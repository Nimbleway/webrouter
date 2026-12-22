"""A pinned request against a real TLS server: each name's certificate is checked, even at one shared address."""

from __future__ import annotations

import asyncio
import datetime
import ssl
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx
import pytest

from web_router.routing.url_targets import Target

x509 = pytest.importorskip("cryptography.x509")
from cryptography.hazmat.primitives import hashes, serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import ec  # noqa: E402
from cryptography.x509.oid import NameOID  # noqa: E402

GOOD, OTHER, LOCAL = "good.test", "other.test", "127.0.0.1"


def _certificate(folder: Path) -> tuple[Path, Path]:
    """A self-signed certificate valid for :data:`GOOD` only, and its key."""
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, GOOD)])
    now = datetime.datetime.now(datetime.UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=1))
        .not_valid_after(now + datetime.timedelta(hours=1))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(GOOD)]), critical=False)
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )
    cert_path, key_path = folder / "cert.pem", folder / "key.pem"
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(
        key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    )
    return cert_path, key_path


class _Ok(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"  # keeps the connection open unless the client asks to close it

    def do_GET(self) -> None:
        self.send_response(200)
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"ok")

    def log_message(self, *args: object) -> None:
        pass


@pytest.fixture
def server(tmp_path: Path) -> Iterator[tuple[int, ssl.SSLContext]]:
    """A local TLS server for :data:`GOOD`, and a client context that trusts its certificate."""
    cert, key = _certificate(tmp_path)
    serving = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    serving.load_cert_chain(cert, key)
    httpd = ThreadingHTTPServer((LOCAL, 0), _Ok)
    httpd.socket = serving.wrap_socket(httpd.socket, server_side=True)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield httpd.server_address[1], ssl.create_default_context(cafile=str(cert))
    httpd.shutdown()
    httpd.server_close()


def _request(name: str, port: int) -> httpx.Request:
    url, headers, extensions = Target(url=f"https://{name}:{port}/", host=name, address=LOCAL).pinned()
    return httpx.Request("GET", url, headers=headers, extensions=extensions)


def test_a_second_name_at_the_same_address_has_its_own_certificate_checked(
    server: tuple[int, ssl.SSLContext],
) -> None:
    port, trust = server
    with httpx.Client(verify=trust) as client:
        assert client.send(_request(GOOD, port)).text == "ok"
        with pytest.raises(httpx.ConnectError, match="certificate"):
            client.send(_request(OTHER, port))


def test_the_async_client_checks_a_second_names_certificate_too(server: tuple[int, ssl.SSLContext]) -> None:
    port, trust = server

    async def both() -> None:
        async with httpx.AsyncClient(verify=trust) as client:
            assert (await client.send(_request(GOOD, port))).text == "ok"
            with pytest.raises(httpx.ConnectError, match="certificate"):
                await client.send(_request(OTHER, port))

    asyncio.run(both())
