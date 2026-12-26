"""
Which IP addresses count as the public internet. Shared by the model downloader and the agent's web tools, so both
refuse this computer and the local network in the same way.

IPv6 can carry an IPv4 address inside it. On IPv6-only and many mobile networks the resolver answers with NAT64
addresses (64:ff9b::/96, RFC 6052) for sites that only have IPv4: such an address is as public as the IPv4 address
inside, so that one is judged. 64:ff9b::7f00:1 is 127.0.0.1 and is refused; 64:ff9b::808:808 is 8.8.8.8 and is allowed.
"""

import ipaddress
from typing import Union

IPAddress = Union[ipaddress.IPv4Address, ipaddress.IPv6Address]

NAT64_PREFIX = ipaddress.ip_network("64:ff9b::/96")

DISALLOWED_CIDRS = [
    # IPv4
    ipaddress.ip_network("0.0.0.0/8"),          # Current network
    ipaddress.ip_network("10.0.0.0/8"),          # RFC 1918 Private
    ipaddress.ip_network("100.64.0.0/10"),       # RFC 6598 Carrier-Grade NAT
    ipaddress.ip_network("127.0.0.0/8"),         # RFC 1122 Loopback
    ipaddress.ip_network("169.254.0.0/16"),      # RFC 3927 Link-Local
    ipaddress.ip_network("172.16.0.0/12"),       # RFC 1918 Private
    ipaddress.ip_network("192.0.0.0/24"),        # RFC 6890 IETF Protocol Assignments
    ipaddress.ip_network("192.0.2.0/24"),        # RFC 5737 Documentation (TEST-NET-1)
    ipaddress.ip_network("192.168.0.0/16"),      # RFC 1918 Private
    ipaddress.ip_network("198.18.0.0/15"),       # RFC 2544 Benchmarking
    ipaddress.ip_network("198.51.100.0/24"),     # RFC 5737 Documentation (TEST-NET-2)
    ipaddress.ip_network("203.0.113.0/24"),      # RFC 5737 Documentation (TEST-NET-3)
    ipaddress.ip_network("224.0.0.0/4"),         # RFC 5771 Multicast
    ipaddress.ip_network("240.0.0.0/4"),         # RFC 1112 Reserved / Class E
    ipaddress.ip_network("255.255.255.255/32"),  # Broadcast
    # IPv6
    ipaddress.ip_network("::1/128"),             # Loopback
    ipaddress.ip_network("::/128"),              # Unspecified
    ipaddress.ip_network("64:ff9b:1::/48"),      # RFC 8215 Local-use NAT64 (the operator's own network)
    ipaddress.ip_network("100::/64"),            # Discard-Only Prefix
    ipaddress.ip_network("2001::/32"),           # Teredo tunnelling (carries an IPv4 address)
    ipaddress.ip_network("2001:db8::/32"),       # Documentation
    ipaddress.ip_network("2002::/16"),           # 6to4 tunnelling, deprecated (carries an IPv4 address)
    ipaddress.ip_network("fc00::/7"),            # Unique Local Unicast (ULA)
    ipaddress.ip_network("fe80::/10"),           # Link-Local Unicast
    ipaddress.ip_network("ff00::/8"),            # Multicast
]


def effective_address(ip: IPAddress) -> IPAddress:
    """The IPv4 address inside an IPv4-mapped or NAT64 address; any other address unchanged."""
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped:
            return ip.ipv4_mapped
        if ip in NAT64_PREFIX:
            return ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
    return ip


def is_ip_allowed(ip_str: str) -> bool:
    """True only for a globally routable, public address."""
    try:
        ip = effective_address(ipaddress.ip_address(ip_str.split("%")[0]))
    except ValueError:
        return False
    if (
        not ip.is_global
        or ip.is_loopback
        or ip.is_private
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    ):
        return False
    return not any(ip in net for net in DISALLOWED_CIDRS if net.version == ip.version)
