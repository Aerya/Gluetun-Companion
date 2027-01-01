"""
Live latency, jitter and packet loss of the production VPN tunnel.

One ``ping`` runs inside the production Gluetun container
(``GLUETUN_CONTAINER``), so every probe leaves through its VPN interface and is
subject to its kill switch.  It sends one probe per second, in bursts of
``BURST`` probes: if Companion stops, the command left inside Gluetun ends by
itself within seconds.  Only ``docker exec`` is needed, exactly as for
:mod:`app.vpn_traffic`: no extra container, capability or port.

* latency - round-trip time of a probe, in ms;
* jitter  - mean absolute difference between consecutive round-trip times;
* loss    - probes without a reply within ``REPLY_TIMEOUT`` seconds.

Time during which nothing could be measured (Gluetun stopped, Docker exec
refused) is left empty.  It is never reported as packet loss.
"""

from __future__ import annotations

import ipaddress
import logging
import os
import re
import threading
import time
from collections import deque

from . import docker_exec

logger = logging.getLogger(__name__)

BURST = 30
REPLY_TIMEOUT = 2.0
WINDOW_SECS = 60                    # statistics shown as "current"
LIVE_BUFFER_SECS = 15 * 60
RETENTION_SECS = 31 * 86400
PURGE_EVERY_SECS = 3600
ERROR_RETRY_SECS = 10
STALE_SECS = 15
DEFAULT_TARGET = '1.1.1.1'

SETTING_DEFAULTS = {
    'latency_monitor_enabled': '0',
    'latency_target': DEFAULT_TARGET,
}

SCHEMA = '''
    CREATE TABLE IF NOT EXISTS vpn_latency_minute (
        target      TEXT NOT NULL,
        bucket      INTEGER NOT NULL,
        sent        INTEGER NOT NULL DEFAULT 0,
        received    INTEGER NOT NULL DEFAULT 0,
        rtt_sum     REAL NOT NULL DEFAULT 0,
        rtt_min     REAL,
        rtt_max     REAL,
        jitter_sum  REAL NOT NULL DEFAULT 0,
        jitter_n    INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (target, bucket)
    );
'''

# range -> (duration, seconds per point)
RANGES = {
    '1h': (3600, 60),
    '24h': (86400, 300),
    '7d': (7 * 86400, 1800),
    '30d': (30 * 86400, 7200),
}

# Never starts with "-", so it cannot be read as a ping option.
_LABEL_RE = re.compile(r'[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?')
# BusyBox: "seq=0 ttl=57 time=9.1 ms" - iputils: "icmp_seq=1 ttl=57 time=9.1 ms"
_REPLY_RE = re.compile(r'\b(icmp_)?seq=(\d+)\b.*?\btime[=<]([\d.]+)')


def ensure_schema(db) -> None:
    # The original fork had no target column. Keep those unlabelled
    # observations separate instead of attributing them to today's target.
    columns = {row[1] for row in db.execute('PRAGMA table_info(vpn_latency_minute)')}
    if columns and 'target' not in columns:
        db.execute('ALTER TABLE vpn_latency_minute RENAME TO vpn_latency_unlabelled')
    db.executescript(SCHEMA)
    for key, value in SETTING_DEFAULTS.items():
        db.execute('INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)', (key, value))


def valid_target(value: str | None) -> bool:
    if not value or len(value) > 253 or '%' in value:
        return False
    try:
        ipaddress.ip_address(value)
        return True
    except ValueError:
        return (not re.fullmatch(r'[0-9.]+', value)
                and all(_LABEL_RE.fullmatch(label) for label in value.removesuffix('.').split('.')))


def parse_reply(line: str) -> tuple[int, float] | None:
    """Return ``(zero-based probe index, rtt in ms)`` or ``None``."""
    match = _REPLY_RE.search(line)
    if not match:
        return None
    index = int(match[2]) - (1 if match[1] else 0)
    return (index, float(match[3])) if index >= 0 else None


class Unavailable(Exception):
    """Nothing can be measured; ``args[0]`` is the reason shown to the user."""


class DockerPinger:
    """Run ``ping`` inside Gluetun and yield its output line by line."""

    def __init__(self, client_factory=None):
        self._client_factory = client_factory
        self._client = None

    def _api(self):
        if self._client is None:
            if self._client_factory is not None:
                self._client = self._client_factory()
            else:
                import docker
                # Same optional least-privilege proxy as the traffic monitor.
                dedicated = os.environ.get('TRAFFIC_DOCKER_HOST', '').strip()
                self._client = (docker.DockerClient(base_url=dedicated, timeout=15)
                                if dedicated else docker.from_env(timeout=15))
        return self._client.api

    def lines(self, container: str, target: str):
        try:
            api = self._api()
        except Exception as exc:
            self._client = None
            raise Unavailable('docker_unreachable') from exc
        gate = docker_exec.gate_for(api)
        permission = gate.check(api)
        if permission == docker_exec.DENIED:
            raise Unavailable('exec_forbidden')
        if permission == docker_exec.UNKNOWN:
            self._client = None
            raise Unavailable('docker_unreachable')
        try:
            exec_id = api.exec_create(
                container,
                ['ping', '-c', str(BURST), '-W', str(int(REPLY_TIMEOUT)),
                 '-w', str(BURST + int(REPLY_TIMEOUT)), target],
                stdout=True, stderr=True, tty=False, privileged=False,
            )['Id']
            stream = api.exec_start(exec_id, stream=True, tty=False)
            try:
                pending = b''
                for chunk in stream:
                    pending += chunk
                    *complete, pending = pending.split(b'\n')
                    for line in complete:
                        yield line.decode('utf-8', errors='replace').strip()
                if pending:
                    yield pending.decode('utf-8', errors='replace').strip()
            finally:
                # docker-py 7.2 closes the socket but leaves the HTTP reader
                # open until cyclic GC (https://github.com/docker/docker-py/issues/3345).
                # Capture it before cancellation, including on early generator exit.
                response = getattr(stream, '_response', None)
                try:
                    stream.close()
                except (AttributeError, OSError, ValueError):
                    pass  # Already closed by the peer.
                finally:
                    if response is not None:
                        response.close()
        except Exception as exc:
            code = docker_exec._status_code(exc)
            if code in docker_exec.DENIED_CODES:
                gate.mark_denied()
                raise Unavailable('exec_forbidden') from exc
            if code in (404, 409):
                raise Unavailable('container_down') from exc
            self._client = None
            raise Unavailable('docker_unreachable') from exc


class LatencyMonitor:
    def __init__(self, container_name: str, pinger=None, clock=time.time, settings_getter=None):
        self.container_name = container_name
        self.pinger = pinger or DockerPinger()
        self.clock = clock
        self._settings_getter = settings_getter
        self._lock = threading.RLock()
        self._samples: deque = deque()       # (ts, rtt or None, difference or None)
        self._minutes: dict[tuple[str, int], list] = {}
        self._sample_target = self.target()
        self._pending: dict[int, float] = {}
        self._burst_start: float | None = None
        self._next = 0
        self._previous_rtt: float | None = None
        self._reason = 'starting'
        self._last_purge = 0.0
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None

    # ── settings ──
    def _setting(self, key: str) -> str:
        if self._settings_getter is not None:
            return self._settings_getter(key, SETTING_DEFAULTS[key])
        from .database import get_setting
        return get_setting(key, SETTING_DEFAULTS[key])

    def enabled(self) -> bool:
        return self._setting('latency_monitor_enabled') == '1'

    def target(self) -> str:
        value = self._setting('latency_target').strip()
        return value if valid_target(value) else DEFAULT_TARGET

    # ── samples ──
    def _record(self, ts: float, rtt: float | None) -> None:
        difference = None
        if rtt is not None:
            if self._previous_rtt is not None:
                difference = abs(rtt - self._previous_rtt)
            self._previous_rtt = rtt
        # Store the same millisecond precision as the incremental API cursor.
        ts = round(ts, 3)
        if self._samples:
            ts = max(ts, round(self._samples[-1][0] + 0.001, 3))
        self._samples.append((ts, rtt, difference))
        while self._samples and self._samples[0][0] < ts - LIVE_BUFFER_SECS:
            self._samples.popleft()
        slot = self._minutes.setdefault((self._sample_target, int(ts // 60) * 60), [0, 0, 0.0, None, None, 0.0, 0])
        slot[0] += 1
        if rtt is not None:
            slot[1] += 1
            slot[2] += rtt
            slot[3] = rtt if slot[3] is None else min(slot[3], rtt)
            slot[4] = rtt if slot[4] is None else max(slot[4], rtt)
        if difference is not None:
            slot[5] += difference
            slot[6] += 1

    def _settle(self, now: float) -> None:
        """Wait for out-of-order replies until each probe's own deadline."""
        if self._burst_start is None:
            return
        while self._next < BURST:
            sent = self._burst_start + self._next
            if self._next not in self._pending and now < sent + REPLY_TIMEOUT:
                break
            self._record(sent, self._pending.pop(self._next, None))
            self._next += 1

    def _reply(self, index: int, rtt: float, now: float) -> None:
        if self._next <= index < BURST and rtt <= REPLY_TIMEOUT * 1000:
            self._pending.setdefault(index, rtt)
        self._settle(now)

    def _pause(self, reason: str) -> None:
        with self._lock:
            self._burst_start = None
            self._previous_rtt = None
            self._reason = reason

    # ── loop ──
    def run_burst(self) -> float:
        """Run one burst and return how long to wait before the next one."""
        if not self.enabled():
            self._pause('disabled')
            return ERROR_RETRY_SECS
        target = self.target()
        with self._lock:
            if target != self._sample_target or self._reason == 'disabled':
                self._samples.clear()
                self._previous_rtt = None
                self._sample_target = target
                self._reason = 'starting'
            self._pending.clear()
            self._next = 0
        started = False       # ping printed its banner: probes are being sent
        answered = False
        error = ''
        lines = self.pinger.lines(self.container_name, target)
        try:
            for line in lines:
                if not self.enabled() or self.target() != target:
                    self._pause('starting')
                    return 0
                now = self.clock()
                with self._lock:
                    reply = parse_reply(line)
                    if not started and (line.startswith('PING ') or reply):
                        started = True
                        self._burst_start, self._next, self._reason = now, 0, ''
                    if reply:
                        answered = True
                        self._reply(*reply, now)
                    elif line.startswith('ping:') or 'exec failed' in line:
                        error = line
                    if not reply:
                        self._settle(now)
        except Unavailable as exc:
            self._pause(exc.args[0])
            return ERROR_RETRY_SECS
        finally:
            lines.close()

        if 'exec failed' in error:
            self._pause('ping_missing')
            return ERROR_RETRY_SECS
        now = self.clock()
        with self._lock:
            if not started:
                self._pause('probe_failed' if error else 'container_down')
                return ERROR_RETRY_SECS
            if error and not answered:
                # The kill switch or a missing route rejected the probe locally:
                # the tunnel does not carry traffic, which is a lost probe.
                if self._next == 0:
                    self._record(now, None)
                self._burst_start, self._reason = None, ''
                return 3
            self._settle(now)
            self._burst_start = None
        return 0

    def _run(self) -> None:
        while True:
            try:
                wait = self.run_burst()
                self.flush()
            except Exception:
                logger.warning('Tunnel latency: burst failed', exc_info=True)
                self._pause('docker_unreachable')
                wait = ERROR_RETRY_SECS
            if wait:
                self._wake.wait(wait)
            self._wake.clear()

    def start(self) -> None:
        with self._lock:
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._run, name='tunnel-latency', daemon=True)
                self._thread.start()
                logger.info('Tunnel latency monitor started (container: %s)', self.container_name)

    def wake(self) -> None:
        self._wake.set()

    # ── persistence ──
    def flush(self) -> None:
        from .database import get_db
        with self._lock:
            minutes, self._minutes = self._minutes, {}
        now = self.clock()
        purge = now - self._last_purge >= PURGE_EVERY_SECS
        if not minutes and not purge:
            return
        try:
            with get_db() as db:
                db.executemany('''
                    INSERT INTO vpn_latency_minute VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(target, bucket) DO UPDATE SET
                        sent = sent + excluded.sent,
                        received = received + excluded.received,
                        rtt_sum = rtt_sum + excluded.rtt_sum,
                        rtt_min = MIN(COALESCE(rtt_min, excluded.rtt_min), COALESCE(excluded.rtt_min, rtt_min)),
                        rtt_max = MAX(COALESCE(rtt_max, excluded.rtt_max), COALESCE(excluded.rtt_max, rtt_max)),
                        jitter_sum = jitter_sum + excluded.jitter_sum,
                        jitter_n = jitter_n + excluded.jitter_n
                ''', [(target, bucket, *slot) for (target, bucket), slot in minutes.items()])
                if purge:
                    db.execute('DELETE FROM vpn_latency_minute WHERE bucket < ?',
                               (int(now - RETENTION_SECS),))
                    self._last_purge = now
        except Exception as exc:
            logger.warning('Tunnel latency: %d minute(s) not saved (%s)', len(minutes), exc)

    # ── read side ──
    def live(self, since: float | None = None) -> dict:
        now = self.clock()
        enabled, target = self.enabled(), self.target()
        with self._lock:
            if enabled and self._sample_target == target:
                self._settle(now)
                samples, reason = list(self._samples), self._reason
            else:
                samples, reason = [], 'starting'
        recent = [s for s in samples if s[0] > now - WINDOW_SECS]
        rtts = [s[1] for s in recent if s[1] is not None]
        differences = [s[2] for s in recent if s[2] is not None]
        if not enabled:
            status, reason = 'disabled', ''
        elif reason:
            status = 'starting' if reason in ('starting', 'disabled') else 'unavailable'
        elif not recent or recent[-1][0] < now - STALE_SECS:
            status = 'starting'
        elif all(s[1] is None for s in recent[-5:]):
            status = 'no_reply'
        else:
            status = 'ok'
        measuring = status in ('ok', 'no_reply')
        return {
            'now': now, 'status': status, 'reason': reason, 'target': target,
            'rtt': round(recent[-1][1], 2) if measuring and recent[-1][1] is not None else None,
            'avg': round(sum(rtts) / len(rtts), 2) if measuring and rtts else None,
            'min': min(rtts) if measuring and rtts else None,
            'max': max(rtts) if measuring and rtts else None,
            'jitter': round(sum(differences) / len(differences), 2) if measuring and differences else None,
            'loss': round(100 * (len(recent) - len(rtts)) / len(recent), 1) if measuring else None,
            'samples': [[round(t, 3), r, None if d is None else round(d, 2)]
                        for t, r, d in samples if since is None or t > since],
        }

    def history(self, range_key: str, target: str | None = None) -> dict:
        from .database import get_db
        duration, step = RANGES[range_key]
        target = target or self.target()
        self.flush()
        now = self.clock()
        with get_db() as db:
            rows = db.execute('''
                SELECT bucket / ? * ? AS t, SUM(sent) AS sent, SUM(received) AS received,
                       SUM(rtt_sum) AS rtt_sum, MIN(rtt_min) AS lo, MAX(rtt_max) AS hi,
                       SUM(jitter_sum) AS jitter_sum, SUM(jitter_n) AS jitter_n
                FROM vpn_latency_minute WHERE target = ? AND bucket >= ? GROUP BY t ORDER BY t
            ''', (step, step, target, int(now - duration))).fetchall()
        return {
            'target': target, 'range': range_key, 'start': now - duration, 'end': now, 'step': step,
            'points': [{
                't': r['t'],
                'avg': round(r['rtt_sum'] / r['received'], 2) if r['received'] else None,
                'min': r['lo'], 'max': r['hi'],
                'jitter': round(r['jitter_sum'] / r['jitter_n'], 2) if r['jitter_n'] else None,
                'loss': round(100 * (r['sent'] - r['received']) / r['sent'], 2) if r['sent'] else None,
            } for r in rows],
        }


_monitor: LatencyMonitor | None = None
_monitor_lock = threading.Lock()


def get_monitor(container_name: str) -> LatencyMonitor:
    global _monitor
    with _monitor_lock:
        if _monitor is None:
            _monitor = LatencyMonitor(container_name)
        return _monitor
