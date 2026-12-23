"""Centralized SSRF protection, DNS resolution pinning, and redirect validation (R0.1).

Prevents non-canonical IPv4 forms (`0x7f000001`, `2130706433`, `127.1`, `0177.0.0.1`),
IPv6 loopback/mapped/NAT64 addresses (`[::1]`, `[::ffff:127.0.0.1]`, `64:ff9b::/96`),
trailing-dot localhost tricks (`localhost.`), DNS rebinding to internal IPs (`127.0.0.1.nip.io`),
cloud metadata endpoints (`169.254.169.254`, `100.64.0.0/10`), embedded userinfo,
and unsafe HTTP redirect hops into private networks.
"""

from __future__ import annotations

import ipaddress
import re
import socket
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit, urlunsplit

import httpx2 as httpx

from ..errors import ToolError

Resolver = Callable[[str, int], Sequence[str]]

_CGNAT_V4 = ipaddress.IPv4Network("100.64.0.0/10")
_NAT64_V6 = ipaddress.IPv6Network("64:ff9b::/96")
_NAT64_LOCAL_V6 = ipaddress.IPv6Network("64:ff9b:1::/48")

_BLOCKED_HOSTS = frozenset({
    "localhost",
    "ip6-localhost",
    "ip6-loopback",
    "metadata",
    "metadata.google.internal",
    "metadata.azure.internal",
    "instance-data",
})
_BLOCKED_SUFFIXES = (".localhost", ".local", ".internal")
_CANONICAL_V4_RE = re.compile(r"^(?:0|[1-9]\d{0,2})(?:\.(?:0|[1-9]\d{0,2})){3}$")
_REDIRECT_CODES = frozenset({301, 302, 303, 307, 308})
_MAX_REDIRECTS = 5


@dataclass(frozen=True)
class ResolvedTarget:
    """A validated external HTTP(S) target pinned to an inspected public IP address."""

    url: str
    scheme: str
    host: str
    port: int | None
    pinned_ip: str
    pinned_url: str
    host_header: str
    sni_hostname: str


def _default_resolver(host: str, port: int) -> list[str]:
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise ToolError(f"Could not resolve public host: {host}") from exc
    ips: list[str] = []
    for info in infos:
        sockaddr = info[4]
        if sockaddr:
            addr = str(sockaddr[0])
            if addr not in ips:
                ips.append(addr)
    return ips


def validate_public_ip(raw_ip: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address:
    """Validate that an IP string is a globally routable unicast address."""
    text = raw_ip.strip()
    if "%" in text:
        raise ToolError(f"Refused scoped IP address: {raw_ip}")
    try:
        ip = ipaddress.ip_address(text)
    except ValueError as exc:
        raise ToolError(f"Invalid IP address: {raw_ip}") from exc

    if isinstance(ip, ipaddress.IPv6Address):
        if ip in _NAT64_V6:
            embedded = ipaddress.IPv4Address(ip.packed[-4:])
            validate_public_ip(str(embedded))
            return ip
        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_multicast
            or ip.is_reserved
            or ip.is_unspecified
            or ip.is_site_local
            or not ip.is_global
        ):
            raise ToolError(f"Refused non-public IPv6 address: {ip}")
        if ip.ipv4_mapped is not None:
            validate_public_ip(str(ip.ipv4_mapped))
        if ip.sixtofour is not None:
            validate_public_ip(str(ip.sixtofour))
        if ip.teredo is not None:
            validate_public_ip(str(ip.teredo[0]))
            validate_public_ip(str(ip.teredo[1]))
        if ip in _NAT64_LOCAL_V6:
            embedded = ipaddress.IPv4Address(ip.packed[-4:])
            validate_public_ip(str(embedded))
        return ip

    if (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
        or ip in _CGNAT_V4
        or not ip.is_global
    ):
        raise ToolError(f"Refused non-public IPv4 address: {ip}")
    return ip


def _check_host_syntax(raw_host: str) -> tuple[str, bool]:
    """Validate hostname syntax and reject non-canonical IPv4 and reserved internal hostnames.

    Returns ``(canonical_host, is_ip_literal)``.
    """
    host = raw_host.strip().lower().rstrip(".")
    if not host or any(c.isspace() for c in host) or any(ch in host for ch in "@\\"):
        raise ToolError("Only http:// or https:// URLs with a valid public host are permitted.")

    if host in _BLOCKED_HOSTS or host.endswith(_BLOCKED_SUFFIXES):
        raise ToolError(f"Refused private or loopback host: {host}")

    if host.isdigit() or re.fullmatch(r"0x[0-9a-f]+", host):
        raise ToolError(f"Refused non-canonical numeric host: {host}")

    # Direct IPv4 / IPv6 literal check.
    try:
        ip = validate_public_ip(host)
        return str(ip), True
    except ToolError as exc:
        if "Refused " in str(exc):
            raise

    # Catch non-canonical IPv4 forms accepted by platform resolvers (`0x7f000001`, `127.1`, `0177.0.0.1`).
    try:
        packed = socket.inet_aton(host)
    except OSError:
        packed = b""
    if packed:
        decoded = ipaddress.IPv4Address(packed)
        validate_public_ip(str(decoded))
        if not _CANONICAL_V4_RE.match(host) or str(decoded) != host:
            raise ToolError(f"Refused non-canonical IPv4 host: {host}")
        return host, True

    return host, False


def _parse_url(raw_url: str) -> tuple[str, str, str, int | None, str, bool]:
    raw = raw_url.strip()
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in ('"', "'"):
        raw = raw[1:-1].strip()
    raw = raw.rstrip(",;!?")
    # Strip a single trailing sentence period only outside IP/host confusion; keep urlsplit honest for `localhost.`
    if not raw or any(ord(c) < 32 or c in '"<>\\' for c in raw):
        raise ToolError("Only http:// or https:// web URLs are permitted.")
    # Repair single-slash or missing-slash http(s) typos from voice/LLM output (e.g. `https:/example.com`).
    raw = re.sub(r"^(https?):/(?!/)", r"\1://", raw, flags=re.IGNORECASE)
    if re.match(r"^https?:(?!//)[A-Za-z0-9]", raw, flags=re.IGNORECASE):
        raw = re.sub(r"^(https?):", r"\1://", raw, count=1, flags=re.IGNORECASE)
    candidate = raw if re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", raw) else f"https://{raw}"
    try:
        parts = urlsplit(candidate)
        port = parts.port
    except ValueError as exc:
        raise ToolError("Only http:// or https:// web URLs are permitted.") from exc

    scheme = parts.scheme.lower()
    if scheme not in ("http", "https"):
        raise ToolError("Only http:// or https:// web URLs are permitted.")
    if parts.username is not None or parts.password is not None:
        raise ToolError("URLs containing embedded credentials are not permitted.")
    if not parts.hostname or any(ch.isspace() for ch in parts.netloc):
        raise ToolError("Only http:// or https:// web URLs are permitted.")

    host, is_ip = _check_host_syntax(parts.hostname)
    host_net = f"[{host}]" if ":" in host else host
    netloc = f"{host_net}:{port}" if port is not None else host_net
    safe_path = (parts.path or "").replace(" ", "%20")
    safe_query = parts.query.replace(" ", "%20")
    clean_url = urlunsplit((scheme, netloc, safe_path, safe_query, ""))
    return clean_url, scheme, host, port, netloc, is_ip


def validate_public_url(
    raw_url: str,
    *,
    resolve_dns: bool = True,
    resolver: Resolver | None = None,
) -> str:
    """Validate that `raw_url` points to a public http(s) host (and public DNS IPs when resolving)."""
    target = resolve_and_validate_url(raw_url, resolver=resolver, resolve_dns=resolve_dns)
    return target.url


def resolve_and_validate_url(
    raw_url: str,
    *,
    resolver: Resolver | None = None,
    resolve_dns: bool = True,
) -> ResolvedTarget:
    """Validate syntax, resolve DNS once, validate every IP, and produce a pinned connect target."""
    clean_url, scheme, host, port, host_header, is_ip = _parse_url(raw_url)
    effective_port = port if port is not None else (443 if scheme == "https" else 80)

    if is_ip:
        pinned_ip = host
    elif resolve_dns:
        raw_ips = list((resolver or _default_resolver)(host, effective_port))
        if not raw_ips:
            raise ToolError(f"Could not resolve public host: {host}")
        validated = [validate_public_ip(addr) for addr in raw_ips]
        pinned_ip = str(validated[0])
    else:
        pinned_ip = host

    parts = urlsplit(clean_url)
    ip_net = f"[{pinned_ip}]" if ":" in pinned_ip else pinned_ip
    pinned_netloc = f"{ip_net}:{port}" if port is not None else ip_net
    pinned_url = urlunsplit((scheme, pinned_netloc, parts.path or "/", parts.query, ""))
    sni_hostname = host if scheme == "https" and not is_ip else ""

    return ResolvedTarget(
        url=clean_url,
        scheme=scheme,
        host=host,
        port=port,
        pinned_ip=pinned_ip,
        pinned_url=pinned_url,
        host_header=host_header,
        sni_hostname=sni_hostname,
    )


async def fetch_public_url(
    raw_url: str,
    *,
    headers: dict[str, str] | None = None,
    params: dict[str, str] | None = None,
    client: httpx.AsyncClient | None = None,
    resolver: Resolver | None = None,
    max_redirects: int = _MAX_REDIRECTS,
    timeout_s: float = 12.0,
) -> tuple[str, httpx.Response]:
    """Fetch a public HTTP(S) URL with pinned validated IP connection and hop-by-hop redirect checks."""
    http = client or httpx.AsyncClient(timeout=timeout_s, follow_redirects=False)
    current = raw_url
    try:
        for _hop in range(max_redirects + 1):
            target = resolve_and_validate_url(current, resolver=resolver, resolve_dns=True)
            req_headers = dict(headers or {})
            req_headers["Host"] = target.host_header
            extensions = {"sni_hostname": target.sni_hostname} if target.sni_hostname else {}
            resp = await http.get(
                target.pinned_url,
                headers=req_headers,
                params=params if _hop == 0 else None,
                extensions=extensions,
            )
            if resp.status_code in _REDIRECT_CODES:
                loc = (resp.headers.get("location") or "").strip()
                if not loc:
                    raise ToolError("Redirect response had no Location header.")
                current = urljoin(target.url, loc)
                continue
            return target.url, resp
        raise ToolError(f"Too many HTTP redirects (exceeded {max_redirects} hops).")
    except ToolError:
        raise
    except httpx.HTTPError as exc:
        raise ToolError(f"Page fetch failed ({type(exc).__name__}).") from exc
    finally:
        if client is None:
            await http.aclose()
