import os
from unittest.mock import patch

import pytest

from app import database
from app.profiles import (PROFILES, parse_policy, read_policy, score_results,
                          score_servers_detail, stability_factor)
from app.scheduler import _best_result_for_active_profile


def sample():
    return [dict(server='Fast', dl=700, ul=20, lat=20, jitter_ms=50, packet_loss_pct=0),
            dict(server='Stable', dl=600, ul=40, lat=10, jitter_ms=2, packet_loss_pct=0)]


def test_forum_example_and_penalty():
    assert 700 * stability_factor(50, 0, 0, 90) == pytest.approx(668.5)
    scores = score_results(sample(), 'stability', {'Fast': 999, 'Stable': 1})
    assert scores['Stable'] > scores['Fast']
    assert scores['Stable'] == score_results(sample()[1:], 'stability', {})['Stable']


@pytest.mark.parametrize('key', PROFILES)
def test_display_and_cycle_share_scoring(key):
    rows = [dict(name=r['server'], avg_dl=r['dl'], avg_ul=r['ul'], avg_lat=r['lat'])
            for r in sample()]
    stability = {r['server']: dict(avg_jitter=r['jitter_ms'], avg_loss=0) for r in sample()}
    scores, details = score_servers_detail(rows, key, stability, penalty=90)
    assert scores == score_results(sample(), key, {'Fast': 668.5, 'Stable': 598.92})
    assert set(scores) == set(details)


def test_zero_limit_missing_values_and_custom_weights():
    results = sample()
    results[0]['jitter_ms'] = None
    results[1]['packet_loss_pct'] = 0.1
    assert score_results(results, 'stability', {}, policy=parse_policy({'max_loss': '0'})) == {}
    policy = parse_policy(dict(dl=100, jit=0, loss=0, reconnect=0))
    scores = score_results(results, 'custom', {}, policy=policy)
    assert scores['Fast'] > scores['Stable']
    policy['max_jit'] = 2
    assert list(score_results(results, 'custom', {}, policy=policy)) == ['Stable']


@pytest.mark.parametrize('invalid', [dict(max_loss='nan'), dict(max_jit=-1), dict(dl=101),
                                     dict(dl=0, jit=0, loss=0, reconnect=0)])
def test_bad_policy(invalid):
    with pytest.raises(ValueError):
        parse_policy(invalid)


@pytest.fixture
def client(tmp_path, monkeypatch):
    from app import create_app
    monkeypatch.setattr(database, '_db_path', database._db_path)
    with patch.dict(os.environ, {'DATA_DIR': str(tmp_path), 'SECRET_KEY': 'k' * 40,
                                 'DOCKER_HOST': 'tcp://127.0.0.1:1'}), \
         patch('app.scheduler.start_scheduler'), patch('app.gluetun.cleanup_test_containers'), \
         patch('app.routes.get_active_server', return_value='Stable'), \
         patch('app._cleanup_hooks_registered', True), patch('app.routes.get_current_filters', return_value={}):
        app = create_app()
        app.config['TESTING'] = True
        client = app.test_client()
        with client.session_transaction() as sess:
            sess.update(logged_in=True, username='admin', _csrf_token='test')
        with database.get_db() as db:
            for r in sample():
                db.execute('INSERT INTO servers(name) VALUES (?)', (r['server'],))
                db.execute("""INSERT INTO speed_tests
                    (server_name, success, download_mbps, jitter_ms, packet_loss_pct, test_method)
                    VALUES (?, 1, ?, ?, 0, 'sidecar')""", (r['server'], r['dl'], r['jitter_ms']))
        yield client


def test_settings_ranking_and_no_fallback(client):
    form = {'weight_' + k: str(v if v is not None else '') for k, v in parse_policy({}).items()}
    form.update(action='save_switch', active_profile='custom', _csrf_token='test', weight_max_jit='30')
    assert client.post('/settings', data=form).status_code == 302
    assert read_policy()['max_jit'] == 30
    assert 'weight_max_jit' in client.get('/settings').get_data(as_text=True)
    html = client.get('/servers').get_data(as_text=True)
    assert 'id="profileBestName">Stable<' in html
    assert 'Gigue excessive' in html
    best, scores = _best_result_for_active_profile(sample())
    assert best['server'] == 'Stable' and 'Fast' not in scores
    form['weight_max_jit'] = '0'
    client.post('/settings', data=form)
    assert _best_result_for_active_profile(sample()) == (None, {})
    assert 'Aucun serveur admissible' in client.get('/servers').get_data(as_text=True)
    form['weight_max_jit'] = '-1'
    assert client.post('/settings', data=form, headers={'Accept': 'application/json'}).status_code == 400
    assert read_policy()['max_jit'] == 0


@pytest.mark.parametrize('lang, browser, title, single, dismiss', [
    ('fr', 'en', 'Nouveautés', 'Monoflux', 'Ne plus afficher'),
    ('en', 'fr', 'What&#39;s new', 'Single-stream', 'Don&#39;t show again'),
])
def test_announcement_uses_saved_language(client, lang, browser, title, single, dismiss):
    database.set_setting('ui_lang', lang)
    database.set_setting('active_profile', 'ddl')
    with patch('app.routes.get_public_ips', return_value=(None, None)), \
         patch('app.routes.probe_diagnostic', return_value=('running', None, '')), \
         patch('app.routes.get_active_server_info', return_value={
             'name': 'Stable', 'source': 'catalogue', 'verified': True}):
        html = client.get('/', headers={'Accept-Language': browser}).get_data(as_text=True)
    assert f'id="whatsNewTitle">{title}<' in html
    assert dismiss in html
    assert 'companion_news_resume_v1' in html
    assert ('Reprise des benchmarks' if lang == 'fr' else 'Resuming benchmarks') in html
    assert 'https://github.com/CrispCrew/Gluetun-Companion' in html
    assert ('la gigue' if lang == 'fr' else 'jitter') in html
    assert ('25 Mo' if lang == 'fr' else '25 MB') in html
    servers = client.get('/servers').get_data(as_text=True)
    assert single in servers
    assert 'id="whatsNew"' not in servers


def test_public_addresses_across_pages(client):
    from app.caching import cache
    from app.scheduler import _test_one_server_sidecar
    from contextlib import ExitStack
    v4, v6 = '1.1.1.1', '2606:4700:4700::1111'
    database.set_setting('sidecar_disconnect_wait_seconds', '0')
    database.set_setting('api_token', 'test')
    data = dict(ip=v4, ipv4=v4, ipv6=v6, download_mbps=500, jitter_ms=1, packet_loss_pct=0)
    with ExitStack() as stack:
        for name, value in [('create_test_gluetun', (True, None)), ('create_speed_sidecar', (True, None)),
                            ('stream_sidecar_logs', None), ('wait_for_sidecar', (True, 1)),
                            ('run_sidecar_test', data), ('cleanup_test_containers', None)]:
            stack.enter_context(patch('app.gluetun.' + name, return_value=value))
        _test_one_server_sidecar('Stable', 'name', 'vpn', 'image', 'sidecar', 8766, 3, 5, 1)
        with database.get_db() as db:
            db.execute("INSERT INTO switches(to_server,success,to_ipv4,to_ipv6) VALUES ('Stable',1,?,?)",
                       (v4, v6))
        for module in ('app.routes', 'app.gluetun'):
            stack.enter_context(patch(module + '.get_active_server_info', return_value={
                'name': 'Stable', 'source': 'catalogue', 'verified': True}))
            stack.enter_context(patch(module + '.probe_diagnostic', return_value=('running', v4, '')))
        stack.enter_context(patch('app.gluetun.get_active_server', return_value='Stable'))
        stack.enter_context(patch('app.gluetun.get_current_filters', return_value={}))
        stack.enter_context(patch('app.dns_path.get_dns_path', return_value={}))
        probe = stack.enter_context(patch('app.routes.get_public_ips', return_value=(v4, v6)))
        cache.clear()
        for path in ('/', '/api/status', '/servers?sort=ip_asc', '/history?sort=ip_desc',
                     '/switches', '/api/v1/status',
                     '/api/v1/servers', '/api/v1/history', '/api/v1/switches'):
            response = client.get(path, headers={'Authorization': 'Bearer test'})
            text = response.get_data(as_text=True)
            assert response.status_code == 200 and v4 in text and v6 in text, path
        assert probe.call_count == 1
        for mode, pair in [('ipv6', (None, v6)), ('ipv4', (v4, None)), ('dual', (v4, v6))]:
            client.post('/settings', data=dict(_csrf_token='test', action='save_vpn', public_ip_mode=mode))
            probe.return_value = pair
            live = client.get('/api/status').get_json()
            assert live['ip_mode'] == mode
            assert (live['public_ipv4'], live['public_ipv6']) == pair
        assert 'name="public_ip_mode"' in client.get('/settings').get_data(as_text=True)
        cache.clear()
        with patch('app.routes.probe_diagnostic', return_value=('stopped', None, 'timeout')):
            live = client.get('/api/status').get_json()
            assert live['public_ipv4'] is None and live['public_ipv6'] is None


@pytest.mark.parametrize('profile', PROFILES)
def test_red_exclusion_across_profiles(client, profile):
    from app.server_eligibility import excluded_red_servers
    from app.scheduler import _select_failover_candidate
    assert not excluded_red_servers()
    client.post('/settings', data=dict(action='save_switch', _csrf_token='test', exclude_red='on'))
    assert excluded_red_servers() == {'Fast'}
    assert _select_failover_candidate('Stable') is None
    results = sample()
    results[0]['jitter_ms'] = 1
    best, scores = _best_result_for_active_profile(results, profile)
    assert 'Fast' not in scores
    results[1]['packet_loss_pct'] = 5
    assert _best_result_for_active_profile(results, profile) == (None, {})
    assert 'Stabilité rouge' in client.get('/servers').get_data(as_text=True)


def test_unverified_switch_is_distinct_in_history_and_api(client):
    from app.scheduler import _record_switch
    _record_switch('Old', 'PendingTarget', 'auto_best', False, outcome='unverified')
    _record_switch('Old', 'FailedTarget', 'manual', False, outcome='failed')
    history = client.get('/switches?status_filter=unverified').get_data(as_text=True)
    assert 'PendingTarget' in history and 'FailedTarget' not in history
    database.set_setting('api_token', 'dummy')
    response = client.get('/api/v1/switches', headers={'Authorization': 'Bearer dummy'})
    assert {row['outcome'] for row in response.json['results']} == {'failed', 'unverified'}
