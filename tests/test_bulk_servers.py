from unittest.mock import patch

import pytest

from app import database
from test_sidecar_diagnostics import setup_app, signed_client


@pytest.fixture
def client(setup_app):
    with database.get_db() as db:
        db.executemany("INSERT INTO servers (id, name) VALUES (?, ?)",
                       [(1, 'Keep'), (2, 'Other'), (3, 'Third')])
        db.execute("INSERT INTO speed_tests(server_name, success, download_mbps) VALUES ('Other', 1, 42)")
    return signed_client(setup_app)


def post(client, action, ids, **kwargs):
    return client.post('/servers/bulk', json=dict(action=action, ids=ids, **kwargs),
                       headers={'X-CSRF-Token': 'test-csrf'})


def test_enable_disable_and_assign_selection(client):
    profile = database.create_vpn_profile('Air', 'airvpn', {})
    assert post(client, 'disable', [2, 3]).status_code == 200
    assert post(client, 'assign', [2, 3], profile=profile).status_code == 200
    assert post(client, 'enable', [2, 2]).status_code == 200
    with database.get_db() as db:
        rows = db.execute('SELECT enabled, vpn_profile_id FROM servers ORDER BY id')
        assert [tuple(row) for row in rows] == [(1, None), (1, profile), (0, profile)]


def test_confirmed_removal_keeps_performance_history(client):
    assert post(client, 'delete', [2, 3], confirmed=2).status_code == 200
    assert post(client, 'delete', [2, 3], confirmed=2).status_code == 409
    with database.get_db() as db:
        assert [r['name'] for r in db.execute('SELECT name FROM servers')] == ['Keep']
        db.execute("INSERT INTO servers (name) VALUES ('Other')")
    assert client.get('/api/server-detail?name=Other').json['distribution']['median'] == 42


def test_bulk_rejects_stale_and_invalid_requests_atomically(client):
    assert client.post('/servers/bulk', json={}).status_code == 403
    assert post(client, 'delete', [1, 2], confirmed=1).status_code == 400
    assert post(client, 'delete', [1, 999], confirmed=2).status_code == 409
    assert post(client, 'assign', [1, 2], profile=999).status_code == 400
    for ids in ([], [True], [1, 'bad'], [2**64]):
        assert post(client, 'disable', ids).status_code == 400
    with database.get_db() as db:
        assert db.execute('SELECT COUNT(*) FROM servers WHERE enabled=1').fetchone()[0] == 3


def test_bulk_tests_use_the_existing_queue(client):
    with patch('app.test_queue.enqueue', return_value=True) as enqueue:
        assert post(client, 'test', [3, 1, 3]).status_code == 200
        assert [row['name'] for row in enqueue.call_args.args[1]] == ['Third', 'Keep']


def test_late_country_exclusion_protects_whole_selection(client):
    with database.get_db() as db:
        db.execute("INSERT INTO airvpn_snapshot (name, country, country_code) "
                   "VALUES ('Other', 'France', 'FR')")
    database.set_setting('excluded_countries', '["FR"]')
    assert post(client, 'delete', [1, 2], confirmed=2).status_code == 409
    with database.get_db() as db:
        assert db.execute('SELECT COUNT(*) FROM servers').fetchone()[0] == 3
