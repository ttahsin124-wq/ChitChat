"""ChitChat web client: serves the 3D UI and bridges each browser tab to the chat server over TCP.

  browser --HTTP POST /login /send /logout--> client.py --TCP JSON lines--> server.py
  browser <--Server-Sent Events /events------ client.py <--TCP JSON lines-- server.py

Browsers cannot open raw TCP sockets, so this bridge holds one real TCP connection per tab.
Run:  python client.py [server_host] [server_port] [web_port]   then open http://127.0.0.1:8000
GET /preview?sid=..&url=.. fetches a web page's title and description for a link preview (public sites only).
Add --lan to let phones and laptops on the same Wi-Fi open it too: it then listens on every network
card and serves HTTPS with cert.pem/key.pem, so passwords don't cross the Wi-Fi in plain text.
"""
import ipaddress
import json
import secrets
import socket
import ssl
import sys
import urllib.error
import urllib.request
from html.parser import HTMLParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

LAN = "--lan" in sys.argv
ARGS = [a for a in sys.argv[1:] if a != "--lan"]
SERVER = (ARGS[0] if len(ARGS) > 0 else "127.0.0.1", int(ARGS[1]) if len(ARGS) > 1 else 55555)
WEB_PORT = int(ARGS[2]) if len(ARGS) > 2 else 8000
PAGE = Path(__file__).with_name("static") / "index.html"
# Trust only the server's own self-signed cert (pinning). Hostname checking is off because
# LAN users connect by IP; the pinned cert still proves we're talking to the real server.
TLS = ssl.create_default_context(cafile=Path(__file__).with_name("cert.pem"))
TLS.check_hostname = False
sessions = {}  # session id -> (tcp socket, line reader), one per browser tab


def error(text):
    return json.dumps({"error": text}).encode()


# ---- link previews: the bridge reads the page (the browser can't: other sites don't allow it) ----
def public_url(url):
    """True only for http(s) addresses whose host is on the public internet. Stops a message from making this
    computer open pages on itself (127.0.0.1) or the home network (192.168..., a router's admin page...)."""
    u = urlparse(url)
    if u.scheme not in ("http", "https") or not u.hostname:
        return False
    try:
        found = socket.getaddrinfo(u.hostname, u.port or (443 if u.scheme == "https" else 80), proto=socket.IPPROTO_TCP)
    except (OSError, ValueError):
        return False
    # shortcut: the name is looked up again when connecting, so a DNS answer that changes in between isn't caught;
    # pin the checked address when connecting if this ever faces untrusted users
    return all(ipaddress.ip_address(info[4][0].split("%")[0]).is_global for info in found)


class SafeRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not public_url(newurl):  # a public page may not bounce us onto a private address
            raise urllib.error.URLError("redirect to a private address")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


FETCH = urllib.request.build_opener(SafeRedirects)


class PageInfo(HTMLParser):
    """Collects <title> and the <meta> tags sites fill in for link previews (Open Graph)."""

    def __init__(self):
        super().__init__()
        self.meta, self.title, self.in_title = {}, "", False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "title":
            self.in_title = True
        elif tag == "meta" and a.get("content"):
            self.meta.setdefault((a.get("property") or a.get("name") or "").lower(), a["content"])

    def handle_endtag(self, tag):
        self.in_title = self.in_title and tag != "title"

    def handle_data(self, data):
        if self.in_title:
            self.title += data


def parse_preview(html):
    page = PageInfo()
    page.feed(html)
    title = (page.meta.get("og:title") or page.title).strip()
    if not title:
        return None
    return {"title": " ".join(title.split())[:120], "site": page.meta.get("og:site_name", "")[:60],
            "description": " ".join((page.meta.get("og:description") or page.meta.get("description") or "").split())[:240]}


previews = {}  # url -> preview (or None), so each page is fetched once


def link_preview(url):
    if url in previews:
        return previews[url]
    if len(previews) > 500:
        previews.clear()
    info = None
    if public_url(url):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "ChitChat-link-preview", "Accept": "text/html"})
            with FETCH.open(req, timeout=6) as r:
                if "html" in r.headers.get("Content-Type", ""):
                    info = parse_preview(r.read(300_000).decode(r.headers.get_content_charset() or "utf-8", "replace"))
        except (OSError, ValueError):  # unreachable, too slow, refused: no preview now, but try again next time
            return None
    previews[url] = info  # remembered: a real answer, or a page that has nothing to show
    return info


class Bridge(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass  # keep the console quiet

    def reply(self, code, body=b"", ctype="application/json"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        url = urlparse(self.path)
        if url.path == "/":
            self.reply(200, PAGE.read_bytes(), "text/html; charset=utf-8")
        elif url.path == "/events":
            self.events(parse_qs(url.query).get("sid", [""])[0])
        elif url.path == "/preview":  # only for signed-in tabs, so other web pages can't use this bridge to fetch
            q = parse_qs(url.query)
            if q.get("sid", [""])[0] not in sessions:
                return self.reply(404, error("unknown session"))
            info = link_preview(q.get("url", [""])[0][:2000])
            if info:
                self.reply(200, json.dumps(info).encode())
            else:
                self.reply(204)
        else:
            self.reply(404, error("not found"))

    def do_POST(self):
        url = urlparse(self.path)
        sid = parse_qs(url.query).get("sid", [""])[0]
        size = int(self.headers.get("Content-Length") or 0)
        if size > 65536:  # one file piece (48 KB of base64) plus a little JSON fits; the server checks again
            return self.reply(413, error("too large"))
        try:
            body = json.loads(self.rfile.read(size) or b"{}")
        except ValueError:
            return self.reply(400, error("bad json"))
        if not isinstance(body, dict):
            body = {}
        if url.path == "/login":
            return self.login(body)
        if sid not in sessions:
            return self.reply(404, error("Session ended - refresh the page"))
        sock = sessions[sid][0]
        try:
            if url.path == "/send":
                sock.sendall((json.dumps(body) + "\n").encode())
            elif url.path == "/logout":
                sessions.pop(sid, None)
                sock.shutdown(socket.SHUT_RDWR)  # wakes the /events reader so it cleans up
        except OSError:
            return self.reply(502, error("Lost connection to chat server"))
        self.reply(204)

    def login(self, body):
        sock = None
        try:
            sock = TLS.wrap_socket(socket.create_connection(SERVER, timeout=5))
            hello = {"type": body.get("mode") if body.get("mode") in ("register", "reset") else "login",
                     "email": str(body.get("email", "")), "password": str(body.get("password", "")),
                     "name": str(body.get("name", "")), "code": str(body.get("code", ""))}
            sock.sendall((json.dumps(hello) + "\n").encode())
            lines = sock.makefile("rb")
            first = json.loads(lines.readline() or b"{}")
        except ssl.SSLCertVerificationError:
            return self.reply(502, error("Server's TLS certificate doesn't match cert.pem - copy the server's cert.pem here"))
        except (OSError, ValueError):
            if sock:
                sock.close()
            return self.reply(502, error(f"Can't reach the chat server at {SERVER[0]}:{SERVER[1]}"))
        if first.get("type") != "welcome":
            sock.close()
            return self.reply(400, error(first.get("text", "Login refused")))
        sock.settimeout(None)
        sid = secrets.token_urlsafe(16)
        sessions[sid] = (sock, lines)
        self.reply(200, json.dumps({"sid": sid, "name": first["name"],
                                    "recovery_code": first.get("recovery_code")}).encode())

    def events(self, sid):
        if sid not in sessions:
            return self.reply(404, error("unknown session"))
        sock, lines = sessions[sid]
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        try:
            for line in lines:  # each server line is already one JSON event
                self.wfile.write(b"data: " + line.rstrip(b"\r\n") + b"\n\n")
                self.wfile.flush()
        except OSError:
            pass  # tab closed or server gone
        finally:
            sessions.pop(sid, None)
            sock.close()


class LanServer(ThreadingHTTPServer):
    """The bridge over HTTPS, for other devices on the LAN."""
    web_tls = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)

    def finish_request(self, request, client_address):
        # TLS handshake runs in the request's own thread so one slow phone can't stall the others
        request.settimeout(10)
        try:
            tls = self.web_tls.wrap_socket(request, server_side=True)
        except OSError:  # plain http://, or the visitor refused the self-signed cert
            return
        with tls:
            tls.settimeout(None)  # /events stays open for as long as the tab does
            super().finish_request(tls, client_address)


def lan_ip():
    """This computer's address on the local network (connecting UDP sends no packet; it only picks a route)."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("10.255.255.255", 1))
            return s.getsockname()[0]
        except OSError:
            return "127.0.0.1"


if __name__ == "__main__":
    if LAN:
        LanServer.web_tls.load_cert_chain(Path(__file__).with_name("cert.pem"), Path(__file__).with_name("key.pem"))
        web = LanServer(("0.0.0.0", WEB_PORT), Bridge)
        print(f"ChitChat web client on the LAN: open https://{lan_ip()}:{WEB_PORT} on any device on this Wi-Fi\n"
              f"  (the browser warns about the self-signed certificate: choose Advanced -> Proceed)   "
              f"chat server {SERVER[0]}:{SERVER[1]}")
    else:
        web = ThreadingHTTPServer(("127.0.0.1", WEB_PORT), Bridge)
        print(f"ChitChat web client: open http://127.0.0.1:{WEB_PORT}   (chat server {SERVER[0]}:{SERVER[1]})")
    try:
        web.serve_forever()
    except KeyboardInterrupt:
        pass
