import socket

import pytest

from argos.security import (
    UnsafeURLError, clean_text, host_matches_domain, is_public_ip, normalize_domain, same_site_host, validate_url,
)

PUBLIC = "93.184.216.34"


def fake(mapping):
    def _r(host, port):
        v = mapping.get(host)
        if v is None:
            raise socket.gaierror("nope")
        return list(v)
    return _r


@pytest.mark.parametrize("ip", ["8.8.8.8", "93.184.216.34", "1.1.1.1", "2606:4700:4700::1111"])
def test_public_ips_allowed(ip):
    assert is_public_ip(ip)


@pytest.mark.parametrize("ip", [
    "127.0.0.1", "127.255.255.254", "10.0.0.1", "172.16.5.4", "172.31.255.255", "192.168.1.1",
    "169.254.169.254", "169.254.0.1", "100.64.0.1", "0.0.0.0", "224.0.0.1", "240.0.0.1", "255.255.255.255",
    "192.0.0.1", "198.18.0.1", "203.0.113.5",
    "::1", "::", "fe80::1", "fc00::1", "fd12:3456::1", "ff02::1",
    "::ffff:127.0.0.1", "::ffff:10.0.0.1", "::ffff:169.254.169.254",
    "2002:7f00:0001::", "2002:0a00:0001::", "64:ff9b::7f00:1", "64:ff9b::a00:1",
    "not-an-ip", "",
])
def test_non_public_ips_blocked(ip):
    assert not is_public_ip(ip)


@pytest.mark.parametrize("url", [
    "file:///etc/passwd", "ftp://example.com/", "gopher://example.com/", "javascript:alert(1)",
    "data:text/html,hi", "//example.com/x", "example.com", "",
])
def test_bad_schemes_rejected(url):
    with pytest.raises(UnsafeURLError):
        validate_url(url, resolver=fake({"example.com": [PUBLIC]}))


@pytest.mark.parametrize("url", [
    "http://user:pass@example.com/", "http://user@example.com/", "https://example.com@evil.com/",
])
def test_credentials_rejected(url):
    with pytest.raises(UnsafeURLError):
        validate_url(url, resolver=fake({"example.com": [PUBLIC], "evil.com": [PUBLIC]}))


@pytest.mark.parametrize("url", [
    "http://example.com:22/", "http://example.com:6379/", "https://example.com:3306/", "http://example.com:0/",
])
def test_unusual_ports_rejected(url):
    with pytest.raises(UnsafeURLError):
        validate_url(url, resolver=fake({"example.com": [PUBLIC]}))


@pytest.mark.parametrize("url", [
    "http://localhost/", "http://LOCALHOST:8080/", "http://foo.localhost/", "http://printer.local/",
    "http://db.internal/", "http://127.0.0.1/", "http://[::1]/", "http://10.1.2.3/", "http://169.254.169.254/latest/meta-data/",
    "http://[::ffff:127.0.0.1]/", "http://0.0.0.0/",
])
def test_private_literals_and_names_rejected(url):
    with pytest.raises(UnsafeURLError):
        validate_url(url, resolver=fake({}))


@pytest.mark.parametrize("url", [
    "http://2130706433/", "http://0x7f.1/", "http://0177.0.0.1/", "http://127.1/", "http://017700000001/",
])
def test_obfuscated_loopback_rejected_with_real_resolver(url):
    # Uses the OS resolver: either it resolves to 127.0.0.1 (rejected as private) or fails to resolve (rejected).
    with pytest.raises(UnsafeURLError):
        validate_url(url)


def test_hostname_resolving_to_private_rejected():
    with pytest.raises(UnsafeURLError):
        validate_url("http://evil.example/", resolver=fake({"evil.example": ["127.0.0.1"]}))


def test_any_private_record_rejects_whole_host():
    with pytest.raises(UnsafeURLError):
        validate_url("http://mixed.example/", resolver=fake({"mixed.example": [PUBLIC, "10.0.0.5"]}))


def test_unresolvable_and_empty_resolution_rejected():
    with pytest.raises(UnsafeURLError):
        validate_url("http://nx.example/", resolver=fake({}))
    with pytest.raises(UnsafeURLError):
        validate_url("http://empty.example/", resolver=fake({"empty.example": []}))


def test_valid_url_is_normalised_and_fragment_stripped():
    t = validate_url("HTTPS://Example.COM/a/b?x=1#frag", resolver=fake({"example.com": [PUBLIC]}))
    assert t.url == "https://example.com/a/b?x=1"
    assert (t.scheme, t.host, t.port, t.ips) == ("https", "example.com", 443, (PUBLIC,))


def test_non_default_allowed_port_kept_and_ipv4_preferred():
    t = validate_url("http://example.com:8080/", resolver=fake({"example.com": ["2606:4700:4700::1111", PUBLIC]}))
    assert t.url == "http://example.com:8080/" and t.port == 8080
    assert t.ips[0] == PUBLIC


def test_idna_host():
    t = validate_url("http://bücher.example/", resolver=fake({"xn--bcher-kva.example": [PUBLIC]}))
    assert t.host == "xn--bcher-kva.example"


def test_too_long_and_control_chars():
    with pytest.raises(UnsafeURLError):
        validate_url("http://example.com/" + "a" * 3000, resolver=fake({"example.com": [PUBLIC]}))
    with pytest.raises(UnsafeURLError):
        validate_url("http://example.com/\r\nHost: evil", resolver=fake({"example.com": [PUBLIC]}))


def test_allow_private_flag_is_explicit_opt_in():
    t = validate_url("http://127.0.0.1:5000/", allow_private=True)
    assert t.ips == ("127.0.0.1",)


@pytest.mark.parametrize("raw,expected", [
    ("https://WWW.Example.com/path?x=1", "www.example.com"),
    ("example.com", "example.com"),
    (" Example.COM. ", "example.com"),
    ("http://example.com:8080/x", "example.com"),
    ("bücher.de", "xn--bcher-kva.de"),
])
def test_normalize_domain_ok(raw, expected):
    assert normalize_domain(raw) == expected


@pytest.mark.parametrize("raw", ["", "localhost", "127.0.0.1", "[::1]", "a", "a..b", "-bad.com", "bad-.com", "x@y.com",
                                 "http://user:pw@example.com", "foo.local", "1.2.3.4", "exa mple.com", "a.123", "x" * 70 + ".com"])
def test_normalize_domain_rejects(raw):
    with pytest.raises(ValueError):
        normalize_domain(raw)


def test_host_matching():
    assert host_matches_domain("www.example.com", "example.com")
    assert host_matches_domain("blog.example.com", "example.com")
    assert host_matches_domain("example.com", "www.example.com")
    assert not host_matches_domain("notexample.com", "example.com")
    assert not host_matches_domain("example.com.evil.com", "example.com")
    assert same_site_host("www.example.com", "example.com")
    assert not same_site_host("blog.example.com", "example.com")


def test_clean_text():
    assert clean_text("  a \n\t b\x00 ", max_len=10, field="x") == "a b"
    with pytest.raises(ValueError):
        clean_text("", max_len=5, field="Name")
    with pytest.raises(ValueError):
        clean_text("abcdef", max_len=5, field="Name")
    assert clean_text("", max_len=5, allow_empty=True) == ""
