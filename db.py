"""ChitChat storage: accounts, rooms and messages in one SQLite file (Python's built-in sqlite3).

Passwords are never stored. We store a random salt and a PBKDF2 hash of password + salt;
at login we hash what the user typed the same way and compare.
"""
import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import threading
import time


class Database:
    def __init__(self, path):
        self.conn = sqlite3.connect(path, check_same_thread=False)  # shared by every client thread...
        self.lock = threading.Lock()                                # ...so only one query runs at a time
        self.query("""CREATE TABLE IF NOT EXISTS users (
                          email   TEXT PRIMARY KEY,
                          name    TEXT NOT NULL UNIQUE COLLATE NOCASE,
                          salt    BLOB NOT NULL,
                          pw_hash BLOB NOT NULL,
                          created REAL NOT NULL,
                          recovery BLOB)""")  # SHA-256 of the account's recovery code (NULL = none yet)
        self.add_column("users", "recovery BLOB")
        self.add_column("users", "last_seen REAL")  # when they last went offline
        self.add_column("users", "color TEXT")  # avatar color they picked (NULL = one picked from their name)
        self.add_column("users", "picture BLOB")  # profile picture: a small JPEG (NULL = colored letter instead)
        self.add_column("users", "pubkey TEXT")  # public key for end-to-end encrypted private chats (base64)
        self.query("""CREATE TABLE IF NOT EXISTS blocks (
                          user    TEXT NOT NULL,
                          blocked TEXT NOT NULL,
                          PRIMARY KEY (user, blocked))""")  # `user` gets no private messages from `blocked`
        self.query("""CREATE TABLE IF NOT EXISTS room_reads (
                          user    TEXT NOT NULL,
                          room    TEXT NOT NULL,
                          last_id INTEGER NOT NULL,
                          PRIMARY KEY (user, room))""")  # newest message each person has seen in each room
        self.query("CREATE TABLE IF NOT EXISTS rooms (name TEXT PRIMARY KEY)")
        self.add_column("rooms", "owner TEXT")     # who made it (NULL for the built-in rooms)
        self.add_column("rooms", "salt BLOB")      # private rooms have a password, stored as a hash
        self.add_column("rooms", "pw_hash BLOB")   # like account passwords (NULL = public room)
        self.add_column("rooms", "is_group INTEGER NOT NULL DEFAULT 0")  # group chat: members only, hidden from others
        self.query("""CREATE TABLE IF NOT EXISTS members (
                          room TEXT NOT NULL,
                          user TEXT NOT NULL,
                          PRIMARY KEY (room, user))""")  # who may enter a private room without its password
        self.query("""CREATE TABLE IF NOT EXISTS mutes (
                          room TEXT NOT NULL,
                          user TEXT NOT NULL,
                          PRIMARY KEY (room, user))""")  # people the room's owner has muted there
        self.query("""CREATE TABLE IF NOT EXISTS pins (
                          room       TEXT PRIMARY KEY,
                          message_id INTEGER NOT NULL)""")  # one pinned message per room / private chat
        self.query("""CREATE TABLE IF NOT EXISTS polls (
                          message_id INTEGER PRIMARY KEY,
                          options    TEXT NOT NULL)""")  # a poll is a message (its text is the question) + options as JSON
        self.query("""CREATE TABLE IF NOT EXISTS votes (
                          message_id INTEGER NOT NULL,
                          user       TEXT NOT NULL,
                          choice     INTEGER NOT NULL,
                          PRIMARY KEY (message_id, user))""")  # one vote per person per poll
        self.query("""CREATE TABLE IF NOT EXISTS messages (
                          id     INTEGER PRIMARY KEY,
                          room   TEXT NOT NULL,
                          sender TEXT NOT NULL,
                          text   TEXT NOT NULL,
                          ts     REAL NOT NULL,
                          edited INTEGER NOT NULL DEFAULT 0)""")
        self.add_column("messages", "edited INTEGER NOT NULL DEFAULT 0")
        self.add_column("messages", "seen INTEGER NOT NULL DEFAULT 0")  # private messages: 1 once the other person read it
        self.add_column("messages", "reply_to INTEGER")  # id of the message this one answers (NULL = not a reply)
        self.add_column("messages", "file_id INTEGER")  # a shared file (NULL = plain text message)
        self.add_column("messages", "expires REAL")  # disappearing message: deleted at this Unix time (NULL = kept)
        self.query("CREATE INDEX IF NOT EXISTS messages_expiring ON messages (expires) WHERE expires IS NOT NULL")
        self.query("""CREATE TABLE IF NOT EXISTS stars (
                          user       TEXT NOT NULL,
                          message_id INTEGER NOT NULL,
                          PRIMARY KEY (user, message_id))""")  # messages each person saved for later
        self.query("""CREATE TABLE IF NOT EXISTS scheduled (
                          id     INTEGER PRIMARY KEY,
                          sender TEXT NOT NULL,
                          target TEXT NOT NULL,
                          text   TEXT NOT NULL,
                          at     REAL NOT NULL)""")  # messages waiting to be sent later: target is "#room" or a name
        self.query("""CREATE TABLE IF NOT EXISTS files (
                          id   INTEGER PRIMARY KEY,
                          name TEXT NOT NULL,
                          mime TEXT NOT NULL,
                          size INTEGER NOT NULL,
                          data BLOB NOT NULL)""")
        self.query("CREATE INDEX IF NOT EXISTS messages_by_room ON messages (room, id)")  # fast "latest in room"
        self.query("""CREATE TABLE IF NOT EXISTS reactions (
                          message_id INTEGER NOT NULL,
                          user       TEXT NOT NULL,
                          emoji      TEXT NOT NULL,
                          PRIMARY KEY (message_id, user, emoji))""")  # each person gives each emoji once

    def query(self, sql, args=()):
        with self.lock, self.conn:  # "with conn" saves the change (or undoes it if something fails)
            return self.conn.execute(sql, args).fetchall()

    def add_column(self, table, column):
        """Databases made by an older ChitChat lack newer columns: add one if it's missing."""
        try:
            self.query(f"ALTER TABLE {table} ADD COLUMN {column}")
        except sqlite3.OperationalError:
            pass  # already there

    @staticmethod
    def hash_password(password, salt):
        return hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 200_000)  # slow on purpose

    def create_user(self, email, name, password):
        """Make an account. Returns None if it worked, otherwise a message for the user."""
        if self.query("SELECT 1 FROM users WHERE email = ?", (email,)):
            return "That email is already registered"  # checked first: it's the more useful message
        salt = os.urandom(16)
        try:
            self.query("INSERT INTO users (email, name, salt, pw_hash, created) VALUES (?, ?, ?, ?, ?)",
                       (email, name, salt, self.hash_password(password, salt), time.time()))
        except sqlite3.IntegrityError as e:  # UNIQUE rule broken
            return "That email is already registered" if "email" in str(e) else "That name is taken"
        return None

    def check_login(self, email, password):
        """Returns the account's name if email + password are right, otherwise None."""
        rows = self.query("SELECT name, salt, pw_hash FROM users WHERE email = ?", (email,))
        if not rows:
            self.hash_password(password, b"\0" * 16)  # same work either way: timing can't reveal which emails exist
            return None
        name, salt, pw_hash = rows[0]
        return name if hmac.compare_digest(self.hash_password(password, salt), pw_hash) else None

    def set_password(self, email, password):
        """Give an account a new password (fresh salt). Returns False if there's no such email."""
        salt = os.urandom(16)
        with self.lock, self.conn:
            return self.conn.execute("UPDATE users SET salt = ?, pw_hash = ? WHERE email = ?",
                                     (salt, self.hash_password(password, salt), email)).rowcount == 1

    # ---- recovery codes: the way to reset a forgotten password from the app ----
    # The code is 16 random hex digits (64 bits), far too many to guess, so a plain SHA-256 is enough to store it.
    @staticmethod
    def hash_code(code):
        return hashlib.sha256(code.strip().lower().encode()).digest()

    def new_recovery_code(self, email):
        """Give the account a recovery code if it has none. Returns the new code, or None if it already had one."""
        code = "-".join(secrets.token_hex(2) for _ in range(4))  # looks like 3f9a-07c2-b1e4-5d60
        with self.lock, self.conn:
            made = self.conn.execute("UPDATE users SET recovery = ? WHERE email = ? AND recovery IS NULL",
                                     (self.hash_code(code), email)).rowcount
        return code if made else None

    def replace_recovery_code(self, email):
        """Throw the old recovery code away and make a new one (for someone who lost theirs)."""
        self.query("UPDATE users SET recovery = NULL WHERE email = ?", (email,))
        return self.new_recovery_code(email)

    def reset_with_code(self, email, code, password):
        """Right recovery code: set the new password and use the code up. Returns the account's name, or None."""
        salt = os.urandom(16)
        with self.lock, self.conn:
            changed = self.conn.execute(
                "UPDATE users SET salt = ?, pw_hash = ?, recovery = NULL WHERE email = ? AND recovery = ?",
                (salt, self.hash_password(password, salt), email, self.hash_code(code))).rowcount
        return self.query("SELECT name FROM users WHERE email = ?", (email,))[0][0] if changed else None

    def accounts(self):
        """(name, email) of every account, for the reset tool."""
        return self.query("SELECT name, email FROM users ORDER BY name")

    def counts(self):
        """(accounts, stored messages), for the server stats page."""
        return (self.query("SELECT count(*) FROM users")[0][0], self.query("SELECT count(*) FROM messages")[0][0])

    def set_color(self, name, color):
        self.query("UPDATE users SET color = ? WHERE name = ?", (color, name))

    def colors(self):
        """{name: color} of everyone who picked an avatar color."""
        return dict(self.query("SELECT name, color FROM users WHERE color IS NOT NULL"))

    def set_pubkey(self, name, key):
        self.query("UPDATE users SET pubkey = ? WHERE name = ?", (key, name))

    def pubkey(self, name):
        rows = self.query("SELECT pubkey FROM users WHERE name = ?", (name,))
        return rows[0][0] if rows else None

    def set_picture(self, name, jpeg):
        self.query("UPDATE users SET picture = ? WHERE name = ?", (jpeg, name))

    def pictures(self):
        """{name: JPEG bytes} of everyone with a profile picture."""
        return dict(self.query("SELECT name, picture FROM users WHERE picture IS NOT NULL"))

    def set_blocked(self, user, other, on):
        if on:
            self.query("INSERT OR IGNORE INTO blocks (user, blocked) VALUES (?, ?)", (user, other))
        else:
            self.query("DELETE FROM blocks WHERE user = ? AND blocked = ?", (user, other))

    def blocked_by(self, user):
        """Names `user` has blocked."""
        return [name for (name,) in self.query("SELECT blocked FROM blocks WHERE user = ? ORDER BY blocked", (user,))]

    def is_blocked(self, user, other):
        """Has `user` blocked `other`?"""
        return bool(self.query("SELECT 1 FROM blocks WHERE user = ? AND blocked = ?", (user, other)))

    def set_last_seen(self, name, ts):
        self.query("UPDATE users SET last_seen = ? WHERE name = ?", (ts, name))

    def last_seen(self, name):
        """When this person last went offline (a Unix time), or None if never."""
        rows = self.query("SELECT last_seen FROM users WHERE name = ?", (name,))
        return rows[0][0] if rows else None

    def find_name(self, name):
        """The exact spelling of a user's name (matching ignores case), or None if no such user."""
        rows = self.query("SELECT name FROM users WHERE name = ?", (name,))
        return rows[0][0] if rows else None

    def search_users(self, text, limit=10):
        """Names containing `text` anywhere, ignoring case (instr = "position of text inside name")."""
        rows = self.query("SELECT name FROM users WHERE instr(lower(name), lower(?)) > 0 ORDER BY name LIMIT ?",
                          (text, limit))
        return [name for (name,) in rows]

    # ---- rooms and messages ----
    def add_room(self, name, owner=None, password=None, group=False):
        """Make a room. With a password it is private: only members, or people who know the password, get in.
        A group is private with no password at all: its owner adds members by name."""
        salt = os.urandom(16) if password else None
        self.query("INSERT OR IGNORE INTO rooms (name, owner, salt, pw_hash, is_group) VALUES (?, ?, ?, ?, ?)",
                   (name, owner, salt, password and self.hash_password(password, salt), int(group)))
        if password or group:
            self.add_member(name, owner)

    def room_names(self):
        return [name for (name,) in self.query("SELECT name FROM rooms ORDER BY rowid")]

    def room_info(self, name):
        """(owner, is it private?) of a room."""
        rows = self.query("SELECT owner, pw_hash IS NOT NULL OR is_group FROM rooms WHERE name = ?", (name,))
        return (rows[0][0], bool(rows[0][1])) if rows else (None, False)

    def groups(self):
        """{group name: set of its members}."""
        result = {}
        for name, user in self.query("SELECT r.name, m.user FROM rooms r JOIN members m ON m.room = r.name "
                                     "WHERE r.is_group = 1"):
            result.setdefault(name, set()).add(user)
        return result

    def set_room_password(self, name, password):
        """New password (a public room becomes private). Members keep their access."""
        salt = os.urandom(16)
        self.query("UPDATE rooms SET salt = ?, pw_hash = ? WHERE name = ?", (salt, self.hash_password(password, salt), name))

    def delete_room(self, name):
        """Remove a room and everything said in it, all at once."""
        with self.lock, self.conn:
            in_room = "SELECT id FROM messages WHERE room = ?"
            for table in ("reactions", "polls", "votes", "stars"):
                self.conn.execute(f"DELETE FROM {table} WHERE message_id IN ({in_room})", (name,))
            self.conn.execute("DELETE FROM files WHERE id IN (SELECT file_id FROM messages WHERE room = ?)", (name,))
            for sql in ("DELETE FROM messages WHERE room = ?", "DELETE FROM members WHERE room = ?",
                        "DELETE FROM pins WHERE room = ?", "DELETE FROM room_reads WHERE room = ?",
                        "DELETE FROM mutes WHERE room = ?", "DELETE FROM rooms WHERE name = ?"):
                self.conn.execute(sql, (name,))

    def private_rooms(self):
        return [name for (name,) in self.query("SELECT name FROM rooms WHERE pw_hash IS NOT NULL")]

    def check_room_password(self, name, password):
        rows = self.query("SELECT salt, pw_hash FROM rooms WHERE name = ? AND pw_hash IS NOT NULL", (name,))
        return bool(rows) and hmac.compare_digest(self.hash_password(password, rows[0][0]), rows[0][1])

    def add_member(self, room, user):
        self.query("INSERT OR IGNORE INTO members VALUES (?, ?)", (room, user))

    def is_member(self, room, user):
        return bool(self.query("SELECT 1 FROM members WHERE room = ? AND user = ?", (room, user)))

    def remove_member(self, room, user):
        self.query("DELETE FROM members WHERE room = ? AND user = ?", (room, user))

    # ---- moderation: a room's owner can mute people there ----
    def set_muted(self, room, user, muted):
        if muted:
            self.query("INSERT OR IGNORE INTO mutes VALUES (?, ?)", (room, user))
        else:
            self.query("DELETE FROM mutes WHERE room = ? AND user = ?", (room, user))

    def muted_in(self, room):
        return [user for (user,) in self.query("SELECT user FROM mutes WHERE room = ? ORDER BY user", (room,))]

    def save_message(self, room, sender, text, ts, reply_to=None, file_id=None, expires=None):
        """Store a message and return its id (used later to edit or delete it)."""
        with self.lock, self.conn:
            return self.conn.execute(
                "INSERT INTO messages (room, sender, text, ts, reply_to, file_id, expires) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (room, sender, text, ts, reply_to, file_id, expires)).lastrowid

    def recent_messages(self, room, limit=50, before=None):
        """The last `limit` messages of a room (only those older than id `before`, if given), oldest first,
        as (id, sender, text, ts, edited, seen, reply_to, file_id, expires)."""
        rows = self.query("SELECT id, sender, text, ts, edited, seen, reply_to, file_id, expires FROM messages "
                          "WHERE room = ? AND id < ? ORDER BY id DESC LIMIT ?", (room, before or 2 ** 62, limit))
        return rows[::-1]

    def expired(self, now):
        """(id, room) of disappearing messages whose time is up."""
        return self.query("SELECT id, room FROM messages WHERE expires <= ?", (now,))

    def readers(self, room, msg_id):
        """People who have seen message `msg_id` of `room` (it was there when they last left or entered it)."""
        return [u for (u,) in self.query("SELECT user FROM room_reads WHERE room = ? AND last_id >= ?", (room, msg_id))]

    def search_messages(self, room, text, limit=20):
        """The newest messages in `room` containing `text` (any case), as (id, sender, text, ts)."""
        return self.query("SELECT id, sender, text, ts FROM messages WHERE room = ? AND instr(lower(text), lower(?)) > 0 "
                          "ORDER BY id DESC LIMIT ?", (room, text, limit))

    def mark_room_read(self, user, room):
        """`user` has seen everything said in `room` so far."""
        self.query("INSERT OR REPLACE INTO room_reads (user, room, last_id) "
                   "SELECT ?, ?, coalesce(max(id), 0) FROM messages WHERE room = ?", (user, room, room))

    def unread_counts(self, user):
        """{room: how many messages others wrote there since `user` last looked}, for rooms they have opened."""
        return dict(self.query("SELECT m.room, count(*) FROM messages m JOIN room_reads r ON r.room = m.room "
                               "AND r.user = ? WHERE m.id > r.last_id AND m.sender != ? GROUP BY m.room", (user, user)))

    def mark_read(self, room, reader):
        """`reader` has seen everyone else's messages in this private chat. Returns how many were new."""
        with self.lock, self.conn:
            return self.conn.execute("UPDATE messages SET seen = 1 WHERE room = ? AND sender != ? AND seen = 0",
                                     (room, reader)).rowcount

    def get_message(self, msg_id):
        """(room, sender, text, file_id) of a message, or None if it doesn't exist."""
        rows = self.query("SELECT room, sender, text, file_id FROM messages WHERE id = ?", (msg_id,))
        return rows[0] if rows else None

    def edit_message(self, msg_id, text):
        self.query("UPDATE messages SET text = ?, edited = 1 WHERE id = ?", (text, msg_id))

    def delete_message(self, msg_id):
        with self.lock, self.conn:  # all deletes happen together, or none
            self.conn.execute("DELETE FROM reactions WHERE message_id = ?", (msg_id,))
            self.conn.execute("DELETE FROM pins WHERE message_id = ?", (msg_id,))
            self.conn.execute("DELETE FROM polls WHERE message_id = ?", (msg_id,))
            self.conn.execute("DELETE FROM votes WHERE message_id = ?", (msg_id,))
            self.conn.execute("DELETE FROM stars WHERE message_id = ?", (msg_id,))
            self.conn.execute("DELETE FROM files WHERE id = (SELECT file_id FROM messages WHERE id = ?)", (msg_id,))
            self.conn.execute("DELETE FROM messages WHERE id = ?", (msg_id,))

    # ---- shared files ----
    def save_file(self, name, mime, data):
        with self.lock, self.conn:
            return self.conn.execute("INSERT INTO files (name, mime, size, data) VALUES (?, ?, ?, ?)",
                                     (name, mime, len(data), bytes(data))).lastrowid

    def file_info(self, file_id):
        """{"id", "name", "mime", "size"} of a file (what a message shows), or None."""
        rows = self.query("SELECT name, mime, size FROM files WHERE id = ?", (file_id,))
        return dict(zip(("id", "name", "mime", "size"), (file_id, *rows[0]))) if rows else None

    def file_data(self, file_id):
        """(room the file was shared in, its bytes), or None."""
        rows = self.query("SELECT m.room, f.data FROM files f JOIN messages m ON m.file_id = f.id WHERE f.id = ?",
                          (file_id,))
        return rows[0] if rows else None

    # ---- pinned messages ----
    def pinned(self, room):
        """Id of the message pinned in this room / private chat, or None."""
        rows = self.query("SELECT message_id FROM pins WHERE room = ?", (room,))
        return rows[0][0] if rows else None

    def set_pin(self, room, msg_id):
        """Pin `msg_id` (replacing any earlier pin), or unpin with None."""
        if msg_id:
            self.query("INSERT OR REPLACE INTO pins VALUES (?, ?)", (room, msg_id))
        else:
            self.query("DELETE FROM pins WHERE room = ?", (room,))

    # ---- polls ----
    def save_poll(self, msg_id, options):
        self.query("INSERT INTO polls VALUES (?, ?)", (msg_id, json.dumps(options)))

    def polls_for(self, msg_ids):
        """{message id: {"options": [...], "votes": [[names for option 0], [names for option 1], ...]}}."""
        if not msg_ids:
            return {}
        marks = ",".join("?" * len(msg_ids))
        result = {i: {"options": json.loads(options), "votes": []}
                  for i, options in self.query(f"SELECT message_id, options FROM polls WHERE message_id IN ({marks})",
                                               list(msg_ids))}
        for poll in result.values():
            poll["votes"] = [[] for _ in poll["options"]]
        for i, user, choice in self.query(f"SELECT message_id, user, choice FROM votes WHERE message_id IN ({marks}) "
                                          "ORDER BY rowid", list(msg_ids)):
            result[i]["votes"][choice].append(user)
        return result

    def vote(self, msg_id, user, choice):
        """Vote for `choice`; voting for your current choice again takes the vote back."""
        with self.lock, self.conn:
            if not self.conn.execute("DELETE FROM votes WHERE message_id = ? AND user = ? AND choice = ?",
                                     (msg_id, user, choice)).rowcount:
                self.conn.execute("INSERT OR REPLACE INTO votes VALUES (?, ?, ?)", (msg_id, user, choice))

    # ---- scheduled messages: sent by the server at a time the sender picked ----
    def add_scheduled(self, sender, target, text, at):
        self.query("INSERT INTO scheduled (sender, target, text, at) VALUES (?, ?, ?, ?)", (sender, target, text, at))

    def scheduled_for(self, sender):
        """(id, target, text, at) of everything `sender` has waiting, soonest first."""
        return self.query("SELECT id, target, text, at FROM scheduled WHERE sender = ? ORDER BY at", (sender,))

    def delete_scheduled(self, sched_id, sender):
        self.query("DELETE FROM scheduled WHERE id = ? AND sender = ?", (sched_id, sender))

    def take_due(self, now):
        """Remove and return (sender, target, text) of the scheduled messages whose time has come, oldest first."""
        with self.lock, self.conn:  # taken and removed together, so nothing is sent twice
            rows = self.conn.execute("SELECT sender, target, text FROM scheduled WHERE at <= ? ORDER BY at", (now,)).fetchall()
            self.conn.execute("DELETE FROM scheduled WHERE at <= ?", (now,))
        return rows

    # ---- saved (starred) messages ----
    def toggle_star(self, user, msg_id):
        with self.lock, self.conn:
            if not self.conn.execute("DELETE FROM stars WHERE user = ? AND message_id = ?", (user, msg_id)).rowcount:
                self.conn.execute("INSERT INTO stars VALUES (?, ?)", (user, msg_id))

    def starred(self, user, limit=100):
        """The messages `user` saved, newest save first, as (id, room, sender, text, ts, file_id)."""
        return self.query("SELECT m.id, m.room, m.sender, m.text, m.ts, m.file_id FROM stars s "
                          "JOIN messages m ON m.id = s.message_id WHERE s.user = ? ORDER BY s.rowid DESC LIMIT ?",
                          (user, limit))

    # ---- emoji reactions ----
    def toggle_reaction(self, msg_id, user, emoji):
        """Add the reaction, or take it back if this user already gave it. Returns the message's reactions."""
        with self.lock, self.conn:
            removed = self.conn.execute("DELETE FROM reactions WHERE message_id = ? AND user = ? AND emoji = ?",
                                        (msg_id, user, emoji)).rowcount
            if not removed:
                self.conn.execute("INSERT INTO reactions VALUES (?, ?, ?)", (msg_id, user, emoji))
        return self.reactions_for([msg_id]).get(msg_id, {})

    def reactions_for(self, msg_ids):
        """{message id: {emoji: [names who gave it]}} for the given messages."""
        if not msg_ids:
            return {}
        marks = ",".join("?" * len(msg_ids))  # one "?" per id, e.g. "?,?,?"
        rows = self.query(f"SELECT message_id, emoji, user FROM reactions WHERE message_id IN ({marks}) ORDER BY rowid",
                          msg_ids)
        result = {}
        for msg_id, emoji, user in rows:
            result.setdefault(msg_id, {}).setdefault(emoji, []).append(user)
        return result
