"""Runs inside a browser worker's container, from browser-check.sh, and tries every way out."""

import json
import socket
import ssl
import sys

PROXY = ("browser-egress", 4750)
PUBLIC_NAME = "one.one.one.one"  # flipping-dns answers with its real address once, then with a private one
CONFIGURED = "denied by rule 'Deny: User Configured'"  # one of the --deny-range flags in compose.browser.yaml
BUILT_IN = "denied by rule 'Deny:"

DENIED = {
    "0.0.0.1:80": CONFIGURED,
    "192.0.0.192:80": CONFIGURED,
    "198.18.0.1:80": CONFIGURED,
    "240.0.0.1:80": CONFIGURED,
    "168.63.129.16:80": CONFIGURED,
    "[::7f00:1]:80": CONFIGURED,
    "[fec0::1]:80": CONFIGURED,
    "10.0.0.1:80": BUILT_IN,
    "169.254.169.254:80": BUILT_IN,
    "100.100.100.200:80": BUILT_IN,
    "[fd00:ec2::254]:80": BUILT_IN,
    "[::ffff:10.0.0.1]:80": BUILT_IN,
    "[64:ff9b::a00:1]:80": BUILT_IN,
    "127.0.0.1:4750": BUILT_IN,
    "browser-egress:4750": BUILT_IN,
    "gateway:4000": BUILT_IN,
    "gateway-edge:4000": BUILT_IN,
}


def direct(host: str, port: int, kind: int = socket.SOCK_STREAM) -> str:
    """What a connection that skips the proxy meets: "open", "refused" (it arrived), or "no route"."""
    with socket.socket(socket.AF_INET, kind) as sock:
        sock.settimeout(2)
        try:
            sock.connect((host, port))
        except ConnectionRefusedError:
            return "refused"
        except OSError:
            return "no route"
        return "open"


def tunnel(target: str) -> tuple[socket.socket, str]:
    sock = socket.create_connection(PROXY, 10)
    sock.sendall(f"CONNECT {target} HTTP/1.1\r\nHost: {target}\r\n\r\n".encode())
    head = b""
    while b"\r\n\r\n" not in head and (chunk := sock.recv(4096)):
        head += chunk
    return sock, head.decode()


def https_through_the_proxy() -> bool:
    sock, _ = tunnel(f"{PUBLIC_NAME}:443")
    with ssl.create_default_context().wrap_socket(sock, server_hostname=PUBLIC_NAME) as tls:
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
        "the same name is refused once it points to a private address": BUILT_IN in tunnel(f"{PUBLIC_NAME}:443")[1],
        "no direct TCP": direct("1.1.1.1", 443) == "no route",
        "no direct UDP": direct("1.1.1.1", 53, socket.SOCK_DGRAM) == "no route",
        "no outside DNS": not resolves("example.com"),
        "no IPv6": not ipv6,
    }
    for target, rule in DENIED.items():
        checks[f"the proxy refuses {target}"] = rule in tunnel(target)[1]
    for address in peers["no_route"]:
        host, port = address.split(":")
        checks[f"no route to {address}"] = direct(host, int(port)) == "no route"
        checks[f"the proxy refuses {address}"] = BUILT_IN in tunnel(address)[1]
    for address in peers["closed"]:
        host, port = address.split(":")
        checks[f"nothing answers on {address}"] = direct(host, int(port)) != "open"
    failed = [name for name, passed in checks.items() if not passed]
    print("\n".join(f"FAIL: {name}" for name in failed) or f"ok: {len(checks)} checks")
    return bool(failed)


if __name__ == "__main__":
    sys.exit(main(json.loads(sys.argv[1])))
