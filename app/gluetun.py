"""
Gluetun container control + VPN connectivity helpers.

Network architecture (no shared Docker network required)
---------------------------------------------------------
- Docker socket  → read container env (current filters), switch server via
                   docker compose up -d <service> (only the Gluetun service,
                   so Companion is never inadvertently restarted).
- Proxy port     → VPN status check, public IP, wait loop.
                   The proxy is exposed on the host so the companion reaches it
                   via host.docker.internal (see docker-compose.yml extra_hosts).
"""

import json
import ipaddress
import os
import re
import subprocess
import threading
import time
import logging
from urllib.parse import quote

import docker
import requests
from sidecar.public_ips import MODES, measure

from .database import get_setting
from .docker_exec import run_in_container
from .i18n import get_t

logger = logging.getLogger(__name__)

_PROBE_URL = 'https://www.cloudflare.com/cdn-cgi/trace'

_active_server_cache: dict[str, tuple[str, str]] = {}

# Mapping: short label → Gluetun environment variable name
FILTER_VARS: dict[str, str] = {
    'name':     'SERVER_NAMES',
    'country':  'SERVER_COUNTRIES',
    'region':   'SERVER_REGIONS',
    'city':     'SERVER_CITIES',
    'hostname': 'SERVER_HOSTNAMES',
}

FILTER_LABELS: dict[str, str] = {
    'name':     'Nom',
    'country':  'Pays',
    'region':   'Région',
    'city':     'Ville',
    'hostname': 'Hostname',
}

_WIREGUARD_CONFIG_PATH = '/gluetun/wireguard/wg0.conf'
_WIREGUARD_CONFIG_SWITCH_ERROR = (
    'Gluetun has /gluetun/wireguard/wg0.conf. Companion cannot safely '
    'switch servers while this file controls the WireGuard endpoint. Remove the '
    'file or mount and use a native VPN profile, or keep this custom configuration out '
    'of Companion-managed switching.'
)


def _compose_override_path(compose_dir: str) -> str:
    """Return the override filename Docker Compose will load automatically."""
    if os.path.exists(os.path.join(compose_dir, 'compose.yaml')):
        return os.path.join(compose_dir, 'compose.override.yaml')
    if os.path.exists(os.path.join(compose_dir, 'compose.yml')):
        return os.path.join(compose_dir, 'compose.override.yml')
    return os.path.join(compose_dir, 'docker-compose.override.yml')


# ---------------------------------------------------------------------------
# Companion-triggered restart suppression
# ---------------------------------------------------------------------------
# When Companion itself triggers a Gluetun restart (server switch), we open a
# suppression window so the Docker event listener does not mistake it for an
# external restart and fire a spurious quick check.

_companion_lock            = threading.Lock()
_companion_restart_until: float = 0.0

# Serialize dependent-container reconciliation. Docker Compose recreates are
# transactional (rename old container -> create replacement -> rename back), so
# two concurrent reconciliation paths can otherwise collide on temporary names
# and leave services stranded on a dead Gluetun namespace.
_dependent_recreate_lock = threading.Lock()


def mark_companion_restart(suppress_secs: float = 180.0) -> None:
    """
    Call immediately before Companion triggers a Gluetun restart (server switch).
    The window must cover the full ``connection_wait_seconds`` reconnect time.
    """
    global _companion_restart_until
    with _companion_lock:
        _companion_restart_until = time.time() + suppress_secs
    logger.debug('Companion restart window set for %.0fs', suppress_secs)


def is_companion_restart() -> bool:
    """Return True if we are inside a Companion-triggered restart suppression window."""
    with _companion_lock:
        return time.time() < _companion_restart_until


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _proxies(
    host: str,
    port: int,
    user: str | None = None,
    password: str | None = None,
) -> dict:
    creds = f'{quote(user, safe="")}:{quote(password or "", safe="")}@' if user else ''
    if ':' in host and not host.startswith('['):
        host = f'[{host}]'
    proxy = f'http://{creds}{host}:{port}'
    return {'http': proxy, 'https': proxy}


def _probe(proxy_host: str, proxy_port: int, user: str | None, password: str | None):
    px = _proxies(proxy_host, proxy_port, user, password)
    return requests.get(_PROBE_URL, proxies=px, timeout=10, allow_redirects=False)


def _container_env(container_name: str) -> dict[str, str]:
    """Return the full env dict of a running container."""
    container = docker.from_env().containers.get(container_name)
    env = {}
    for var in container.attrs['Config'].get('Env') or []:
        if '=' in var:
            k, v = var.split('=', 1)
            env[k] = v
    return env


def get_container_env(container_name: str) -> dict[str, str]:
    """Public, read-only access to a container's environment variables."""
    return _container_env(container_name)


WG_CONFIG_PRESENT = 'present'
WG_CONFIG_ABSENT = 'absent'
WG_CONFIG_UNKNOWN = 'unknown'


def wireguard_config_file_state(container_name: str) -> str:
    """Return ``present``, ``absent`` or ``unknown`` for Gluetun's ``wg0.conf``.

    Gluetun gives this file precedence over environment variables.  In
    particular, its ``Endpoint`` conflicts with the ``SERVER_*`` selector that
    Companion writes when switching a native provider such as ProtonVPN.

    ``unknown`` means the check could not be completed: Docker exec refused
    (socket proxy without ``EXEC=1``) or Docker unreachable.  It is never
    reported as ``absent``.
    """
    try:
        container = docker.from_env().containers.get(container_name)
    except Exception as exc:
        logger.debug('Cannot inspect WireGuard configuration for %s: %s', container_name, exc)
        return WG_CONFIG_UNKNOWN
    for mount in container.attrs.get('Mounts') or []:
        destination = (mount.get('Destination') or '').rstrip('/')
        if destination == _WIREGUARD_CONFIG_PATH:
            return WG_CONFIG_PRESENT

    # ``wg0.conf`` can also live in a volume mounted at ``/gluetun``.  The
    # direct mount check above catches the common case without exec'ing;
    # this fallback protects volume-backed installations as well.
    outcome = run_in_container(container, ['test', '-f', _WIREGUARD_CONFIG_PATH])
    if not outcome.ran:
        return WG_CONFIG_UNKNOWN
    if outcome.exit_code == 0:
        return WG_CONFIG_PRESENT
    if outcome.exit_code == 1:
        return WG_CONFIG_ABSENT
    return WG_CONFIG_UNKNOWN   # e.g. 126/127: ``test`` itself could not run


def has_wireguard_config_file(container_name: str) -> bool:
    """True only when ``wg0.conf`` is positively detected."""
    return wireguard_config_file_state(container_name) == WG_CONFIG_PRESENT


def _detect_compose_project(container_name: str) -> str:
    """
    Read the compose project name from the container's Docker labels.
    Docker Compose sets com.docker.compose.project on every managed container.
    """
    try:
        container = docker.from_env().containers.get(container_name)
        project = container.labels.get('com.docker.compose.project', '')
        if project:
            logger.debug('Detected compose project: %s', project)
        return project
    except Exception as exc:
        logger.warning('_detect_compose_project: %s', exc)
        return ''


def _detect_compose_service(container_name: str) -> str:
    """
    Read the compose service name from the container's Docker labels.
    Docker Compose sets com.docker.compose.service on every managed container.
    Falls back to container_name if the label is absent.
    """
    try:
        container = docker.from_env().containers.get(container_name)
        service = container.labels.get('com.docker.compose.service', '')
        if service:
            logger.debug('Detected compose service: %s', service)
            return service
    except Exception as exc:
        logger.warning('_detect_compose_service: %s', exc)
    return container_name


# ---------------------------------------------------------------------------
# Control-backend detection
# ---------------------------------------------------------------------------
# Companion drives Gluetun differently depending on how the container is
# managed.  Compose stacks are recreated with ``docker compose up -d``.  Unraid's
# Docker Manager (``net.unraid.docker.managed=dockerman``) has no compose
# project, so the container is recreated from its Unraid template instead.
# Detection is automatic per container; the ``CONTROL_BACKEND`` environment
# variable (``auto`` | ``compose`` | ``unraid``) forces a backend when needed.

CONTROL_BACKEND_COMPOSE = 'compose'
CONTROL_BACKEND_UNRAID = 'unraid'


def _control_backend_override() -> str:
    """Return a forced control backend from the environment, or '' for auto."""
    value = (os.environ.get('CONTROL_BACKEND', '') or '').strip().lower()
    return value if value in (CONTROL_BACKEND_COMPOSE, CONTROL_BACKEND_UNRAID) else ''


def _management_mode(container_name: str) -> str:
    """Return the control backend for *container_name*: 'compose' or 'unraid'.

    Resolution order (first match wins):
      1. ``CONTROL_BACKEND`` override (``compose``/``unraid``), when set;
      2. a ``com.docker.compose.project`` label        → ``compose``;
      3. ``net.unraid.docker.managed=dockerman`` label → ``unraid``;
      4. default                                        → ``compose``
         (preserves the historical behaviour for plain ``docker run`` setups).
    """
    override = _control_backend_override()
    if override:
        return override
    try:
        labels = docker.from_env().containers.get(container_name).labels or {}
    except Exception as exc:
        logger.warning('_management_mode(%s): %s — defaulting to compose', container_name, exc)
        return CONTROL_BACKEND_COMPOSE
    if labels.get('com.docker.compose.project'):
        return CONTROL_BACKEND_COMPOSE
    if (labels.get('net.unraid.docker.managed') or '').strip().lower() == 'dockerman':
        return CONTROL_BACKEND_UNRAID
    return CONTROL_BACKEND_COMPOSE


# ---------------------------------------------------------------------------
# Docker / container helpers
# ---------------------------------------------------------------------------

def get_current_filters(container_name: str) -> dict[str, str]:
    """
    Return all non-empty Gluetun filter env vars from the running container
    as {filter_type: value}, e.g. {'name': 'Chamukuy,Elgafar'}.
    """
    result: dict[str, str] = {}
    try:
        env = _container_env(container_name)
        for label, env_var in FILTER_VARS.items():
            val = env.get(env_var, '').strip()
            if val:
                result[label] = val
    except Exception as exc:
        logger.warning('get_current_filters: %s', exc)
    return result


def format_filters(filters: dict[str, str]) -> str:
    """Human-readable representation of active filter values, without Gluetun env prefixes."""
    if not filters:
        return '—'
    labels: list[str] = []
    for value in filters.values():
        labels.extend(part.strip() for part in str(value).split(',') if part.strip())
    return ' · '.join(labels) if labels else '—'


def _latest_vpn_endpoint(logs: str) -> str | None:
    """Extract the latest VPN endpoint address reported by Gluetun."""
    patterns = (
        r'\[wireguard\]\s+Connecting to\s+(\[[0-9a-fA-F:]+\]|[0-9.]+):\d+',
        r'\[openvpn\].*?remote[^\n]*?(?:\[AF_INET6?\])?\s*'
        r'(\[[0-9a-fA-F:]+\]|[0-9a-fA-F:.]+):\d+',
    )
    matches: list[tuple[int, str]] = []
    for pattern in patterns:
        for match in re.finditer(pattern, logs, flags=re.IGNORECASE):
            raw = match.group(1).strip('[]')
            try:
                matches.append((match.start(), str(ipaddress.ip_address(raw))))
            except ValueError:
                continue
    return max(matches, default=(0, ''))[1] or None


ACTIVE_SOURCE_CATALOGUE = 'catalogue'    # endpoint matched in Gluetun's catalogue
ACTIVE_SOURCE_CONFIGURED = 'configured'  # single SERVER_* filter value
ACTIVE_SOURCE_OBSERVED = 'observed'      # last server observed earlier


def get_active_server_info(container_name: str) -> dict:
    """Return ``{'name': str | None, 'source': str | None, 'verified': bool}``.

    ``SERVER_NAMES`` and the other ``SERVER_*`` variables are selection
    filters.  They may contain several candidates and therefore cannot be
    presented as the active server.  Gluetun logs the selected VPN endpoint;
    this function maps that address through its live provider catalogue,
    which requires Docker exec.  Only that match is ``verified``.

    Otherwise a single configured filter value is a safe fallback.  With
    several candidates, the last observed real server is preferred instead of
    displaying the whole candidate list.  Both are reported as unverified.
    """
    try:
        container = docker.from_env().containers.get(container_name)
        container.reload()
        container_id = container.id
        logs = container.logs(tail=800).decode('utf-8', errors='replace')
        endpoint = _latest_vpn_endpoint(logs)

        cached = _active_server_cache.get(container_id)
        if endpoint and cached and cached[0] == endpoint:
            return _active_info(cached[1], ACTIVE_SOURCE_CATALOGUE)

        env = _container_env(container_name)
        provider = (env.get('VPN_SERVICE_PROVIDER') or '').strip().lower()
        if endpoint and provider and '/' not in provider and '..' not in provider:
            outcome = run_in_container(
                container, ['cat', f'/gluetun/servers/{provider}.json'], demux=False
            )
            if outcome.ran and outcome.exit_code == 0:
                catalogue = json.loads(outcome.output.decode('utf-8', errors='replace'))
                for server in catalogue.get('servers', []):
                    if endpoint in (server.get('ips') or []):
                        name = (server.get('server_name') or '').strip()
                        if name:
                            _active_server_cache.clear()
                            _active_server_cache[container_id] = (endpoint, name)
                            return _active_info(name, ACTIVE_SOURCE_CATALOGUE)
    except Exception as exc:
        logger.debug('get_active_server endpoint lookup failed: %s', exc)

    filters = get_current_filters(container_name)
    candidates = [
        item.strip()
        for value in filters.values()
        for item in str(value).split(',')
        if item.strip()
    ]
    if len(candidates) == 1:
        return _active_info(candidates[0], ACTIVE_SOURCE_CONFIGURED)
    try:
        observed = get_setting('last_observed_active_server', '').strip()
        if observed and (not candidates or observed in candidates):
            return _active_info(observed, ACTIVE_SOURCE_OBSERVED)
    except Exception:
        pass
    return _active_info(None, None)


def _active_info(name: str | None, source: str | None) -> dict:
    return {'name': name, 'source': source, 'verified': source == ACTIVE_SOURCE_CATALOGUE}


def switch_outcome(container, target, filter_type, connected):
    if not connected:
        return 'failed'
    info = get_active_server_info(container)
    if filter_type != 'name' or not info['verified'] or not info['name']:
        return 'unverified'
    names = {name.strip().casefold() for name in target.split(',')}
    return 'connected' if info['name'].casefold() in names else 'failed'


def get_active_server(container_name: str) -> str | None:
    """Name of the active server, verified or not (see :func:`get_active_server_info`)."""
    return get_active_server_info(container_name)['name']


def _managed_env_pairs(
    filter_value: str,
    filter_type: str,
    wg_profile: 'dict | None',
) -> list[tuple[str, str]]:
    """Compute the ordered (key, value) env vars Companion manages for a switch.

    Single source of truth shared by every control backend (Compose override,
    Unraid template recreate) so they all write exactly the same values and can
    never diverge.  Values are RAW — each backend escapes them for its own
    target format (YAML double-quoted, XML text, …).

    Order (kept stable so the Compose override output is unchanged):
      1. every SERVER_* filter var — the target one set to *filter_value*,
         all others blanked so base-compose values cannot conflict;
      2. DNS filtering (BLOCK_MALICIOUS, DNS_UNBLOCK_HOSTNAMES);
      3. when *wg_profile* is given: VPN_SERVICE_PROVIDER, VPN_TYPE, the profile
         credential vars, then every other known credential key blanked (so a
         previous provider's secret cannot leak into the new session).
    """
    env_var = FILTER_VARS.get(filter_type, 'SERVER_NAMES')

    compose_provider = ''
    vpn_type = 'wireguard'
    profile_vars: dict[str, str] = {}
    if wg_profile:
        compose_provider = wg_profile.get('compose_provider', '')
        if wg_profile.get('vars') is not None:
            profile_vars = dict(wg_profile.get('vars') or {})
        else:
            profile_vars = dict(wg_profile.get('extra_env') or {})
        compose_provider = compose_provider or profile_vars.get('VPN_SERVICE_PROVIDER', '')
        vpn_type = (
            wg_profile.get('vpn_type')
            or profile_vars.get('VPN_TYPE')
            or 'wireguard'
        )

        # These values are generated explicitly below. Profiles imported from
        # older code paths can still contain them, which would otherwise emit
        # duplicate keys.
        managed_vars = {
            'VPN_SERVICE_PROVIDER',
            'VPN_TYPE',
            *FILTER_VARS.values(),
            'SERVER_TYPES',
            'VPN_PORT_FORWARDING',
            'VPN_PORT_FORWARDING_PROVIDER',
            'PORT_FORWARD_ONLY',
            'STREAM_ONLY',
            'SECURE_CORE_ONLY',
            'TOR_ONLY',
            'FREE_ONLY',
        }
        profile_vars = {
            key: value for key, value in profile_vars.items()
            if key not in managed_vars
        }

    uses_server_filter = compose_provider != 'custom'

    pairs: list[tuple[str, str]] = []

    # Set the target filter var, blank-out all others.
    for label, var in FILTER_VARS.items():
        raw = filter_value if uses_server_filter and var == env_var else ''
        pairs.append((var, raw))

    # DNS filtering is managed by Companion as well, so the user's choice
    # survives every regenerated override and provider/server switch.
    try:
        dns_block_malicious = get_setting('dns_block_malicious', '1')
        dns_unblock_hostnames = get_setting('dns_unblock_hostnames', '')
    except Exception:
        # Keep standalone uses and early-startup recovery aligned with
        # Gluetun's own secure default if the settings DB is unavailable.
        dns_block_malicious = '1'
        dns_unblock_hostnames = ''
    pairs.append(('BLOCK_MALICIOUS', 'on' if dns_block_malicious == '1' else 'off'))
    pairs.append(('DNS_UNBLOCK_HOSTNAMES', dns_unblock_hostnames))

    # VPN profile vars (provider + type + credentials).
    if wg_profile:
        if compose_provider:
            pairs.append(('VPN_SERVICE_PROVIDER', compose_provider))
        pairs.append(('VPN_TYPE', vpn_type))
        for k, v in profile_vars.items():
            pairs.append((k, v))
        # Blank every known credential var the profile does not set, so values
        # inherited from the base compose file (another provider/type) cannot
        # leak into the new session (e.g. AirVPN preshared key on Mullvad).
        from .wg_providers import all_credential_keys
        for k in sorted(all_credential_keys() - set(profile_vars)):
            pairs.append((k, ''))

        # ProtonVPN server feature filters.  These combine with broad filters
        # such as SERVER_COUNTRIES, so users can target "any P2P server in
        # any country", "streaming in Switzerland", and similar combinations.
        proton_type_env = {
            'p2p':         'PORT_FORWARD_ONLY',
            'stream':      'STREAM_ONLY',
            'secure_core': 'SECURE_CORE_ONLY',
            'tor':         'TOR_ONLY',
            'free':        'FREE_ONLY',
        }
        selected_types = set()
        raw_types = wg_profile.get('server_types') or []
        if isinstance(raw_types, str):
            raw_types = raw_types.replace(';', ',').split(',')
        for item in raw_types:
            key = str(item or '').strip().lower().replace('-', '_').replace(' ', '_')
            if key == 'streaming':
                key = 'stream'
            if key == 'port_forward':
                key = 'p2p'
            if key in proton_type_env:
                selected_types.add(key)
        if wg_profile.get('port_forwarding') and wg_profile.get('port_forward_only', True):
            selected_types.add('p2p')
        if compose_provider == 'protonvpn':
            for server_type, env_key in proton_type_env.items():
                pairs.append((env_key, 'on' if server_type in selected_types else 'off'))
        else:
            # These selectors are ProtonVPN-specific in Gluetun.  Unraid
            # persists env vars in templates, so explicitly blank stale Proton
            # filters when switching to AirVPN, Mullvad, custom WireGuard, etc.
            for env_key in proton_type_env.values():
                pairs.append((env_key, ''))
        pairs.append(('SERVER_TYPES', ''))

        # Port forwarding (NAT-PMP).  Only Gluetun-native-PF providers
        # (ProtonVPN, PIA, …) honour VPN_PORT_FORWARDING; for any other provider
        # (e.g. AirVPN, which forwards ports through its own panel) we force it
        # OFF so a stray base-compose value cannot make Gluetun reject the
        # session.
        from .wg_providers import supports_native_port_forwarding
        if supports_native_port_forwarding(compose_provider):
            if wg_profile.get('port_forwarding'):
                pairs.append(('VPN_PORT_FORWARDING', 'on'))
                pairs.append(('VPN_PORT_FORWARDING_PROVIDER', compose_provider))
            # capable provider with port forwarding off → leave the base value
            # untouched (do not disable a working manual setup).
        else:
            pairs.append(('VPN_PORT_FORWARDING', 'off'))
            pairs.append(('VPN_PORT_FORWARDING_PROVIDER', ''))

    return pairs


def _profile_secret_keys(wg_profile: 'dict | None') -> set[str]:
    """Return the credential env keys that must be masked for *wg_profile*."""
    if not wg_profile:
        return set()
    from .wg_providers import get_secret_field_keys
    provider = (
        wg_profile.get('compose_provider')
        or (wg_profile.get('vars') or {}).get('VPN_SERVICE_PROVIDER', '')
        or (wg_profile.get('extra_env') or {}).get('VPN_SERVICE_PROVIDER', '')
    )
    return get_secret_field_keys(provider, wg_profile.get('vpn_type', '') or '')


def _unraid_apply_env_and_recreate(
    container_name: str,
    pairs: list[tuple[str, str]],
    secret_keys: set[str],
) -> None:
    """Unraid control backend: persist managed env into the container's Unraid
    template (so it survives Unraid auto-updates), then recreate the live
    container from its inspect via the Docker SDK.
    """
    from . import unraid
    template = unraid.find_template(container_name)
    if template:
        try:
            unraid.write_template_env(template, pairs, secret_keys)
        except Exception as exc:
            logger.warning(
                'Unraid template write-back failed for %s: %s — recreating live anyway',
                container_name, exc,
            )
    else:
        logger.warning(
            'Unraid template for %s not found — recreating live only '
            '(changes will not survive an Unraid container update)', container_name,
        )
    unraid.sdk_recreate(container_name, env_overrides=dict(pairs))


def switch_server(
    filter_value: str,
    filter_type: str,
    container_name: str,
    compose_dir: str,
    compose_project: str = '',
    wg_profile: 'dict | None' = None,
) -> tuple[bool, str | None]:
    """
    Write the override file matching the stack's Compose manifest, set the
    correct Gluetun filter variable to `filter_value`, and clear all other
    filter variables so they don't conflict with the main compose file.

    If *wg_profile* is provided, it must be a dict with:
        compose_provider : str   — value of VPN_SERVICE_PROVIDER (e.g. "airvpn")
        vpn_type         : str   — 'wireguard' (default) or 'openvpn'
        vars             : dict  — credential env vars, secrets already decrypted
                                   e.g. {"WIREGUARD_PRIVATE_KEY": "...", ...}
                                   or   {"OPENVPN_USER": "...", ...}

    When *wg_profile* is provided, VPN_SERVICE_PROVIDER, VPN_TYPE and all
    profile vars are also written to the override so that Gluetun switches
    both the server filter AND the credentials in a single restart.  Every
    known credential var NOT set by the profile is blanked out so that values
    from the base compose file (e.g. another provider's preshared key) cannot
    leak into the new session.
    For VPN_SERVICE_PROVIDER=custom, Gluetun has no SERVER_* selector; all
    SERVER_* vars are cleared and the server name is only used as a stats label.

    Returns (success, error_message).
    """
    if wg_profile and (wg_profile.get('vpn_type') or 'wireguard') == 'wireguard':
        profile_vars = wg_profile.get('vars') or {}
        if not str(profile_vars.get('WIREGUARD_PRIVATE_KEY') or '').strip():
            return False, get_t().get(
                'switch_missing_wireguard_private_key',
                'Bascule refusée : la clé privée WireGuard principale du profil est manquante. '
                'La clé privée Sidecar ne la remplace pas.',
            )

    wg_state = wireguard_config_file_state(container_name)
    if wg_state == WG_CONFIG_UNKNOWN:
        logger.warning(
            'Cannot verify whether %s has %s (Docker exec refused or Docker '
            'unreachable); proceeding with the switch.',
            container_name, _WIREGUARD_CONFIG_PATH,
        )
    if wg_state == WG_CONFIG_PRESENT:
        logger.warning(
            'Refusing Companion-managed switch for %s: %s exists',
            container_name, _WIREGUARD_CONFIG_PATH,
        )
        return False, _WIREGUARD_CONFIG_SWITCH_ERROR

    # Unraid (Docker Manager) hosts have no Compose project: persist the managed
    # env into the container's template and recreate it via the Docker SDK.
    if _management_mode(container_name) == CONTROL_BACKEND_UNRAID:
        pairs = _managed_env_pairs(filter_value, filter_type, wg_profile)
        mark_companion_restart()
        try:
            _unraid_apply_env_and_recreate(
                container_name, pairs, _profile_secret_keys(wg_profile)
            )
            return True, None
        except Exception as exc:
            logger.error('Unraid server switch failed for %s: %s', container_name, exc)
            return False, str(exc)

    # Resolve project and service name BEFORE writing the override so that the
    # YAML key matches the actual Compose service name (which may differ from
    # the container_name when an explicit container_name: is set in the compose).
    project = compose_project or _detect_compose_project(container_name)
    service = _detect_compose_service(container_name)

    def _safe(raw: str) -> str:
        """Sanitise a value against YAML injection."""
        return raw.replace('\\', '\\\\').replace('"', '\\"').replace('\n', '').replace('\r', '')

    # Managed env vars (server filters + DNS + VPN profile) come from the single
    # shared builder so every control backend writes exactly the same values.
    env_lines = ''.join(
        f'      {key}: "{_safe(value)}"\n'
        for key, value in _managed_env_pairs(filter_value, filter_type, wg_profile)
    )

    # Use the Compose service name (not the container name) as the YAML key so
    # that the override is applied to the correct service even when service name
    # and container_name differ.
    override = (
        f'services:\n'
        f'  {service}:\n'
        f'    environment:\n'
        f'{env_lines}'
    )
    override_path = _compose_override_path(compose_dir)
    try:
        with open(override_path, 'w') as fh:
            fh.write(override)
    except OSError as exc:
        return False, f'Cannot write override file: {exc}'

    # Pass only the gluetun service name so that Compose recreates exclusively
    # that service.  This prevents the Companion (or any other service in the
    # same stack) from being inadvertently restarted.
    # Network-dependent containers (network_mode: service:gluetun) are handled
    # separately by restart_network_dependents() once the VPN is confirmed up.
    cmd = ['docker', 'compose']
    if project:
        cmd += ['-p', project]
    cmd += ['up', '-d', service]

    # Tell the Docker event listener this restart is Companion-initiated so it
    # does not trigger a spurious quick check on the resulting 'start' event.
    mark_companion_restart()

    try:
        result = subprocess.run(
            cmd,
            cwd=compose_dir,
            capture_output=True,
            text=True,
            timeout=90,
        )
        if result.returncode != 0:
            err = (result.stderr or result.stdout or 'unknown error').strip()
            logger.error('docker compose failed: %s', err)
            return False, err
        return True, None
    except subprocess.TimeoutExpired:
        return False, 'docker compose timed out after 90s'
    except FileNotFoundError:
        return False, 'docker binary not found in PATH'


def apply_dns_filtering(
    container_name: str,
    compose_dir: str,
    block_malicious: bool,
    unblock_hostnames: str = '',
    compose_project: str = '',
) -> tuple[bool, str | None]:
    """Persist DNS filtering values in Companion's override and recreate Gluetun."""
    if _management_mode(container_name) == CONTROL_BACKEND_UNRAID:
        pairs = [
            ('BLOCK_MALICIOUS', 'on' if block_malicious else 'off'),
            ('DNS_UNBLOCK_HOSTNAMES', unblock_hostnames),
        ]
        try:
            deps = list_network_dependents_for_recreate(container_name)
        except Exception:
            deps = []
        mark_companion_restart()
        try:
            _unraid_apply_env_and_recreate(container_name, pairs, set())
        except Exception as exc:
            logger.error('Unraid DNS update failed for %s: %s', container_name, exc)
            return False, str(exc)
        if deps:
            restart_network_dependents(
                container_name, compose_dir, compose_project, explicit_list=deps
            )
        return True, None

    service = _detect_compose_service(container_name)
    project = compose_project or _detect_compose_project(container_name)
    override_path = _compose_override_path(compose_dir)

    def _safe(raw: str) -> str:
        return raw.replace('\\', '\\\\').replace('"', '\\"').replace('\n', '').replace('\r', '')

    values = {
        'BLOCK_MALICIOUS': 'on' if block_malicious else 'off',
        'DNS_UNBLOCK_HOSTNAMES': unblock_hostnames,
    }

    try:
        network_dependents = list_network_dependents_for_recreate(container_name)
    except Exception as exc:
        logger.warning('Unable to list network dependents before DNS update: %s', exc)
        network_dependents = []

    try:
        if os.path.exists(override_path):
            with open(override_path, encoding='utf-8') as fh:
                lines = fh.readlines()
        else:
            lines = ['services:\n', f'  {service}:\n', '    environment:\n']

        environment_idx = next(
            (i for i, line in enumerate(lines) if line.rstrip() == '    environment:'),
            None,
        )
        if environment_idx is None:
            service_idx = next(
                (i for i, line in enumerate(lines) if line.rstrip() == f'  {service}:'),
                None,
            )
            if service_idx is None:
                if lines and not lines[-1].endswith('\n'):
                    lines[-1] += '\n'
                lines.extend([f'  {service}:\n', '    environment:\n'])
                environment_idx = len(lines) - 1
            else:
                lines.insert(service_idx + 1, '    environment:\n')
                environment_idx = service_idx + 1

        for key, value in values.items():
            replacement = f'      {key}: "{_safe(value)}"\n'
            existing_idx = next(
                (i for i, line in enumerate(lines) if line.lstrip().startswith(f'{key}:')),
                None,
            )
            if existing_idx is None:
                environment_idx += 1
                lines.insert(environment_idx, replacement)
            else:
                lines[existing_idx] = replacement

        tmp_path = override_path + '.tmp'
        with open(tmp_path, 'w', encoding='utf-8', newline='\n') as fh:
            fh.writelines(lines)
        os.replace(tmp_path, override_path)
    except OSError as exc:
        return False, f'Cannot write override file: {exc}'

    cmd = ['docker', 'compose']
    if project:
        cmd += ['-p', project]
    cmd += ['up', '-d', service]
    mark_companion_restart()
    try:
        result = subprocess.run(
            cmd, cwd=compose_dir, capture_output=True, text=True, timeout=90,
        )
        if result.returncode != 0:
            return False, (result.stderr or result.stdout or 'unknown error').strip()
        if network_dependents:
            restart_network_dependents(
                container_name,
                compose_dir,
                project,
                explicit_list=network_dependents,
            )
        return True, None
    except subprocess.TimeoutExpired:
        return False, 'docker compose timed out after 90s'
    except FileNotFoundError:
        return False, 'docker binary not found in PATH'
    except Exception as exc:
        return False, str(exc)


# ---------------------------------------------------------------------------
# Dependent-container restart
# ---------------------------------------------------------------------------

def _cleanup_failed_compose_replacements(
    client,
    container_name: str,
    service: str,
    project: str,
) -> list[str]:
    """Remove abandoned ``Created`` containers from a failed Compose replace.

    Compose temporarily renames the old container while ``--force-recreate``
    installs its replacement.  If that transaction loses track of the renamed
    container, it can fail with ``No such container: <id>_<name>`` and leave a
    different ``<id>_<name>`` replacement in ``Created``.  A later recreate is
    then blocked until that intermediate is removed.

    Only containers carrying Compose's explicit replacement label for this
    service and project are eligible.  Volumes are never removed.
    """
    removed: list[str] = []
    try:
        entries = client.api.containers(all=True)
    except Exception as exc:
        logger.warning('Cannot inspect failed Compose replacements: %s', exc)
        return removed

    for entry in entries or []:
        labels = (entry or {}).get('Labels') or {}
        if str((entry or {}).get('State', '')).lower() != 'created':
            continue
        if labels.get('com.docker.compose.replace') != container_name:
            continue
        if labels.get('com.docker.compose.service') != service:
            continue
        if project and labels.get('com.docker.compose.project') != project:
            continue
        cid = (entry or {}).get('Id', '')
        names = [str(n).lstrip('/') for n in ((entry or {}).get('Names') or [])]
        if not cid or container_name in names:
            continue
        label = names[0] if names else cid[:12]
        try:
            client.api.remove_container(cid, v=False, force=True)
            # Docker may acknowledge the removal before the container name is
            # released.  Retrying Compose immediately then fails with
            # "removal ... is already in progress" and strands the service.
            deadline = time.monotonic() + 10
            while True:
                try:
                    client.api.inspect_container(cid)
                except docker.errors.NotFound:
                    break
                except docker.errors.APIError as exc:
                    if getattr(exc, 'status_code', None) == 404:
                        break
                    raise
                if time.monotonic() >= deadline:
                    raise RuntimeError(
                        f'timed out waiting for Docker to remove {label}'
                    )
                time.sleep(0.1)
            removed.append(label)
            logger.warning(
                'Removed abandoned Compose replacement %s for %s; retrying recreate',
                label, container_name,
            )
        except Exception as exc:
            logger.warning(
                'Cannot remove abandoned Compose replacement %s for %s: %s',
                label, container_name, exc,
            )
    return removed


def _compose_recreate(
    container_name: str,
    compose_dir: str = '',
    compose_project: str = '',
) -> None:
    """
    Recreate a container via ``docker compose up -d --force-recreate <service>``
    so that it re-attaches to the correct (possibly new) network namespace.

    When a container uses ``network_mode: service:X`` and X has just been
    recreated (new container ID), a plain ``docker restart`` fails with
    "joining network namespace … No such container".  Running
    ``docker compose up -d --force-recreate <service>`` lets Compose resolve
    the *current* container ID for X and recreate the dependent properly.

    Candidate strategy (tried in order, first success wins):
      1. Container's own ``com.docker.compose.project.working_dir`` label —
         correct for containers in a *different* Compose stack than Gluetun.
         Works when that stack's directory is mounted inside the Companion
         container, or when running Companion bare-metal.
      2. ``COMPOSE_STACKS_DIR/<project>`` — optional shared stack root for
         dependants managed by another Compose project (for example Dockge).
      3. Caller-supplied ``compose_dir`` — Gluetun's own compose directory,
         which is always mounted inside the Companion container.  Correct for
         containers in the *same* stack as Gluetun.
      4. Plain ``docker restart`` — last resort; may fail if the parent
         container was recreated (stale namespace reference).
    """
    client = docker.from_env()
    c = client.containers.get(container_name)
    labels  = c.labels
    service = labels.get('com.docker.compose.service', '') or container_name

    own_work_dir = labels.get('com.docker.compose.project.working_dir', '')
    own_project  = labels.get('com.docker.compose.project', '')
    stacks_dir = os.environ.get('COMPOSE_STACKS_DIR', '').strip()

    # Build (work_dir, project) candidates in priority order.
    candidates: list[tuple[str, str]] = []
    if own_work_dir:
        candidates.append((own_work_dir, own_project or compose_project))
    if stacks_dir and own_project:
        project_dir = os.path.join(stacks_dir, own_project)
        if project_dir not in {path for path, _ in candidates}:
            candidates.append((project_dir, own_project))
    if compose_dir and compose_dir != own_work_dir:
        candidates.append((compose_dir, compose_project or own_project))

    last_err = ''
    for work_dir, project in candidates:
        # The candidate's compose dir may not be mounted inside the Companion
        # container (cross-stack dependent) — skip to the next candidate
        # instead of letting subprocess raise and abort the whole loop.
        if work_dir and not os.path.isdir(work_dir):
            last_err = f'compose dir not accessible from Companion: {work_dir}'
            logger.warning(
                'Compose recreate attempt skipped for %s: %s — trying next candidate',
                container_name, last_err,
            )
            continue
        cmd = ['docker', 'compose']
        if project:
            cmd += ['-p', project]
        cmd += ['up', '-d', '--force-recreate', service]
        logger.info(
            'Recreating %s via compose: %s (cwd=%s)',
            container_name, ' '.join(cmd), work_dir,
        )
        try:
            result = subprocess.run(
                cmd,
                cwd=work_dir,
                capture_output=True,
                text=True,
                timeout=90,
            )
        except subprocess.TimeoutExpired:
            last_err = 'docker compose timed out after 90s'
            logger.warning(
                'Compose recreate attempt failed for %s (cwd=%s): %s — trying next candidate',
                container_name, work_dir, last_err,
            )
            continue
        except OSError as exc:   # missing docker binary, bad cwd race, etc.
            last_err = str(exc)
            logger.warning(
                'Compose recreate attempt failed for %s (cwd=%s): %s — trying next candidate',
                container_name, work_dir, last_err,
            )
            continue
        if result.returncode == 0:
            return   # success
        last_err = (result.stderr or result.stdout or 'unknown error').strip()
        # Compose can abandon an intermediate replacement in ``Created`` while
        # reporting a different, already-gone temporary name.  Clean up only a
        # positively labelled replacement for this service, then retry once.
        recoverable_compose_race = (
            'No such container:' in last_err
            or 'Conflict. The container name' in last_err
            or 'Error when allocating new name: Conflict' in last_err
        )
        if (recoverable_compose_race and
                _cleanup_failed_compose_replacements(
                    client, container_name, service, project,
                )):
            retry = subprocess.run(
                cmd,
                cwd=work_dir,
                capture_output=True,
                text=True,
                timeout=90,
            )
            if retry.returncode == 0:
                return
            last_err = (retry.stderr or retry.stdout or 'unknown error').strip()
        logger.warning(
            'Compose recreate attempt failed for %s (cwd=%s): %s — trying next candidate',
            container_name, work_dir, last_err,
        )

    if candidates:
        # All compose attempts failed
        raise RuntimeError(f'docker compose up failed for {container_name}: {last_err}')

    # No compose info at all — plain restart (may fail for network-dependent
    # containers after their parent was recreated)
    logger.warning(
        'No compose dir for %s — falling back to plain restart '
        '(may fail if using network_mode: service:X)',
        container_name,
    )
    c.restart(timeout=15)


def _restart_network_dependents_unlocked(
    container_name: str,
    compose_dir: str = '',
    compose_project: str = '',
    exclude: set[str] | None = None,
    pull_set: set[str] | None = None,
    explicit_list: list[str] | None = None,
) -> tuple[list[str], list[str]]:
    """
    Find and recreate every container whose NetworkMode references
    ``container_name`` (i.e. ``network_mode: service:<container_name>`` in
    Compose).  Called after the VPN is confirmed up so the dependents
    re-attach to the live network namespace.

    Docker stores the NetworkMode as ``container:<id>`` (old container ID) or
    ``container:<name>`` depending on the Compose version.  We match both by
    inspecting every running (or errored) container.

    ``compose_dir`` / ``compose_project`` should be the same values used for
    the gluetun service — they are already mounted/known inside the companion
    container and let us call ``docker compose up -d --force-recreate``.

    ``exclude`` — container names to skip (e.g. those paused before the
    benchmark; they will be restarted separately at benchmark end).

    ``explicit_list`` — when provided, use this pre-captured list instead of
    auto-detecting.  Pass the result of ``list_network_dependents()`` called
    *before* switching Gluetun so that containers whose NetworkMode references
    the old Gluetun container ID (stored at creation time) are not missed.

    Returns (restarted_names, updated_image_names).
    """
    restarted: list[str] = []
    updated_imgs: list[str] = []
    exclude_set = set(exclude) if exclude else set()

    # With Gluetun down, both the recreate and sdk_recreate's rollback fail on
    # ``container:<gluetun>`` — deleting the dependent instead of detaching it.
    try:
        gluetun_state = docker.from_env().containers.get(container_name)
        gluetun_state.reload()
        if not (gluetun_state.attrs.get('State') or {}).get('Running'):
            logger.error(
                'Refusing to recreate network dependents: %s is %s, not running — '
                'the recreate would delete them instead of reattaching them',
                container_name, gluetun_state.status,
            )
            return restarted, updated_imgs
    except Exception as exc:
        logger.error(
            'Refusing to recreate network dependents: cannot confirm %s is running (%s)',
            container_name, exc,
        )
        return restarted, updated_imgs

    # Build the list of container names to restart
    if explicit_list is not None:
        # Use the pre-captured list (avoids missing containers with stale Gluetun IDs)
        names_to_restart = [n for n in explicit_list if n not in exclude_set]
        for n in explicit_list:
            if n in exclude_set:
                logger.info(
                    'Skipping network-dependent %s (paused — will restart at benchmark end)', n
                )
    else:
        # Auto-detect: match by current container name or ID.
        # NOTE: this misses containers whose NetworkMode was stored with an older
        # Gluetun container ID (before the switch).  Prefer passing explicit_list.
        names_to_restart = []
        try:
            client = docker.from_env()
            try:
                gluetun    = client.containers.get(container_name)
                gluetun_id = gluetun.id
            except Exception:
                gluetun_id = ''
            name_target = f'container:{container_name}'
            id_target   = f'container:{gluetun_id}' if gluetun_id else None
            for c in _list_containers_safe(client):
                mode = c.attrs['HostConfig'].get('NetworkMode', '')
                if mode == name_target or (id_target and mode == id_target):
                    if c.name in exclude_set:
                        logger.info(
                            'Skipping network-dependent %s (paused — will restart at benchmark end)',
                            c.name,
                        )
                        continue
                    names_to_restart.append(c.name)
        except Exception as exc:
            logger.warning('restart_network_dependents (detect): %s', exc)

    try:
        current_gluetun_id = docker.from_env().containers.get(container_name).id or ''
    except Exception:
        current_gluetun_id = ''

    def _do_recreate(name: str) -> None:
        """Recreate *name* using whichever control backend owns it."""
        if _management_mode(name) == CONTROL_BACKEND_UNRAID:
            from . import unraid
            unraid.sdk_recreate(name, network_mode=f'container:{container_name}')
        else:
            _compose_recreate(name, compose_dir, compose_project)

    # Restart each container and verify that Docker resolved the current
    # Gluetun namespace, rather than accepting a successful Compose exit code
    # while the dependent still references the previous container ID.
    for name in names_to_restart:
        # A second reconciliation may have captured the same stale list while
        # waiting for the lock. If the first pass already attached this service
        # to the current Gluetun, do not force-recreate it again.
        current_state = _dependent_state(name)
        if current_state and current_state.get('running'):
            mode = current_state.get('mode', '')
            current_refs = {f'container:{container_name}'}
            if current_gluetun_id:
                current_refs.update({
                    f'container:{current_gluetun_id}',
                    f'container:{current_gluetun_id[:12]}',
                })
            if mode in current_refs:
                logger.info(
                    'Network-dependent %s already attached to current Gluetun — skipping duplicate recreate',
                    name,
                )
                restarted.append(name)
                continue

        logger.info('Recreating network-dependent container: %s', name)
        try:
            if pull_set and name in pull_set:
                ok, updated, img = pull_image(name)
                logger.info('  pull %s: %s%s', img, 'updated' if updated else 'up to date', '' if ok else ' (failed)')
                if updated:
                    updated_imgs.append(img)
            before = _dependent_state(name)
            _do_recreate(name)
            attached = False
            for attempt in range(2):
                attached, why = _verify_attached(
                    name, container_name, current_gluetun_id, before
                )
                if attached:
                    break
                if attempt == 0:
                    logger.warning(
                        '%s is still not attached to current Gluetun (%s); retrying recreate',
                        name, why,
                    )
                    _do_recreate(name)
                    time.sleep(1)
            if attached:
                restarted.append(name)
            else:
                logger.error(
                    'Network-dependent %s could not be attached to current Gluetun %s: %s',
                    name, current_gluetun_id[:12] or '?', why,
                )
        except Exception as exc:
            logger.warning('Failed to recreate %s: %s', name, exc)

    return restarted, updated_imgs


def restart_network_dependents(
    container_name: str,
    compose_dir: str = '',
    compose_project: str = '',
    exclude: set[str] | None = None,
    pull_set: set[str] | None = None,
    explicit_list: list[str] | None = None,
) -> tuple[list[str], list[str]]:
    """Serialize dependent reconciliation across switch/event/failover paths.

    Multiple background paths can notice the same Gluetun recreation.  Running
    ``docker compose --force-recreate`` for the same dependent concurrently
    causes Compose temporary-name conflicts and can strand the service.
    """
    with _dependent_recreate_lock:
        return _restart_network_dependents_unlocked(
            container_name, compose_dir, compose_project,
            exclude=exclude, pull_set=pull_set, explicit_list=explicit_list,
        )


def _dependent_state(name: str) -> 'dict | None':
    """Return ``{'id', 'started', 'running', 'mode'}`` for *name*, or None."""
    try:
        c = docker.from_env().containers.get(name)
        c.reload()
        state = c.attrs.get('State') or {}
        return {
            'id': c.id,
            'started': state.get('StartedAt', ''),
            'running': bool(state.get('Running')),
            'mode': (c.attrs.get('HostConfig') or {}).get('NetworkMode', ''),
        }
    except Exception as exc:
        logger.debug('_dependent_state(%s): %s', name, exc)
        return None


def _verify_attached(
    name: str,
    container_name: str,
    current_gluetun_id: str,
    before: 'dict | None',
) -> tuple[bool, str]:
    """Return ``(attached, reason)`` for a dependent after a recreate attempt.

    All three checks are needed: running (a recreate can succeed and the
    container exit straight away), StartedAt changed (proof it was restarted at
    all), and a NetworkMode resolving to the *current* Gluetun rather than a
    dead ID.
    """
    after = _dependent_state(name)
    if after is None:
        return False, 'cannot inspect container'
    if not after['running']:
        return False, 'container is not running'
    if before and before['started'] and after['started'] == before['started']:
        return False, 'container was never restarted (StartedAt unchanged)'
    mode = after['mode']
    if not mode.startswith('container:'):
        return False, f'NetworkMode is {mode!r}, not a shared namespace'
    ref = mode[len('container:'):]
    if ref == container_name:
        return True, ''
    if current_gluetun_id and ref in (current_gluetun_id, current_gluetun_id[:12]):
        return True, ''
    return False, f'NetworkMode references {ref[:12]!r}, not the current Gluetun'


def pull_gluetun_before_switch(container_name: str) -> list[str]:
    """Honor the global Gluetun image-update option for production switches."""
    if get_setting('pull_gluetun', '0') != '1':
        return []
    ok, updated, image = pull_image(container_name)
    logger.info(
        'Pre-switch Gluetun pull: %s — %s', image,
        'updated' if updated else 'up to date' if ok else 'failed',
    )
    return [image] if updated else []


def restart_configured_post_switch_containers(
    compose_dir: str = '',
    compose_project: str = '',
    already_restarted: set[str] | None = None,
    exclude: set[str] | None = None,
) -> tuple[list[str], list[str]]:
    """Apply the configured post-switch list consistently on every switch."""
    try:
        names = json.loads(get_setting('post_switch_containers', '[]') or '[]')
        pull_set = set(json.loads(get_setting('pull_post_switch_containers', '[]') or '[]'))
    except (TypeError, ValueError, json.JSONDecodeError):
        logger.warning('Invalid post-switch container settings; skipping configured restarts')
        return [], []
    skipped = set(already_restarted or set()) | set(exclude or set())
    return restart_containers_in_order(
        names, compose_dir, compose_project, exclude=skipped, pull_set=pull_set,
    )


def stop_containers(container_names: list[str]) -> list[str]:
    """
    Gracefully stop the named containers (without removing them) so that
    benchmark speed tests are not distorted by concurrent download traffic.

    Already-stopped containers are skipped without error.
    Returns the list of containers that were in a running state and got stopped
    (plus those already stopped — all are counted as "handled" so the caller
    knows they should be restarted afterwards).
    """
    handled: list[str] = []
    names = [n.strip() for n in container_names if n and n.strip()]
    if not names:
        return handled
    try:
        client = docker.from_env()
        for name in names:
            try:
                c = client.containers.get(name)
                if c.status == 'running':
                    logger.info('Pausing container before benchmark: %s', name)
                    c.stop(timeout=30)
                else:
                    logger.info(
                        'Container %s already stopped (status: %s) — skipping',
                        name, c.status,
                    )
                handled.append(name)
            except Exception as exc:
                logger.warning('Failed to stop container %s: %s', name, exc)
    except Exception as exc:
        logger.warning('stop_containers: %s', exc)
    return handled


def start_stopped_containers(
    container_names: list[str],
    compose_dir: str = '',
    compose_project: str = '',
    pull_set: set[str] | None = None,
    gluetun_name: str = '',
) -> list[str]:
    """
    Start containers that were previously stopped (but not removed) via
    ``stop_containers()``.

    Strategy (handles both network-independent and network-dependent containers):
    1. Detect containers that use ``network_mode: service:<parent>`` (stored as
       ``NetworkMode: container:<id-or-name>``).  After the parent (Gluetun) has
       been **recreated**, a plain ``docker start`` either errors with "no such
       container" or silently starts then immediately exits because the stored
       container ID is stale.  These containers go **directly** to
       ``docker compose up -d --force-recreate`` so Compose resolves the current
       parent ID.
    2. All other containers: try a plain ``docker start`` first.  If that fails,
       fall back to ``docker compose up -d --force-recreate``.

    Returns the list of container names that were successfully started.
    """
    started: list[str] = []
    names = [n.strip() for n in container_names if n and n.strip()]
    if not names:
        return started
    try:
        client = docker.from_env()
        for name in names:
            try:
                c = client.containers.get(name)
                logger.info('Starting paused container: %s (status: %s)', name, c.status)
                if c.status != 'running':
                    if pull_set and name in pull_set:
                        ok, updated, img = pull_image(name)
                        logger.info('  pull %s: %s%s', img, 'updated' if updated else 'up to date', '' if ok else ' (failed)')
                    # Containers that share a network namespace via
                    # "network_mode: service:<parent>" are stored with
                    # NetworkMode = "container:<id-or-name>".  After the parent
                    # (Gluetun) has been *recreated* the old container ID is gone,
                    # so a plain "docker start" either fails with "no such
                    # container" or, worse, silently starts then immediately exits.
                    # Skip straight to compose recreate for these containers.
                    network_mode = c.attrs.get('HostConfig', {}).get('NetworkMode', '')
                    is_net_dependent = (
                        network_mode.startswith('container:')
                        or network_mode.startswith('service:')
                    )
                    container_project = c.labels.get('com.docker.compose.project', '')
                    if is_net_dependent:
                        logger.info(
                            '%s uses NetworkMode %r — using compose recreate directly '
                            '(skipping docker start after parent recreation)',
                            name, network_mode,
                        )
                        # Use the Companion's mounted compose_dir when available.
                        # If compose_project is unset, derive the project name from
                        # the container's own label (avoids using host-side paths
                        # from com.docker.compose.project.working_dir that are
                        # inaccessible from inside the Companion container).
                        if gluetun_name and _management_mode(name) == CONTROL_BACKEND_UNRAID:
                            from . import unraid
                            logger.info(
                                '%s is Unraid-managed — recreating to rejoin %s namespace',
                                name, gluetun_name,
                            )
                            unraid.sdk_recreate(name, network_mode=f'container:{gluetun_name}')
                        elif compose_dir and (not compose_project or container_project == compose_project):
                            effective_project = compose_project or container_project
                            logger.info(
                                '%s — compose recreate with dir=%r project=%r',
                                name, compose_dir, effective_project,
                            )
                            _compose_recreate(name, compose_dir, effective_project)
                        else:
                            logger.info(
                                '%s is in project %r (not %r) — using container labels for recreate',
                                name, container_project, compose_project,
                            )
                            _compose_recreate(name, '', '')
                    else:
                        try:
                            c.start()
                        except Exception as start_exc:
                            # Plain start failed — try compose recreate as fallback.
                            logger.warning(
                                'docker start failed for %s (%s) — trying compose recreate',
                                name, start_exc,
                            )
                            # Only use the caller's compose context (Gluetun's stack)
                            # if the container belongs to the same compose project.
                            if compose_project and container_project == compose_project:
                                _compose_recreate(name, compose_dir, compose_project)
                            else:
                                logger.info(
                                    '%s is in project %r (not %r) — using container labels for recreate',
                                    name, container_project, compose_project,
                                )
                                _compose_recreate(name, '', '')
                started.append(name)
                logger.info('Started paused container: %s OK', name)
            except Exception as exc:
                logger.warning('Failed to start paused container %s: %s', name, exc)
    except Exception as exc:
        logger.warning('start_stopped_containers: %s', exc)
    return started


def pull_image(container_name: str) -> tuple[bool, bool, str]:
    """
    Pull the latest version of the image used by *container_name*.
    Returns (success, updated, image_name).
    *updated* is True when the local image digest changed after the pull.
    """
    try:
        client = docker.from_env()
        c = client.containers.get(container_name)
        image_name = c.attrs['Config']['Image']
        old_id     = c.attrs['Image']          # sha256 of current image
        new_image  = client.images.pull(image_name)
        new_id     = new_image.id
        updated    = old_id != new_id
        if updated:
            logger.info('Image updated for %s: %s', container_name, image_name)
        else:
            logger.info('Image already up to date for %s: %s', container_name, image_name)
        return True, updated, image_name
    except Exception as exc:
        logger.warning('pull_image %s: %s', container_name, exc)
        return False, False, str(exc)


def _list_containers_safe(client, all_containers: bool = True) -> list:
    """Enumerate containers, skipping any the daemon refuses to inspect.

    docker-py's ``containers.list()`` tolerates only ``NotFound``, so one broken
    container (e.g. "RWLayer … is unexpectedly nil" after an unclean shutdown)
    makes every enumeration raise and every caller fall back to an empty list —
    silently disabling dependent detection host-wide.  Such a container cannot
    be repaired anyway, so it is named in the log and skipped.
    """
    result: list = []
    try:
        raw = client.api.containers(all=all_containers)
    except Exception as exc:
        logger.warning('Cannot list containers: %s', exc)
        return result
    for entry in raw or []:
        cid = (entry or {}).get('Id', '')
        if not cid:
            continue
        try:
            result.append(client.containers.get(cid))
        except Exception as exc:
            label = ', '.join(
                str(n).lstrip('/') for n in ((entry or {}).get('Names') or [])
            ) or cid[:12]
            logger.warning(
                'Skipping container %s (%s) — the daemon cannot inspect it: %s',
                label, cid[:12], exc,
            )
    return result


def record_gluetun_id(container_id: str) -> None:
    """Remember a Gluetun container ID in the persistent history.

    The history is what lets ``list_orphaned_network_dependents`` distinguish
    "dependent of a *former Gluetun*" from "dependent of some unrelated dead
    container" (e.g. a second VPN stack the user runs) — Companion must never
    adopt and recreate containers outside its own scope.

    Capped at the 500 most recent IDs.  No-op if the ID is already recorded.
    The cap must stay well above one benchmark's recreate count (one per tested
    server) or orphans lose their reference before adoption; see
    ``record_dependent_names`` for the name-based safety net.
    """
    if not container_id:
        return
    try:
        from .database import get_setting, set_setting
        history = json.loads(get_setting('gluetun_id_history', '[]') or '[]')
        if not isinstance(history, list):
            history = []
        if container_id in history:
            return
        history.append(container_id)
        set_setting('gluetun_id_history', json.dumps(history[-500:]))
    except Exception as exc:
        logger.debug('record_gluetun_id: %s', exc)


def record_dependent_names(names: 'list[str] | set[str]') -> None:
    """Remember the names of containers seen sharing Gluetun's namespace.

    The Gluetun ID history is lossy (a long benchmark rolls old IDs out), which
    strands any dependent broken before the rollover.  Names do not churn, so
    they give ``list_orphaned_network_dependents`` a stable second key: a
    dead-ref orphan with a remembered name is ours whatever ID it points at,
    while one never seen attached (another VPN stack) is still left alone.
    """
    names = [str(n) for n in (names or []) if n]
    if not names:
        return
    try:
        from .database import get_setting, set_setting
        known = json.loads(get_setting('gluetun_dependent_names', '[]') or '[]')
        if not isinstance(known, list):
            known = []
        merged = sorted(set(known) | set(names))
        if merged != sorted(set(known)):
            set_setting('gluetun_dependent_names', json.dumps(merged))
    except Exception as exc:
        logger.debug('record_dependent_names: %s', exc)


def _known_dependent_names() -> set[str]:
    """Return the names of containers ever observed attached to Gluetun."""
    try:
        from .database import get_setting
        known = json.loads(get_setting('gluetun_dependent_names', '[]') or '[]')
        return {str(n) for n in known if n} if isinstance(known, list) else set()
    except Exception:
        return set()


def _known_gluetun_ids() -> set[str]:
    """Return the recorded Gluetun IDs, both full and short (12-char) forms."""
    try:
        from .database import get_setting
        history = json.loads(get_setting('gluetun_id_history', '[]') or '[]')
        if not isinstance(history, list):
            return set()
        ids = {str(i) for i in history if i}
        return ids | {i[:12] for i in ids}
    except Exception:
        return set()


def list_network_dependents(container_name: str) -> list[str]:
    """
    Return the sorted names of running containers that use
    ``network_mode: service:<container_name>`` (i.e. share Gluetun's namespace).
    Read-only — does not restart anything.
    """
    result: list[str] = []
    try:
        client = docker.from_env()
        try:
            gluetun    = client.containers.get(container_name)
            gluetun_id = gluetun.id
            record_gluetun_id(gluetun_id)   # keep the ID history fresh
        except Exception:
            gluetun_id = ''
        name_target = f'container:{container_name}'
        id_target   = f'container:{gluetun_id}' if gluetun_id else None
        for c in _list_containers_safe(client):
            if not (c.attrs.get('State') or {}).get('Running'):
                continue
            mode = c.attrs['HostConfig'].get('NetworkMode', '')
            if mode == name_target or (id_target and mode == id_target):
                result.append(c.name)
        # Remember the names so they stay repairable after the ID they
        # reference ages out of the Gluetun ID history.
        record_dependent_names(result)
    except Exception as exc:
        logger.warning('list_network_dependents: %s', exc)
    return sorted(result)


def list_network_dependents_for_recreate(container_name: str) -> list[str]:
    """
    Extended version of ``list_network_dependents`` for use as a pre-switch
    capture.  Returns the union of:

    * Running containers that currently reference ``container_name`` by name or ID
      (the normal case — Gluetun hasn't been recreated yet).
    * Running containers whose NetworkMode references a **dead** container ID
      (orphaned from a previous Gluetun recreate that didn't fix dependents).

    The second set handles the scenario where a previous switch failed to
    recreate the dependents (VPN timeout, compose error, etc.) — leaving them
    with a stale container reference (``SandboxKey`` empty).  Without this,
    ``list_network_dependents`` returns ``[]`` for already-broken dependents
    and the next switch silently skips them again.
    """
    current  = set(list_network_dependents(container_name))
    orphaned = set(list_orphaned_network_dependents())
    combined = sorted(current | orphaned)
    if orphaned - current:
        logger.info(
            'list_network_dependents_for_recreate: also including %d already-orphaned '
            'container(s) in pre-switch list: %s',
            len(orphaned - current),
            ', '.join(sorted(orphaned - current)),
        )
    return combined


def list_orphaned_network_dependents() -> list[str]:
    """
    Find containers whose network namespace is broken because they reference a
    stale container ID in their NetworkMode (``container:<dead-id>``).

    Called after an **external** Gluetun restart: the old container is gone, so
    ``list_network_dependents`` (which matches by current name/ID) would return
    nothing.  This function instead identifies any container whose NetworkMode
    references a container ID that no longer exists — meaning the network
    namespace it was sharing has been destroyed.

    A container is adopted when its stale reference matches a **recorded former
    Gluetun ID**, or when its **name** was previously observed attached to
    Gluetun (see ``record_dependent_names``, which covers IDs the capped history
    has evicted).  A dead reference matching neither key — a second VPN stack,
    say — is not Companion's to fix, and no later scan ever widens that rule:
    the only blanket adoption is the original one-time legacy pass, which runs
    on a database that has never had an ID history at all.

    Returns the sorted list of container names that need to be recreated.
    """
    result: list[str] = []
    # Only orphans matched by a positive key are worth remembering; a legacy-pass
    # guess must not be promoted into permanent name memory (see below).
    confirmed: list[str] = []
    try:
        from .database import get_setting, set_setting

        client = docker.from_env()
        # Build the set of all currently-known container IDs and names
        all_containers  = _list_containers_safe(client)
        known_ids       = {c.id for c in all_containers}
        # Also include short IDs (first 12 chars) as Docker stores them
        known_short_ids = {c.id[:12] for c in all_containers}
        known_names     = {c.name for c in all_containers}

        gluetun_ids   = _known_gluetun_ids()
        known_deps    = _known_dependent_names()
        # The single one-time pass that adopts any dead-ref orphan: it exists
        # only for databases predating the ID history, where no orphan could
        # possibly match a key.  It is never re-armed — a database that has
        # already run it stays restricted to the two keys above, so widening
        # the memory (names, a larger ID cap) can never retroactively adopt
        # containers belonging to an unrelated VPN stack.
        legacy_pass = get_setting('orphan_legacy_adoption_done', '0') != '1'

        for c in all_containers:
            if not (c.attrs.get('State') or {}).get('Running'):
                continue
            mode = c.attrs['HostConfig'].get('NetworkMode', '')
            if not mode.startswith('container:'):
                continue
            ref = mode[len('container:'):]
            # Reference still resolves → not orphaned
            if ref in known_ids or ref in known_short_ids or ref in known_names:
                continue
            # Dead reference — adopt if it was one of *our* Gluetun IDs, or if
            # we have seen this container attached before (the capped ID history
            # may have rolled past its reference).
            if ref in gluetun_ids or ref[:12] in gluetun_ids:
                logger.debug(
                    'list_orphaned_network_dependents: %s has stale NetworkMode %r '
                    '(former Gluetun ID)', c.name, mode,
                )
                result.append(c.name)
                confirmed.append(c.name)
            elif c.name in known_deps:
                logger.info(
                    'list_orphaned_network_dependents: %s has stale NetworkMode %r — '
                    'ID not in history, but this container was previously attached '
                    'to Gluetun; adopting', c.name, mode,
                )
                result.append(c.name)
                confirmed.append(c.name)
            elif legacy_pass:
                logger.info(
                    'list_orphaned_network_dependents: %s has stale NetworkMode %r — '
                    'adopting once (legacy pass, no ID history yet)', c.name, mode,
                )
                result.append(c.name)
            else:
                logger.debug(
                    'list_orphaned_network_dependents: %s references dead container %r '
                    'which was never a Gluetun managed by Companion — skipping',
                    c.name, ref,
                )

        if legacy_pass:
            set_setting('orphan_legacy_adoption_done', '1')
        # Remember only the orphans a key actually identified, so a future ID
        # rollover cannot strand them again.  Legacy-pass adoptions are
        # deliberately excluded: recording a guess would turn the one-time pass
        # into a permanent claim over containers that may not be ours at all.
        # A genuine dependent adopted that way is recorded anyway once the
        # recreate reattaches it and the next scan sees it attached.
        record_dependent_names(confirmed)
    except Exception as exc:
        logger.warning('list_orphaned_network_dependents: %s', exc)
    return sorted(result)


def list_docker_containers() -> list[str]:
    """Return the names of all currently running Docker containers, sorted."""
    try:
        client = docker.from_env()
        return sorted(c.name for c in _list_containers_safe(client, all_containers=False))
    except Exception as exc:
        logger.warning('list_docker_containers: %s', exc)
        return []


def restart_containers_in_order(
    container_names: list[str],
    compose_dir: str = '',
    compose_project: str = '',
    delay_secs: float = 3.0,
    exclude: set[str] | None = None,
    pull_set: set[str] | None = None,
) -> tuple[list[str], list[str]]:
    """
    Recreate Docker containers one by one in the specified order, with a short
    pause between each.  Intended to be called after a VPN server switch so
    that user-chosen dependents (e.g. qbittorrent, Radarr …) come back up in
    the right sequence.

    Uses ``docker compose up -d --force-recreate <service>`` (not ``docker
    restart``) so that containers using ``network_mode: service:<gluetun>``
    are recreated with the correct new network namespace reference.

    ``compose_dir`` / ``compose_project`` should match those of the gluetun
    service when the dependent containers live in the same Compose stack.

    ``exclude`` — container names to skip (e.g. those paused before the
    benchmark; they will be restarted separately at benchmark end).

    Returns (restarted_names, updated_image_names).
    """
    restarted: list[str] = []
    updated_imgs: list[str] = []
    exclude_set = set(exclude) if exclude else set()
    names = [
        n.strip() for n in container_names
        if n and n.strip() and n.strip() not in exclude_set
    ]
    if not names:
        return restarted, updated_imgs
    logger.info('Post-switch restart: will recreate %d container(s): %s', len(names), ', '.join(names))
    for idx, name in enumerate(names):
        logger.info('Post-switch recreate [%d/%d]: %s …', idx + 1, len(names), name)
        try:
            if pull_set and name in pull_set:
                ok, updated, img = pull_image(name)
                logger.info('  pull %s: %s%s', img, 'updated' if updated else 'up to date', '' if ok else ' (failed)')
                if updated:
                    updated_imgs.append(img)
            _compose_recreate(name, compose_dir, compose_project)
            restarted.append(name)
            logger.info('Post-switch recreate [%d/%d]: %s OK', idx + 1, len(names), name)
        except Exception as exc:
            logger.warning('Post-switch recreate [%d/%d]: %s FAILED — %s', idx + 1, len(names), name, exc)
        if delay_secs > 0 and idx < len(names) - 1:
            time.sleep(delay_secs)
    return restarted, updated_imgs


# ---------------------------------------------------------------------------
# Proxy-based VPN status / IP helpers
# ---------------------------------------------------------------------------

def probe_diagnostic(
    proxy_host: str,
    proxy_port: int,
    proxy_user: str | None = None,
    proxy_password: str | None = None,
) -> tuple[str, str | None, str]:
    """Keep the legacy status and expose only a bounded, credential-free reason."""
    try:
        resp = _probe(proxy_host, proxy_port, proxy_user, proxy_password)
        if resp.status_code != 200:
            return 'stopped', None, 'auth' if resp.status_code == 407 else 'http'
        for line in resp.text.splitlines():
            if line.startswith('ip='):
                return 'running', line[3:].strip(), ''
        return 'running', None, ''
    except requests.exceptions.ProxyError as exc:
        # HTTPS CONNECT failures can surface as ProxyError instead of a response.
        return 'stopped', None, 'auth' if 'Tunnel connection failed: 407' in str(exc) else 'proxy'
    except requests.exceptions.Timeout:
        return 'stopped', None, 'timeout'
    except Exception:
        return 'stopped', None, 'failed'


def probe_status(
    proxy_host: str,
    proxy_port: int,
    proxy_user: str | None = None,
    proxy_password: str | None = None,
) -> tuple[str, str | None]:
    """Compatibility for callers consuming the two original fields."""
    return probe_diagnostic(proxy_host, proxy_port, proxy_user, proxy_password)[:2]


def get_vpn_status(
    proxy_host: str,
    proxy_port: int,
    proxy_user: str | None = None,
    proxy_password: str | None = None,
) -> str:
    return probe_status(proxy_host, proxy_port, proxy_user, proxy_password)[0]


def get_public_ip(
    proxy_host: str,
    proxy_port: int,
    proxy_user: str | None = None,
    proxy_password: str | None = None,
) -> str | None:
    return probe_status(proxy_host, proxy_port, proxy_user, proxy_password)[1]


def ip_mode():
    value = get_setting('public_ip_mode', 'dual')
    return value if value in MODES else 'dual'


def get_public_ips(proxy_host, proxy_port, proxy_user=None, proxy_password=None,
                   *, mode=None, seed=None):
    return measure(mode or ip_mode(), proxies=_proxies(
        proxy_host, proxy_port, proxy_user, proxy_password
    ), seed=seed)


# ---------------------------------------------------------------------------
# Sidecar container management
# ---------------------------------------------------------------------------

_TEST_GLUETUN_NAME      = 'gluetun-companion-test'
_SIDECAR_NAME           = 'gluetun-companion-sidecar'
_CATALOGUE_SIDECAR_NAME = 'gluetun-companion-catalogue'
_SIDECAR_API_PORT       = 8766
_CATALOGUE_SIDECAR_PORT = 8767

# Port-forwarding env neutralized in every benchmark clone: a clone only measures
# throughput, and the inherited VPN_PORT_FORWARDING_UP_COMMAND targets a torrent
# client in the *real* Gluetun's namespace ("up command: failed: Connection
# refused", retried for the whole test).  A per-server NAT-PMP request would also
# churn the mapping production is using.
#
# PORT_FORWARD_ONLY is deliberately kept: it is a server *selection* filter, so it
# keeps benchmarks representative of the servers production connects to.
_CLONE_PF_ENV_OFF: dict[str, str] = {
    'VPN_PORT_FORWARDING':                'off',
    'VPN_PORT_FORWARDING_PROVIDER':       '',
    'VPN_PORT_FORWARDING_UP_COMMAND':     '',
    'VPN_PORT_FORWARDING_DOWN_COMMAND':   '',
    'VPN_PORT_FORWARDING_LISTENING_PORT': '',
}


# Only containers explicitly created as temporary resources may be removed.
_TEMPORARY_LABEL = 'io.gluetun-companion.temporary'


def _is_own_container(container) -> bool:
    """True if *container* is the one this process is itself running in.

    Docker sets a container's hostname to its own short ID by default, so
    comparing against $HOSTNAME lets us recognise ourselves. This matters
    because our internal ephemeral-clone names (_TEST_GLUETUN_NAME,
    _SIDECAR_NAME, ...) are plain, user-guessable strings -- someone
    following the quick-start guide and naming their real Companion
    container e.g. "gluetun-companion-test" would otherwise have it killed
    by our own startup/shutdown cleanup, which matches by name alone.
    """
    own_id = os.environ.get('HOSTNAME', '').strip()
    return bool(own_id) and bool(container.id) and container.id.startswith(own_id)


def _remove_container(client, name: str, kill_first: bool = False) -> bool:
    """Remove an explicitly marked temporary container; refuse name collisions."""
    try:
        c = client.containers.get(name)
        if _is_own_container(c):
            logger.warning(
                '_remove_container %s: refusing to remove our own container', name,
            )
            return False
        labels = c.attrs.get('Config', {}).get('Labels') or {}
        if labels.get(_TEMPORARY_LABEL) != name:
            logger.warning(
                '_remove_container %s: refusing to remove an unmarked container; '
                'inspect and rename it, or remove it manually if it is an obsolete temporary container',
                name,
            )
            return False
        if kill_first:
            try:
                c.kill()
            except Exception:
                pass
        else:
            try:
                c.stop(timeout=10)
            except Exception:
                pass
        c.remove(force=True)
        return True
    except docker.errors.NotFound:
        return True
    except Exception as exc:
        logger.warning('_remove_container %s: %s', name, exc)
        return False


def _test_clone_ipv6_network(client, attrs):
    """Prefer the existing primary IPv6 bridge without copying IPs or aliases."""
    primary = (attrs.get('HostConfig') or {}).get('NetworkMode') or ''
    if primary in ('host', 'none') or primary.startswith('container:'):
        return None
    attached = (attrs.get('NetworkSettings') or {}).get('Networks') or {}
    for name in dict.fromkeys([primary, *attached]):
        if not name or name not in attached:
            continue
        try:
            network = client.networks.get(name).attrs
        except docker.errors.DockerException:
            logger.warning('Cannot inspect network for IPv6 test clone')
            continue
        if (network.get('Driver') == 'bridge' and network.get('EnableIPv6')
                and not network.get('Internal')):
            return name
    return None


def create_test_gluetun(
    real_container_name: str,
    filter_type: str,
    filter_value: str,
    sidecar_port: int = 8766,
    extra_env: 'dict[str, str] | None' = None,
) -> tuple[bool, str | None]:
    """
    Clone the real Gluetun container config, override the SERVER_* filter
    for the target server, and start a new test container.
    The sidecar port is published on the host so the companion can reach the
    sidecar API via host.docker.internal:<sidecar_port>.

    *extra_env* is an optional dict of additional env vars to set/override,
    typically the WireGuard credential vars for a VPN profile
    (e.g. {"VPN_SERVICE_PROVIDER": "airvpn", "VPN_TYPE": "wireguard",
            "WIREGUARD_PRIVATE_KEY": "...", ...}).
    Secret values must already be decrypted by the caller.
    """
    try:
        client = docker.from_env()
        real   = client.containers.get(real_container_name)
        attrs  = real.attrs

        # Build env dict from real container, override filter vars
        env: dict[str, str] = {}
        for var in attrs['Config'].get('Env') or []:
            if '=' in var:
                k, v = var.split('=', 1)
                env[k] = v
        is_custom_provider = (extra_env or {}).get('VPN_SERVICE_PROVIDER') == 'custom'
        for label, var in FILTER_VARS.items():
            env[var] = ''
        if not is_custom_provider:
            env[FILTER_VARS.get(filter_type, 'SERVER_NAMES')] = filter_value

        # Apply VPN profile vars (provider, type, credentials) if provided.
        # When the test targets a specific profile, first clear every known
        # credential var inherited from the real container so credentials of
        # another provider/type cannot leak into the test session.
        if extra_env:
            if extra_env.get('VPN_SERVICE_PROVIDER'):
                from .wg_providers import all_credential_keys
                for k in all_credential_keys():
                    env.pop(k, None)
            env.update(extra_env)

        # The speed sidecar always listens on its fixed internal port.  The
        # cloned Gluetun firewall is inherited from production, so explicitly
        # allow that port without discarding the user's existing rules.
        firewall_ports = [p.strip() for p in env.get('FIREWALL_INPUT_PORTS', '').split(',') if p.strip()]
        if str(_SIDECAR_API_PORT) not in firewall_ports:
            firewall_ports.append(str(_SIDECAR_API_PORT))
        env['FIREWALL_INPUT_PORTS'] = ','.join(firewall_ports)

        # Applied last so it overrides both the inherited env and the managed
        # profile env (which turns port forwarding on for real switches).
        env.update(_CLONE_PF_ENV_OFF)

        image    = attrs['Config']['Image']
        cap_add  = attrs['HostConfig'].get('CapAdd') or []
        sysctls  = attrs['HostConfig'].get('Sysctls') or {}
        devices  = attrs['HostConfig'].get('Devices') or []

        # Remove the speed sidecar first: it shares the test Gluetun network
        # namespace and can otherwise keep the WireGuard session alive while
        # the next test container is being prepared.
        for name in (_SIDECAR_NAME, _TEST_GLUETUN_NAME):
            if not _remove_container(client, name, kill_first=True):
                return False, f'Temporary container name unavailable: {name}; see logs'

        client.containers.run(
            image=image,
            name=_TEST_GLUETUN_NAME,
            network=_test_clone_ipv6_network(client, attrs),
            labels={_TEMPORARY_LABEL: _TEST_GLUETUN_NAME},
            environment=env,
            cap_add=cap_add,
            sysctls=sysctls,
            devices=devices,
            # The configurable setting is the host port.  The sidecar shares
            # this container's network namespace and always listens on 8766.
            ports={f'{_SIDECAR_API_PORT}/tcp': sidecar_port},
            detach=True,
            remove=False,
        )
        logger.info('Test Gluetun container started: %s → %s=%s (host %d → sidecar %d)',
                    _TEST_GLUETUN_NAME, FILTER_VARS.get(filter_type, 'SERVER_NAMES'), filter_value,
                    sidecar_port, _SIDECAR_API_PORT)
        return True, None
    except Exception as exc:
        if any(reason in str(exc).lower() for reason in ('already allocated', 'address already in use')):
            return False, f'TCP {sidecar_port} busy. Settings → Sidecar API port'
        return False, str(exc)


def pull_sidecar_image(sidecar_image: str) -> bool:
    """Best-effort pull of the sidecar image (once per benchmark cycle).

    Returns True if the image is available afterwards (freshly pulled OR already
    cached).  A failed pull is non-fatal: as long as a cached copy exists the
    cycle can keep testing, which makes benchmarks resilient to transient
    registry/DNS failures instead of falling back to the proxy on every server.
    """
    try:
        client = docker.from_env()
        try:
            logger.info('Pulling sidecar image: %s', sidecar_image)
            client.images.pull(sidecar_image)
            logger.info('Sidecar image up to date: %s', sidecar_image)
            return True
        except Exception as exc:
            # Pull failed (e.g. DNS/registry hiccup) — fall back to a cached copy.
            try:
                client.images.get(sidecar_image)
                logger.warning(
                    'Sidecar image pull failed (%s) — using cached image', exc,
                )
                return True
            except Exception:
                logger.error('Sidecar image pull failed and no cached copy: %s', exc)
                return False
    except Exception as exc:
        logger.error('pull_sidecar_image %s: %s', sidecar_image, exc)
        return False


def create_speed_sidecar(
    sidecar_image: str, token: str = '', pull: bool = True,
) -> tuple[bool, str | None]:
    """
    Create the sidecar container in the test Gluetun network namespace.

    *pull* controls registry access: with ``pull=False`` the locally cached
    image is reused (pulled only if missing).  Per-server tests pass
    ``pull=False`` so the image is fetched once per cycle via
    ``pull_sidecar_image`` instead of before every server — this avoids
    hammering the registry/DNS and keeps tests resilient to transient failures.

    *token* is passed as SIDECAR_SECRET env var so the sidecar requires it on
    every request.  Generate with secrets.token_hex(32) in the caller.
    """
    try:
        client = docker.from_env()

        if pull:
            logger.info('Pulling sidecar image: %s', sidecar_image)
            client.images.pull(sidecar_image)
            logger.info('Sidecar image up to date: %s', sidecar_image)
        else:
            # Reuse the cached image; pull only if it is missing locally.
            try:
                client.images.get(sidecar_image)
            except docker.errors.ImageNotFound:
                logger.info('Sidecar image not cached — pulling: %s', sidecar_image)
                client.images.pull(sidecar_image)

        if not _remove_container(client, _SIDECAR_NAME, kill_first=True):
            return False, f'Temporary container name unavailable: {_SIDECAR_NAME}; see logs'

        env: dict[str, str] = {}
        if token:
            env['SIDECAR_SECRET'] = token

        client.containers.run(
            image=sidecar_image,
            name=_SIDECAR_NAME,
            labels={_TEMPORARY_LABEL: _SIDECAR_NAME},
            network_mode=f'container:{_TEST_GLUETUN_NAME}',
            cap_add=['NET_RAW'],
            environment=env,
            detach=True,
            remove=False,
        )
        logger.info('Speed sidecar started: %s (network via %s)', _SIDECAR_NAME, _TEST_GLUETUN_NAME)
        return True, None
    except Exception as exc:
        return False, str(exc)


def stream_sidecar_logs() -> None:
    """Forward gluetun-companion-sidecar container logs to the companion logger (background thread)."""
    _sidecar_logger = logging.getLogger('sidecar')

    def _run():
        try:
            client    = docker.from_env()
            container = client.containers.get(_SIDECAR_NAME)
            for raw in container.logs(stream=True, follow=True):
                line = raw.decode('utf-8', errors='replace').strip()
                if line:
                    _sidecar_logger.info(line)
        except Exception as exc:
            _sidecar_logger.debug('Log stream ended: %s', exc)

    threading.Thread(target=_run, daemon=True, name='sidecar-logs').start()


class SidecarReadinessError(RuntimeError):
    """A safe, actionable failure (no response bodies, tokens or Docker env)."""


def wait_for_sidecar(
    host: str,
    port: int,
    timeout: int = 90,
    token: str = '',
) -> tuple[bool, float]:
    """Wait for readiness; distinguish transport, HTTP and VPN failures."""
    from .i18n import get_t
    from .diagnostics import valid_sidecar_host
    if not valid_sidecar_host(host):
        raise SidecarReadinessError(get_t()['sidecar_invalid_host'])
    url = f'http://{host}:{port}/health'
    headers = {'X-Sidecar-Token': token} if token else {}
    start = time.monotonic()
    deadline = start + timeout
    failure = 'sidecar_unreachable'
    status = ''
    # Bound individual calls by the remaining readiness budget.
    while time.monotonic() < deadline:
        try:
            resp = requests.get(url, headers=headers, allow_redirects=False,
                                timeout=min(5, max(.1, deadline - time.monotonic())))
            if resp.status_code != 200:
                failure, status = 'sidecar_http_error', str(resp.status_code)
            else:
                try:
                    data = resp.json()
                except ValueError:
                    data = None
                if not isinstance(data, dict):
                    failure = 'sidecar_invalid_response'
                elif data.get('vpn'):
                    return True, round(time.monotonic() - start, 1)
                else:
                    failure = 'sidecar_vpn_not_ready'
        except requests.RequestException:
            failure = 'sidecar_unreachable'
        time.sleep(min(3, max(0, deadline - time.monotonic())))
    message = get_t()[failure].format(url=url, status=status)
    logger.warning('%s', message)
    raise SidecarReadinessError(message)


def get_sidecar_host(config: dict) -> str:
    """Use the explicit UI address, environment override, then legacy host."""
    from flask import has_app_context
    if has_app_context():
        saved = get_setting('sidecar_host', '').strip()
        if saved:
            return saved
    return str(config.get('SIDECAR_HOST') or config['GLUETUN_HOST'])


def run_sidecar_test(
    host: str,
    port: int,
    duration: int = 8,
    streams: int = 4,
    method: str = 'dual',
    iperf_fallback: str = '1',
    token: str = '',
) -> dict:
    """
    Call the sidecar /test endpoint and return the result dict.
    Raises RuntimeError if the call fails.
    """
    url     = f'http://{host}:{port}/test'
    headers = {'X-Sidecar-Token': token} if token else {}
    # Ookla controls its own duration; give generous timeout
    timeout = duration * 4 + 120
    resp = requests.post(
        url,
        params={
            'duration':       duration,
            'streams':        streams,
            'method':         method,
            'iperf_fallback': iperf_fallback,
            'ip_mode':        ip_mode(),
        },
        headers=headers,
        timeout=timeout,
    )
    resp.raise_for_status()
    return resp.json()


def run_sidecar_ping_test(
    host: str,
    port: int,
    targets: list[str] | None = None,
    count: int = 20,
    interval: float = 0.2,
    token: str = '',
) -> dict | None:
    """
    Call the sidecar /ping endpoint to measure jitter and packet loss from
    inside the VPN tunnel (TCP handshakes to diverse IPs).

    Expected sidecar response:
        {"results": [{"target": "1.1.1.1", "avg_ms": 12.3, "jitter_ms": 2.1,
                       "packet_loss_pct": 0.0, "ping_min_ms": 10.1, "ping_max_ms": 15.2}]}

    Returns aggregated dict or None if the endpoint is unavailable (old sidecar
    or network failure) — callers must handle None gracefully.
    """
    if targets is None:
        targets = ['1.1.1.1', '8.8.8.8', '9.9.9.9']
    url     = f'http://{host}:{port}/ping'
    headers = {'X-Sidecar-Token': token} if token else {}
    timeout = count * interval * len(targets) + 30
    try:
        resp = requests.post(
            url,
            params={
                'targets':  ','.join(targets),
                'count':    count,
                'interval': interval,
            },
            headers=headers,
            timeout=timeout,
        )
        if resp.status_code == 404:
            logger.debug('Sidecar /ping not available (old image) — skipping stability test')
            return None
        resp.raise_for_status()
        data = resp.json()
    except requests.exceptions.ConnectionError:
        return None
    except Exception as exc:
        logger.warning('Sidecar stability test error: %s', exc)
        return None

    results = data.get('results', [])
    if not results:
        return None

    jitters  = [r['jitter_ms']       for r in results if r.get('jitter_ms')       is not None]
    losses   = [r['packet_loss_pct'] for r in results if r.get('packet_loss_pct') is not None]
    mins_    = [r['ping_min_ms']     for r in results if r.get('ping_min_ms')      is not None]
    maxs_    = [r['ping_max_ms']     for r in results if r.get('ping_max_ms')      is not None]

    if not jitters:
        return None

    return {
        'jitter_ms':       round(sum(jitters) / len(jitters), 1),
        'packet_loss_pct': round(sum(losses)  / len(losses),  1) if losses else 0.0,
        'ping_min_ms':     round(min(mins_), 1)  if mins_ else None,
        'ping_max_ms':     round(max(maxs_), 1)  if maxs_ else None,
    }




def cleanup_test_containers(sidecar_image: str | None = None) -> None:
    """Stop and remove the test Gluetun and sidecar containers.

    The sidecar image is intentionally kept cached between server tests and
    cycles: it is pulled once per benchmark cycle (see ``pull_sidecar_image``),
    not per server.  Deleting and re-pulling it for every server hammered the
    registry/DNS and made each test fail on a transient DNS hiccup.  The
    *sidecar_image* argument is kept for backward compatibility but no longer
    triggers image removal.
    """
    client = docker.from_env()
    cleaned = True
    for name in [_SIDECAR_NAME, _TEST_GLUETUN_NAME]:
        if not _remove_container(client, name, kill_first=True):
            cleaned = False
    if cleaned:
        logger.info('Test containers cleaned up')


def create_catalogue_sidecar(
    sidecar_image: str,
    port: int = _CATALOGUE_SIDECAR_PORT,
    token: str = '',
    gluetun_container_name: str | None = None,
) -> tuple[bool, str | None]:
    """
    Create a standalone sidecar container (bridge network, internet access).
    When possible, mount the real Gluetun /gluetun volume read-only so the
    sidecar can read /gluetun/servers.json (the exact catalogue Gluetun loaded).
    It falls back to the public Gluetun GitHub catalogue when no volume is found.

    *token* is passed as SIDECAR_SECRET env var so all sidecar endpoints
    require it on every request.  Generate with secrets.token_hex(32) in
    the caller and reuse the same token for all subsequent HTTP calls.
    """
    try:
        client = docker.from_env()

        logger.info('Pulling sidecar image for catalogue: %s', sidecar_image)
        client.images.pull(sidecar_image)

        if not _remove_container(client, _CATALOGUE_SIDECAR_NAME):
            return False, f'Temporary container name unavailable: {_CATALOGUE_SIDECAR_NAME}; see logs'

        env: dict[str, str] = {}
        if token:
            env['SIDECAR_SECRET'] = token
        volumes: dict[str, dict[str, str]] = {}
        if gluetun_container_name:
            try:
                real = client.containers.get(gluetun_container_name)
                attrs = real.attrs
                for mount in attrs.get('Mounts') or []:
                    if (mount.get('Destination') or '').rstrip('/') == '/gluetun':
                        source = mount.get('Source') or mount.get('Name') or ''
                        if source:
                            volumes[source] = {'bind': '/gluetun', 'mode': 'ro'}
                            break
                if not volumes:
                    for bind in attrs.get('HostConfig', {}).get('Binds') or []:
                        parts = bind.split(':')
                        if len(parts) >= 2 and parts[1].rstrip('/') == '/gluetun':
                            volumes[parts[0]] = {'bind': '/gluetun', 'mode': 'ro'}
                            break
            except Exception as exc:
                logger.warning(
                    'Catalogue sidecar: cannot inspect Gluetun volume from %s: %s',
                    gluetun_container_name, exc,
                )

        client.containers.run(
            image=sidecar_image,
            name=_CATALOGUE_SIDECAR_NAME,
            labels={_TEMPORARY_LABEL: _CATALOGUE_SIDECAR_NAME},
            network_mode='bridge',
            environment=env,
            volumes=volumes or None,
            ports={'8766/tcp': port},
            detach=True,
            remove=False,
        )
        logger.info(
            'Catalogue sidecar started: %s (port: %d, auth: %s, gluetun_volume: %s)',
            _CATALOGUE_SIDECAR_NAME, port, 'yes' if token else 'no',
            'yes' if volumes else 'no',
        )
        return True, None
    except Exception as exc:
        return False, str(exc)


def cleanup_catalogue_sidecar() -> None:
    """Stop and remove the catalogue sidecar container."""
    try:
        if _remove_container(docker.from_env(), _CATALOGUE_SIDECAR_NAME):
            logger.info('Catalogue sidecar removed')
    except Exception as exc:
        logger.debug('cleanup_catalogue_sidecar: %s', exc)


def wait_for_vpn(
    proxy_host: str,
    proxy_port: int,
    timeout: int = 60,
    proxy_user: str | None = None,
    proxy_password: str | None = None,
) -> tuple[bool, float]:
    """
    Wait until the VPN proxy is responsive or timeout expires.
    Returns (success, elapsed_seconds) where elapsed includes the initial sleep.
    """
    start = time.time()
    time.sleep(4)
    deadline = start + timeout
    while time.time() < deadline:
        try:
            resp = _probe(proxy_host, proxy_port, proxy_user, proxy_password)
            if resp.status_code == 200:
                return True, round(time.time() - start, 1)
        except Exception:
            pass
        time.sleep(3)
    return False, round(time.time() - start, 1)
