"""Public, bounded diagnostics. Never expose Docker environments or HTTP bodies."""
import os
import re


def image_identity(container) -> dict:
    image = container.image
    attrs = image.attrs
    labels = (attrs.get('Config') or {}).get('Labels') or {}
    return {
        'image_id': image.id,
        'revision': labels.get('org.opencontainers.image.revision', ''),
        'version': labels.get('org.opencontainers.image.version', ''),
        'digests': attrs.get('RepoDigests') or [],
    }


def runtime_images() -> dict:
    import docker
    result = {}
    try:
        client = docker.from_env()
    except Exception:
        return result
    try:
        for name, container_name in (
            ('companion', os.environ.get('HOSTNAME', '')),
            ('sidecar', 'gluetun-companion-sidecar'),
        ):
            if not container_name:
                continue
            try:
                result[name] = image_identity(client.containers.get(container_name))
            except Exception:
                result[name] = None
    finally:
        client.close()
    return result


def valid_sidecar_host(value: str) -> bool:
    # A host only, never a URL, credentials, path or port.
    if not value or len(value) > 253:
        return False
    if value.startswith('[') and value.endswith(']'):
        import ipaddress
        try:
            return ipaddress.IPv6Address(value[1:-1]) is not None
        except ValueError:
            return False
    return bool(re.fullmatch(r'[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?', value))


def sidecar_bindings(port):
    """Docker reservations include stopped containers. Host processes remain unknown."""
    import docker
    from .gluetun import _TEMPORARY_LABEL, _TEST_GLUETUN_NAME
    owners = {}
    try:
        for container in docker.from_env().containers.list(all=True):
            if container.labels.get(_TEMPORARY_LABEL) == _TEST_GLUETUN_NAME:
                continue
            bindings = container.attrs.get('HostConfig', {}).get('PortBindings') or {}
            for key, entries in bindings.items():
                if key.endswith('/tcp'):
                    for entry in entries or []:
                        value = entry.get('HostPort', '')
                        if value.isdigit():
                            owners[int(value)] = container.name
    except Exception:
        return None
    suggestion = next((p for p in range(port + 1, min(port + 101, 65536))
                       if p not in owners), None)
    return dict(owner=owners.get(port), suggestion=suggestion)


def control_probe(container):
    import requests
    from .database import get_setting
    from .port_forwarding import _gluetun_control_url_candidates
    key = get_setting('port_forward_gluetun_api_key', '')
    base = _gluetun_control_url_candidates(None, container)[0]
    try:
        response = requests.get(base + '/v1/portforward', timeout=3, allow_redirects=False,
                                headers={'X-API-Key': key} if key else {})
        if response.status_code in (401, 403):
            return 'pf_control_auth_required'
        if response.status_code == 200:
            return 'pf_ok'
    except requests.RequestException:
        pass
    return 'control_unknown'
