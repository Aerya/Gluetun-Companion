"""Durable progress for the single full benchmark owned by the scheduler.

A measurement is committed with its speed_tests row, before sidecar cleanup.
A verdict is committed with the server's failure counter, after tracker checks.
Do not persist profile variables, proxy credentials or tracker responses.
"""
import json
import logging
import math
from dataclasses import dataclass

from .database import get_db, get_setting

logger = logging.getLogger(__name__)

IDENTITY = ('id', 'name', 'filter_type', 'vpn_profile_id', 'vp_provider')
SCORES = ('dl', 'ul', 'lat', 'jitter_ms', 'packet_loss_pct', 'dl_single', 'tracker_ok')
FINAL = {'queue_ok', 'queue_failed', 'queue_key', 'queue_missing', 'queue_cancelled'}


def identity(row):
    return {key: row[key] for key in IDENTITY}


def begin(db, cycle_id, servers, *, container, trigger, started, sidecar, fallback,
          auto_switch, filters, quick_check):
    plan = dict(version=1, servers=[identity(row) for row in servers], container=container,
                trigger=trigger, started=started, sidecar=sidecar, fallback=fallback,
                auto_switch=auto_switch, filters=filters, quick_check=quick_check)
    # Only the scheduler holding the VPN lock can start a full cycle.
    db.execute('DELETE FROM benchmark_resume')
    db.execute('INSERT INTO benchmark_resume (cycle_id, plan) VALUES (?, ?)',
               (cycle_id, json.dumps(plan)))


def record(db, cycle_id, name, state, result=None):
    if cycle_id is None:
        return
    scores = {k: result[k] for k in SCORES if k in result} if result else None
    db.execute('''INSERT INTO benchmark_steps (cycle_id, name, state, scores)
                  VALUES (?, ?, ?, ?)
                  ON CONFLICT(cycle_id, name) DO UPDATE SET
                    state=excluded.state, scores=excluded.scores''',
               (cycle_id, name, state, json.dumps(scores) if scores else None))


def clear(db, cycle_id):
    db.execute('DELETE FROM benchmark_resume WHERE cycle_id=?', (cycle_id,))


@dataclass
class Resume:
    cycle_id: int
    plan: dict
    steps: dict
    settle_until: float

    def select(self, eligible):
        """Keep the original order and progress, but never test stale identities."""
        current = {row['name']: row for row in eligible}
        return [current[saved['name']] for saved in self.plan['servers']
                if saved['name'] in current and identity(current[saved['name']]) == saved]

    def report(self):
        report = {}
        for saved in self.plan['servers']:
            name = saved['name']
            state, _ = self.steps.get(name, (None, None))
            if state == 'measured':
                state = 'queue_ok'
            elif state in ('failed', 'sidecar_failed'):
                state = 'queue_failed'
            report[name] = state if state in FINAL else 'queue_cancelled'
        return report


def _validate(plan, steps):
    """Reject incomplete or incompatible snapshots before starting any VPN work."""
    if (plan['version'] != 1 or not plan['servers'] or
            plan['trigger'] not in (None, 'scheduled', 'api', 'import', 'docker_event_benchmark') or
            not all(isinstance(plan[k], bool) for k in ('sidecar', 'fallback', 'auto_switch')) or
            not math.isfinite(plan['started']) or
            not isinstance(plan['filters'], (dict, type(None))) or
            not isinstance(plan['quick_check'], (dict, type(None)))):
        raise ValueError('incompatible plan')
    names = {identity(row)['name'] for row in plan['servers']}
    if len(names) != len(plan['servers']) or not names.issuperset(steps):
        raise ValueError('inconsistent server list')
    for state, scores in steps.values():
        if state not in FINAL and state not in ('measured', 'failed', 'sidecar_failed'):
            raise ValueError('unknown step')
        if state in ('measured', 'queue_ok') and (
                not isinstance(scores, dict) or 'dl' not in scores or not set(scores).issubset(SCORES)):
            raise ValueError('missing or invalid result')


def load(container, *, manual=False):
    """Called before startup clears transient flags. Never infer a plan from history."""
    with get_db() as db:
        row = db.execute('''SELECT r.cycle_id, r.plan, c.finished_at FROM benchmark_resume r
                            JOIN benchmark_cycles c ON c.id=r.cycle_id''').fetchone()
        if not row:
            return None
        cid = row['cycle_id']
        try:
            plan = json.loads(row['plan'])
            steps = {r['name']: (r['state'], json.loads(r['scores']) if r['scores'] else None)
                     for r in db.execute('SELECT * FROM benchmark_steps WHERE cycle_id=?', (cid,))}
            _validate(plan, steps)
            settle = float(get_setting('benchmark_settle_until') or 0)
            if not math.isfinite(settle):
                raise ValueError('invalid cooldown')
            resume = Resume(cid, plan, steps, settle)
            stopped = manual or get_setting('benchmark_stop_requested') == '1'
            changed = (plan['container'] != container or
                       plan['sidecar'] != (get_setting('sidecar_mode', '1') == '1'))
            automatic = plan['trigger'] in ('scheduled', 'docker_event_benchmark')
            disabled = automatic and (
                get_setting('auto_benchmark', '1') != '1' or
                db.execute('SELECT 1 FROM rotation_pools WHERE enabled=1 AND auto_rotate=1').fetchone())
            if not (row['finished_at'] or stopped or changed or disabled):
                return resume
            report = resume.report()
            db.execute('''UPDATE benchmark_cycles SET finished_at=CURRENT_TIMESTAMP,
                          report=?, servers_tested=? WHERE id=? AND finished_at IS NULL''',
                       (json.dumps(report), list(report.values()).count('queue_ok'), cid))
            logger.info('Not resuming cancelled or incompatible benchmark #%d', cid)
        except (ValueError, KeyError, TypeError, OverflowError):
            logger.warning('Invalid checkpoint for benchmark #%d, skipping recovery', cid)
        clear(db, cid)
    return None
