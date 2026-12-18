import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app import traffic_relay as relay


@pytest.mark.parametrize('bad', [
    '', 'A=80', 'A=65536', 'A=8765', 'A=8766', 'A=8887', 'A=abc',
    'A=18941\nB=18941', 'A=18941\na=18942', '<script>=18941',
    '\n'.join(f'App{i}={19000+i}' for i in range(33)),
])
def test_invalid_ports(monkeypatch, bad):
    monkeypatch.setenv('GLUETUN_PROXY_PORT', '8887')
    with pytest.raises(ValueError):
        relay.listeners(bad)


def test_allow_list(monkeypatch):
    for bad in ['', '0.0.0.0/0', '::1', '8.8.8.8', '10.0.0.1,172.0.0.0/8']:
        monkeypatch.setenv('TRAFFIC_RELAY_ALLOW', bad)
        with pytest.raises(ValueError):
            relay.allowed_networks()
    monkeypatch.setenv('TRAFFIC_RELAY_ALLOW', '10.0.0.1, 192.168.0.0/24')
    assert len(relay.allowed_networks()) == 2
    assert relay.listeners('Music = 18942\r\nBrowser=18941') == {18942: 'Music', 18941: 'Browser'}


def test_stream_bytes_and_failure():
    async def run():
        worker = relay.Relay()
        target = ('gluetun', 8888)
        client, upstream = MagicMock(), MagicMock()
        client.drain = AsyncMock()
        upstream.drain = AsyncMock()
        request = b'CONNECT example.test:443 HTTP/1.1\r\nProxy-Authorization: Basic dummy\r\n\r\n'
        reply = b'HTTP/1.1 200 OK\r\n\r\n'
        reader, response = asyncio.StreamReader(), asyncio.StreamReader()
        for source, data in [(reader, request), (response, reply)]:
            source.feed_data(data)
            source.feed_eof()
        with patch.object(asyncio, 'open_connection', return_value=(response, upstream)) as connect:
            await worker._forward('Music', reader, client, target)
            connect.assert_awaited_once_with(*target)
        upstream.write.assert_called_once_with(request)
        client.write.assert_called_once_with(reply)
        assert list(worker.drain().values()) == [[len(reply), len(request), 0, 0, 0, 0]]
        client.reset_mock()
        with patch.object(asyncio, 'open_connection', side_effect=ConnectionRefusedError) as connect:
            await worker._forward('Music', reader, client, target)
            connect.assert_awaited_once_with(*target)
        client.close.assert_called_once()
        assert not worker.drain()
    asyncio.run(run())


def test_partial_bind_failure_closes_other_ports(monkeypatch):
    monkeypatch.setenv('TRAFFIC_RELAY_ALLOW', '127.0.0.1')
    worker = relay.Relay()
    server = MagicMock()
    with patch.object(asyncio, 'start_server', side_effect=[server, OSError]):
        worker.configure('Browser=18941\nMusic=18942')
        worker._worker.join(timeout=3)
    assert worker.status == 'error'
    server.close.assert_called_once()
    server.start_serving.assert_not_called()
    worker.close()
