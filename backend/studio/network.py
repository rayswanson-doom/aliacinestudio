"""Bind-address policy. Upstream defaults to 0.0.0.0; we default to loopback."""
from __future__ import annotations

import ipaddress
import socket
from dataclasses import dataclass
from typing import Mapping, Optional, Tuple

LOOPBACK = "127.0.0.1"
ANY_V4 = "0.0.0.0"
DEFAULT_PORT = 8765
_TRUE = {"1", "true", "yes", "on"}


def env_flag(env: Mapping[str, str], name: str) -> bool:
    return env.get(name, "").strip().lower() in _TRUE


def parse_port(raw: object, default: int = DEFAULT_PORT) -> int:
    if raw is None or str(raw).strip() == "":
        return default
    try:
        port = int(str(raw).strip(), 10)
    except ValueError:
        raise ValueError(f"invalid port: {raw!r}") from None
    if not 1 <= port <= 65535:
        raise ValueError(f"port out of range: {port}")
    return port


def normalize_host(raw: str) -> str:
    """Accept only IP literals or 'localhost' (no DNS names, no surprises)."""
    host = raw.strip()
    if host.lower() == "localhost":
        return LOOPBACK
    try:
        return str(ipaddress.ip_address(host))
    except ValueError:
        raise ValueError(f"host must be an IP address or 'localhost': {raw!r}") from None


def is_loopback(host: str) -> bool:
    return ipaddress.ip_address(host).is_loopback


@dataclass(frozen=True)
class BindPolicy:
    host: str
    port: int
    lan: bool
    warnings: Tuple[str, ...] = ()


def resolve_bind(
    env: Mapping[str, str],
    lan_flag: bool = False,
    host_arg: Optional[str] = None,
    port_arg: Optional[int] = None,
) -> BindPolicy:
    """Loopback unless LAN access is explicitly requested (--lan / ALIACINE_STUDIO_LAN=1)."""
    warnings = []
    lan = lan_flag or env_flag(env, "ALIACINE_STUDIO_LAN")
    port = parse_port(port_arg if port_arg is not None else env.get("PORT"))

    if lan:
        host = ANY_V4
        if host_arg:
            requested = normalize_host(host_arg)
            if not is_loopback(requested):
                host = requested  # LAN mode pinned to one specific interface
        return BindPolicy(host, port, True, tuple(warnings))

    requested_raw = host_arg or env.get("HOST") or LOOPBACK
    host = normalize_host(requested_raw)
    if not is_loopback(host):
        warnings.append(
            f"Ignoring HOST={requested_raw}: non-local binds require --lan "
            "(which also turns on the access code). Binding to 127.0.0.1 instead."
        )
        host = LOOPBACK
    return BindPolicy(host, port, False, tuple(warnings))


def primary_lan_ip() -> Optional[str]:
    """Best-effort LAN address. The UDP connect sends no packets."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("192.0.2.1", 9))  # TEST-NET-1, never routed
        ip = sock.getsockname()[0]
        return None if ip.startswith("127.") else ip
    except OSError:
        return None
    finally:
        sock.close()
