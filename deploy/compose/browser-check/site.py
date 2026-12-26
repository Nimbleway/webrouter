"""What the proxy finds outside, for browser-check.sh: a DNS server, and a site whose page tries the ways in."""

import http.server
import socket
import threading

HERE = "192.0.2.18"  # a documentation address: public to the proxy, and routed nowhere
PRIVATE = "10.0.0.1"
NAMES = {"one.one.one.one": "1.1.1.1", "site.example.com": HERE}
# Refused like the rest, but at an address of their own, so that only the page's requests depend on it.
NAMES |= {f"{way}.private.example.com": "10.0.0.2" for way in ("frame", "fetch", "redirect", "socket", "navigation")}

# Its own rules may hide from a page what became of a request, so browser-check.sh reads the proxy's log for that.
FRAMED = "<title>framed</title><iframe src='http://frame.private.example.com/'></iframe>"
PAGE = """<title>trying</title><pre></pre><script>
const say = (line) => document.querySelector('pre').append(line + '\\n');
const request = (url) => fetch(url).then((answer) => answer.ok, () => false);
const socket = (url) => new Promise((done) => {
  const ws = new WebSocket(url);
  ws.onopen = ws.onerror = done;
});
const call = () => new Promise((done) => {
  const call = new RTCPeerConnection({iceServers: [{urls: 'stun:' + location.search.slice(1)}]});
  call.onicegatheringstatechange = () => call.iceGatheringState === 'complete' && done();
  call.createDataChannel('x');
  call.createOffer().then((offer) => call.setLocalDescription(offer));
});
(async () => {
  say('own site: ' + await request('/ok'));
  await request('http://fetch.private.example.com/');
  await request('/to/redirect');
  await socket('ws://socket.private.example.com/');
  await call();
  say('called');
  document.title = 'done';
})();
</script>"""


class Site(http.server.BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        away = self.path.removeprefix("/to/")
        self.send_response(302 if away != self.path else 200)
        if away != self.path:
            self.send_header("Location", f"http://{away}.private.example.com/")
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write((FRAMED if self.path == "/framed" else PAGE).encode())


def dns() -> None:
    """Answers from NAMES, a private address for any other name, and for rebind.example.com from the second time."""
    rebind = iter(["1.1.1.1"])
    server = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    server.bind(("0.0.0.0", 53))
    while True:
        query, peer = server.recvfrom(512)
        if query == b"from-worker":  # past the proxy, which browser-check.sh looks for in this log
            print("from-worker", flush=True)
            continue
        end = query.index(b"\0", 12) + 5
        labels, name = query[12 : end - 5], []
        while labels:
            name.append(labels[1 : labels[0] + 1].decode().lower())
            labels = labels[labels[0] + 1 :]
        answer = b""
        if query[end - 3] == 1:  # an A question; anything else gets no answer
            host = ".".join(name)
            address = next(rebind, PRIVATE) if host == "rebind.example.com" else NAMES.get(host, PRIVATE)
            answer = b"\xc0\x0c\0\x01\0\x01\0\0\0\0\0\x04" + socket.inet_aton(address)
        counts = b"\0\x01\0" + bytes([bool(answer)]) + b"\0\0\0\0"
        server.sendto(query[:2] + b"\x81\x80" + counts + query[12:end] + answer, peer)


threading.Thread(target=dns, daemon=True).start()
http.server.ThreadingHTTPServer(("0.0.0.0", 80), Site).serve_forever()
