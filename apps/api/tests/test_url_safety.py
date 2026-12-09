"""SSRF guard: only public http(s) addresses on allowed ports are ever requested."""

import pytest

from app.fetch.url_safety import UnsafeUrlError, check_url


def resolver_for(*addresses: str):  # type: ignore[no-untyped-def]
    def resolve(host: str, port: int) -> list[str]:
        return list(addresses)

    return resolve


def failing_resolver(host: str, port: int) -> list[str]:
    raise OSError("no such host")


@pytest.mark.parametrize("address", ["93.184.215.14", "2606:4700:4700::1111"])
def test_public_addresses_are_allowed(address: str) -> None:
    safe = check_url("https://example.com/page?q=1", resolver=resolver_for(address))
    assert safe.host == "example.com" and safe.port == 443 and safe.addresses == (address,)


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "127.5.5.5",
        "10.1.2.3",
        "172.16.0.1",
        "192.168.1.10",
        "169.254.169.254",  # cloud metadata
        "100.64.0.1",  # carrier-grade NAT
        "0.0.0.0",  # noqa: S104 - an address under test, not a bind
        "224.0.0.1",
        "240.0.0.1",
        "::1",
        "fe80::1",
        "fc00::1",
        "::ffff:127.0.0.1",  # IPv4-mapped loopback
        "::ffff:169.254.169.254",
        "2002:7f00:1::",  # 6to4 wrapping 127.0.0.1
    ],
)
def test_non_public_addresses_are_refused(address: str) -> None:
    with pytest.raises(UnsafeUrlError) as err:
        check_url("http://example.com/", resolver=resolver_for(address))
    assert err.value.code == "NON_PUBLIC_ADDRESS"


def test_any_private_address_among_the_answers_is_refused() -> None:
    with pytest.raises(UnsafeUrlError) as err:
        check_url("http://example.com/", resolver=resolver_for("93.184.215.14", "10.0.0.5"))
    assert err.value.code == "NON_PUBLIC_ADDRESS"


@pytest.mark.parametrize(
    ("url", "code"),
    [
        ("http://127.0.0.1/admin", "NON_PUBLIC_ADDRESS"),
        ("http://[::1]/", "NON_PUBLIC_ADDRESS"),
        ("http://169.254.169.254/latest/meta-data/", "NON_PUBLIC_ADDRESS"),
        ("http://localhost/", "NON_PUBLIC_ADDRESS"),
        ("http://printer.local/", "NON_PUBLIC_ADDRESS"),
        ("ftp://example.com/file", "BAD_SCHEME"),
        ("file:///etc/passwd", "BAD_SCHEME"),
        ("javascript:alert(1)", "BAD_SCHEME"),
        ("https://user:pass@example.com/", "CREDENTIALS_IN_URL"),
        ("https://example.com:8443/", "BAD_PORT"),
        ("http://example.com:22/", "BAD_PORT"),
        ("http:///nohost", "NO_HOST"),
        ("https://example.com/" + "a" * 2100, "URL_TOO_LONG"),
    ],
)
def test_bad_urls_are_refused_before_any_request(url: str, code: str) -> None:
    with pytest.raises(UnsafeUrlError) as err:
        check_url(url, resolver=resolver_for("93.184.215.14"))
    assert err.value.code == code


def test_literal_public_ip_needs_no_dns() -> None:
    assert check_url("http://93.184.215.14/", resolver=failing_resolver).addresses == (
        "93.184.215.14",
    )


def test_unresolvable_host_is_refused() -> None:
    with pytest.raises(UnsafeUrlError) as err:
        check_url("https://no-such-host.example/", resolver=failing_resolver)
    assert err.value.code == "DNS_FAILED"


def test_allowed_ports_are_configurable() -> None:
    url = "https://example.com:8443/"
    safe = check_url(url, resolver=resolver_for("93.184.215.14"), allowed_ports=[443, 8443])
    assert safe.port == 8443
