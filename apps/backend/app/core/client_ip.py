from ipaddress import IPv4Network, IPv6Network, ip_address, ip_network

Network = IPv4Network | IPv6Network


def parse_trusted_proxies(raw: str) -> list[Network]:
    """Parse a comma-separated list of IPs/CIDRs. Wildcards are rejected on purpose."""
    networks: list[Network] = []
    for item in (part.strip() for part in raw.split(",")):
        if not item:
            continue
        try:
            networks.append(ip_network(item, strict=False))
        except ValueError:
            raise ValueError(
                f"Invalid TRUSTED_PROXY_IPS entry {item!r}: use IP addresses or CIDR ranges."
            ) from None
    return networks


def _is_trusted(addr: str, trusted: list[Network]) -> bool:
    try:
        ip = ip_address(addr)
    except ValueError:
        return False
    return any(ip in net for net in trusted)


def resolve_client_ip(peer: str | None, forwarded_for: str | None, trusted: list[Network]) -> str:
    """Return the client IP, honouring X-Forwarded-For only from trusted proxies.

    The header is read right to left, skipping trusted proxy hops; the first
    untrusted address is the client. Anything the client itself put at the left
    of the header is never reached. If the peer is not a trusted proxy the header
    is ignored entirely.
    """
    if peer is None:
        return "unknown"
    if not forwarded_for or not _is_trusted(peer, trusted):
        return peer
    for hop in reversed([h.strip() for h in forwarded_for.split(",")]):
        try:
            ip_address(hop)
        except ValueError:
            return peer  # malformed header: do not guess
        if not _is_trusted(hop, trusted):
            return hop
    return peer
