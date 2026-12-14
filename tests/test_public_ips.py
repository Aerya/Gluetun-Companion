from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import patch

import pytest
import requests

from app.gluetun import _test_clone_ipv6_network
from app.notify import _switch_text_body, _switch_discord_payload
from app.i18n import TRANSLATIONS
from sidecar.public_ips import addresses, measure, ENDPOINTS

V4, V6 = '1.1.1.1', '2606:4700:4700::1111'


@pytest.mark.parametrize('bad', ['::1', '127.0.0.1', '::ffff:1.1.1.1', 'ff02::1',
                                 '<html>', 'fe80::1%eth0', '1.1.1.1\n2.2.2.2', None])
def test_invalid_addresses(bad):
    assert addresses('dual', bad) == (None, None)


@pytest.mark.parametrize('mode, expected', [('dual', (V4, V6)), ('ipv4', (V4, None)),
                                             ('ipv6', (None, V6))])
def test_family_and_proxy(mode, expected):
    proxies = {'https': 'http://proxy.invalid:8887'}
    def fake(url, **kw):
        assert kw['proxies'] == proxies and kw['allow_redirects'] is False
        if url == ENDPOINTS[6][0]:
            raise requests.Timeout()
        return SimpleNamespace(status_code=200, text=V6 if url in ENDPOINTS[6] else V4)
    with patch('requests.get', side_effect=fake) as get:
        assert measure(mode, proxies=proxies) == expected
        assert get.call_count == (1 if mode == 'ipv4' else 2 if mode == 'ipv6' else 3)


def test_partial_results_and_seed():
    with patch('requests.get', return_value=SimpleNamespace(status_code=200, text=V4)) as get:
        assert measure('dual', proxies=None, seed=V4) == (V4, None)
        assert [c.args[0] for c in get.call_args_list] == list(ENDPOINTS[6])
    with patch('requests.get', return_value=SimpleNamespace(status_code=302, text=V6)):
        assert measure('dual', proxies=None, seed=V4) == (V4, None)
    with pytest.raises(ValueError):
        measure('dual', proxies={})


def test_ipv6_clone_only_eligible_attached_bridges():
    attrs = {'HostConfig': {'NetworkMode': 'preferred'},
             'NetworkSettings': {'Networks': {'other': {}, 'preferred': {}}}}
    networks = {k: SimpleNamespace(attrs=dict(Driver='bridge', EnableIPv6=True, Internal=False))
                for k in ('preferred', 'other')}
    client = SimpleNamespace(networks=networks)
    assert _test_clone_ipv6_network(client, attrs) == 'preferred'
    networks['preferred'].attrs['Internal'] = True
    assert _test_clone_ipv6_network(client, attrs) == 'other'
    for mode in ('host', 'none', 'container:x'):
        attrs['HostConfig']['NetworkMode'] = mode
        assert _test_clone_ipv6_network(client, attrs) is None
    attrs['HostConfig']['NetworkMode'] = 'other'
    networks['other'].attrs['EnableIPv6'] = False
    assert _test_clone_ipv6_network(client, attrs) is None


def test_sidecar_contract():
    from sidecar import app
    with ExitStack() as stack:
        for name, response in [('_SECRET', ''), ('_librespeed_run', lambda _: (5, 2)),
                               ('_measure_latency', lambda: 1), ('_measure_dns', lambda: 2),
                               ('_measure_stability', lambda *_: None)]:
            stack.enter_context(patch.object(app, name, response))
        probe = stack.enter_context(patch.object(app, 'measure', return_value=(None, V6)))
        client = app.app.test_client()
        assert client.get('/test?ip_mode=bad').status_code == 400
        data = client.post('/test?method=librespeed&ip_mode=ipv6').get_json()
        probe.assert_called_once_with('ipv6', proxies=None)
        assert data['ip'] == data['ipv6'] == V6 and data['ipv4'] is None


@pytest.mark.parametrize('render', [_switch_text_body, _switch_discord_payload])
def test_ipv6_only_notifications(render):
    body = render('a', 'b', 1, 2, 1, None, V6, TRANSLATIONS['en'], from_ipv6=V6)
    assert str(body).count(V6) == 2


def test_ipv6_proxy_literal():
    from app.gluetun import _proxies
    for host in ('::1', '[::1]'):
        assert _proxies(host, 8887)['https'] == 'http://[::1]:8887'
