"""
Usage-profile definitions and per-profile server scoring.

Profiles use weights over these metrics:
  dl       — multi-stream download Mbps  (higher = better)
  ul       — upload Mbps                  (higher = better)
  lat      — latency ms                   (lower  = better)
  jit      — jitter ms                    (lower  = better)
  loss     — packet loss %                (lower  = better)
  reconnect — involuntary reconnect count (lower = better)
  single   — single-stream download Mbps  (higher = better)

The 'balanced' profile (w_dl=1, others=0) reproduces the existing
benchmark behaviour exactly when combined with the weighted_score
(order-preserving normalisation).

Public functions
----------------
score_servers(rows, profile_key, stability)  → {name: float} for /servers display
score_results(results, profile_key, ws_dict) → {name: float} for _do_benchmark
"""

from __future__ import annotations

PROFILES: dict[str, dict] = {
    'balanced': {
        'label_fr':   'Équilibré (défaut)',
        'label_en':   'Balanced (default)',
        'hint_fr':    'Sélection basée sur le score pondéré existant (débit + historique + stabilité)',
        'hint_en':    'Selection based on the existing weighted score (speed + history + stability)',
        'weights':    {'dl': 1.0, 'ul': 0.0, 'lat': 0.0, 'jit': 0.0, 'loss': 0.0, 'single': 0.0},
        'use_single': False,
    },
    'stability': {
        'label_fr': 'Stabilité prioritaire', 'label_en': 'Stability First',
        'hint_fr': '40 % échecs, 35 % gigue, 15 % reconnexions, 10 % débit descendant.',
        'hint_en': '40% failures, 35% jitter, 15% reconnects, 10% download.',
        'weights': dict(dl=10, ul=0, lat=0, jit=35, loss=40, reconnect=15),
        'use_single': False,
    },
    'custom': {
        'label_fr': 'Personnalisé', 'label_en': 'Custom',
        'hint_fr': 'Les poids sont ramenés à 100 % automatiquement.',
        'hint_en': 'Weights are automatically normalized to 100%.',
        'weights': dict(dl=10, ul=0, lat=0, jit=35, loss=40, reconnect=15),
        'use_single': False,
    },
    'gaming': {
        'label_fr':   'Jeu en ligne',
        'label_en':   'Gaming',
        'hint_fr':    'Priorité à la faible latence et au jitter ; débit secondaire',
        'hint_en':    'Prioritises low latency and jitter; speed is secondary',
        'weights':    {'dl': 0.2, 'ul': 0.2, 'lat': 0.4, 'jit': 0.4, 'loss': 0.3, 'single': 0.0},
        'use_single': False,
    },
    'torrent': {
        'label_fr':   'BitTorrent',
        'label_en':   'BitTorrent',
        'hint_fr':    "Priorité à l'upload multiflux ; latence ignorée",
        'hint_en':    'Prioritises multi-stream upload; latency ignored',
        'weights':    {'dl': 0.3, 'ul': 1.0, 'lat': 0.0, 'jit': 0.0, 'loss': 0.2, 'single': 0.0},
        'use_single': False,
    },
    'ddl': {
        'label_fr':   'DDL (mono-flux)',
        'label_en':   'DDL (single-stream)',
        'hint_fr':    'Priorité au débit monoflux ; idéal pour Usenet / téléchargeurs directs',
        'hint_en':    'Prioritises single-stream download; ideal for Usenet / direct downloaders',
        'weights':    {'dl': 0.3, 'ul': 0.0, 'lat': 0.0, 'jit': 0.0, 'loss': 0.1, 'single': 1.0},
        'use_single': True,
    },
    'download': {
        'label_fr':   'Téléchargement (multi-flux)',
        'label_en':   'Download (multi-stream)',
        'hint_fr':    'Priorité au débit de téléchargement multiflux maximal',
        'hint_en':    'Prioritises maximum multi-stream download throughput',
        'weights':    {'dl': 1.0, 'ul': 0.0, 'lat': 0.1, 'jit': 0.0, 'loss': 0.1, 'single': 0.0},
        'use_single': False,
    },
    'streaming': {
        'label_fr':   'Streaming vidéo',
        'label_en':   'Video streaming',
        'hint_fr':    'Bon débit + faible jitter ; stabilité importante',
        'hint_en':    'Good throughput + low jitter; stability matters',
        'weights':    {'dl': 0.6, 'ul': 0.0, 'lat': 0.2, 'jit': 0.4, 'loss': 0.3, 'single': 0.0},
        'use_single': False,
    },
}


def _opt(v) -> 'float | None':
    """Return float(v) when v is a real measurement, None when it is missing."""
    return float(v) if v is not None else None


def _pnorm(vals: dict[str, 'float | None'], invert: bool = False) -> dict[str, float]:
    """Min-max normalise a {name: value | None} dict to [0, 1].

    Entries whose value is None (no measurement at all) receive a neutral
    score of 0.5 — they neither win nor lose on this dimension.
    If *invert* is True the direction is flipped (lower raw = 1.0).
    When all known values are identical every measured server gets 1.0.
    """
    if not vals:
        return {}
    known = {k: v for k, v in vals.items() if v is not None}
    if not known:
        return {k: 0.5 for k in vals}
    mn = min(known.values())
    mx = max(known.values())
    if mx == mn:
        normed = {k: 1.0 for k in known}
    else:
        normed = {k: (v - mn) / (mx - mn) for k, v in known.items()}
    if invert and mx != mn:
        normed = {k: 1.0 - n for k, n in normed.items()}
    result = {k: 0.5 for k in vals}   # neutral score for unmeasured servers
    result.update(normed)
    return result


def _row_get(row, key: str, default=None):
    """Return a value from dict-like rows, including sqlite3.Row."""
    if hasattr(row, 'get'):
        return row.get(key, default)
    try:
        return row[key]
    except (KeyError, IndexError):
        return default


DIRECT = ('stability', 'custom')


def parse_policy(data):
    """Validate form or stored JSON. A blank cap disables it, zero is strict."""
    policy = {}
    for key, default in PROFILES['custom']['weights'].items():
        value = int(data.get(key, default))
        if not 0 <= value <= 100:
            raise ValueError(key)
        policy[key] = value
    if not sum(policy.values()):
        raise ValueError('weights')
    for key, maximum in [('max_jit', 60000), ('max_loss', 100)]:
        raw = data.get(key)
        value = None if raw in (None, '') else float(raw)
        if value is not None and not 0 <= value <= maximum:
            raise ValueError(key)
        policy[key] = value
    return policy


def read_policy():
    import json
    from .database import get_setting
    return parse_policy(json.loads(get_setting('score_policy', '{}')))


def history_options():
    from .database import get_setting, get_docker_event_counts
    from .server_eligibility import excluded_red_servers
    return dict(policy=read_policy(), excluded=excluded_red_servers(),
                reconnects=get_docker_event_counts(days=int(get_setting('db_retention_days', '30'))),
                penalty=float(get_setting('stability_weight', '30')))


def stability_factor(jitter_ms, packet_loss_pct, reconnect_count, stability_weight):
    """Shared historical and live download penalty for legacy profiles."""
    jitter = min((jitter_ms or 0) / 1000, .15)
    loss = min(max(packet_loss_pct or 0, 0) / 40, .25)
    reconnect = min(reconnect_count * .10, .30)
    raw = (1 - jitter) * (1 - loss) * (1 - reconnect)
    return 1 - max(0, min(stability_weight, 100)) / 100 * (1 - raw)


def score_servers(rows, profile_key, stability, **options):
    return score_servers_detail(rows, profile_key, stability, **options)[0]


def score_servers_detail(rows, profile_key, stability, *, policy=None, reconnects=None,
                         penalty=30, weighted=None, excluded=None):
    """Use one scorer for historical averages and cycle measurements.

    Only eligible names enter scores. Details retain the reason for each exclusion.
    Live legacy downloads already include history, confidence and penalties.
    """
    profile = PROFILES.get(profile_key, PROFILES['balanced'])
    policy = policy or parse_policy({})
    weights = profile['weights']
    if profile_key == 'custom':
        weights = {key: policy[key] for key in weights}
    direct = profile_key in DIRECT
    raw = {}
    reasons = {}
    for row in rows:
        name = row['name']
        if excluded and name in excluded:
            reasons[name] = 'excluded_red'
            continue
        st = stability.get(name) or {}
        values = dict(dl=float(row['avg_dl'] or 0), ul=float(row['avg_ul'] or 0),
                      single=float(_row_get(row, 'avg_dl_single') or 0),
                      lat=_opt(row['avg_lat']), jit=_opt(st.get('avg_jitter')),
                      loss=_opt(st.get('avg_loss')), reconnect=(reconnects or {}).get(name, 0))
        raw[name] = values
        if direct:
            if weights['lat'] and values['lat'] is None:
                reasons[name] = 'missing_lat'
            if weights['ul'] and row['avg_ul'] is None:
                reasons[name] = 'missing_ul'
            for key in ('jit', 'loss'):
                cap = policy['max_' + key]
                if values[key] is None and (weights[key] or cap is not None):
                    reasons[name] = 'missing_' + key
                    break
                if cap is not None and values[key] > cap:
                    reasons[name] = 'max_' + key
                    break
            if values['dl'] <= 0:
                reasons[name] = 'missing_dl'

    normalized = {}
    for key, weight in weights.items():
        if not weight:
            continue
        column = {n: v[key] for n, v in raw.items() if n not in reasons}
        if key == 'dl' and not direct:
            column = weighted if weighted is not None else {
                n: v['dl'] * stability_factor(v['jit'], v['loss'], v['reconnect'], penalty)
                for n, v in raw.items()
            }
        if direct:
            # Fixed scales prevent an outlier or a different shortlist changing a score.
            scale = dict(dl=100, ul=100, lat=50, jit=15, loss=1, reconnect=1)[key]
            normalized[key] = {
                n: (0 if v is None else
                    (v if key in ('dl', 'ul') else scale) / (scale + max(0, v)))
                for n, v in column.items()
            }
        else:
            normalized[key] = _pnorm(column, invert=key in ('lat', 'jit', 'loss'))

    scores = {}
    details = {name: {'reason': reason} for name, reason in reasons.items()}
    for name, values in raw.items():
        if name in reasons:
            continue
        components = {k: col[name] for k, col in normalized.items()}
        score = sum(weights[k] * v for k, v in components.items()) / sum(weights.values())
        scores[name] = round(score, 4)
        details[name] = dict(score=round(score * 100), raws=values, weights=weights,
                             components={k: round(v * 100) for k, v in components.items()})
    return scores, details


def score_results(results, profile_key, weighted_scores, **options):
    rows = [dict(name=r['server'], avg_dl=r['dl'], avg_ul=r.get('ul'),
                 avg_lat=r.get('lat'), avg_dl_single=r.get('dl_single')) for r in results]
    stability = {r['server']: dict(avg_jitter=r.get('jitter_ms'),
                                   avg_loss=r.get('packet_loss_pct')) for r in results}
    return score_servers(rows, profile_key, stability, weighted=weighted_scores, **options)
