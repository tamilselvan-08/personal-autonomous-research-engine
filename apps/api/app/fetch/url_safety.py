"""SSRF guard: may PARE (or its browser) send a request to this URL?

Every URL that comes from outside (search results, redirects, page subresources) passes
through ``check_url`` before any request is made. A URL is allowed only if it is http(s),
has no credentials, uses an allowed port, and **every** address its host resolves to is a
public (globally routable) address. Loopback, private, link-local (cloud metadata at
169.254.169.254), carrier-grade NAT, multicast, reserved and unspecified addresses are
refused, including when hidden inside IPv6 forms (IPv4-mapped, IPv4-compatible, 6to4,
Teredo).

Known limitation: the browser resolves the host again itself, so a DNS answer that changes
between this check and the connection (DNS rebinding) is not caught. Every request is
re-checked, which narrows the window; closing it needs an egress proxy that pins the
checked address (hardening phase).
"""

import asyncio
import ipaddress
import socket
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from urllib.parse import urlsplit

MAX_URL_LENGTH = 2000
_DEFAULT_PORTS = {"http": 80, "https": 443}

IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address
Resolver = Callable[[str, int], list[str]]


class UnsafeUrlError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class SafeUrl:
    url: str
    scheme: str
    host: str
    port: int
    addresses: tuple[str, ...]


def system_resolver(host: str, port: int) -> list[str]:
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return [str(info[4][0]) for info in infos]


def _embedded_ipv4(ip: ipaddress.IPv6Address) -> ipaddress.IPv4Address | None:
    if ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    if ip.sixtofour is not None:
        return ip.sixtofour
    if ip.teredo is not None:
        return ip.teredo[1]
    if int(ip) >> 32 == 0 and int(ip) > 1:  # deprecated IPv4-compatible ::a.b.c.d
        return ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
    return None


def is_public_address(ip: IPAddress) -> bool:
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.scope_id:
            return False
        embedded = _embedded_ipv4(ip)
        if embedded is not None and not is_public_address(embedded):
            return False
    return bool(
        ip.is_global
        and not ip.is_multicast
        and not ip.is_reserved
        and not ip.is_loopback
        and not ip.is_link_local
        and not ip.is_unspecified
        and not ip.is_private
    )


def _parse_ip(text: str) -> IPAddress | None:
    try:
        return ipaddress.ip_address(text.split("%", 1)[0] if "%" in text else text)
    except ValueError:
        return None


def check_url(
    url: str,
    *,
    resolver: Resolver = system_resolver,
    allowed_ports: Iterable[int] = (80, 443),
) -> SafeUrl:
    """Raise UnsafeUrlError unless the URL is safe to request. Resolves DNS (blocking)."""
    if len(url) > MAX_URL_LENGTH:
        raise UnsafeUrlError("URL_TOO_LONG", "URL is too long.")
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError as exc:
        raise UnsafeUrlError("BAD_URL", "URL can't be parsed.") from exc
    scheme = parts.scheme.lower()
    if scheme not in _DEFAULT_PORTS:
        raise UnsafeUrlError("BAD_SCHEME", "Only http and https URLs are fetched.")
    if parts.username is not None or parts.password is not None:
        raise UnsafeUrlError("CREDENTIALS_IN_URL", "URLs with credentials are not fetched.")
    host = (parts.hostname or "").rstrip(".").lower()
    if not host:
        raise UnsafeUrlError("NO_HOST", "URL has no host.")
    port = port or _DEFAULT_PORTS[scheme]
    if port not in set(allowed_ports):
        raise UnsafeUrlError("BAD_PORT", f"Port {port} is not allowed.")
    if host == "localhost" or host.endswith((".localhost", ".local", ".internal")):
        raise UnsafeUrlError("NON_PUBLIC_ADDRESS", "Local host names are not fetched.")

    literal = _parse_ip(host)
    if literal is not None:
        addresses = [str(literal)]
    else:
        try:
            addresses = resolver(host, port)
        except (OSError, UnicodeError) as exc:
            raise UnsafeUrlError("DNS_FAILED", "The host name could not be resolved.") from exc
    if not addresses:
        raise UnsafeUrlError("DNS_FAILED", "The host name could not be resolved.")
    for text in addresses:
        ip = _parse_ip(text)
        if ip is None or not is_public_address(ip):
            raise UnsafeUrlError(
                "NON_PUBLIC_ADDRESS", "The host resolves to a private or reserved address."
            )
    return SafeUrl(
        url=url, scheme=scheme, host=host, port=port, addresses=tuple(sorted(set(addresses)))
    )


async def check_url_async(
    url: str,
    *,
    resolver: Resolver = system_resolver,
    allowed_ports: Iterable[int] = (80, 443),
) -> SafeUrl:
    return await asyncio.to_thread(
        check_url, url, resolver=resolver, allowed_ports=tuple(allowed_ports)
    )
