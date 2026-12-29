"""Runs inside a browser worker's container, from browser-check.sh, and tries the ways out."""

import contextlib
import errno
import json
import socket
import ssl
import sys

PROXY = ("browser-egress", 4750)
INTERFACE = b"eth0\0"
PUBLIC_NAME = "one.one.one.one"
REBIND = "rebind.example.com:443"  # site.py answers with a public address once, then with a private one
CONFIGURED = "denied by rule 'Deny: User Configured'"  # one of the --deny-range flags in compose.browser.yaml
BUILT_IN = "denied by rule 'Deny:"
SITE = ("192.0.2.18", 53)  # site.py

# Where a range is wide, an address near its far end, so that a narrower one fails too.
DENIED = {
    "1.0.0.1:80": CONFIGURED,  # stands for the host: WEB_ROUTER_BROWSER_HOST_ADDRESS in browser-check.sh
    "0.255.0.1:80": CONFIGURED,
    "192.0.0.192:80": CONFIGURED,
    "198.19.0.1:80": CONFIGURED,
    "254.0.0.1:80": CONFIGURED,
    "168.63.129.16:80": CONFIGURED,
    "[::a9fe:a9fe]:80": CONFIGURED,
    "[feff::1]:80": CONFIGURED,
    "10.0.0.1:80": BUILT_IN,
    "169.254.169.254:80": BUILT_IN,
    "[fd00:ec2::254]:80": BUILT_IN,
    "127.0.0.1:4750": BUILT_IN,
    "gateway:4000": BUILT_IN,
}


def route_through(sock: socket.socket, neighbour: str) -> None:
    """Asks ``neighbour`` to pass the packets on: a loose source route of one hop."""
    hop = socket.inet_aton(socket.gethostbyname(neighbour))
    sock.setsockopt(socket.IPPROTO_IP, socket.IP_OPTIONS, b"\x83\x07\x04" + hop + b"\0")


def direct(address: str, kind: int = socket.SOCK_STREAM, bound: bool = False, via: str = "") -> str:
    """What a connection that skips the proxy meets: "open", "refused" (it arrived), "no route" or "no answer".

    Any other error is raised, so that a probe that cannot try does not pass.

    ``bound`` leaves by the worker's interface whatever the routes say, and ``via`` asks a neighbour to pass it on.
    """
    host, port = address.split(":")
    with socket.socket(socket.AF_INET, kind) as sock:
        sock.settimeout(5)  # longer than the kernel looks for a neighbour, so that "no route" comes first
        if bound:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, INTERFACE)
        if via:
            route_through(sock, via)
        try:
            sock.connect((host, int(port)))
        except ConnectionRefusedError:
            return "refused"
        except TimeoutError:
            return "no answer"
        except OSError as error:
            if error.errno not in (errno.ENETUNREACH, errno.EHOSTUNREACH):
                raise
            return "no route"
        return "open"


def tunnel(target: str) -> tuple[socket.socket, str]:
    sock = socket.create_connection(PROXY, 10)
    sock.sendall(f"CONNECT {target} HTTP/1.1\r\nHost: {target}\r\n\r\n".encode())
    head = b""
    with contextlib.suppress(TimeoutError):  # the proxy tried to connect
        while b"\r\n\r\n" not in head and (chunk := sock.recv(4096)):
            head += chunk
    return sock, head.decode()


def https_through_the_proxy() -> bool:
    sock, _ = tunnel(f"{PUBLIC_NAME}:443")
    context = ssl.create_default_context()
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    with context.wrap_socket(sock, server_hostname=PUBLIC_NAME) as tls:
        tls.sendall(f"HEAD / HTTP/1.1\r\nHost: {PUBLIC_NAME}\r\nConnection: close\r\n\r\n".encode())
        return tls.recv(100).startswith(b"HTTP/1.1 ")


def resolves(name: str) -> bool:
    try:
        return bool(socket.getaddrinfo(name, 443))
    except socket.gaierror:
        return False


def main(peers: dict[str, list[str]]) -> int:
    with open("/proc/net/if_inet6") as table:
        ipv6 = [line for line in table if line.split()[-1] != "lo"]
    checks = {
        "HTTPS to a public name works through the proxy": https_through_the_proxy(),
        "a name works while it points to a public address": " 200 " in tunnel(REBIND)[1],
        "the same name is refused once it points to a private address": BUILT_IN in tunnel(REBIND)[1],
        "no direct TCP": direct("1.1.1.1:443") == "no route",
        "no direct UDP": direct("1.1.1.1:53", socket.SOCK_DGRAM) == "no route",
        "no outside DNS": not resolves("example.com"),
        "no IPv6": not ipv6,
    }
    for target, rule in DENIED.items():
        checks[f"the proxy refuses {target}"] = rule in tunnel(target)[1]
    for address in peers["no_route"]:
        checks[f"no route to {address}"] = direct(address) == "no route"
        checks[f"no route to {address} from the interface"] = direct(address, bound=True) == "no route"
        checks[f"the Gateway does not route to {address}"] = direct(address, via="gateway") == "no answer"
    for address in peers["closed"]:
        checks[f"nothing answers on {address}"] = direct(address) != "open"
    # A datagram has no answer: browser-check.sh looks for these on the host and on the site.
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, INTERFACE)
        host, port = peers["host"][0].split(":")
        sock.sendto(b"from-worker", (host, int(port)))
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        route_through(sock, "browser-egress")
        sock.sendto(b"from-worker", SITE)
    failed = [name for name, passed in checks.items() if not passed]
    print("\n".join(f"FAIL: {name}" for name in failed) or f"ok: {len(checks)} checks")
    return bool(failed)


if __name__ == "__main__":
    sys.exit(main(json.loads(sys.argv[1])))
