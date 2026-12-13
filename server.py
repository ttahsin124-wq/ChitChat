"""ChitChat server: multi-room chat over raw TCP sockets.

Wire protocol: one JSON object per line ("\\n"-delimited, UTF-8). Line framing fixes the
classic recv(1024) bug where two messages arrive glued together or one arrives split.

  client -> server   {"type":"nick","name":..}  (first line), then
                     {"type":"join","room":..}  /  {"type":"msg","text":..}
  server -> client   welcome | error | joined (+history) | msg | system (+users) | rooms

Every connection is wrapped in TLS (cert.pem + key.pem next to this file), so chat text never
crosses the network in plain text.

Run:  python server.py [host] [port]     (host 0.0.0.0 lets other machines on the LAN join)
"""
import json
import re
import socket
import ssl
import sys
import threading
import time
from collections import deque
from pathlib import Path

HERE = Path(__file__).parent
DEFAULT_ROOMS = ("lobby", "games", "study")
ROOM_RE = re.compile(r"[a-z0-9_-]{1,20}")
MAX_ROOMS = 24
MAX_LINE = 4096  # bytes per line; a longer line disconnects the client


def read(lines):
    """Next JSON object from a client stream; None means disconnect."""
    try:
        line = lines.readline(MAX_LINE + 1)
    except OSError:
        return None
    if not line or len(line) > MAX_LINE:
        return None
    try:
        msg = json.loads(line)
    except ValueError:
        return {}
    return msg if isinstance(msg, dict) else {}


class Client:
    def __init__(self, sock):
        self.sock, self.name, self.room = sock, None, None
        self._wlock = threading.Lock()  # stops two threads interleaving bytes of different messages

    def send(self, **msg):
        data = (json.dumps(msg) + "\n").encode()
        try:
            with self._wlock:
                self.sock.sendall(data)
        except OSError:
            pass  # client is gone; its own handler thread cleans up


class ChatServer:
    def __init__(self, host="127.0.0.1", port=55555):
        self.tls = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
        self.tls.load_cert_chain(HERE / "cert.pem", HERE / "key.pem")
        self.sock = socket.create_server((host, port))
        self.sock.settimeout(1)  # lets Ctrl+C through on Windows
        self.port = self.sock.getsockname()[1]
        self.lock = threading.Lock()
        self.clients = set()
        self.history = {room: deque(maxlen=50) for room in DEFAULT_ROOMS}

    def serve_forever(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except TimeoutError:
                continue
            except OSError:  # listening socket closed
                return
            threading.Thread(target=self.handle, args=(conn,), daemon=True).start()

    def handle(self, raw):
        # TLS handshake runs in this client's thread so a slow or bogus peer can't stall accept()
        raw.settimeout(10)
        try:
            sock = self.tls.wrap_socket(raw, server_side=True)
        except OSError:  # includes ssl.SSLError: plain-TCP client, bad cert, timeout
            raw.close()
            return
        sock.settimeout(None)
        me = Client(sock)
        lines = sock.makefile("rb")
        try:
            hello = read(lines)
            name = str(hello.get("name", "")).strip()[:16] if hello and hello.get("type") == "nick" else ""
            with self.lock:
                ok = bool(name) and not any(c.name.lower() == name.lower() for c in self.clients)
                if ok:
                    me.name = name
                    self.clients.add(me)
            if not ok:
                me.send(type="error", text="That name is taken" if name else "Please choose a name")
                return
            me.send(type="welcome", name=name)
            self.join(me, "lobby")
            while (msg := read(lines)) is not None:
                if msg.get("type") == "join":
                    self.join(me, str(msg.get("room", "")))
                elif msg.get("type") == "msg":
                    self.chat(me, str(msg.get("text", "")))
        finally:
            with self.lock:
                self.clients.discard(me)
            sock.close()
            if me.room:
                self.room_event(me.room, f"{me.name} left")
                self.broadcast_rooms()

    def join(self, me, room):
        room = room.strip().lower()
        if not ROOM_RE.fullmatch(room):
            return me.send(type="error", text="Room names use 1-20 letters, digits, - or _")
        with self.lock:
            if room == me.room:
                return
            if room not in self.history and len(self.history) >= MAX_ROOMS:
                return me.send(type="error", text="Room limit reached")
            old, me.room = me.room, room
            # sent under the lock so no room message can overtake it
            me.send(type="joined", room=room, history=list(self.history.setdefault(room, deque(maxlen=50))))
        if old:
            self.room_event(old, f"{me.name} left")
        self.room_event(room, f"{me.name} joined")
        self.broadcast_rooms()

    def chat(self, me, text):
        text = text.strip()[:500]
        if not text:
            return
        msg = {"type": "msg", "room": me.room, "from": me.name, "text": text, "ts": time.time()}
        with self.lock:
            self.history[me.room].append(msg)
            members = [c for c in self.clients if c.room == me.room]
        for c in members:
            c.send(**msg)

    def room_event(self, room, text):
        with self.lock:
            members = [c for c in self.clients if c.room == room]
        users = sorted(c.name for c in members)
        for c in members:
            c.send(type="system", room=room, text=text, users=users)

    def broadcast_rooms(self):
        with self.lock:
            counts = {room: 0 for room in self.history}
            for c in self.clients:
                if c.room:
                    counts[c.room] += 1
            everyone = list(self.clients)
        for c in everyone:
            c.send(type="rooms", rooms=counts)


if __name__ == "__main__":
    host = sys.argv[1] if len(sys.argv) > 1 else "127.0.0.1"
    port = int(sys.argv[2]) if len(sys.argv) > 2 else 55555
    server = ChatServer(host, port)
    print(f"ChitChat server listening on {host}:{server.port}  (Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
