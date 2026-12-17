"""Global eligibility rules for automatic VPN server selection."""

from __future__ import annotations

import json


def parse_excluded_countries(raw: str | None) -> set[str]:
    """Return normalized ISO country codes from the JSON setting."""
    try:
        values = json.loads(raw or '[]')
    except (TypeError, json.JSONDecodeError):
        return set()
    if not isinstance(values, list):
        return set()
    return {
        str(value).strip().upper()
        for value in values
        if str(value).strip()
    }


def available_countries(db) -> list[dict[str, str]]:
    """List countries known by either the Gluetun catalogue or AirVPN API."""
    rows = db.execute(
        '''SELECT country_code, MAX(country) AS country
           FROM (
               SELECT country_code, country FROM gluetun_catalogue
               UNION ALL
               SELECT country_code, country FROM airvpn_snapshot
           )
           WHERE country_code != ''
           GROUP BY UPPER(country_code)
           ORDER BY country COLLATE NOCASE, country_code'''
    ).fetchall()
    return [
        {'code': row['country_code'].upper(), 'name': row['country'] or row['country_code'].upper()}
        for row in rows
    ]


def excluded_server_names(db, country_codes: set[str]) -> set[str]:
    """Resolve server names belonging to globally excluded countries."""
    if not country_codes:
        return set()
    placeholders = ','.join('?' for _ in country_codes)
    params = sorted(country_codes)
    rows = db.execute(
        f'''SELECT DISTINCT name
            FROM (
                SELECT name, UPPER(country_code) AS country_code
                FROM gluetun_catalogue
                UNION ALL
                SELECT name, UPPER(country_code) AS country_code
                FROM airvpn_snapshot
            )
            WHERE country_code IN ({placeholders})''',
        params,
    ).fetchall()
    return {row['name'] for row in rows}


def is_server_excluded(db, server_name: str | None, country_codes: set[str] | None = None) -> bool:
    """Return True when *server_name* belongs to a globally excluded country.

    This is intentionally cheap and safe to call immediately before an automatic
    switch so a country exclusion changed while a benchmark is running still wins.
    """
    name = (server_name or '').strip()
    if not name:
        return False
    if country_codes is None:
        from .database import get_setting
        country_codes = parse_excluded_countries(get_setting('excluded_countries', '[]'))
    if not country_codes:
        return False
    return name in excluded_server_names(db, country_codes)


def is_red(jitter, loss):
    return (jitter is not None and jitter >= 50) or (loss is not None and loss >= 5)


def excluded_red_servers(results=()):
    from .database import get_setting, get_stability_all
    if get_setting('exclude_red', '0') != '1':
        return set()
    excluded = {name for name, stats in get_stability_all().items()
                if is_red(stats['avg_jitter'], stats['avg_loss'])}
    excluded.update(row['server'] for row in results
                    if is_red(row.get('jitter_ms'), row.get('packet_loss_pct')))
    return excluded
