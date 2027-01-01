"""Restart the real scheduler on a temporary database with isolated VPN calls."""
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
from unittest.mock import Mock

import pytest
from flask import Flask

from app import benchmark_resume as checkpoint, database, gluetun, scheduler


def setup_cycle(patch, directory, count=3):
    patch.setattr(database, '_db_path', None)
    database.init_db(str(directory / 'companion.db'))
    profile = database.create_vpn_profile('Test', 'airvpn', {'TEST': 'profile-secret'},
                                          sidecar_reuse_profile=True)
    with database.get_db() as db:
        db.executemany("INSERT INTO servers(name, filter_type, vpn_profile_id) VALUES (?, 'name', ?)",
                       [(f'S{i:02}', profile) for i in range(1, count + 1)])
    for key, value in dict(auto_switch=0, sidecar_mode=1, sidecar_proxy_fallback=0,
                           sidecar_disconnect_wait_seconds=0, speedtest_retries=0,
                           benchmark_scope_mode='all', auto_benchmark=1, notif_benchmark_failure=0,
                           proxy_password='proxy-secret').items():
        database.set_setting(key, str(value))
    app = Flask(__name__)
    app.config.update(GLUETUN_CONTAINER='vpn', GLUETUN_HOST='vpn', GLUETUN_PROXY_PORT=8887,
                      COMPOSE_DIR='/compose', COMPOSE_PROJECT='')
    return app


def isolate(patch, calls):
    patch.setattr(scheduler, '_shutting_down', threading.Event())
    patch.setattr(scheduler, '_stop_event', threading.Event())
    patch.setattr(scheduler, '_port_conflict', Mock(return_value=False))
    patch.setattr(scheduler, '_refresh_before_benchmark', Mock())
    for method, result in [('pull_sidecar_image', None), ('get_current_filters', {}),
                           ('create_speed_sidecar', (True, None)), ('stream_sidecar_logs', None),
                           ('wait_for_sidecar', (True, 1)), ('cleanup_test_containers', None)]:
        patch.setattr(gluetun, method, Mock(return_value=result))
    patch.setattr(gluetun, 'switch_server', Mock(side_effect=AssertionError('unexpected switch')))

    def start(container, filter_type, name, *args, **kwargs):
        calls.append(name)
        return True, None

    def measure(*args, **kwargs):
        return dict(ip='192.0.2.1', download_mbps=900 if calls[-1] == 'S01' else 150,
                    upload_mbps=20, latency_ms=21, jitter_ms=1, packet_loss_pct=0)

    patch.setattr(gluetun, 'create_test_gluetun', start)
    patch.setattr(gluetun, 'run_sidecar_test', measure)


def worker(directory, phase):
    import app
    with pytest.MonkeyPatch.context() as patch:
        calls = []
        isolate(patch, calls)
        patch.setenv('DATA_DIR', str(directory))
        patch.setenv('GLUETUN_CONTAINER', 'vpn')
        patch.setenv('SECRET_KEY', 'local-test-only')
        patch.setattr(app, '_cleanup_hooks_registered', True)
        patch.setattr(scheduler, 'BackgroundScheduler', Mock())
        patch.setattr(scheduler, 'start_docker_event_listener', Mock())
        patch.setattr('app.vpn_traffic.start_monitor', Mock())
        patch.setattr('app.tunnel_latency.get_monitor', Mock())
        measure = gluetun.run_sidecar_test

        def test(*args, **kwargs):
            with (directory / 'attempts').open('a') as log:
                print(calls[-1], file=log)
            if phase == 'second':
                os._exit(74)  # Interrupted during the first unmeasured server.
            return measure(*args, **kwargs)

        def cleanup(*args, **kwargs):
            if phase == 'first' and len(calls) == 22:
                os._exit(73)  # The result is durable but the loop counter still says 21.

        patch.setattr(gluetun, 'run_sidecar_test', test)
        patch.setattr(gluetun, 'cleanup_test_containers', cleanup)
        if phase == 'first':
            scheduler._do_benchmark(setup_cycle(patch, directory, 50),
                                    skip_quick_check=True, trigger='scheduled')
        else:
            app.create_app()
            assert scheduler._lock.acquire(timeout=30)
            scheduler._lock.release()
            scheduler._refresh_before_benchmark.assert_not_called()
        gluetun.switch_server.assert_not_called()


def test_two_process_restarts(tmp_path, monkeypatch):
    for phase, expected in [('first', 73), ('second', 74), ('last', 0)]:
        proc = subprocess.run([sys.executable, __file__, str(tmp_path), phase], timeout=45,
                              env={**os.environ, 'PYTHONPATH': str(Path(__file__).resolve().parents[1]),
                                   'DOCKER_HOST': 'tcp://127.0.0.1:1'})
        assert proc.returncode == expected
    names = [f'S{i:02}' for i in range(1, 51)]
    assert (tmp_path / 'attempts').read_text().splitlines() == names[:23] + names[22:]
    monkeypatch.setattr(database, '_db_path', str(tmp_path / 'companion.db'))
    with database.get_db() as db:
        cycle, = db.execute('SELECT * FROM benchmark_cycles')
        assert cycle['finished_at'] and cycle['servers_tested'] == 50
        assert cycle['best_server'] == 'SERVER_NAMES=S01'
        assert json.loads(cycle['report']) == dict.fromkeys(names, 'queue_ok')
        assert [r[0] for r in db.execute("SELECT server_name FROM speed_tests "
                                         "WHERE test_trigger='scheduled' ORDER BY id")] == names
        assert not db.execute('SELECT * FROM benchmark_steps').fetchall()
    assert checkpoint.load('vpn') is None
    assert database.get_setting('benchmark_running') == '0'


@pytest.fixture
def interrupted(tmp_path, monkeypatch):
    calls = []
    isolate(monkeypatch, calls)
    app = setup_cycle(monkeypatch, tmp_path)
    gluetun.cleanup_test_containers.side_effect = (
        lambda *args: scheduler._shutting_down.set())
    scheduler._do_benchmark(app, skip_quick_check=True, trigger='scheduled')
    scheduler._shutting_down.clear()
    gluetun.cleanup_test_containers.side_effect = None
    assert calls == ['S01']
    with database.get_db() as db:
        assert 'secret' not in db.execute('SELECT plan FROM benchmark_resume').fetchone()[0]
    return app, calls


@pytest.mark.parametrize('reason', ['stop', 'manual', 'mode', 'container', 'disabled', 'invalid'])
def test_cancelled_checkpoints(interrupted, reason):
    if reason == 'stop':
        scheduler.request_stop()
    elif reason == 'mode':
        database.set_setting('sidecar_mode', '0')
    elif reason == 'disabled':
        database.set_setting('auto_benchmark', '0')
    elif reason == 'invalid':
        with database.get_db() as db:
            db.execute("UPDATE benchmark_resume SET plan='{}'")
    assert checkpoint.load('other' if reason == 'container' else 'vpn', manual=reason == 'manual') is None
    assert checkpoint.load('vpn') is None
    with database.get_db() as db:
        assert not db.execute('SELECT * FROM benchmark_resume').fetchall()


def test_recheck_eligibility_without_new_selection(interrupted, monkeypatch):
    app, calls = interrupted
    with database.get_db() as db:
        db.execute("UPDATE servers SET enabled=0 WHERE name='S02'")
        db.execute("INSERT INTO servers(name, filter_type, vpn_profile_id) SELECT 'New', "
                   "filter_type, vpn_profile_id FROM servers WHERE name='S01'")
    monkeypatch.setattr(scheduler, '_apply_benchmark_scope', Mock(side_effect=AssertionError))
    assert scheduler._do_benchmark(app, resume=checkpoint.load('vpn')) == 2
    assert calls == ['S01', 'S03']
    with database.get_db() as db:
        report = json.loads(db.execute('SELECT report FROM benchmark_cycles').fetchone()[0])
        assert report == {'S01': 'queue_ok', 'S02': 'queue_cancelled', 'S03': 'queue_ok'}
    gluetun.switch_server.assert_not_called()


@pytest.mark.parametrize('fallback', [False, True])
def test_failure_before_verdict(tmp_path, monkeypatch, fallback):
    calls = []
    isolate(monkeypatch, calls)
    app = setup_cycle(monkeypatch, tmp_path, 1)
    database.set_setting('sidecar_proxy_fallback', str(int(fallback)))
    monkeypatch.setattr(gluetun, 'run_sidecar_test', Mock(side_effect=RuntimeError('offline')))
    original = scheduler._record_test

    def stop_after_commit(*args, **kwargs):
        original(*args, **kwargs)
        scheduler._shutting_down.set()

    monkeypatch.setattr(scheduler, '_record_test', stop_after_commit)
    proxy = Mock(return_value=dict(server='S01', filter_type='name', dl=500, ul=30, lat=20))
    monkeypatch.setattr(scheduler, '_test_server_with_retry', proxy)
    scheduler._do_benchmark(app, skip_quick_check=True)
    proxy.assert_not_called()
    scheduler._shutting_down.clear()
    database.set_setting('auto_benchmark', '0')  # Manual cycle.
    database.set_setting('auto_switch', '1')  # Cannot opt an existing cycle into switches.
    database.set_setting('sidecar_proxy_fallback', '1')
    resume = checkpoint.load('vpn')
    assert resume.steps['S01'] == ('sidecar_failed', None)
    assert scheduler._do_benchmark(app, resume=resume) == int(fallback)
    assert calls == ['S01']
    assert proxy.call_count == int(fallback)
    with database.get_db() as db:
        assert db.execute('SELECT consecutive_failures FROM servers').fetchone()[0] == int(not fallback)
        assert db.execute('SELECT COUNT(*) FROM speed_tests WHERE success=0').fetchone()[0] == 1
    assert checkpoint.load('vpn') is None
    gluetun.switch_server.assert_not_called()


def test_preserve_cooldown_and_tracker_checks(interrupted, monkeypatch):
    import time
    app, calls = interrupted
    database.set_setting('benchmark_settle_until', str(time.time() + 120))
    database.set_setting('tracker_check_enabled', '1')
    database.set_setting('notif_benchmark_start', '1')
    start = Mock()
    monkeypatch.setattr('app.notify.send_benchmark_start_notification', start)
    check = Mock(return_value={'ok': True, 'total': 1})
    monkeypatch.setattr('app.torrent_trackers.check_enabled_trackers', check)
    wait = Mock()
    monkeypatch.setattr(scheduler, '_wait_for_sidecar_sessions', wait)
    assert scheduler._do_benchmark(app, resume=checkpoint.load('vpn')) == 3
    assert 0 < wait.call_args.args[0] <= 120
    assert calls == ['S01', 'S02', 'S03']
    assert [c.kwargs['server_name'] for c in check.call_args_list] == calls
    start.assert_not_called()


def test_legacy_history_never_replayed(tmp_path, monkeypatch):
    setup_cycle(monkeypatch, tmp_path)
    database.set_setting('benchmark_running', '1')
    database.set_setting('benchmark_done_servers', '2')
    with database.get_db() as db:
        db.execute('INSERT INTO benchmark_cycles(started_at) VALUES(CURRENT_TIMESTAMP)')
    assert checkpoint.load('vpn') is None


def test_measurement_and_checkpoint_roll_back_together(interrupted, monkeypatch):
    resume = checkpoint.load('vpn')
    monkeypatch.setattr(checkpoint, 'record', Mock(side_effect=RuntimeError('write interrupted')))
    with pytest.raises(RuntimeError, match='write interrupted'):
        scheduler._record_test('S02', success=True, download_mbps=150, cycle_id=resume.cycle_id)
    with database.get_db() as db:
        assert db.execute('SELECT COUNT(*) FROM speed_tests').fetchone()[0] == 1
    assert checkpoint.load('vpn').steps == resume.steps


if __name__ == '__main__':
    worker(Path(sys.argv[1]), sys.argv[2])
