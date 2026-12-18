"""Optional per-socket accounting for containers in Gluetun's network namespace."""
import json
import logging
import select
import subprocess
import time
from pathlib import Path

log = logging.getLogger(__name__)
ROOT = Path('/host-cgroup')
HELPER = '/usr/local/bin/gc-count'


def discover(api, tunnel_id):
    """Use one Docker list request. Ignore unrelated namespaces and sidecars."""
    rows = api.containers()
    tunnel = next(row for row in rows if row['Id'] == tunnel_id)
    targets = {'container:' + tunnel_id, 'container:' + tunnel['Names'][0].lstrip('/')}
    return sorted(
        (row['Id'], row['Names'][0].lstrip('/'), row['Id'] == tunnel_id)
        for row in rows if row['Id'] == tunnel_id or
        row.get('HostConfig', {}).get('NetworkMode') in targets
    )


def group_generation(container_id):
    # A Docker restart can replace a cgroup without changing the container ID.
    for rel in (f'system.slice/docker-{container_id}.scope', f'docker/{container_id}'):
        try:
            return (ROOT / rel).stat().st_ino
        except FileNotFoundError:
            continue
    return None


class AppMeter:
    def __init__(self):
        self.proc = None
        self.identity = None
        self.groups = []
        self.generation = ()
        self.previous = None
        self.refresh = self.retry = 0
        self.status = 'waiting'

    def close(self):
        if self.proc is not None:
            proc, self.proc = self.proc, None
            proc.kill()
            proc.wait()
            proc.stdin.close()
            proc.stdout.close()
        self.previous = self.identity = None
        self.refresh = self.retry = 0
        self.status = 'waiting'

    def sample(self, reader, reading):
        now = time.monotonic()
        if now < self.retry:
            return {}
        try:
            if not (ROOT / 'cgroup.controllers').is_file():
                raise FileNotFoundError('missing cgroup v2 mount')
            if self.identity != reading.identity or now >= self.refresh:
                groups = discover(reader._get_client().api, reading.container_id)
                generation = tuple(group_generation(g[0]) for g in groups)
                if (self.identity != reading.identity or groups != self.groups
                        or generation != self.generation):
                    self.close()
                    self.groups = groups
                    self.generation = generation
                    index = reading.identity.rsplit('|', 1)[-1]
                    self.proc = subprocess.Popen(
                        [HELPER, str(ROOT), index, *(g[0] for g in groups)],
                        stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                        env={},
                    )
                    self.identity = reading.identity
                self.refresh = now + 30
            rows = self.deltas(len(self.groups), 6)
            return {(name, proxy): row for (_, name, proxy), row in zip(self.groups, rows, strict=True)
                    if any(row)}
        except Exception as exc:
            self.close()
            self.status = 'mount' if not (ROOT / 'cgroup.controllers').is_file() else 'unavailable'
            self.retry = now + 60
            log.warning('VPN app counters unavailable (%s)', type(exc).__name__)
            return {}

    def deltas(self, count, width):
        self.proc.stdin.write(b'\n')
        self.proc.stdin.flush()
        if not select.select([self.proc.stdout], [], [], 2)[0]:
            raise TimeoutError('eBPF helper timed out')
        values = json.loads(self.proc.stdout.readline(32768))
        if len(values) != count or any(
            len(row) != width or not all(type(v) is int and v >= 0 for v in row)
            for row in values
        ):
            raise ValueError('invalid eBPF counters')
        old, self.previous = self.previous, values
        self.status = 'active'
        if old is None:
            return [[0] * width for _ in range(count)]
        return [[max(0, v - p) for v, p in zip(row, prev, strict=True)]
                for row, prev in zip(values, old, strict=True)]


def add(target, key, values):
    slot = target.setdefault(key, [0] * 6)
    for i, value in enumerate(values):
        slot[i] += value


def periods(bucket):
    from .vpn_traffic import local_day, local_month
    return (('minute', str(bucket)), ('hour', str(bucket // 3600 * 3600)),
             ('day', local_day(bucket)), ('month', local_month(bucket)))


def record(pending, delta, samples):
    from .vpn_traffic import split_over_minutes
    if delta is None or delta.event not in ('ok', 'wrap'):
        return
    for (name, proxy), values in samples.items():
        for i, value in enumerate(values):
            if value:
                for bucket, part in split_over_minutes(delta.start, delta.end, value):
                    pending.setdefault((bucket, name, proxy), [0] * 6)[i] += part


def persist(db, pending):
    db.executemany("""
        INSERT INTO vpn_traffic_apps VALUES (?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT(period,bucket,name,proxy) DO UPDATE SET
          tcp_rx=tcp_rx+excluded.tcp_rx, tcp_tx=tcp_tx+excluded.tcp_tx,
          udp_rx=udp_rx+excluded.udp_rx, udp_tx=udp_tx+excluded.udp_tx,
          other_rx=other_rx+excluded.other_rx, other_tx=other_tx+excluded.other_tx
    """, [(period, key, name, proxy, *values)
          for (bucket, name, proxy), values in pending.items()
          for period, key in periods(bucket)])


def breakdown(range_key, source, pending, summary, status, paths=None, relay=None, direct=True):
    from .traffic_relay import RELAY
    from .traffic_paths import CLIENT, GATEWAY
    from .database import get_db
    if range_key == 'months':
        period, start = 'month', ''
    elif range_key in ('7d', '30d'):
        period, start = 'day', source[0]['t']
    else:
        period, start = 'minute', str(source[0]['t'])
    totals = {}
    with get_db() as db:
        for row in db.execute("""
            SELECT name, proxy, SUM(tcp_rx), SUM(tcp_tx), SUM(udp_rx), SUM(udp_tx),
                   SUM(other_rx), SUM(other_tx) FROM vpn_traffic_apps
            WHERE period=? AND bucket>=? GROUP BY name,proxy
        """, (period, start)):
            add(totals, (row[0], row[1]), row[2:])
    for (bucket, name, proxy), values in pending.items():
        if dict(periods(bucket))[period] >= start:
            add(totals, (name, proxy), values)
    rows, clients, relayed = [], [], []
    remaining = [summary['rx'], summary['tx']]
    for (name, proxy), values in sorted(totals.items(), key=lambda item: -sum(item[1])):
        if proxy == RELAY:
            if relay is not None:
                relayed.append(dict(name=name, rx=values[0], tx=values[1]))
            continue
        if not direct:
            continue
        if proxy in (GATEWAY, CLIENT) and paths is None:
            continue
        if proxy == CLIENT:
            clients.append(dict(name=name, protocol='TCP', rx=values[0], tx=values[1]))
            continue
        for i, proto in enumerate(('TCP', 'UDP', 'other')):
            rx, tx = values[2*i:2*i+2]
            if rx or tx:
                item = dict(name=name, proxy=proxy == 1, protocol=proto, rx=rx, tx=tx)
                if proxy == GATEWAY:
                    item['gateway'] = True
                rows.append(item)
                remaining[0] -= rx
                remaining[1] -= tx
    result = dict(status=status, rows=rows, rx=remaining[0], tx=remaining[1])
    if relay is not None:
        result['relay'] = dict(status=relay.status, rows=relayed)
    if paths is not None:
        result['paths'] = dict(clients=clients, proxy=paths.proxy_status, gateway=paths.gateway_status)
    return result


def tooltip_rows(totals, seconds, kinds):
    return [[name, kind, sum(values[::2]) / seconds, sum(values[1::2]) / seconds]
            for (name, kind), values in sorted(totals.items(), key=lambda pair: -sum(pair[1]))
            if kind in kinds and any(values)]


def annotate(chart, pending, kinds, rate):
    """Match only the bytes in each displayed bucket, including unflushed data."""
    from .database import get_db
    if not chart or not chart['points']:
        return
    width = chart['width']
    first = chart['points'][0]['t']
    if isinstance(first, str):
        period = 'day' if width else 'month'
    else:
        period = 'hour' if width == 3600 else 'minute'
    grouped = {}

    def include(bucket, name, kind, rx, tx):
        if kind in kinds:
            key = bucket if isinstance(first, str) else int(bucket) // width * width
            add(grouped.setdefault(key, {}), (name, kind), [rx, tx])

    with get_db() as db:
        for row in db.execute("""
            SELECT bucket, name, proxy, tcp_rx+udp_rx+other_rx, tcp_tx+udp_tx+other_tx
            FROM vpn_traffic_apps WHERE period=? AND bucket>=?
        """, (period, str(first))):
            include(*row)
    for (bucket, name, kind), values in pending.items():
        include(dict(periods(bucket))[period], name, kind, sum(values[::2]), sum(values[1::2]))
    for point in chart['points']:
        point['apps'] = tooltip_rows(grouped.get(point['t'], {}), width if rate else 1, kinds)
