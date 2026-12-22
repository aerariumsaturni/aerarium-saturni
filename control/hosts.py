"""Which addresses the settings may be used from."""

from __future__ import annotations

import ipaddress
import re
from urllib.parse import urlsplit

_HOST = re.compile(r"(?P<name>\[[0-9a-f:.]+\]|[a-z0-9_-]+(?:\.[a-z0-9_-]+)*)(?::(?P<port>[0-9]{1,5}))?")
DEFAULT_PORT = {"http": 80, "https": 443}


def parse_host(text: str, scheme: str) -> tuple[str, int] | None:
    """(name, port) of a `Host` value, or None if it is not one. No user info, no path, no
    trailing dot, no list."""
    match = _HOST.fullmatch(text.lower())
    if match is None:
        return None
    port = int(match["port"]) if match["port"] else DEFAULT_PORT[scheme]
    return (match["name"].strip("[]"), port) if 0 < port < 65536 else None


def parse_origin(text: str) -> tuple[str, int] | None:
    scheme, separator, rest = text.partition("://")
    if not separator or scheme.lower() not in DEFAULT_PORT:     # "null" ends here
        return None
    return parse_host(rest, scheme.lower())


def host_allowed(name: str, base_url: str) -> bool:
    """Loopback, a name in a tailnet, or the host of `base_url` (`APP_BASE_URL`)."""
    if name == "localhost" or name.endswith(".ts.net"):
        return True
    try:
        address = ipaddress.ip_address(name)
        if address in ipaddress.ip_network("127.0.0.0/8") or address == ipaddress.IPv6Address("::1"):
            return True
    except (ValueError, TypeError):
        pass
    try:
        ours = urlsplit(base_url).hostname
    except ValueError:
        return False
    return bool(ours) and name == ours
