from unittest.mock import Mock, patch

import pytest

from app import traffic_paths as paths
from app.docker_exec import ExecOutcome


def docker_row(name, ip, net='shared'):
    return {'Id': name + '-id', 'Names': ['/' + name], 'NetworkSettings': {
        'Networks': {net: {'IPAddress': ip, 'Gateway': '10.0.0.1'}}}}


def test_inventory_ignores_ambiguity_and_matches_before_nat_only_once():
    vpn = docker_row('vpn', '10.0.0.2')
    vpn['Ports'] = [{'PrivatePort': 8888, 'PublicPort': 8800, 'Type': 'tcp'}]
    rows = [vpn, docker_row('direct', '10.0.0.3'), docker_row('forward', '10.0.0.4'),
            docker_row('other', '10.0.0.3', 'unrelated'), docker_row('dup1', '10.0.0.5'),
            docker_row('dup2', '10.0.0.5')]
    peers, configs, names, partial = paths.inventory(
        rows, 'vpn-id', 8888, 'desktop=::ffff:192.168.1.8\n@forward=192.168.1.2:8800')
    assert peers['10.0.0.5'] is None
    assert names == ['desktop', 'direct', 'forward']
    assert configs[0]['Peers'] == [['192.168.1.8'], ['10.0.0.3']]
    assert configs[1] == dict(ID='forward-id', Port=8800, Peers=[['192.168.1.2']])
    assert not partial
    assert paths.inventory(rows, 'vpn-id', 8888, 'router=10.0.0.1')[3]
    assert paths.inventory(rows, 'vpn-id', 8888, '@forward=192.168.1.2:9999')[3]


@pytest.mark.parametrize('bad', ['x=bad', 'x=::1\ny=::1', '@x=host:8888',
                                 '@x=127.0.0.1:0', 'a=192.0.2.1\na=192.0.2.2',
                                 '<script>=::1', 'a' * 4097])
def test_bad_mapping(bad):
    with pytest.raises(ValueError):
        paths.mappings(bad)


def test_proxy_settings():
    assert paths.proxy_port({}) == 0
    assert paths.proxy_port({'HTTPPROXY': 'on'}) == 8888
    assert paths.proxy_port({'HTTPPROXY': 'true', 'HTTPPROXY_LISTENING_ADDRESS': '[::]:9999'}) == 9999
    assert paths.proxy_port({'HTTPPROXY': 'true', 'HTTPPROXY_LISTENING_ADDRESS': ':99999'}) == 0


def test_gateway_filters_and_resets(monkeypatch):
    monkeypatch.delenv('TRAFFIC_GATEWAY_CHAIN', raising=False)
    meter = paths.PathMeter()
    meter.by_ip = {'10.0.0.3': 'downloader'}
    reading = Mock(iface='tun0', container_id='vpn-id')
    client = Mock()

    def rules(value):
        return ExecOutcome('ok', 0, f"""
1 {value} ACCEPT all -- hggate tun0 10.0.0.3 0.0.0.0/0
1 {value} ACCEPT udp -- tun0 hggate 0.0.0.0/0 10.0.0.3/32
1 {value} DROP tcp -- tun0 hggate 0.0.0.0/0 10.0.0.3
1 {value} ACCEPT tcp -- eth0 hggate 0.0.0.0/0 10.0.0.3
1 {value} ACCEPT tcp -- tun0 hggate 0.0.0.0/0 10.0.0.0/24
""".encode())

    with patch.object(paths.docker_exec, 'run_in_container',
                      side_effect=[rules(100), rules(150), rules(20), ExecOutcome('denied'), rules(500)]) as run:
        assert meter._gateway(client, reading, 0) == {}
        run.assert_called_once_with(client.containers.get.return_value,
                                    ['iptables', '-nvxL', 'HYDRA_GATEWAY'], stderr=False, privileged=False)
        assert meter._gateway(client, reading, 5) == {
            ('downloader', paths.GATEWAY): [0, 0, 50, 0, 0, 50]}
        assert meter._gateway(client, reading, 10) == {}
        assert meter._gateway(client, reading, 15) == {}
        assert meter.gateway_status == 'unavailable'
        assert meter._gateway(client, reading, 20) == {}
        assert run.call_count == 4
        assert meter._gateway(client, reading, 80) == {}
        assert meter.gateway_status == 'active'


def test_shared_namespace_requires_explicit_client():
    vpn = docker_row('vpn', '10.0.0.2')
    owner = docker_row('owner', '10.0.0.3')
    other = docker_row('app', '')
    other['HostConfig'] = {'NetworkMode': 'container:owner-id'}
    peers, _, labels, _ = paths.inventory([vpn, owner, other], 'vpn-id', 8888, '')
    assert peers['10.0.0.3'] is None
    assert not labels
