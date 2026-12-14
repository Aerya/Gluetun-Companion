"""Public address probes shared by Companion and the isolated speed sidecar."""

from concurrent.futures import ThreadPoolExecutor
from ipaddress import ip_address

import requests

MODES = ('dual', 'ipv4', 'ipv6')
ENDPOINTS = {
    4: ('https://api.ipify.org/', 'https://ipv4.icanhazip.com/'),
    6: ('https://ipv6.icanhazip.com/', 'https://api6.ipify.org/'),
}


def addresses(mode, *values):
    """Classify by actual family, including legacy single-address responses."""
    found = {}
    for value in values:
        if not isinstance(value, str) or len(value) > 64 or '%' in value:
            continue
        try:
            ip = ip_address(value.strip())
        except ValueError:
            continue
        if ip.is_global and not ip.is_multicast and not getattr(ip, 'ipv4_mapped', None):
            if mode in ('dual', f'ipv{ip.version}'):
                found.setdefault(ip.version, str(ip))
    return found.get(4), found.get(6)


def _probe_family(version, proxies):
    # A failed proxy request must never be retried outside that proxy.
    for url in ENDPOINTS[version]:
        try:
            response = requests.get(url, proxies=proxies, timeout=2, allow_redirects=False)
            if response.status_code == 200:
                value = addresses(f'ipv{version}', response.text)[0 if version == 4 else 1]
                if value:
                    return value
        except requests.RequestException:
            continue
    return None


def measure(mode, *, proxies, seed=None):
    """Only the sidecar (already inside the VPN namespace) passes proxies=None."""
    if mode not in MODES or (proxies is not None and not proxies.get('https')):
        raise ValueError('Invalid IP probe configuration')
    pair = list(addresses(mode, seed))
    targets = [(i, v) for i, v in enumerate((4, 6))
               if mode in ('dual', f'ipv{v}') and not pair[i]]
    if targets:
        with ThreadPoolExecutor(max_workers=len(targets)) as pool:
            jobs = [(i, pool.submit(_probe_family, v, proxies)) for i, v in targets]
            for i, job in jobs:
                pair[i] = job.result()
    return tuple(pair)
