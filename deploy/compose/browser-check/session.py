"""Runs in the Gateway's container, from browser-check.sh: a session on worker 1, on the page of site.py."""

import socket
import ssl
import sys
import time

import httpx

TLS = "/run/webrouter-tls"
WORKER = "https://browser-worker-1:9443"
SESSION = f"{WORKER}/session/browser-check-0001"


def until_done(worker: httpx.Client) -> str:
    """The page's text once its script has finished, or what there is after 20 s."""
    for _ in range(20):
        page = worker.post(f"{SESSION}/read", json={}).json()
        if page["title"] == "done":
            break
        time.sleep(1)
    return str(page["content"])


def free_again(worker: httpx.Client) -> bool:
    """Whether a new worker takes the ended one's place."""
    for _ in range(30):
        try:
            if worker.get(f"{WORKER}/healthz").status_code == 200:
                return True
        except httpx.TransportError:
            pass
        time.sleep(1)
    return False


def silent(udp: socket.socket) -> bool:
    try:
        udp.recv(100)
    except TimeoutError:
        return True
    return False


def main() -> int:
    context = ssl.create_default_context(cafile=f"{TLS}/ca.crt")
    context.load_cert_chain(f"{TLS}/tls.crt", f"{TLS}/tls.key")
    # The page's WebRTC is pointed here, the one place that shares a network with the worker.
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
        udp.connect(("browser-worker-1", 9443))
        here = udp.getsockname()[0]
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp, httpx.Client(verify=context, timeout=60) as worker:
        udp.bind((here, 3478))
        udp.settimeout(1)

        def status_of(url: str) -> object:
            return worker.post(f"{SESSION}/goto", json={"url": url}).json().get("status_code")

        def refused(url: str) -> bool:
            answer = worker.post(f"{SESSION}/goto", json={"url": url})
            return answer.status_code == 403 and "10.0.0." not in answer.text

        checks = {
            "a session opens": worker.post(SESSION, json={"timeout": 120}).status_code == 201,
            "a page without HTTPS loads": status_of(f"http://site.example.com/?{here}:3478") == 200,
        }
        text = until_done(worker)
        checks["the page's script reaches its own site"] = "own site: true" in text
        checks["the page's WebRTC call sends nothing"] = "called" in text and silent(udp)
        checks["a page is not sent on to a private name"] = refused("http://site.example.com/to/navigation")
        checks["a page does not frame a private name"] = refused("http://site.example.com/framed")
        checks["a page with HTTPS loads"] = status_of("https://one.one.one.one/") == 200
        checks["the session closes"] = worker.delete(SESSION).status_code == 204
        checks["the worker is free again"] = free_again(worker)
    failed = [name for name, passed in checks.items() if not passed]
    print("\n".join(f"FAIL: {name}" for name in failed) or f"ok: {len(checks)} checks of a real session")
    return bool(failed)


if __name__ == "__main__":
    sys.exit(main())
