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
    with patch('app.routes.probe_diagnostic', return_value=('running', None, '')), \
         patch('app.routes.get_active_server_info', return_value={
             'name': 'Stable', 'source': 'catalogue', 'verified': True}):
        html = client.get('/', headers={'Accept-Language': browser}).get_data(as_text=True)
    assert f'id="whatsNewTitle">{title}<' in html
    assert dismiss in html
    assert 'companion_news_stability_proxy_v1' in html
    servers = client.get('/servers').get_data(as_text=True)
    assert single in servers
    assert 'id="whatsNew"' not in servers
