"""ChitChat storage: user accounts in one SQLite file (Python's built-in sqlite3).

Passwords are never stored. We store a random salt and a PBKDF2 hash of password + salt;
at login we hash what the user typed the same way and compare.
"""
import hashlib
import hmac
import os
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
                          created REAL NOT NULL)""")

    def query(self, sql, args=()):
        with self.lock, self.conn:  # "with conn" saves the change (or undoes it if something fails)
            return self.conn.execute(sql, args).fetchall()

    @staticmethod
    def hash_password(password, salt):
        return hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 200_000)  # slow on purpose

    def create_user(self, email, name, password):
        """Make an account. Returns None if it worked, otherwise a message for the user."""
        if self.query("SELECT 1 FROM users WHERE email = ?", (email,)):
            return "That email is already registered"  # checked first: it's the more useful message
        salt = os.urandom(16)
        try:
            self.query("INSERT INTO users VALUES (?, ?, ?, ?, ?)",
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
