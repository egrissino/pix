import ipaddress
import socket
import sys
from urllib.parse import urlsplit

LOCAL_HOSTNAMES = {"localhost", "localhost.localdomain", ""}

_allowed_hostnames: set[str] = set()
_allowed_ips: set[str] = set()
_lan_only = False
_installed = False


class EgressBlocked(PermissionError):
    pass


def _is_ip_literal(host: str) -> bool:
    try:
        ipaddress.ip_address(host.split("%")[0])
        return True
    except ValueError:
        return False


def _is_loopback(host: str) -> bool:
    try:
        return ipaddress.ip_address(host.split("%")[0]).is_loopback
    except ValueError:
        return False


def _is_local_network(host: str) -> bool:
    try:
        address = ipaddress.ip_address(host.split("%")[0])
    except ValueError:
        return False
    return address.is_private or address.is_link_local or address.is_multicast or address.is_loopback


def _resolve_allowed_hostnames() -> None:
    for hostname in _allowed_hostnames:
        try:
            _allowed_ips.update(str(info[4][0]) for info in socket.getaddrinfo(hostname, None))
        except socket.gaierror:
            pass


def _check_hostname(host: object) -> None:
    if host is None:
        return
    name = host.decode() if isinstance(host, bytes) else str(host)
    if name.lower() in LOCAL_HOSTNAMES or name in _allowed_hostnames or _is_ip_literal(name):
        return
    raise EgressBlocked(f"blocked name lookup for {name}")


def _check_connect(sock: socket.socket, address: object) -> None:
    if sock.family not in (socket.AF_INET, socket.AF_INET6):
        return
    host = str(address[0])
    if _is_loopback(host) or host in _allowed_ips or (_lan_only and _is_local_network(host)):
        return
    _resolve_allowed_hostnames()
    if host in _allowed_ips:
        return
    raise EgressBlocked(f"blocked outbound connection to {host}:{address[1]}")


def _audit(event: str, args: tuple) -> None:
    if event in ("socket.getaddrinfo", "socket.gethostbyname"):
        _check_hostname(args[0])
    elif event == "socket.connect":
        _check_connect(args[0], args[1])


def install_lan_only_guard() -> None:
    global _lan_only
    _lan_only = True
    install_egress_guard([])


def install_egress_guard(internal_service_urls: list[str]) -> None:
    global _installed
    for url in internal_service_urls:
        hostname = urlsplit(url).hostname
        if hostname and not _is_ip_literal(hostname):
            _allowed_hostnames.add(hostname)
        elif hostname:
            _allowed_ips.add(hostname)
    _resolve_allowed_hostnames()
    if not _installed:
        sys.addaudithook(_audit)
        _installed = True
