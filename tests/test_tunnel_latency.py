import http.client
import socket
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

import requests
import urllib3
from docker.types import CancellableStream

from app import database, tunnel_latency as tl


class ParseTest(unittest.TestCase):
    def test_busybox_and_iputils_replies(self):
        self.assertEqual(tl.parse_reply('64 bytes from 1.1.1.1: seq=0 ttl=57 time=9.123 ms'), (0, 9.123))
        self.assertEqual(tl.parse_reply('64 bytes from 1.1.1.1: icmp_seq=1 ttl=57 time=9.1 ms'), (0, 9.1))
        self.assertIsNone(tl.parse_reply('PING 1.1.1.1 (1.1.1.1): 56 data bytes'))
        self.assertIsNone(tl.parse_reply('From 10.0.0.1 icmp_seq=1 Destination Host Unreachable'))

    def test_legacy_history_is_preserved_without_misattribution(self):
        db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        db.execute('CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT)')
        db.execute('CREATE TABLE vpn_latency_minute (bucket INTEGER PRIMARY KEY)')
        db.execute('INSERT INTO vpn_latency_minute VALUES (60)')
        tl.ensure_schema(db)
        tl.ensure_schema(db)
        self.assertEqual(db.execute('SELECT bucket FROM vpn_latency_unlabelled').fetchall(), [(60,)])
        self.assertEqual(db.execute('SELECT target FROM vpn_latency_minute').fetchall(), [])

    def test_target_cannot_be_an_option_or_a_command(self):
        for good in ('1.1.1.1', 'example.com', '::1', '2606:4700:4700::1111'):
            self.assertTrue(tl.valid_target(good), good)
        for bad in ('', '-f', '1.1.1.1 -f', 'a;b', '$(id)', 'host:123', '1..2', '999.999.999.999', 'a\nb', None):
            self.assertFalse(tl.valid_target(bad), bad)


class Clock:
    def __init__(self):
        self.now = 1_800_000_000.0

    def __call__(self):
        return self.now


class Script:
    """Replays (seconds since the burst began, line)."""

    def __init__(self, clock, *bursts):
        self.clock, self.bursts = clock, list(bursts)

    def lines(self, container, target):
        start = self.clock.now
        burst = self.bursts.pop(0)
        if isinstance(burst, Exception):
            raise burst
        for at, line in burst:
            self.clock.now = start + at
            yield line


def reply(seq, rtt):
    return seq + rtt / 1000, f'64 bytes from 1.1.1.1: seq={seq} ttl=57 time={rtt} ms'


BANNER = (0, 'PING 1.1.1.1 (1.1.1.1): 56 data bytes')
END = (32, '30 packets transmitted')


class MonitorTest(unittest.TestCase):
    def monitor(self, *bursts, **settings):
        clock = Clock()
        values = {**tl.SETTING_DEFAULTS, 'latency_monitor_enabled': '1', **settings}
        return tl.LatencyMonitor('gluetun', Script(clock, *bursts), clock,
                                 lambda key, default: values.get(key, default)), clock

    def test_latency_and_jitter(self):
        rtts = [10, 14, 10] + [10] * 27
        monitor, _ = self.monitor([BANNER, *(reply(i, r) for i, r in enumerate(rtts))])
        self.assertEqual(monitor.run_burst(), 0)
        live = monitor.live()
        self.assertEqual((live['status'], live['rtt'], live['min'], live['max'], live['loss']), ('ok', 10, 10, 14, 0))
        self.assertAlmostEqual(live['jitter'], 8 / 29, places=2)

    def test_missing_replies_are_losses_and_late_ones_are_not_counted_twice(self):
        burst = [BANNER, *(reply(i, 10) for i in range(30) if i not in (5, 6, 20))]
        burst.insert(7, (8.5, '64 bytes from 1.1.1.1: seq=5 ttl=57 time=3500 ms'))
        monitor, _ = self.monitor(sorted(burst, key=lambda x: x[0]))
        monitor.run_burst()
        live = monitor.live()
        self.assertEqual(len(live['samples']), 30)
        self.assertEqual(live['loss'], 10.0)

    def test_reordered_and_expired_replies(self):
        monitor, _ = self.monitor([BANNER, reply(1, 10), reply(0, 1300), reply(2, 2200), END])
        monitor.run_burst()
        values = [s[1] for s in monitor.live()['samples']]
        self.assertEqual(values[:3], [1300, 10, None])
        self.assertEqual(len(values), 30)

    def test_loss_is_visible_while_ping_prints_nothing(self):
        monitor, clock = self.monitor([BANNER, reply(0, 10), END])
        lines = monitor.pinger.lines('gluetun', '1.1.1.1')
        monitor._burst_start, monitor._next, monitor._reason = clock.now, 0, ''
        next(lines)
        monitor._reply(0, 10, clock.now)
        clock.now += 9
        live = monitor.live()
        self.assertEqual(live['status'], 'no_reply')
        self.assertIsNone(live['rtt'])

    def test_total_outage_is_full_loss(self):
        monitor, _ = self.monitor([BANNER, END])
        monitor.run_burst()
        live = monitor.live()
        self.assertEqual((live['status'], live['loss'], live['avg'], len(live['samples'])), ('no_reply', 100.0, None, 30))

    def test_blocked_by_kill_switch_is_a_loss(self):
        monitor, _ = self.monitor([BANNER, (0, 'ping: sendto: Operation not permitted')])
        self.assertGreater(monitor.run_burst(), 0)
        self.assertEqual(monitor.live()['status'], 'no_reply')

    def test_unmeasurable_time_is_not_a_loss(self):
        for burst, reason in (
            ([(0, "ping: bad address 'invalid'")], 'probe_failed'),
            (tl.Unavailable('exec_forbidden'), 'exec_forbidden'),
            ([(0, 'OCI runtime exec failed: exec: "ping": executable file not found in $PATH')], 'ping_missing'),
            ([], 'container_down'),
        ):
            monitor, _ = self.monitor(burst)
            self.assertGreater(monitor.run_burst(), 0)
            live = monitor.live()
            self.assertEqual((live['status'], live['reason'], live['loss'], live['samples']),
                             ('unavailable', reason, None, []))

    def test_gluetun_stopping_mid_burst_is_not_counted_afterwards(self):
        monitor, clock = self.monitor([BANNER, reply(0, 10), reply(1, 10)])
        monitor.run_burst()
        clock.now += 20
        live = monitor.live()
        self.assertEqual(len(live['samples']), 2)
        self.assertEqual(live['status'], 'starting')

    def test_disabled(self):
        monitor, _ = self.monitor(latency_monitor_enabled='0')
        monitor.run_burst()
        self.assertEqual(monitor.live()['status'], 'disabled')

    def test_since_returns_only_new_samples(self):
        monitor, clock = self.monitor([BANNER, *(reply(i, 10) for i in range(30))])
        clock.now += 0.0004
        monitor.run_burst()
        samples = monitor.live()['samples']
        self.assertEqual(monitor.live(since=samples[-3][0])['samples'], samples[-2:])

    def test_history_is_persisted_and_purged(self):
        old = database._db_path
        with tempfile.TemporaryDirectory() as folder:
            database._db_path = str(Path(folder) / 'x.db')
            try:
                with database.get_db() as db:
                    db.execute('CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT)')
                    tl.ensure_schema(db)
                    db.execute("INSERT INTO vpn_latency_minute (target, bucket, sent) VALUES ('1.1.1.1', 60, 9)")
                full = [BANNER, *(reply(i, 10 if i % 2 else 20) for i in range(30) if i != 3)]
                monitor, _ = self.monitor(full, list(full))
                monitor.run_burst()
                monitor.flush()
                monitor.run_burst()
                points = monitor.history('30d')['points']
                self.assertEqual(sum(p['loss'] for p in points) / len(points), points[0]['loss'])
                self.assertAlmostEqual(points[0]['loss'], 3.33, places=2)
                self.assertEqual((points[0]['min'], points[0]['max']), (10, 20))
                with database.get_db() as db:
                    self.assertIsNone(db.execute('SELECT 1 FROM vpn_latency_minute WHERE bucket = 60').fetchone())
            finally:
                database._db_path = old


class DockerPingerTest(unittest.TestCase):
    def pinger(self, chunks, *, stream=None):
        client = MagicMock()
        client.api.base_url = 'http://latency-test'
        missing = Exception()
        missing.status_code = 404
        if stream is None:
            stream = MagicMock()
            stream.__iter__.return_value = iter(chunks)
        self.stream = stream
        client.api.exec_start.side_effect = [missing, stream]
        client.api.exec_create.return_value = {'Id': 'x'}
        return tl.DockerPinger(lambda: client), client.api

    def test_docker_exec_releases_http_reader_before_garbage_collection(self):
        # The Docker SDK closes the socket, but its HTTP file object can keep
        # the descriptor alive until cyclic GC. Exercise the real wrappers.
        sock, peer = socket.socketpair()
        self.addCleanup(sock.close)
        self.addCleanup(peer.close)
        response = requests.Response()
        reader = http.client.HTTPResponse(sock)
        self.addCleanup(reader.close)
        response.raw = urllib3.HTTPResponse(body=reader, original_response=reader,
                                            preload_content=False)
        reader.fp.raw._response = response  # docker.APIClient._get_raw_response_socket
        stream = CancellableStream(iter([b'PING a\n']), response)
        pinger, _ = self.pinger([], stream=stream)
        self.assertEqual(list(pinger.lines('gluetun', '1.1.1.1')), ['PING a'])
        self.assertTrue(response.raw.closed)
        self.assertEqual(sock.fileno(), -1)

    def test_cancelling_a_burst_closes_response_even_if_socket_is_gone(self):
        pinger, _ = self.pinger([b'PING a\n', b'next\n'])
        self.stream.close.side_effect = OSError('socket already closed')
        lines = pinger.lines('gluetun', '1.1.1.1')
        self.assertEqual(next(lines), 'PING a')
        lines.close()
        self.stream.close.assert_called_once()
        self.stream._response.close.assert_called_once()

    def test_lines_are_joined_across_chunks(self):
        pinger, api = self.pinger([b'PING a\n64 by', b'tes\nend'])
        self.assertEqual(list(pinger.lines('gluetun', '1.1.1.1')), ['PING a', '64 bytes', 'end'])
        self.stream.close.assert_called_once()
        container, command = api.exec_create.call_args.args
        self.assertEqual((container, command[0], command[-1]), ('gluetun', 'ping', '1.1.1.1'))


if __name__ == '__main__':
    unittest.main()
