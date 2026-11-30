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
