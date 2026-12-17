"""Regression coverage for the reported Synology failure and setup workflow."""
import threading
from unittest.mock import Mock, patch

import pytest
import requests
from flask import render_template

from app.gluetun import SidecarReadinessError, get_sidecar_host, wait_for_sidecar
from app.i18n import TRANSLATIONS
from app.scheduler import _wait_for_sidecar_sessions
from app.diagnostics import valid_sidecar_host, image_identity


@pytest.mark.parametrize('response,key', [
    (requests.ConnectionError('secret must not leak'), 'sidecar_unreachable'),
    (Mock(status_code=403, text='secret response'), 'sidecar_http_error'),
    (Mock(status_code=200, json=Mock(return_value={'vpn': False})), 'sidecar_vpn_not_ready'),
    (Mock(status_code=200, json=Mock(side_effect=ValueError('secret response'))), 'sidecar_invalid_response'),
    (Mock(status_code=200, json=Mock(return_value=[])), 'sidecar_invalid_response'),
])
def test_readiness_preserves_safe_actionable_failure(response, key):
    args = {'side_effect': response} if isinstance(response, Exception) else {'return_value': response}
    with patch('app.gluetun.time.monotonic', side_effect=[0, 0, 0, 0, 2]), \
         patch('app.gluetun.time.sleep'), patch('app.gluetun.requests.get', **args), \
         patch('app.i18n.get_t', return_value=TRANSLATIONS['en']):
        with pytest.raises(SidecarReadinessError) as error:
            wait_for_sidecar('gluetun-test', 8766, timeout=1, token='private-token')
    expected = TRANSLATIONS['en'][key].format(url='http://gluetun-test:8766/health', status='403')
    assert str(error.value) == expected
    assert 'secret' not in str(error.value)
    assert 'private-token' not in str(error.value)


def test_readiness_success_uses_ephemeral_token():
    with patch('app.gluetun.time.monotonic', side_effect=[0, 0, 0, .5]), \
         patch('app.gluetun.requests.get', return_value=Mock(status_code=200, json=lambda: {'vpn': True})) as get:
        assert wait_for_sidecar('192.168.1.20', 8767, token='test-token') == (True, .5)
    assert get.call_args.args == ('http://192.168.1.20:8767/health',)
    assert get.call_args.kwargs['headers'] == {'X-Sidecar-Token': 'test-token'}


@pytest.mark.parametrize('value', ['http://nas', 'user:password@nas', 'nas:8766', 'nas/path', '', 'nas?token=secret'])
def test_sidecar_host_is_a_host_only(value):
    assert not valid_sidecar_host(value)


@pytest.mark.parametrize('value', ['192.168.1.20', 'host.docker.internal', 'nas', '[::1]'])
def test_sidecar_host_accepts_addresses(value):
    assert valid_sidecar_host(value)


def test_session_wait_wakes_on_stop_and_clears_status():
    event = threading.Event()
    writes = []
    def wake(timeout):
        event.set()
    with patch('app.scheduler._stop_event', event), \
         patch.object(event, 'wait', side_effect=wake) as wait, \
         patch('app.scheduler.manual_switch_pending', return_value=False), \
         patch('app.database.set_setting', side_effect=lambda k, v: writes.append((k, v))), \
         patch('app.scheduler._progress_log'):
        _wait_for_sidecar_sessions(180)
    wait.assert_called_once()
    assert wait.call_args.args[0] <= 1
    assert writes[0][0] == 'benchmark_settle_until'
    assert writes[-1] == ('benchmark_settle_until', '')


def test_session_wait_yields_to_manual_switch():
    with patch('app.scheduler._stop_event', threading.Event()), \
         patch('app.scheduler.manual_switch_pending', return_value=True), \
         patch('app.database.set_setting') as setting, patch('app.scheduler._progress_log'):
        _wait_for_sidecar_sessions(180)
    assert setting.call_args.args == ('benchmark_settle_until', '')


def test_image_identity_uses_actual_container_image():
    image = Mock(id='sha256:real', attrs={'RepoDigests': ['repo@sha256:digest'], 'Config': {
        'Labels': {'org.opencontainers.image.revision': 'commit', 'org.opencontainers.image.version': 'main'},
        'Env': ['PRIVATE_KEY=secret']}})
    info = image_identity(Mock(image=image))
    assert info['revision'] == 'commit'
    assert info['image_id'] == 'sha256:real'
    assert 'secret' not in str(info)


@pytest.fixture
def setup_app(tmp_path, monkeypatch):
    monkeypatch.setenv('SECRET_KEY', 'k' * 48)
    monkeypatch.setenv('DATA_DIR', str(tmp_path))
    monkeypatch.setenv('DOCKER_HOST', 'tcp://127.0.0.1:1')
    monkeypatch.setenv('GLUETUN_CONTAINER', 'gluetun-test')
    monkeypatch.setenv('GLUETUN_HOST', 'gluetun-test')
    monkeypatch.delenv('SIDECAR_HOST', raising=False)
    with patch('app.scheduler.start_scheduler'), patch('app.gluetun.cleanup_test_containers'), \
         patch('app._cleanup_hooks_registered', True):
        from app import create_app
        app = create_app()
    app.config['TESTING'] = True
    return app


def signed_client(app):
    client = app.test_client()
    with client.session_transaction() as session:
        session['logged_in'] = True
        session['_csrf_token'] = 'test-csrf'
    return client


def test_setup_address_persists_and_is_used_by_benchmarks(setup_app):
    client = signed_client(setup_app)
    assert client.post('/getting-started/sidecar-host', data={
        '_csrf_token': 'test-csrf', 'sidecar_host': '192.168.1.20'}).status_code == 302
    with setup_app.app_context():
        assert get_sidecar_host(setup_app.config) == '192.168.1.20'
    client.post('/getting-started/sidecar-host', data={
        '_csrf_token': 'test-csrf', 'sidecar_host': 'http://user:secret@nas/path'})
    with setup_app.app_context():
        assert get_sidecar_host(setup_app.config) == '192.168.1.20'
    assert client.post('/getting-started/sidecar-host', data={'sidecar_host': 'other'}).status_code == 403
    assert setup_app.test_client().post('/getting-started/sidecar-host', data={}).status_code in (302, 403)


def test_guide_shows_real_steps_and_only_sidecar_success_completes_setup(setup_app):
    from app.routes import _setup_context
    from app.scheduler import _record_test
    with setup_app.app_context(), patch('app.routes.get_container_env', return_value={'VPN_TYPE': 'wireguard'}), \
         patch('app.routes._runtime_images', return_value={}):
        _record_test('Adhil', success=True, method='proxy_qc')
        assert not _setup_context()['first_success']
        _record_test('Adhil', success=True, method='sidecar')
        assert _setup_context()['first_success']
    client = signed_client(setup_app)
    with patch('app.routes.get_container_env', return_value={}), patch('app.routes._runtime_images', return_value={}):
        response = client.get('/getting-started')
    assert response.status_code == 200
    assert b'SIDECAR_HOST' in response.data
    assert b'EXEC: 1' in response.data


def test_failure_detail_is_escaped_and_keyboard_accessible(setup_app):
    with setup_app.test_request_context('/'):
        html = render_template('_failure_detail.html', r={'error_msg': '<script>secret</script>'},
                               t=TRANSLATIONS['en'])
    assert '<script>secret' not in html
    assert '&lt;script&gt;' in html
    assert '<summary' in html and 'diagnostic-copy' in html


def test_guide_dispatches_only_an_enabled_server_in_isolation(setup_app):
    from app.database import get_db, create_vpn_profile
    profile_id = create_vpn_profile('Test', 'airvpn', {}, sidecar_reuse_profile=True)
    with get_db() as db:
        db.execute("INSERT INTO servers (name, filter_type, enabled) VALUES ('Adhil', 'name', 1)")
        server_id = db.execute("SELECT id FROM servers WHERE name='Adhil'").fetchone()['id']
    client = signed_client(setup_app)
    with patch('app.routes.trigger_single_server') as trigger:
        response = client.post('/getting-started/test', data={
            '_csrf_token': 'test-csrf', 'server_id': server_id, 'profile_id': profile_id})
    assert response.status_code == 302
    assert trigger.call_args.kwargs == {'isolated': True, 'profile_id': profile_id}
    assert trigger.call_args.args[1:] == ('Adhil', 'name')
    with get_db() as db:
        db.execute('UPDATE servers SET enabled=0 WHERE id=?', (server_id,))
    with patch('app.routes.trigger_single_server') as trigger:
        client.post('/getting-started/test', data={'_csrf_token': 'test-csrf', 'server_id': server_id})
    trigger.assert_not_called()


def test_isolated_single_test_never_switches_or_falls_back(setup_app):
    from app import scheduler
    from app.database import set_setting
    for result in ({'dl': 200}, None):
        with setup_app.app_context():
            set_setting('sidecar_mode', '0')
            set_setting('sidecar_proxy_fallback', '1')
        with patch('app.port_forwarding.get_gluetun_provider', return_value='airvpn'), \
             patch('app.scheduler._test_server_sidecar_with_retry', return_value=result) as sidecar, \
             patch('app.scheduler._test_server_with_retry') as proxy, \
             patch('app.scheduler._update_consecutive_failures'), \
             patch('app.gluetun.switch_server') as switch:
            scheduler._do_single_server(setup_app, 'Adhil', 'name', isolated=True)
        sidecar.assert_called_once()
        proxy.assert_not_called()
        switch.assert_not_called()


def test_setup_requires_explicit_sidecar_identity(setup_app):
    from app.database import get_db, create_vpn_profile
    profile_id = create_vpn_profile('Main only', 'airvpn', {})
    with get_db() as db:
        db.execute("INSERT INTO servers (name, filter_type, enabled) VALUES ('Adhil', 'name', 1)")
        server_id = db.execute("SELECT id FROM servers WHERE name='Adhil'").fetchone()['id']
    with patch('app.routes.trigger_single_server') as trigger:
        signed_client(setup_app).post('/getting-started/test', data={
            '_csrf_token': 'test-csrf', 'server_id': server_id, 'profile_id': profile_id})
    trigger.assert_not_called()


def test_setup_uses_selected_profile_without_reassigning_server(setup_app):
    from app import scheduler
    from app.database import get_db, create_vpn_profile
    profile_id = create_vpn_profile('Dedicated', 'airvpn', {'WIREGUARD_PRIVATE_KEY': 'main-key'},
                                    sidecar_private_key='bench-key', sidecar_addresses='10.2.0.2/32')
    with get_db() as db:
        db.execute("INSERT INTO servers (name, filter_type, enabled) VALUES ('Adhil', 'name', 1)")
    with patch('app.port_forwarding.get_gluetun_provider', return_value='airvpn'), \
         patch('app.scheduler._test_server_sidecar_with_retry', return_value=None) as sidecar, \
         patch('app.scheduler._update_consecutive_failures'):
        scheduler._do_single_server(setup_app, 'Adhil', 'name', isolated=True, profile_id=profile_id)
    assert sidecar.call_args.kwargs['extra_env']['WIREGUARD_PRIVATE_KEY'] == 'bench-key'
    with get_db() as db:
        assert db.execute("SELECT vpn_profile_id FROM servers WHERE name='Adhil'").fetchone()['vpn_profile_id'] is None


def test_countdown_is_exposed_only_while_benchmark_runs(setup_app):
    from app.routes import _benchmark_progress
    from app.database import set_setting
    with setup_app.test_request_context('/'):
        set_setting('benchmark_running', '1')
        set_setting('benchmark_settle_until', '1180')
        with patch('app.routes.time.time', return_value=1000):
            assert _benchmark_progress()['settle_remaining'] == 180
            set_setting('benchmark_running', '0')
            assert _benchmark_progress()['settle_remaining'] == 0


def test_stopped_container_reserves_sidecar_port():
    from types import SimpleNamespace
    from app.diagnostics import sidecar_bindings
    container = SimpleNamespace(labels={}, name='library', attrs={'HostConfig': {'PortBindings': {
        '80/tcp': [{'HostPort': '8766'}, {'HostPort': '8767'}]}}})
    with patch('docker.from_env') as docker:
        listing = docker.return_value.containers.list
        listing.return_value = [container]
        assert sidecar_bindings(8766) == dict(owner='library', suggestion=8768)
        listing.assert_called_once_with(all=True)


def test_control_refusal_has_no_response_body():
    from app.diagnostics import control_probe
    with patch('app.port_forwarding._gluetun_control_url_candidates', return_value=['http://vpn']), \
         patch('app.database.get_setting', return_value='dummy'), patch('requests.get') as get:
        get.return_value.status_code = 401
        assert control_probe('vpn') == 'pf_control_auth_required'
        assert get.call_args.kwargs['allow_redirects'] is False


def test_queue_deduplicates_and_isolates_batches(setup_app):
    from app import test_queue
    from app.database import get_db, create_vpn_profile
    client = signed_client(setup_app)
    profile = create_vpn_profile('Isolated', 'airvpn', {}, sidecar_private_key='dummy')
    with get_db() as db:
        ids = [db.execute("INSERT INTO servers(name, vpn_profile_id) VALUES (?, ?)",
                          (name, profile)).lastrowid for name in ('First', 'Second')]
    with patch('app.test_queue.threading.Thread') as thread:
        for batch in (ids[:1], ids):
            response = client.post('/servers/isolated', data={
                '_csrf_token': 'test-csrf', 'server_id': batch})
            assert response.status_code == 302
        thread.assert_called_once()
    assert client.get('/api/isolated-tests').json['pending'] == ['First', 'Second']
    with patch('app.scheduler._do_single_server', side_effect=[RuntimeError(), 'queue_ok']) as run:
        test_queue._drain(setup_app)
        assert [c.args[1] for c in run.call_args_list] == ['First', 'Second']
        assert all(c.kwargs['isolated'] for c in run.call_args_list)
    assert not test_queue.snapshot()['pending']
    assert test_queue.snapshot()['recent'][:2] == [('Second', 'queue_ok'), ('First', 'queue_failed')]


def test_distribution_and_cycle_report(setup_app):
    from app.database import get_db
    client = signed_client(setup_app)
    with get_db() as db:
        db.execute("INSERT INTO servers(name) VALUES ('Adhil')")
        for speed in [24, 59, 426]:
            db.execute("INSERT INTO speed_tests(server_name, success, download_mbps) VALUES ('Adhil', 1, ?)",
                       (speed,))
        db.execute("INSERT INTO benchmark_cycles(started_at, finished_at, report) VALUES (CURRENT_TIMESTAMP, CURRENT_TIMESTAMP, ?)",
                   ('{"Adhil":"queue_ok","Skipped":"queue_key"}',))
    result = client.get('/api/server-detail?name=Adhil').json['distribution']
    assert result['median'] == 59 and result['count'] == 3 and result['deviation'] > 180
    with patch('app.routes.probe_diagnostic', return_value=('stopped', None, 'failed')):
        assert '2 · 1 · 0 · 1' in client.get('/').get_data(as_text=True)


def test_lan_access_requires_opt_in_and_preserves_auth_boundaries(setup_app):
    from app.database import get_setting, set_setting
    from werkzeug.security import generate_password_hash
    admin = signed_client(setup_app)
    guest = setup_app.test_client()
    path = '/api/isolated-tests'
    assert guest.get(path).status_code == 302
    form = dict(action='lan_access', lan_access='1', _csrf_token='test-csrf', current_password='incorrect')
    original = generate_password_hash('sample')
    set_setting('admin_password_hash', original)
    admin.post('/settings', data=form)
    assert not get_setting('lan_origin')
    form['current_password'] = 'sample'
    admin.post('/settings', data=form, headers={'X-Forwarded-For': '127.0.0.1'})
    assert not get_setting('lan_origin')
    admin.post('/settings', data=form)
    assert guest.get(path).status_code == 200
    assert guest.get(path, environ_overrides={'REMOTE_ADDR': 'fd00::7'}).status_code == 200
    assert guest.get(path, environ_overrides={'REMOTE_ADDR': '203.0.113.1'}).status_code == 302
    assert guest.get(path, base_url='http://another.example').status_code == 302
    for header in ['Forwarded', 'X-Forwarded-For', 'X-Real-IP', 'Via']:
        assert guest.get(path, headers={header: 'localhost'}).status_code == 302
    with guest.session_transaction() as sess:
        assert not sess.get('logged_in')
        sess['_csrf_token'] = 'guest'
    assert guest.post('/settings', data={'action': 'save_switch'}).status_code == 403
    guest.post('/settings', data=dict(action='credentials', password='changed', _csrf_token='guest'))
    assert get_setting('admin_password_hash') == original
    set_setting('api_token', 'example')
    assert guest.get('/api/v1/status').status_code == 401
    form.pop('lan_access')
    form['_csrf_token'] = 'guest'
    assert guest.post('/settings', data=form).location.endswith('/login')
    assert guest.get(path).status_code == 302
    assert get_setting('admin_password_hash') == original
