from unittest.mock import Mock, patch

from app import traffic_apps as apps
from app.vpn_traffic import Reading


def container(name, mode='bridge'):
    return {'Id': name + '-id', 'Names': ['/' + name], 'HostConfig': {'NetworkMode': mode}}


def test_only_shared_namespace():
    api = Mock()
    api.containers.return_value = [container('vpn'), container('sidecar'),
                                   container('one', 'container:vpn-id'),
                                   container('two', 'container:vpn'),
                                   container('three', 'container:other-id')]
    assert apps.discover(api, 'vpn-id') == [
        ('one-id', 'one', False), ('two-id', 'two', False), ('vpn-id', 'vpn', True)]


def test_baseline_changes_and_failure(tmp_path):
    (tmp_path / 'cgroup.controllers').touch()
    reader = Mock()
    reader._get_client.return_value.api.containers.return_value = [container('vpn')]
    meter = apps.AppMeter()
    reading = Reading('ok', identity='vpn-id|start|tun0|4', container_id='vpn-id')
    with patch.object(apps, 'ROOT', tmp_path), patch.object(apps.subprocess, 'Popen') as launch, \
            patch.object(apps.select, 'select', return_value=([1], [], [])) as ready:
        proc = launch.return_value
        proc.stdout.readline.side_effect = [b'[[4,2,1,0,0,0]]', b'[[12,3,1,1,0,0]]',
                                            b'[[99,99,0,0,0,0]]']
        assert meter.sample(reader, reading) == {}
        assert meter.sample(reader, reading) == {('vpn', True): [8, 1, 0, 1, 0, 0]}
        reading.identity = 'vpn-id|start|tun0|7'
        assert meter.sample(reader, reading) == {}
        assert launch.call_count == 2
        ready.return_value = ([], [], [])
        assert meter.sample(reader, reading) == {}
        assert meter.status == 'unavailable'
        assert proc.kill.call_count == 2
        assert meter.proc is None
