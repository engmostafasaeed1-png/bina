"""Which provider addresses the platform owner may enter.

The platform sends the provider's API key to this address, so a mistyped or hostile one would
hand the key to someone else. ``https`` to any host is allowed. Plain ``http`` is allowed only
to this machine, to Docker's name for the host, and to private-network IP literals (a model
server on the owner's own network). The host name is never resolved: only what is typed counts.
"""

import ipaddress
from typing import Final
from urllib.parse import urlsplit

INVALID_ADDRESS: Final = "invalid_provider_address"

_LOCAL_HOSTS: Final = frozenset({"localhost", "127.0.0.1", "::1", "host.docker.internal"})
_PRIVATE_NETWORKS: Final = tuple(
    ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
)


def _http_host_allowed(host: str) -> bool:
    if host in _LOCAL_HOSTS:
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False  # a name: even one that looks local (``localhost.evil.com``) is refused
    return any(ip in net for net in _PRIVATE_NETWORKS if ip.version == net.version)


_METADATA_HOSTS: Final = frozenset(
    ipaddress.ip_address(h) for h in ("fd00:ec2::254", "100.100.100.200")
)


def _is_never_allowed(host: str) -> bool:
    """Cloud metadata services (169.254.169.254, fd00:ec2::254, 100.100.100.200), link-local and
    unspecified literals: refused on any scheme."""
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip.is_link_local or ip.is_unspecified or ip in _METADATA_HOSTS


def check_address(base_url: str) -> str | None:
    """None when the address is allowed, otherwise ``"invalid_provider_address"``."""
    if not base_url or base_url != base_url.strip():
        return INVALID_ADDRESS
    if any(c.isspace() or c == "\\" or not c.isprintable() for c in base_url):
        return INVALID_ADDRESS
    try:
        parts = urlsplit(base_url)
        host = parts.hostname
        port = parts.port  # raises ValueError on a malformed port
    except ValueError:
        return INVALID_ADDRESS
    if parts.scheme not in ("http", "https") or not host or port == 0:
        return INVALID_ADDRESS
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        return INVALID_ADDRESS
    if parts.fragment or "#" in base_url:
        return INVALID_ADDRESS
    if parts.query or "?" in base_url:  # the connector appends /chat/completions to it
        return INVALID_ADDRESS
    if _is_never_allowed(host):
        return INVALID_ADDRESS
    if parts.scheme == "http" and not _http_host_allowed(host):
        return INVALID_ADDRESS
    return None
