"""Optional per-application TCP listeners, forwarding only to Gluetun's HTTP proxy."""
import asyncio
import ipaddress
import logging
import os
import re
import threading
import time

log = logging.getLogger(__name__)
RELAY = 4
PRIVATE = tuple(map(ipaddress.ip_network, ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16', '127.0.0.0/8')))


def allowed_networks():
    networks = []
    for value in os.getenv('TRAFFIC_RELAY_ALLOW', '').split(','):
        if not value.strip():
            continue
        net = ipaddress.IPv4Network(value.strip())
        if not any(net.subnet_of(parent) for parent in PRIVATE):
            raise ValueError('allow')
        networks.append(net)
    if not networks:
        raise ValueError('allow')
    return tuple(networks)


def listeners(text):
    upstream = int(os.getenv('GLUETUN_PROXY_PORT', '8887'))
    result = {}
    if len(text) > 2048:
        raise ValueError('ports')
    for line in text.splitlines():
        if not line.strip():
            continue
        name, _, raw = line.partition('=')
        name, raw = name.strip(), raw.strip()
        if not re.fullmatch(r'[\w][\w .-]{0,39}', name) or not re.fullmatch('[0-9]{4,5}', raw):
            raise ValueError('ports')
        port = int(raw)
        if (not 1024 <= port <= 65535 or port in (8765, 8766, upstream) or
                port in result or name.casefold() in (n.casefold() for n in result.values())):
            raise ValueError('ports')
        result[port] = name
    if not 1 <= len(result) <= 32:
        raise ValueError('ports')
    return result


class Relay:
    """One bounded asyncio worker per monitor. Config changes close old streams."""
    def __init__(self):
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._worker = None
        self._pending = {}
        self._config = None
        self.status = 'off'
        self._retry = 0

    def drain(self):
        with self._lock:
            pending, self._pending = self._pending, {}
            return pending

    def close(self):
        self._stop.set()
        if self._worker:
            self._worker.join(timeout=3)
            if self._worker.is_alive():
                self.status = 'error'
                return
        self._worker = self._config = None
        self.status = 'off'
        self._retry = 0

    def configure(self, text):
        if self._config == text and ((self._worker and self._worker.is_alive())
                                     or time.monotonic() < self._retry):
            return
        self.close()
        if self._worker is not None:
            return
        try:
            ports = listeners(text)
            networks = allowed_networks()
            target = (os.environ.get('GLUETUN_HOST', 'host.docker.internal'),
                      int(os.environ.get('GLUETUN_PROXY_PORT', '8887')))
            self._config = text
            self.status = 'starting'
            self._stop.clear()
            self._worker = threading.Thread(target=self._run, args=(ports, networks, target),
                                            name='traffic-relay', daemon=True)
            self._worker.start()
        except (ValueError, RuntimeError):
            self._worker = None
            self.status = 'error'

    def _run(self, ports, networks, target):
        try:
            asyncio.run(self._serve(ports, networks, target))
        except Exception as exc:
            self.status = 'error'
            self._retry = time.monotonic() + 60
            log.warning('Traffic relay unavailable (%s)', type(exc).__name__)

    async def _serve(self, ports, networks, target):
        servers, active = [], set()

        def accept(reader, writer):
            peer = writer.get_extra_info('peername')
            if (self._stop.is_set() or len(active) >= 128 or not peer or
                    not any(ipaddress.ip_address(peer[0]) in net for net in networks)):
                writer.close()
                return
            name = ports[writer.get_extra_info('sockname')[1]]
            task = asyncio.create_task(self._forward(name, reader, writer, target))
            active.add(task)
            task.add_done_callback(active.discard)

        try:
            for port in ports:
                servers.append(await asyncio.start_server(
                    accept, '0.0.0.0', port, start_serving=False, backlog=64))
            for server in servers:
                await server.start_serving()
            self.status = 'active'
            while not self._stop.is_set():
                await asyncio.sleep(.2)
        finally:
            for server in servers:
                server.close()
            for task in active:
                task.cancel()
            await asyncio.gather(*active, return_exceptions=True)

    async def _forward(self, name, reader, writer, target):
        # Opaque streams preserve CONNECT, TLS, and the proxy's own authentication.
        last = time.monotonic()
        upstream = None
        tasks = []

        async def copy(source, dest, direction):
            nonlocal last
            while chunk := await source.read(65536):
                dest.write(chunk)
                await asyncio.wait_for(dest.drain(), 60)
                last = time.monotonic()
                with self._lock:
                    key = (int(time.time() // 60) * 60, name, RELAY)
                    self._pending.setdefault(key, [0] * 6)[direction] += len(chunk)
            dest.write_eof()

        try:
            reply, upstream = await asyncio.wait_for(asyncio.open_connection(*target), 8)
            tasks = [asyncio.create_task(copy(reader, upstream, 1)),
                     asyncio.create_task(copy(reply, writer, 0))]
            while True:
                done, _ = await asyncio.wait(tasks, timeout=30, return_when=asyncio.FIRST_EXCEPTION)
                if done or time.monotonic() - last >= 600:
                    break
        except (OSError, TimeoutError):
            pass
        finally:
            for task in tasks:
                task.cancel()
            writer.close()
            if upstream:
                upstream.close()
            await asyncio.gather(*tasks, return_exceptions=True)
