"""Single-process FIFO for isolated tests. Never enqueue a production switch."""
import logging
import threading
from collections import deque

from .database import get_db

_guard = threading.Lock()
_pending = {}
_recent = deque(maxlen=20)
logger = logging.getLogger(__name__)


def snapshot():
    with _guard:
        return dict(pending=list(_pending.values()), recent=list(_recent))


def enqueue(app, servers):
    with _guard:
        additions = {row['id']: row['name'] for row in servers if row['id'] not in _pending}
        if not additions or len(_pending) + len(additions) > 200:
            return False
        start = not _pending
        _pending.update(additions)
        if start:
            try:
                threading.Thread(target=_drain, args=(app,), daemon=True, name='isolated-tests').start()
            except Exception:
                _pending.clear()
                raise
        return True


def _run_one(app, server_id, name):
    from .scheduler import _automatic_slot, _do_single_server, _stop_event
    with _automatic_slot() as allowed:
        if not allowed:
            return 'queue_cancelled'
        with get_db() as db:
            row = db.execute(
                'SELECT filter_type, vpn_profile_id FROM servers WHERE id=? AND name=?',
                (server_id, name),
            ).fetchone()
        if not row or not row['vpn_profile_id']:
            return 'queue_missing'
        _stop_event.clear()
        return _do_single_server(app, name, row['filter_type'], isolated=True,
                                 profile_id=row['vpn_profile_id'])


def _drain(app):
    while True:
        with _guard:
            server_id, name = next(iter(_pending.items()))
        try:
            with app.app_context():
                result = _run_one(app, server_id, name)
        except Exception:
            logger.exception('Isolated test failed for server %d', server_id)
            result = 'queue_failed'
        with _guard:
            _recent.appendleft((name, result or 'queue_failed'))
            del _pending[server_id]
            if result == 'queue_cancelled':
                _recent.extendleft((pending, result) for pending in _pending.values())
                _pending.clear()
            if not _pending:
                return
