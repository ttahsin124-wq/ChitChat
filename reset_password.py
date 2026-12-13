"""Forgot a password? Set a new one. Run this on the server machine:  python reset_password.py

Passwords are stored only as hashes, so an old password can never be shown, only replaced.
The new password is typed without being shown on screen.
"""
from getpass import getpass
from pathlib import Path

from db import Database

db = Database(Path(__file__).with_name("chitchat.db"))

print("Accounts:")
for name, email in db.accounts():
    print(f"  {name:<16} {email}")

email = input("\nEmail of the account to reset: ").strip().lower()
password = getpass("New password (8-128 characters, hidden): ")
if not 8 <= len(password) <= 128:
    print("Password must be 8-128 characters. Nothing changed.")
elif password != getpass("Type it again: "):
    print("The two passwords don't match. Nothing changed.")
elif db.set_password(email, password):
    print(f"Done. Sign in as {email} with the new password.")
else:
    print(f"No account with the email {email}. Nothing changed.")
