import ipaddress


def public_ip(address: str, error: str) -> str:
    """Return the canonical global unicast address, including mapped IPv4."""
    ip = ipaddress.ip_address(address)
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    if (not ip.is_global or ip.is_multicast or ip.is_reserved
            or (isinstance(ip, ipaddress.IPv6Address) and ip.is_site_local)):
        raise ValueError(error)
    return str(ip)
