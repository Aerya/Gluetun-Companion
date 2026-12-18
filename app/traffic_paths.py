"""Optional local proxy and existing IPv4 forwarding counters. Never change routes."""
import ipaddress
import json
import logging
import os
import re
import subprocess
import time

from . import docker_exec, traffic_apps

log = logging.getLogger(__name__)
# Stored in the existing integer 'proxy' column. 0 and 1 retain their original meaning.
GATEWAY = 2
CLIENT = 3


def proxy_port(env):
    if env.get('HTTPPROXY', '').lower() not in ('on', 'yes', 'true', '1'):
        return 0
    value = env.get('HTTPPROXY_LISTENING_ADDRESS', ':8888').rsplit(':', 1)[-1]
    return int(value) if re.fullmatch('[0-9]{1,5}', value) and 0 < int(value) <= 65535 else 0


def address(raw):
    ip = ipaddress.ip_address(raw)
    return str(getattr(ip, 'ipv4_mapped', None) or ip)


def mappings(text):
    """Alias=LAN source IP or @container=IP:published-port for pre-NAT accounting."""
    aliases, clients = {}, {}
    if len(text) > 4096:
        raise ValueError
    for line in text.splitlines():
        if not line.strip():
            continue
        name, _, value = line.strip().partition('=')
        local = name.startswith('@')
        name = name[1:] if local else name
        if not re.fullmatch('[a-zA-Z0-9][a-zA-Z0-9_.-]{0,62}', name) or '%' in value:
            raise ValueError
        if local:
            host, _, port = value.rpartition(':')
            if not re.fullmatch('[0-9]{1,5}', port) or not 0 < int(port) <= 65535:
                raise ValueError
            if name in clients or len(clients) >= 32:
                raise ValueError
            if host.startswith('[') and host.endswith(']'):
                host = host[1:-1]
            elif ':' in host:
                raise ValueError
            clients[name] = (address(host), int(port))
        else:
            ip = address(value)
            if ip in aliases or name in aliases.values():
                raise ValueError
            aliases[ip] = name
    return aliases, clients


def inventory(rows, tunnel_id, port, text):
    tunnel = next(r for r in rows if r['Id'] == tunnel_id)
    networks = tunnel['NetworkSettings']['Networks']
    aliases, clients = mappings(text)
    by_ip, selected = {}, {}
    shared = {r.get('HostConfig', {}).get('NetworkMode') for r in rows}
    published = {p['PublicPort'] for p in tunnel.get('Ports', [])
                 if p.get('PrivatePort') == port and p.get('Type') == 'tcp' and 'PublicPort' in p}
    for row in rows:
        if row['Id'] == tunnel_id:
            continue
        name = row['Names'][0].lstrip('/')
        ambiguous = 'container:' + row['Id'] in shared or 'container:' + name in shared
        if name in clients and clients[name][1] in published:
            selected[name] = row['Id']
        for net, endpoint in row['NetworkSettings']['Networks'].items():
            if net not in networks:
                continue
            for key in ('IPAddress', 'GlobalIPv6Address'):
                if endpoint.get(key):
                    ip = address(endpoint[key])
                    by_ip[ip] = None if ambiguous or ip in by_ip else name

    # Ignore NAT gateways and ambiguous peers. Never infer an app by port alone.
    gateways = {address(e[k]) for e in networks.values()
                for k in ('Gateway', 'IPv6Gateway', 'IPAddress', 'GlobalIPv6Address') if e.get(k)}
    peers = {}
    for ip, name in by_ip.items():
        if name and name not in selected and ip not in gateways:
            peers.setdefault(name, []).append(ip)
    names = {r['Names'][0].lstrip('/') for r in rows}
    partial = len(selected) != len(clients)
    for ip, name in aliases.items():
        if ip not in by_ip and ip not in gateways and name not in names:
            peers[name] = [ip]
        else:
            partial = True
    labels = sorted(peers)
    configs = [dict(ID=tunnel_id, Port=port, Peers=[sorted(peers[n]) for n in labels])]
    for name in sorted(selected):
        host, external = clients[name]
        configs.append(dict(ID=selected[name], Port=external, Peers=[[host]]))
        labels.append(name)
    return by_ip, configs, labels, partial


def forward_counts(output, iface, by_ip):
    """Only terminal ACCEPT rules with one exact peer and the actual tunnel."""
    counters = {}
    for line in output.splitlines():
        fields = line.split()
        if len(fields) < 9 or fields[2] != 'ACCEPT' or not fields[1].isdigit():
            continue
        _, size, _, proto, _, incoming, outgoing, src, dst = fields[:9]
        if iface not in (incoming, outgoing) or incoming == outgoing or '*' in (incoming, outgoing):
            continue
        tx = outgoing == iface
        peer = (src if tx else dst).removesuffix('/32')
        name = by_ip.get(peer)
        if not name:
            continue
        idx = {'tcp': 0, 'udp': 2}.get(proto, 4) + int(tx)
        # Rule identity stays in memory. All-protocol rules remain explicitly mixed.
        key = (name, idx, tuple(fields[2:]))
        counters[key] = counters.get(key, 0) + int(size)
    return counters


class PathMeter:
    def __init__(self):
        self.proxy = traffic_apps.AppMeter()
        self.close()

    def close(self):
        self.proxy.close()
        self.key = self.spec = self.previous = None
        self.by_ip, self.configs, self.labels = {}, [], []
        self.refresh = self.retry = self.gateway_retry = 0
        self.proxy_status = self.gateway_status = 'waiting'

    def _gateway(self, client, reading, now):
        if now < self.gateway_retry:
            return {}
        try:
            chain = os.getenv('TRAFFIC_GATEWAY_CHAIN', 'HYDRA_GATEWAY')
            if not re.fullmatch('[a-zA-Z0-9_][a-zA-Z0-9_-]{0,27}', chain):
                raise ValueError
            container = client.containers.get(reading.container_id)
            result = docker_exec.run_in_container(
                container, ['iptables', '-nvxL', chain], stderr=False, privileged=False)
            if not result.ran or result.exit_code != 0:
                raise RuntimeError
            current = forward_counts(result.output.decode(), reading.iface, self.by_ip)
            old, self.previous = self.previous or {}, current
            self.gateway_status = 'active' if current else 'empty'
            samples = {}
            for key, value in current.items():
                name, index, _ = key
                diff = value - old.get(key, value)
                if diff > 0:
                    samples.setdefault((name, GATEWAY), [0] * 6)[index] += diff
            return samples
        except Exception:
            self.previous = None
            self.gateway_status = 'unavailable'
            self.gateway_retry = now + 60
            return {}

    def _proxy(self, now):
        if not self.labels or not self.configs[0]['Port'] or now < self.proxy.retry:
            return {}
        try:
            if self.proxy.proc is None:
                self.proxy.proc = subprocess.Popen(
                    [traffic_apps.HELPER, str(traffic_apps.ROOT), 'proxy'],
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, env={})
                self.proxy.proc.stdin.write(json.dumps(self.configs).encode() + b'\n')
            rows = self.proxy.deltas(len(self.labels), 2)
            self.proxy_status = 'partial' if self.partial else 'active'
            return {(name, CLIENT): [*counts, 0, 0, 0, 0]
                    for name, counts in zip(self.labels, rows, strict=True) if any(counts)}
        except Exception as exc:
            self.proxy.close()
            self.proxy.retry = now + 60
            self.proxy_status = 'unavailable'
            log.warning('Proxy counters unavailable (%s)', type(exc).__name__)
            return {}

    def sample(self, reader, reading, text):
        now = time.monotonic()
        key = (reading.identity, reading.proxy_port, text)
        if key != self.key:
            self.close()
            self.key = key
        if now < self.retry:
            return {}
        try:
            client = reader._get_client()
            if now >= self.refresh:
                info = inventory(client.api.containers(), reading.container_id, reading.proxy_port, text)
                _, configs, labels, partial = info
                spec = (configs, labels, [traffic_apps.group_generation(c['ID']) for c in configs])
                if spec != self.spec:
                    self.proxy.close()
                    self.spec = spec
                    self.proxy_status = 'waiting' if labels else 'empty'
                    if partial:
                        self.proxy_status = 'partial'
                    if not reading.proxy_port:
                        self.proxy_status = 'off'
                self.by_ip, self.configs, self.labels, self.partial = info
                self.refresh = now + 30
            return {**self._proxy(now), **self._gateway(client, reading, now)}
        except Exception as exc:
            self.close()
            self.key = key
            self.proxy_status = self.gateway_status = 'unavailable'
            self.retry = now + 60
            log.warning('Path discovery unavailable (%s)', type(exc).__name__)
            return {}
