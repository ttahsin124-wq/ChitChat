"""ChitChat server: multi-room chat over raw TCP sockets.

Wire protocol: one JSON object per line ("\\n"-delimited, UTF-8). Line framing fixes the
classic recv(1024) bug where two messages arrive glued together or one arrives split.

  client -> server   {"type":"register","email":..,"password":..,"name":..}
                     or {"type":"login","email":..,"password":..}
                     or {"type":"reset","email":..,"code":..,"password":..}  (forgot password; first line), then
                     {"type":"join","room":..,"password"?}  /  {"type":"msg","text":..}
                     (joining a new room makes it, owned by you; a password makes it private)
                     {"type":"dm","to":..,"text":..}  /  {"type":"dm_open","with":..}  (private messages)
                     msg and dm may add "reply_to": id of the message they answer
                     {"type":"typing"}  or  {"type":"typing","to":..}
                     {"type":"edit","id":..,"text":..}  /  {"type":"delete","id":..}  (own messages only)
                     {"type":"search","q":..}  (find people by name)
                     {"type":"react","id":..,"emoji":..}  (toggle an emoji reaction)
                     {"type":"read","with":..}  (I've read that person's private messages)
                     {"type":"change_password","old":..,"new":..}  /  {"type":"new_code","password":..}
                     {"type":"file_start","name":..,"mime":..,"size":..,"to"?,"reply_to"?}, then
                     {"type":"file_chunk","data":<base64 piece>} ... then {"type":"file_end"}  (share a file)
                     {"type":"file_get","id":..}  (download one; it comes back as file_part pieces)
                     {"type":"kick","user":..}  /  {"type":"mute","user":..,"on":true|false}  (room owner only)
                     {"type":"invite","user":..}  (room owner adds someone to a private room)
                     {"type":"room_password","password":..}  /  {"type":"room_delete"}  (room owner only)
                     {"type":"find","q":..,"with"?}  (search messages in my room, or my private chat with someone)
                     {"type":"pin","id":..}  (pin a message to the top of its chat; again to unpin)
                     {"type":"group","name":..,"members":[names]}  (group chat: only its members see it)
                     {"type":"poll","question":..,"options":[2-6],"to"?}  /  {"type":"vote","id":..,"choice":index}
                     {"type":"ping","t":..}  (heartbeat: the server echoes t back so the client can time the round trip)
                     {"type":"stats"}  (server numbers: who's online, traffic, uptime)
                     {"type":"forward","id":..,"to":"#room" or a name}  (send a copy of a message elsewhere)
                     {"type":"leave"}  (leave the private room or group I'm in for good)
                     {"type":"color","color":one of COLORS}  /  {"type":"block","user":..,"on":true|false}
                     {"type":"picture","data":<base64 JPEG, or "" to remove>}  (profile picture)
                     {"type":"call","to":..,"data":{..}}  (voice call setup: passed to that person as-is)
                     msg, dm and file_start may add "ttl": one of TTLS seconds (a disappearing message)
                     {"type":"older","with"?,"before":id}  (50 more messages older than `before`, scrolling up)
                     {"type":"seen","id":..}  (who has seen this room message)
                     {"type":"star","id":..}  (save a message for later; again to unsave)
                     {"type":"schedule","text":..,"at":<Unix time, within 7 days>,"to"?}  /  {"type":"unschedule","id":..}
                     {"type":"export","with"?}  (every message of my room, or my private chat with someone)
                     {"type":"gcall","on":true|false}  (join the voice call of the group I'm in, or leave it; its
                     setup goes through "call" with "g": the group, between people in that call only)
                     {"type":"pubkey","key":<base64 P-256 public key>}  (end-to-end encryption: dm_history
                     then carries the other person's key; encrypted private texts start with "e2e:")
  server -> client   welcome | error | joined (+history) | msg | system (+users) | rooms | dm | dm_history | typing | edited | deleted | search_results | reactions
                     | presence (someone came online / went offline, with last_seen) | read (by: who read my private messages)
                     | account (ok, text, maybe a new recovery code: answers change_password / new_code)
                     | file_part (id, data, last) | locked (room needs its password) | muted (room, muted names)
                     | invited (room, by) | found (q, results) | pinned (key: room or "dm:a|b", message or null)
                     | poll (id, votes: a list of names per option) | pong (t, echoed from ping)
                     | stats (online, connections, accounts, messages, rooms, bytes_in, bytes_out, uptime)
                     | unread (room: a new message in a room I'm not in) | colors ({name: color}) | blocked (names)
                     | pictures ({name: base64 JPEG, or null once removed}) | call (from, data)
                     | announce (text: typed by whoever runs the server, see CONSOLE below)
                     | mention (room, from, text: someone wrote @me in a room I'm not in) | older (key, messages)
                     | seen_by (id, names) | saved (messages I saved, each with where: "#room" or a name)
                     | scheduled (items: my messages waiting to be sent) | export (key, messages) | gcall (room, members)
                     (rooms also carries unread: {room: count})

Every connection is wrapped in TLS (cert.pem + key.pem next to this file), so chat text never
crosses the network in plain text.

Run:  python server.py [host] [port]     (host 0.0.0.0 lets other machines on the LAN join)

CONSOLE: while it runs, type in the server's terminal: help | who | rooms | stats | say <text> | kick <name>
"""
import base64
import json
import types
import re
import socket
import ssl
import sys
import threading
import time
from collections import deque
from pathlib import Path

from db import Database

HERE = Path(__file__).parent
DEFAULT_ROOMS = ("lobby", "games", "study")
REACTIONS = ("👍", "❤️", "😂", "😮", "😢", "🔥")  # the only emoji the server accepts as reactions
ROOM_RE = re.compile(r"[a-z0-9_-]{1,20}")
NAME_RE = re.compile(r"[A-Za-z0-9_-]{1,16}")
EMAIL_RE = re.compile(r"[^@\s]{1,64}@[^@\s]+\.[^@\s]{2,}")
MAX_ROOMS = 24
MAX_LINE = 65536  # bytes per line; a longer line disconnects the client
MAX_FILE = 2 * 1024 * 1024  # biggest file people can share (2 MB)
CHUNK = 48_000  # files travel as base64 text in pieces this long, each one JSON line under MAX_LINE
COLORS = ("#aa88ff", "#ff7eb6", "#6ec8ff", "#5fd69a", "#f2c94c", "#ff9a5c", "#3ccfcf", "#ff6b6b")  # avatar colors
PUBKEY_RE = re.compile(r"[A-Za-z0-9+/]{80,120}={0,2}")  # a raw P-256 public key is 65 bytes = 88 base64 characters
MAX_PICTURE = 32 * 1024  # profile pictures arrive already shrunk to 128x128 by the page
TTLS = (30, 300, 3600, 86400)  # disappearing messages: 30 s, 5 min, 1 hour or 1 day
MAX_SCHEDULED, SCHEDULE_AHEAD = 20, 7 * 86400  # per person: at most 20 waiting, at most a week ahead
MAX_GCALL = 6  # a group call is a mesh (everyone connects to everyone), so it stays small
MENTION_RE = re.compile(r"@([A-Za-z0-9_-]{1,16})")
RATE_COUNT, RATE_WINDOW = 5, 5.0  # anti-spam: at most 5 messages (or files) per person every 5 seconds


def read(lines, me=None):
    """Next JSON object from a client stream; None means disconnect. Counts the bytes into `me`."""
    try:
        line = lines.readline(MAX_LINE + 1)
    except OSError:
        return None
    if me:
        me.bytes_in += len(line)
    if not line or len(line) > MAX_LINE:
        return None
    try:
        msg = json.loads(line)
    except ValueError:
        return {}
    return msg if isinstance(msg, dict) else {}


def as_int(value):
    """A message id from the client, or None if it isn't a whole number."""
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def clip(text, private):
    """A message's text, cut to 500 characters. Encrypted private texts ("e2e:" + base64) are longer
    than what they say, so they may use up to 4000 (500 characters of text, encrypted, fit)."""
    text = text.strip()
    return text[:4000] if private and text.startswith("e2e:") else text[:500]


def ttl_of(msg):
    """The disappearing-message time a client asked for, or None (kept forever)."""
    ttl = as_int(msg.get("ttl"))
    return ttl if ttl in TTLS else None


def dm_key(a, b):
    """Private conversations are stored like a room whose name no real room can have."""
    return "dm:" + "|".join(sorted([a.lower(), b.lower()]))


class Client:
    def __init__(self, sock):
        self.sock, self.name, self.email, self.room = sock, None, None, None
        self.replaced = False  # True when the same account signed in again somewhere else
        self.upload = None  # the file this client is sending us right now, piece by piece
        self.sent = deque()  # when this client's recent messages arrived, for the rate limit
        self.bytes_in = self.bytes_out = 0  # traffic on this connection (JSON lines, before TLS adds its bytes)
        self._wlock = threading.Lock()  # stops two threads interleaving bytes of different messages

    def allow(self):
        """Rate limit (a sliding window): True if this message is allowed, False if it's too many too fast."""
        now = time.monotonic()
        while self.sent and now - self.sent[0] > RATE_WINDOW:
            self.sent.popleft()  # forget messages older than the window
        if len(self.sent) >= RATE_COUNT:
            return False
        self.sent.append(now)
        return True

    def send(self, **msg):
        data = (json.dumps(msg) + "\n").encode()
        try:
            with self._wlock:
                self.sock.sendall(data)
                self.bytes_out += len(data)
        except OSError:
            pass  # client is gone; its own handler thread cleans up


class ChatServer:
    def __init__(self, host="127.0.0.1", port=55555, db_path=HERE / "chitchat.db"):
        self.db = Database(db_path)
        self.tls = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
        self.tls.load_cert_chain(HERE / "cert.pem", HERE / "key.pem")
        self.sock = socket.create_server((host, port))
        self.sock.settimeout(1)  # lets Ctrl+C through on Windows
        self.port = self.sock.getsockname()[1]
        self.lock = threading.Lock()
        self.clients = set()
        self.started = time.time()
        self.connections = 0  # every TLS connection since the server started
        self.old_traffic = [0, 0]  # bytes in / out of connections that have closed
        self.gcalls = {}  # group -> names of the people in its voice call right now
        for room in DEFAULT_ROOMS:
            self.db.add_room(room)
        self.rooms = self.db.room_names()  # every room ever created, kept across restarts

    def serve_forever(self):
        threading.Thread(target=self.sweep, daemon=True).start()
        while True:
            try:
                conn, _ = self.sock.accept()
            except TimeoutError:
                continue
            except OSError:  # listening socket closed
                return
            threading.Thread(target=self.handle, args=(conn,), daemon=True).start()

    def sweep(self):
        """Once a second, delete disappearing messages whose time is up, for everyone who has them on screen."""
        while True:
            time.sleep(1)
            for msg_id, key in self.db.expired(time.time()):
                self.db.delete_message(msg_id)
                for c in self.audience(key):
                    c.send(type="deleted", id=msg_id)
            self.deliver_scheduled()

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
        with self.lock:
            self.connections += 1
        try:
            email, name, problem = self.authenticate(read(lines, me))
            if problem:
                time.sleep(1)  # slows down anyone guessing passwords
                me.send(type="error", text=problem)
                return
            me.email = email
            self.sign_in(me, name)
            # recovery_code is shown once: for a new account, an older one without a code, or after a reset
            me.send(type="welcome", name=name, recovery_code=self.db.new_recovery_code(email))
            me.send(type="colors", colors=self.db.colors())
            # shortcut: everyone's picture at sign-in (~10 KB each) is fine for a class-sized server; fetch on demand if it grows
            me.send(type="pictures", pictures={n: base64.b64encode(p).decode() for n, p in self.db.pictures().items()})
            me.send(type="blocked", names=self.db.blocked_by(name))
            self.send_saved(me)
            self.send_scheduled(me)
            with self.lock:
                calls = [(room, sorted(names, key=str.lower)) for room, names in self.gcalls.items()]
            for room, names in calls:  # group calls already going on in my groups
                if self.can_see(me, room):
                    me.send(type="gcall", room=room, members=names)
            self.join(me, "lobby")
            self.announce(name)
            while (msg := read(lines, me)) is not None:
                if msg.get("type") in ("msg", "dm", "file_start", "poll", "forward", "picture", "schedule") and not me.allow():
                    me.send(type="error", text=f"Slow down: at most {RATE_COUNT} messages every {RATE_WINDOW:g} seconds")
                    continue
                if msg.get("type") == "ping":
                    me.send(type="pong", t=msg.get("t"))
                elif msg.get("type") == "stats":
                    self.stats(me)
                elif msg.get("type") == "join":
                    self.join(me, str(msg.get("room", "")), str(msg.get("password") or ""))
                elif msg.get("type") == "msg":
                    self.chat(me, str(msg.get("text", "")), as_int(msg.get("reply_to")), ttl=ttl_of(msg))
                elif msg.get("type") == "dm":
                    self.direct(me, str(msg.get("to", "")), str(msg.get("text", "")), as_int(msg.get("reply_to")),
                                ttl=ttl_of(msg))
                elif msg.get("type") == "dm_open":
                    self.open_dm(me, str(msg.get("with", "")))
                elif msg.get("type") == "typing":
                    self.typing(me, str(msg["to"]) if msg.get("to") else None)
                elif msg.get("type") == "edit":
                    self.edit(me, as_int(msg.get("id")), str(msg.get("text", "")))
                elif msg.get("type") == "delete":
                    self.delete(me, as_int(msg.get("id")))
                elif msg.get("type") == "search":
                    self.search(me, str(msg.get("q", "")))
                elif msg.get("type") == "react":
                    self.react(me, as_int(msg.get("id")), str(msg.get("emoji", "")))
                elif msg.get("type") == "read":
                    self.mark_read(me, str(msg.get("with", "")))
                elif msg.get("type") == "change_password":
                    self.change_password(me, str(msg.get("old", "")), str(msg.get("new", "")))
                elif msg.get("type") == "new_code":
                    self.new_code(me, str(msg.get("password", "")))
                elif msg.get("type") == "file_start":
                    self.file_start(me, msg)
                elif msg.get("type") == "file_chunk":
                    self.file_chunk(me, str(msg.get("data", "")))
                elif msg.get("type") == "file_end":
                    self.file_end(me)
                elif msg.get("type") == "file_get":
                    self.file_get(me, as_int(msg.get("id")))
                elif msg.get("type") == "kick":
                    self.kick(me, str(msg.get("user", "")))
                elif msg.get("type") == "mute":
                    self.mute(me, str(msg.get("user", "")), msg.get("on") is True)
                elif msg.get("type") == "invite":
                    self.invite(me, str(msg.get("user", "")))
                elif msg.get("type") == "room_password":
                    self.room_password(me, str(msg.get("password", "")))
                elif msg.get("type") == "room_delete":
                    self.delete_room(me)
                elif msg.get("type") == "find":
                    self.find(me, str(msg.get("q", "")), str(msg.get("with") or ""))
                elif msg.get("type") == "schedule":
                    self.schedule(me, str(msg.get("text", "")), str(msg.get("to") or ""), msg.get("at"))
                elif msg.get("type") == "unschedule":
                    self.db.delete_scheduled(as_int(msg.get("id")), me.name)
                    self.send_scheduled(me)
                elif msg.get("type") == "export":
                    self.export(me, str(msg.get("with") or ""))
                elif msg.get("type") == "gcall":
                    self.group_call(me, msg.get("on") is True)
                elif msg.get("type") == "older":
                    self.older(me, str(msg.get("with") or ""), as_int(msg.get("before")))
                elif msg.get("type") == "seen":
                    self.seen_by(me, as_int(msg.get("id")))
                elif msg.get("type") == "star":
                    self.star(me, as_int(msg.get("id")))
                elif msg.get("type") == "pin":
                    self.pin(me, as_int(msg.get("id")))
                elif msg.get("type") == "group":
                    members = msg.get("members")
                    self.make_group(me, str(msg.get("name", "")), members if isinstance(members, list) else [])
                elif msg.get("type") == "poll":
                    options = msg.get("options")
                    self.make_poll(me, str(msg.get("question", "")), options if isinstance(options, list) else [],
                                   str(msg.get("to") or ""))
                elif msg.get("type") == "forward":
                    self.forward(me, as_int(msg.get("id")), str(msg.get("to", "")))
                elif msg.get("type") == "leave":
                    self.leave(me)
                elif msg.get("type") == "color":
                    self.set_color(me, str(msg.get("color", "")))
                elif msg.get("type") == "call":
                    self.relay_call(me, str(msg.get("to", "")), msg.get("data"))
                elif msg.get("type") == "pubkey":
                    key = str(msg.get("key", ""))
                    if PUBKEY_RE.fullmatch(key):
                        self.db.set_pubkey(me.name, key)
                    else:
                        me.send(type="error", text="That encryption key isn't valid")
                elif msg.get("type") == "picture":
                    self.set_picture(me, str(msg.get("data", "")))
                elif msg.get("type") == "block":
                    self.block(me, str(msg.get("user", "")), msg.get("on") is True)
                elif msg.get("type") == "vote":
                    self.vote(me, as_int(msg.get("id")), as_int(msg.get("choice")))
        finally:
            with self.lock:
                self.clients.discard(me)
                self.old_traffic[0] += me.bytes_in
                self.old_traffic[1] += me.bytes_out
            sock.close()
            if me.name:
                self.leave_gcalls(me.name)  # a new session (if any) starts outside the call
            if me.name and not me.replaced:  # really gone (not just moved to a newer session)
                self.db.set_last_seen(me.name, time.time())
                self.announce(me.name)
            if me.room:
                self.db.mark_room_read(me.name, me.room)
                if not me.replaced:  # a replaced session's user is still here in the new one
                    self.room_event(me.room, f"{me.name} left")
                self.broadcast_rooms()

    def authenticate(self, hello):
        """First message must be login, register or reset. Returns (email, name, None) or (None, None, problem)."""
        if not hello or hello.get("type") not in ("login", "register", "reset"):
            return None, None, "Please sign in"
        email = str(hello.get("email", "")).strip().lower()
        password = str(hello.get("password", ""))
        if hello["type"] == "login":
            name = self.db.check_login(email, password)
            return (email, name, None) if name else (None, None, "Wrong email or password")
        if not 8 <= len(password) <= 128:
            return None, None, "Password must be 8-128 characters"
        if hello["type"] == "reset":  # forgot password: the recovery code proves it's your account
            name = self.db.reset_with_code(email, str(hello.get("code", "")), password)
            return (email, name, None) if name else (None, None, "Wrong email or recovery code")
        name = str(hello.get("name", "")).strip()
        if not EMAIL_RE.fullmatch(email) or len(email) > 254:
            return None, None, "Please enter a valid email"
        if not NAME_RE.fullmatch(name):
            return None, None, "Names use 1-16 letters, digits, _ or -"
        problem = self.db.create_user(email, name, password)
        return (None, None, problem) if problem else (email, name, None)

    def sign_in(self, me, name):
        """Add this connection. If the account was already signed in elsewhere, sign that one out."""
        me.name = name
        with self.lock:
            old = next((c for c in self.clients if c.name == name), None)
            self.clients.add(me)
        if old:
            old.replaced = True
            old.send(type="error", text="You signed in somewhere else", replaced=True)
            try:
                old.sock.shutdown(socket.SHUT_RDWR)  # its own thread sees the close and cleans up
            except OSError:
                pass

    # ---- account settings: both need the current password, so a borrowed open laptop can't take over ----
    def password_ok(self, me, password):
        if self.db.check_login(me.email, password):
            return True
        time.sleep(1)  # slows down guessing
        me.send(type="account", ok=False, text="Your current password is wrong")
        return False

    def change_password(self, me, old, new):
        if not 8 <= len(new) <= 128:
            return me.send(type="account", ok=False, text="New password must be 8-128 characters")
        if self.password_ok(me, old):
            self.db.set_password(me.email, new)
            me.send(type="account", ok=True, text="Password changed")

    def new_code(self, me, password):
        if self.password_ok(me, password):
            me.send(type="account", ok=True, text="New recovery code made; the old one no longer works",
                    code=self.db.replace_recovery_code(me.email))

    def join(self, me, room, password=""):
        """Enter a room. A room that doesn't exist yet is made, owned by `me`; a password makes it private."""
        room = room.strip().lower()
        if not ROOM_RE.fullmatch(room):
            return me.send(type="error", text="Room names use 1-20 letters, digits, - or _")
        existed = room in self.rooms
        if existed and room != me.room and not self.may_enter(me, room, password):  # outside the lock: may sleep
            return
        if not existed and password and not 4 <= len(password) <= 128:
            return me.send(type="error", text="Room passwords must be 4-128 characters")
        with self.lock:
            if room == me.room:
                return
            if room not in self.rooms:
                if len(self.rooms) >= MAX_ROOMS:
                    return me.send(type="error", text="Room limit reached")
                self.rooms.append(room)
                self.db.add_room(room, me.name, password or None)
            elif not existed:  # someone made it a moment ago, so its password wasn't checked
                return me.send(type="error", text=f"#{room} was just made by someone else; click it to join")
            old, me.room = me.room, room
            for seen in (old, room):  # everything in the room I leave and the one I enter counts as read
                if seen:
                    self.db.mark_room_read(me.name, seen)
            # sent under the lock so no room message can overtake it
            history = [{"type": "msg", "room": room, **m} for m in self.load(room)]
            me.send(type="joined", room=room, history=history, owner=self.db.room_info(room)[0],
                    muted=self.db.muted_in(room), pinned=self.quote(room, self.db.pinned(room)))
        if old:
            self.room_event(old, f"{me.name} left")
        self.room_event(room, f"{me.name} joined")
        self.broadcast_rooms()

    def may_enter(self, me, room, password):
        """Private rooms let in their owner and members, and anyone with the password (who becomes a member)."""
        owner, private = self.db.room_info(room)
        if not private or me.name == owner or self.db.is_member(room, me.name):
            return True
        if room in self.db.groups():
            me.send(type="error", text=f"#{room} is a group: only people its owner added can go in")
            return False
        if password and self.db.check_room_password(room, password):
            self.db.add_member(room, me.name)
            return True
        if password:
            time.sleep(1)  # slows down guessing
        me.send(type="locked", room=room,
                text=f"Wrong password for #{room}" if password else f"#{room} is private: enter its password")
        return False

    def make_group(self, me, name, members):
        """A group chat: a room with no password that only the people added to it can see and enter."""
        name = name.strip().lower()
        if not ROOM_RE.fullmatch(name):
            return me.send(type="error", text="Group names use 1-20 letters, digits, - or _")
        people = []
        for wanted in members[:20]:
            found = self.db.find_name(str(wanted).strip())
            if not found:
                return me.send(type="error", text=f"No one is called {str(wanted)[:16]}")
            if found != me.name and found not in people:
                people.append(found)
        if not people:
            return me.send(type="error", text="Add at least one other person to the group")
        with self.lock:
            if name in self.rooms:
                return me.send(type="error", text=f"There is already a room called #{name}")
            if len(self.rooms) >= MAX_ROOMS:
                return me.send(type="error", text="Room limit reached")
            self.rooms.append(name)
            self.db.add_room(name, me.name, group=True)
        for person in people:
            self.db.add_member(name, person)
        with self.lock:
            targets = [c for c in self.clients if c.name in people]
        for c in targets:
            c.send(type="invited", room=name, by=me.name)
        self.join(me, name)  # also sends everyone their (filtered) room list

    def make_poll(self, me, question, options, to):
        """A poll is a message whose text is the question, plus 2-6 options people vote on."""
        options = [str(o).strip()[:80] for o in options[:6] if str(o).strip()]
        if not question.strip() or not 2 <= len(options) <= 6:
            return me.send(type="error", text="A poll needs a question and 2-6 options")
        if to:
            self.direct(me, to, question, poll=options)
        else:
            self.chat(me, question, poll=options)

    def vote(self, me, msg_id, choice):
        found = self.db.get_message(msg_id) if msg_id else None
        if not found or not self.can_see(me, found[0]):
            return
        poll = self.db.polls_for([msg_id]).get(msg_id)
        if not poll or choice is None or not 0 <= choice < len(poll["options"]):
            return
        self.db.vote(msg_id, me.name, choice)
        votes = self.db.polls_for([msg_id])[msg_id]["votes"]
        for c in self.audience(found[0]):
            c.send(type="poll", id=msg_id, votes=votes)

    def chat(self, me, text, reply_to=None, upload=None, poll=None, room=None, ttl=None):
        """A room message: to my room, or (forwarding) to `room`."""
        text, room = text.strip()[:500], room or me.room
        if not text or not room:  # no room for a moment while a deleted room's people move to the lobby
            return
        if me.name in self.db.muted_in(room):
            return me.send(type="error", text=f"The owner of #{room} has muted you here")
        reply = self.quote(room, reply_to)
        file = self.store_file(upload)
        ts = time.time()
        msg = {"type": "msg", "room": room, "from": me.name, "text": text, "ts": ts, "edited": False, "expires": ttl and ts + ttl,
               "reactions": {}, "reply": reply, "file": file, "poll": poll and {"options": poll, "votes": [[] for _ in poll]}}
        with self.lock:
            msg["id"] = self.db.save_message(room, me.name, text, ts, reply and reply["id"], file and file["id"], msg["expires"])
            if poll:
                self.db.save_poll(msg["id"], poll)
            members = [c for c in self.clients if c.room == room]
            elsewhere = [c for c in self.clients if c.room != room and c.name != me.name]
        for c in members:
            c.send(**msg)
        mentioned = {n.lower() for n in MENTION_RE.findall(text)}
        for c in elsewhere:  # bumps the unread count on that room's card
            if self.can_see(c, room):
                c.send(type="unread", room=room)
                if c.name.lower() in mentioned:  # "@me" while I'm in another room: tell me
                    c.send(type="mention", room=room, text=text[:200], **{"from": me.name})

    def direct(self, me, to, text, reply_to=None, upload=None, poll=None, ttl=None):
        """Private message: saved, then sent only to the two people in the conversation."""
        text, to = clip(text, True), self.db.find_name(to)
        if not to:
            return me.send(type="error", text="No such user")
        if not text or to == me.name:
            return
        if self.db.is_blocked(to, me.name):
            return me.send(type="error", text=f"{to} isn't accepting private messages from you")
        key = dm_key(me.name, to)
        reply = self.quote(key, reply_to)
        file = self.store_file(upload)
        ts = time.time()
        msg = {"type": "dm", "from": me.name, "to": to, "text": text, "ts": ts, "edited": False, "expires": ttl and ts + ttl,
               "seen": False, "reactions": {}, "reply": reply, "file": file,
               "poll": poll and {"options": poll, "votes": [[] for _ in poll]}}
        with self.lock:
            msg["id"] = self.db.save_message(key, me.name, text, ts, reply and reply["id"], file and file["id"], msg["expires"])
            if poll:
                self.db.save_poll(msg["id"], poll)
            both = [c for c in self.clients if c.name in (me.name, to)]
        for c in both:
            c.send(**msg)

    def open_dm(self, me, other):
        """Send the saved conversation between me and `other`."""
        other = self.db.find_name(other)
        if not other:
            return me.send(type="error", text="No such user")
        key = dm_key(me.name, other)
        history = [{"type": "dm", "to": other if m["from"] == me.name else me.name, **m} for m in self.load(key)]
        me.send(type="dm_history", **{"with": other, "messages": history}, **self.presence(other), key=self.db.pubkey(other),
                pinned=self.quote(key, self.db.pinned(key)))
        self.mark_read(me, other)  # opening the chat means I've now seen their messages

    def mark_read(self, me, other):
        """I've read `other`'s private messages: remember it, and tell them so they see ✓✓."""
        other = self.db.find_name(other)
        if other and self.db.mark_read(dm_key(me.name, other), me.name):
            with self.lock:
                targets = [c for c in self.clients if c.name == other]
            for c in targets:
                c.send(type="read", by=me.name)

    def load(self, key, before=None):
        """The saved messages of a room (or private chat) as dicts ready to send: the newest 50,
        or the 50 just older than message id `before`."""
        rows = self.db.recent_messages(key, before=before)
        reactions = self.db.reactions_for([row[0] for row in rows])
        polls = self.db.polls_for([row[0] for row in rows])
        return [{"id": i, "from": sender, "text": text, "ts": ts, "edited": bool(edited), "seen": bool(seen),
                 "reactions": reactions.get(i, {}), "reply": self.quote(key, reply_to),
                 "file": file_id and self.db.file_info(file_id), "poll": polls.get(i), "expires": expires}
                for i, sender, text, ts, edited, seen, reply_to, file_id, expires in rows]

    def older(self, me, other, before):
        """Scrolling up: the 50 messages before `before` in my room, or in my private chat with `other`."""
        other = other and self.db.find_name(other)
        key = dm_key(me.name, other) if other else me.room
        if not key or not before:
            return
        messages = self.load(key, before)
        for m in messages:
            m["type"] = "dm" if other else "msg"
            if other:
                m["to"] = other if m["from"] == me.name else me.name
            else:
                m["room"] = key
        me.send(type="older", key=key, messages=messages)

    def seen_by(self, me, msg_id):
        """Who has seen a room message: everyone who was in the room after it was sent, or is in it now."""
        found = self.db.get_message(msg_id) if msg_id else None
        if not found or found[0].startswith("dm:") or not self.can_see(me, found[0]):
            return
        room, sender = found[0], found[1]
        with self.lock:
            here = {c.name for c in self.clients if c.room == room}
        names = sorted((set(self.db.readers(room, msg_id)) | here) - {sender}, key=str.lower)
        me.send(type="seen_by", id=msg_id, names=names)

    # ---- scheduled messages ----
    def schedule(self, me, text, to, at):
        """Keep a message to send at time `at`: to my room (as it is now), or privately to `to`."""
        now = time.time()
        if isinstance(at, bool) or not isinstance(at, (int, float)) or not now < at <= now + SCHEDULE_AHEAD:
            return me.send(type="error", text="Pick a time within the next 7 days")
        text = clip(text, bool(to))
        if not text:
            return
        if to:
            target = self.db.find_name(to)
            if not target or target == me.name:
                return me.send(type="error", text="No such user")
        elif me.room:
            target = "#" + me.room
        else:
            return
        if len(self.db.scheduled_for(me.name)) >= MAX_SCHEDULED:
            return me.send(type="error", text=f"At most {MAX_SCHEDULED} scheduled messages at a time")
        self.db.add_scheduled(me.name, target, text, float(at))
        self.send_scheduled(me)

    def send_scheduled(self, me):
        me.send(type="scheduled", items=[{"id": i, "to": target, "text": text, "at": at}
                                         for i, target, text, at in self.db.scheduled_for(me.name)])

    def deliver_scheduled(self):
        """Send the scheduled messages that are due, as if their sender had just typed them."""
        for sender, target, text in self.db.take_due(time.time()):
            with self.lock:
                online = [c for c in self.clients if c.name == sender]
            # sender offline: a stand-in with their name (errors, like "muted", go nowhere)
            me = online[0] if online else types.SimpleNamespace(name=sender, send=lambda **msg: None)
            if not target.startswith("#"):
                self.direct(me, target, text)
            elif target[1:] in self.rooms and self.can_see(me, target[1:]):  # the room may be gone, or they left it
                self.chat(me, text, room=target[1:])
            for c in online:
                self.send_scheduled(c)

    def export(self, me, other):
        """Every message (up to 5000) of my room or my private chat with `other`, for a download."""
        other = other and self.db.find_name(other)
        key = dm_key(me.name, other) if other else me.room
        if not key or not self.can_see(me, key):
            return
        rows = self.db.recent_messages(key, limit=5000)
        me.send(type="export", key=key, messages=[
            {"from": sender, "text": text, "ts": ts, "file": file_id and (self.db.file_info(file_id) or {}).get("name")}
            for _, sender, text, ts, _, _, _, file_id, _ in rows])

    # ---- group voice calls: the server keeps who is in each group's call; the sound goes browser to browser ----
    def group_call(self, me, on):
        if not on:
            return self.leave_gcalls(me.name)
        room = me.room
        if not room or room not in self.db.groups() or not self.can_see(me, room):
            return me.send(type="error", text="Group calls are for groups: open one first")
        with self.lock:
            busy = [r for r, names in self.gcalls.items() if me.name in names and r != room]
            members = self.gcalls.setdefault(room, set())
            full = me.name not in members and len(members) >= MAX_GCALL
            if not full and not busy:
                members.add(me.name)
        if busy:
            return me.send(type="error", text=f"You are already in the call of #{busy[0]}")
        if full:
            return me.send(type="error", text=f"The call is full ({MAX_GCALL} people)")
        self.gcall_update(room)

    def leave_gcalls(self, name):
        with self.lock:
            rooms = [r for r, names in self.gcalls.items() if name in names]
            for r in rooms:
                self.gcalls[r].discard(name)
        for r in rooms:
            self.gcall_update(r)

    def gcall_update(self, room):
        """Tell everyone in the group (online) who is in its call now."""
        with self.lock:
            members = sorted(self.gcalls.get(room, ()), key=str.lower)
            if not members:
                self.gcalls.pop(room, None)
            everyone = list(self.clients)
        for c in everyone:
            if self.can_see(c, room):
                c.send(type="gcall", room=room, members=members)

    def star(self, me, msg_id):
        """Save a message I can see for later, or unsave it."""
        found = self.db.get_message(msg_id) if msg_id else None
        if not found or not self.can_see(me, found[0]):
            return me.send(type="error", text="No such message")
        self.db.toggle_star(me.name, msg_id)
        self.send_saved(me)

    def send_saved(self, me):
        """My saved messages (only those I can still see: not from a group I left)."""
        result = []
        for i, key, sender, text, ts, file_id in self.db.starred(me.name):
            if not self.can_see(me, key):
                continue
            if key.startswith("dm:"):
                other = next((n for n in key[3:].split("|") if n != me.name.lower()), me.name.lower())
                where = self.db.find_name(other) or other
            else:
                where = "#" + key
            result.append({"id": i, "where": where, "from": sender, "text": text[:4000], "ts": ts,
                           "file": file_id and self.db.file_info(file_id)})
        me.send(type="saved", messages=result)

    # ---- files: they arrive in pieces (file_start, file_chunk..., file_end) and leave the same way ----
    def file_start(self, me, msg):
        size = as_int(msg.get("size"))
        if size is None or not 0 < size <= MAX_FILE:
            me.upload = None
            return me.send(type="error", text="Files can be up to 2 MB")
        me.upload = {"name": str(msg.get("name", "")).strip()[-100:] or "file",  # keep the end: the extension
                     "mime": str(msg.get("mime", ""))[:100], "size": size, "data": bytearray(),
                     "to": str(msg.get("to") or ""), "reply_to": as_int(msg.get("reply_to")), "ttl": ttl_of(msg)}

    def file_chunk(self, me, data):
        up = me.upload
        if not up:
            return
        try:
            up["data"] += base64.b64decode(data, validate=True)
        except ValueError:  # not valid base64
            me.upload = None
            return me.send(type="error", text="The file arrived damaged; please send it again")
        if len(up["data"]) > up["size"]:
            me.upload = None
            me.send(type="error", text="The file is bigger than it said")

    def file_end(self, me):
        up, me.upload = me.upload, None
        if not up or len(up["data"]) != up["size"]:
            return me.send(type="error", text="The file didn't arrive completely; please send it again")
        if up["to"]:
            self.direct(me, up["to"], up["name"], up["reply_to"], up, ttl=up["ttl"])
        else:
            self.chat(me, up["name"], up["reply_to"], up, ttl=up["ttl"])

    def store_file(self, upload):
        """Save a finished upload; returns what messages show about it ({"id", "name", "mime", "size"})."""
        if not upload:
            return None
        return self.db.file_info(self.db.save_file(upload["name"], upload["mime"], upload["data"]))

    def can_see(self, me, key):
        """May `me` see what was said in room / private chat `key`?"""
        if key.startswith("dm:"):
            return me.name.lower() in key[3:].split("|")
        owner, private = self.db.room_info(key)
        return not private or me.name == owner or self.db.is_member(key, me.name)

    def file_get(self, me, file_id):
        """Send a file's bytes in base64 pieces; the last one says last=True."""
        found = self.db.file_data(file_id) if file_id else None
        if not found or not self.can_see(me, found[0]):
            return me.send(type="error", text="No such file")
        data = base64.b64encode(found[1]).decode()
        for start in range(0, len(data), CHUNK):
            me.send(type="file_part", id=file_id, data=data[start:start + CHUNK], last=start + CHUNK >= len(data))

    def quote(self, key, msg_id):
        """The bit of message `msg_id` that a reply shows above itself; None if that message isn't in
        this conversation (or was deleted), so nobody can quote a private message somewhere else."""
        found = self.db.get_message(msg_id) if msg_id else None
        if not found or found[0] != key:
            return None
        return {"id": msg_id, "from": found[1], "text": found[2][:80]}

    def audience(self, key):
        """Who sees a message: everyone in its room, or the two people of a private chat."""
        with self.lock:
            if key.startswith("dm:"):
                pair = key[3:].split("|")
                return [c for c in self.clients if c.name.lower() in pair]
            return [c for c in self.clients if c.room == key]

    def own_message(self, me, msg_id, owner_ok=False):
        """The room key of message `msg_id` if `me` wrote it (or, with owner_ok, if `me` owns the room
        it was said in); otherwise tell them no and return None."""
        found = self.db.get_message(msg_id) if msg_id else None
        if found and (found[1] == me.name or (owner_ok and self.owns(me, found[0]))):
            return found[0]
        me.send(type="error", text="You can only change your own messages")
        return None

    # ---- moderation: the person who made a room can delete messages there, kick and mute people ----
    def owns(self, me, room):
        return bool(room) and not room.startswith("dm:") and self.db.room_info(room)[0] == me.name

    def moderate(self, me, user):
        """The real spelling of `user` if `me` may moderate them in my current room; otherwise None."""
        if not self.owns(me, me.room):
            me.send(type="error", text="Only the room's owner can do that")
            return None
        found = self.db.find_name(user)
        if not found:
            me.send(type="error", text=f"No one is called {user[:16]}")
        return found if found != me.name else None

    def invite(self, me, user):
        """The owner adds someone to their private room by name: no password needed."""
        room, user = me.room, self.moderate(me, user)
        if not user:
            return
        if not self.db.room_info(room)[1]:
            return me.send(type="error", text=f"#{room} is public: anyone can already join")
        self.db.add_member(room, user)
        self.room_event(room, f"{me.name} added {user}")
        with self.lock:
            targets = [c for c in self.clients if c.name == user]
        for c in targets:
            c.send(type="invited", room=room, by=me.name)
        self.broadcast_rooms()  # a group now shows in their room list

    def room_password(self, me, password):
        """Owner sets a new password: the old one stops working (a public room becomes private)."""
        if not self.owns(me, me.room):
            return me.send(type="error", text="Only the room's owner can do that")
        if me.room in self.db.groups():
            return me.send(type="error", text="Groups have no password: add people by name")
        if not 4 <= len(password) <= 128:
            return me.send(type="error", text="Room passwords must be 4-128 characters")
        self.db.set_room_password(me.room, password)
        self.room_event(me.room, f"{me.name} set a new room password")
        self.broadcast_rooms()  # the 🔒 may be new

    def delete_room(self, me):
        """Owner deletes the room and all its messages; everyone inside goes to the lobby."""
        room = me.room
        if not self.owns(me, room):
            return me.send(type="error", text="Only the room's owner can do that")
        with self.lock:
            self.rooms.remove(room)
            inside = [c for c in self.clients if c.room == room]
            for c in inside:
                c.room = None  # so moving them doesn't announce "left" in a room that's gone
        self.db.delete_room(room)
        for c in inside:
            self.join(c, "lobby")
            c.send(type="error", text=f"{me.name} deleted #{room}")
        self.broadcast_rooms()

    def kick(self, me, user):
        """Send `user` back to the lobby. In a private room they also need the password again."""
        room, user = me.room, self.moderate(me, user)
        if not user:
            return
        self.db.remove_member(room, user)
        with self.lock:
            targets = [c for c in self.clients if c.name == user and c.room == room]
        if targets:
            self.room_event(room, f"{me.name} removed {user} from the room")
        for c in targets:
            self.join(c, "lobby")
            c.send(type="error", text=f"{me.name} removed you from #{room}")  # after the move, so it shows in the lobby
        self.broadcast_rooms()  # a group disappears from their room list

    def mute(self, me, user, on):
        room, user = me.room, self.moderate(me, user)
        if not user:
            return
        self.db.set_muted(room, user, on)
        self.room_event(room, f"{me.name} {'muted' if on else 'unmuted'} {user}")
        muted = self.db.muted_in(room)
        for c in self.audience(room):
            c.send(type="muted", room=room, muted=muted)

    def edit(self, me, msg_id, text):
        key = self.own_message(me, msg_id)
        text = clip(text, bool(key) and key.startswith("dm:"))
        if key and text:
            self.db.edit_message(msg_id, text)
            for c in self.audience(key):
                c.send(type="edited", id=msg_id, text=text)

    def delete(self, me, msg_id):
        key = self.own_message(me, msg_id, owner_ok=True)  # a room's owner may delete anyone's message there
        if key:
            self.db.delete_message(msg_id)
            for c in self.audience(key):
                c.send(type="deleted", id=msg_id)

    def react(self, me, msg_id, emoji):
        """Toggle my emoji on a message, then send the new counts to everyone who can see it."""
        found = self.db.get_message(msg_id) if msg_id else None
        if emoji not in REACTIONS or not found:
            return
        key = found[0]
        if not self.can_see(me, key):
            return  # no reacting inside someone else's private chat
        reactions = self.db.toggle_reaction(msg_id, me.name, emoji)
        for c in self.audience(key):
            c.send(type="reactions", id=msg_id, reactions=reactions)

    def search(self, me, q):
        """Find people by any part of their name, and say who is online right now."""
        q = q.strip()[:16]
        found = [name for name in self.db.search_users(q) if name != me.name] if q else []
        me.send(type="search_results", q=q, users=[{"name": n, **self.presence(n)} for n in found])

    def pin(self, me, msg_id):
        """Pin a message to the top of its chat, or unpin it if it already is.
        In a room only the owner may; in a private chat either person may."""
        found = self.db.get_message(msg_id) if msg_id else None
        if not found or not self.can_see(me, found[0]):
            return
        key = found[0]
        if not key.startswith("dm:") and not self.owns(me, key):
            return me.send(type="error", text="Only the room's owner can pin messages")
        msg_id = None if self.db.pinned(key) == msg_id else msg_id  # pinning the pinned one = unpin
        self.db.set_pin(key, msg_id)
        message = self.quote(key, msg_id)
        for c in self.audience(key):
            c.send(type="pinned", key=key, message=message)

    def find(self, me, q, other):
        """Search what was said in my room, or in my private chat with `other`."""
        q = q.strip()[:50]
        other = other and self.db.find_name(other)
        key = dm_key(me.name, other) if other else me.room
        rows = self.db.search_messages(key, q) if q and key and self.can_see(me, key) else []
        me.send(type="found", q=q, results=[{"id": i, "from": sender, "text": text[:120], "ts": ts}
                                            for i, sender, text, ts in rows])

    def presence(self, name):
        """Is this person online now, and if not, when were they last seen?"""
        with self.lock:
            online = any(c.name == name for c in self.clients)
        return {"online": online, "last_seen": None if online else self.db.last_seen(name)}

    def announce(self, name):
        """Tell everyone that `name` just came online or went offline."""
        status = self.presence(name)
        with self.lock:
            everyone = list(self.clients)
        for c in everyone:
            c.send(type="presence", name=name, **status)

    def typing(self, me, to):
        """Tell others that `me` is typing: everyone in my room, or one person in a private chat."""
        if to and self.db.is_blocked(to, me.name):
            return
        with self.lock:
            if to:
                targets = [c for c in self.clients if c.name == to]
            else:
                targets = [c for c in self.clients if c.room == me.room and c is not me]
        for c in targets:
            c.send(type="typing", room=None if to else me.room, **{"from": me.name})

    def forward(self, me, msg_id, to):
        """Send a copy of a message I can see to a room I may post in ("#room") or to a person."""
        found = self.db.get_message(msg_id) if msg_id else None
        if not found or not self.can_see(me, found[0]):
            return me.send(type="error", text="No such message")
        _, sender, text, file_id = found
        if text.startswith("e2e:"):  # only the two people in that chat hold the key
            return me.send(type="error", text="Encrypted messages can't be forwarded")
        upload = None
        if file_id:  # a copy of the file, so deleting the original doesn't break the forwarded one
            info = self.db.file_info(file_id)
            upload = {"name": info["name"], "mime": info["mime"], "data": self.db.file_data(file_id)[1]}
        else:
            text = f"↪ {sender}: {text}"
        to = to.strip()
        if to.startswith("#"):
            room = to[1:].lower()
            if room not in self.rooms or not self.can_see(me, room):
                return me.send(type="error", text=f"You can't post in #{room[:20]}")
            self.chat(me, text, upload=upload, room=room)
        else:
            self.direct(me, to, text, upload=upload)

    def leave(self, me):
        """Leave a private room or group for good: getting back in needs its password or the owner."""
        room = me.room
        owner, private = self.db.room_info(room) if room else (None, False)
        if not private:
            return me.send(type="error", text="Only private rooms and groups can be left: just pick another room")
        if owner == me.name:
            return me.send(type="error", text=f"You own #{room}: delete it instead")
        self.db.remove_member(room, me.name)
        self.join(me, "lobby")  # says "left" in the room, and the group drops out of my room list

    def set_color(self, me, color):
        if color not in COLORS:
            return me.send(type="error", text="Pick one of the colors shown")
        self.db.set_color(me.name, color)
        with self.lock:
            everyone = list(self.clients)
        for c in everyone:
            c.send(type="colors", colors={me.name: color})

    def relay_call(self, me, to, data):
        """Voice calls are WebRTC: the browsers talk to each other directly, and the server only passes on
        the setup messages (offer, answer, network candidates, hang up) between the two of them."""
        to = self.db.find_name(to)
        if not isinstance(data, dict) or len(json.dumps(data)) > 16_000:
            return me.send(type="error", text="That call message isn't valid")
        if not to or to == me.name:
            return me.send(type="error", text="No such user")
        if "g" in data:  # group call setup: only between two people who are both in that group's call
            with self.lock:
                names = self.gcalls.get(str(data["g"]), set())
            if me.name not in names or to not in names:
                return  # someone just left: nothing to set up
        elif self.db.is_blocked(to, me.name):
            return me.send(type="error", text=f"{to} isn't accepting calls from you")
        with self.lock:
            targets = [c for c in self.clients if c.name == to]
        if not targets:
            return me.send(type="error", text=f"{to} is offline, so they can't take a call")
        for c in targets:
            c.send(type="call", data=data, **{"from": me.name})

    def set_picture(self, me, data):
        """Set (or with "" remove) my profile picture, and show it to everyone."""
        jpeg = None
        if data:
            try:
                jpeg = base64.b64decode(data, validate=True)
            except ValueError:
                return me.send(type="account", ok=False, text="That picture arrived damaged; please try again")
            if not jpeg.startswith(b"\xff\xd8\xff") or len(jpeg) > MAX_PICTURE:  # JPEG files start with FF D8 FF
                return me.send(type="account", ok=False, text="Profile pictures must be a JPEG up to 32 KB")
        self.db.set_picture(me.name, jpeg)
        me.send(type="account", ok=True, text="Profile picture saved" if jpeg else "Profile picture removed")
        with self.lock:
            everyone = list(self.clients)
        for c in everyone:
            c.send(type="pictures", pictures={me.name: data or None})

    def block(self, me, user, on):
        """Stop (or allow again) private messages from `user` to me."""
        user = self.db.find_name(user)
        if not user or user == me.name:
            return me.send(type="error", text="No such user")
        self.db.set_blocked(me.name, user, on)
        me.send(type="blocked", names=self.db.blocked_by(me.name))

    def stats(self, me):
        with self.lock:
            online = sorted({c.name for c in self.clients})
            bytes_in = self.old_traffic[0] + sum(c.bytes_in for c in self.clients)
            bytes_out = self.old_traffic[1] + sum(c.bytes_out for c in self.clients)
            connections, rooms = self.connections, len(self.rooms)
        accounts, messages = self.db.counts()
        me.send(type="stats", online=online, connections=connections, accounts=accounts, messages=messages,
                rooms=rooms, bytes_in=bytes_in, bytes_out=bytes_out, uptime=round(time.time() - self.started))

    def console_command(self, line):
        """One line typed in the server's terminal. Returns what to print back."""
        cmd, _, arg = line.strip().partition(" ")
        arg = arg.strip()
        with self.lock:
            online = sorted(self.clients, key=lambda c: c.name.lower())
        if cmd in ("", "help"):
            return "commands: who | rooms | stats | say <text> | kick <name>"
        if cmd == "who":
            return "\n".join(f"{c.name}  in {c.room or 'a private chat'}" for c in online) or "nobody is online"
        if cmd == "rooms":
            counts = {r: sum(c.room == r for c in online) for r in self.rooms}
            return "\n".join(f"#{r}  {n} here" for r, n in counts.items())
        if cmd == "stats":
            accounts, messages = self.db.counts()
            return (f"{len(online)} online, {self.connections} connections, {accounts} accounts, "
                    f"{messages} messages, up {round(time.time() - self.started)} s")
        if cmd == "say" and arg:
            for c in online:
                c.send(type="announce", text=arg[:500])
            return f"sent to {len(online)} people"
        if cmd == "kick" and arg:
            target = next((c for c in online if c.name.lower() == arg.lower()), None)
            if not target:
                return f"{arg} isn't online"
            # replaced=True in the message stops their app from reconnecting by itself
            target.send(type="error", text="The server disconnected you", replaced=True)
            try:
                target.sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            return f"kicked {target.name}"
        return f"unknown command: {line.strip()} (type help)"

    def room_event(self, room, text):
        with self.lock:
            members = [c for c in self.clients if c.room == room]
        users = sorted({c.name for c in members})  # a set: a replaced session may linger for a moment
        for c in members:
            c.send(type="system", room=room, text=text, users=users)

    def broadcast_rooms(self):
        with self.lock:
            counts = {room: 0 for room in self.rooms}
            for c in self.clients:
                if c.room:
                    counts[c.room] += 1
            everyone = list(self.clients)
        private, groups = self.db.private_rooms(), self.db.groups()
        for c in everyone:  # each person sees only the groups they are in
            mine = [g for g, members in groups.items() if c.name in members]
            c.send(type="rooms", rooms={r: n for r, n in counts.items() if r not in groups or r in mine},
                   private=private, groups=mine, unread=self.db.unread_counts(c.name))


if __name__ == "__main__":
    host = sys.argv[1] if len(sys.argv) > 1 else "127.0.0.1"
    port = int(sys.argv[2]) if len(sys.argv) > 2 else 55555
    server = ChatServer(host, port)
    print(f"ChitChat server listening on {host}:{server.port}  (Ctrl+C to stop, type help for commands)")

    def console():
        for line in sys.stdin:  # ends quietly when stdin closes (e.g. run in the background)
            print(server.console_command(line), flush=True)
    threading.Thread(target=console, daemon=True).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
