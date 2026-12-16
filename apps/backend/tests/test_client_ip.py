import pytest

from app.core.client_ip import parse_trusted_proxies, resolve_client_ip
from app.core.config import Settings

PROXY = parse_trusted_proxies("172.18.0.0/16, 10.0.0.5")


def test_header_ignored_when_no_proxy_is_trusted() -> None:
    assert resolve_client_ip("203.0.113.9", "1.2.3.4", []) == "203.0.113.9"


def test_header_ignored_from_untrusted_peer() -> None:
    assert resolve_client_ip("203.0.113.9", "1.2.3.4", PROXY) == "203.0.113.9"


def test_header_used_from_trusted_proxy() -> None:
    assert resolve_client_ip("172.18.0.2", "198.51.100.7", PROXY) == "198.51.100.7"


def test_spoofed_left_entries_are_ignored() -> None:
    # Client sent "6.6.6.6"; the proxy appended the real address.
    assert resolve_client_ip("172.18.0.2", "6.6.6.6, 198.51.100.7", PROXY) == "198.51.100.7"


def test_chain_of_trusted_hops_is_skipped() -> None:
    assert resolve_client_ip("172.18.0.2", "198.51.100.7, 10.0.0.5", PROXY) == "198.51.100.7"


@pytest.mark.parametrize("header", ["garbage", "198.51.100.7, nope", None, ""])
def test_malformed_or_missing_header_falls_back_to_peer(header: str | None) -> None:
    assert resolve_client_ip("172.18.0.2", header, PROXY) == "172.18.0.2"


def test_no_peer() -> None:
    assert resolve_client_ip(None, "1.2.3.4", PROXY) == "unknown"


@pytest.mark.parametrize("bad", ["*", "0.0.0.0/0x", "proxy.local"])
def test_invalid_trusted_proxy_config_is_rejected(bad: str) -> None:
    with pytest.raises(ValueError, match="TRUSTED_PROXY_IPS"):
        Settings(trusted_proxy_ips=bad, _env_file=None)
