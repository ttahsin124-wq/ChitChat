"""Self-check for the chat server. Run: python -m unittest test_server.py"""
import base64
import json
import os
import socket
import ssl
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import loadtest
from server import HERE, ChatServer

TLS = ssl.create_default_context(cafile=HERE / "cert.pem")
TLS.check_hostname = False
PASSWORD = "password123"


def start_server(db_path):
    server = ChatServer(port=0, db_path=db_path)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


class Peer:
    """A test client. Signs in (or registers) as soon as it connects."""

    def __init__(self, port, name, register=True, password=PASSWORD, kind=None, **extra):
        self.sock = TLS.wrap_socket(socket.create_connection(("127.0.0.1", port), timeout=5))
        self.lines = self.sock.makefile("rb")
        self.send(type=kind or ("register" if register else "login"), email=f"{name.lower()}@test.dev",
                  password=password, name=name, **extra)

    def send(self, **msg):
        self.sock.sendall((json.dumps(msg) + "\n").encode())

    def until(self, kind, **match):
        """Read lines until one of this type (and matching fields) arrives; return it."""
        while True:
            msg = json.loads(self.lines.readline())
            if msg["type"] == kind and all(msg.get(k) == v for k, v in match.items()):
                return msg

    def first_of(self, *kinds):
        """Read lines until any of these types arrives; return it (to prove what came first)."""
        while True:
            msg = json.loads(self.lines.readline())
            if msg["type"] in kinds:
                return msg


class ChatTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)  # Windows keeps the open db locked
        cls.server = start_server(Path(cls.tmp.name) / "chat.db")

    def peer(self, name, **kw):
        return Peer(self.server.port, name, **kw)

    def test_register_then_login(self):
        self.peer("alice").until("welcome", name="alice")
        self.assertEqual(self.peer("alice", register=False, password="wrong-pass").until("error")["text"],
                         "Wrong email or password")
        self.peer("alice", register=False).until("welcome", name="alice")

    def test_reset_forgotten_password(self):
        self.peer("pia").until("welcome")
        self.assertTrue(self.server.db.set_password("pia@test.dev", "brand-new-pass"))
        self.assertFalse(self.server.db.set_password("nobody@test.dev", "brand-new-pass"))
        self.assertEqual(self.peer("pia", register=False).until("error")["text"], "Wrong email or password")
        self.peer("pia", register=False, password="brand-new-pass").until("welcome", name="pia")

    def test_forgot_password_with_recovery_code(self):
        code = self.peer("quinn").until("welcome")["recovery_code"]
        self.assertIsNone(self.peer("quinn", register=False).until("welcome")["recovery_code"])  # shown only once

        def reset(c):
            return self.peer("quinn", kind="reset", code=c, password="brand-new-pass")
        self.assertEqual(reset("0000-0000-0000-0000").until("error")["text"], "Wrong email or recovery code")
        new_code = reset(code.upper()).until("welcome", name="quinn")["recovery_code"]  # case doesn't matter
        self.assertNotEqual(new_code, code)
        self.assertEqual(reset(code).until("error")["text"], "Wrong email or recovery code")  # old code used up
        self.peer("quinn", register=False, password="brand-new-pass").until("welcome", name="quinn")

    def test_presence_online_and_last_seen(self):
        rex = self.peer("rex")
        rex.until("joined")
        sal = self.peer("sal")
        self.assertTrue(rex.until("presence", name="sal")["online"])
        sal.sock.shutdown(socket.SHUT_RDWR)  # sal goes offline
        gone = rex.until("presence", name="sal")
        self.assertFalse(gone["online"])
        self.assertAlmostEqual(gone["last_seen"], time.time(), delta=10)
        rex.send(type="search", q="sal")
        self.assertEqual(rex.until("search_results")["users"], [{"name": "sal", **{k: gone[k] for k in ("online", "last_seen")}}])

    def test_read_receipts(self):
        tom, uma = self.peer("tom"), self.peer("uma")
        tom.until("joined")
        uma.until("joined")
        tom.send(type="dm", to="uma", text="did you see this?")
        self.assertFalse(uma.until("dm")["seen"])
        uma.send(type="read", **{"with": "tom"})
        self.assertEqual(tom.until("read")["by"], "uma")
        tom.send(type="dm_open", **{"with": "uma"})
        self.assertTrue(tom.until("dm_history")["messages"][-1]["seen"])  # remembered in the database

    def test_reply_quotes_the_original(self):
        vic, wes = self.peer("vic"), self.peer("wes")
        vic.until("joined")
        wes.until("joined")
        vic.send(type="msg", text="pizza tonight?")
        original = wes.until("msg", text="pizza tonight?")
        wes.send(type="msg", text="yes!", reply_to=original["id"])
        reply = vic.until("msg", text="yes!")["reply"]
        self.assertEqual(reply, {"id": original["id"], "from": "vic", "text": "pizza tonight?"})
        vic.send(type="dm", to="wes", text="secret")
        secret = vic.until("dm", text="secret")
        vic.send(type="msg", text="quoting a private message", reply_to=secret["id"])
        self.assertIsNone(wes.until("msg", text="quoting a private message")["reply"])  # not in this room: no quote

    def test_change_password_and_new_recovery_code(self):
        xia = self.peer("xia")
        first_code = xia.until("welcome")["recovery_code"]
        xia.send(type="change_password", old="wrong-pass", new="another-pass")
        self.assertEqual(xia.until("account"), {"type": "account", "ok": False, "text": "Your current password is wrong"})
        xia.send(type="change_password", old=PASSWORD, new="another-pass")
        self.assertTrue(xia.until("account")["ok"])
        xia.send(type="new_code", password="another-pass")
        new_code = xia.until("account")["code"]
        self.assertNotEqual(new_code, first_code)
        old = self.peer("xia", kind="reset", code=first_code, password="third-pass-1")
        self.assertEqual(old.until("error")["text"], "Wrong email or recovery code")  # old code was replaced
        self.peer("xia", register=False, password="another-pass").until("welcome", name="xia")

    def send_file(self, peer, data, **extra):
        """Share `data` the way the web page does: start, base64 pieces, end."""
        b64 = base64.b64encode(data).decode()
        peer.send(type="file_start", name="photo.png", mime="image/png", size=len(data), **extra)
        for start in range(0, len(b64), 48_000):
            peer.send(type="file_chunk", data=b64[start:start + 48_000])
        peer.send(type="file_end")

    def fetch_file(self, peer, file_id):
        peer.send(type="file_get", id=file_id)
        parts = []
        while not parts or not parts[-1]["last"]:
            parts.append(peer.first_of("file_part", "error"))
            if parts[-1]["type"] == "error":
                return parts[-1]["text"]
        return base64.b64decode("".join(p["data"] for p in parts))

    def test_files_travel_in_pieces(self):
        yan, zed, amy = self.peer("yan"), self.peer("zed"), self.peer("amy")
        for p in (yan, zed, amy):
            p.until("joined")
        data = os.urandom(100_000)  # big enough to need 3 pieces each way
        self.send_file(yan, data)
        msg = zed.until("msg", text="photo.png")
        self.assertEqual(msg["file"], {"id": msg["file"]["id"], "name": "photo.png", "mime": "image/png", "size": 100_000})
        self.assertEqual(self.fetch_file(zed, msg["file"]["id"]), data)

        self.send_file(yan, b"just for zed", to="zed")  # a private file
        private = zed.until("dm", text="photo.png")["file"]["id"]
        self.assertEqual(self.fetch_file(zed, private), b"just for zed")
        self.assertEqual(self.fetch_file(amy, private), "No such file")  # not amy's conversation

        yan.send(type="file_start", name="huge.bin", mime="", size=3 * 1024 * 1024)
        self.assertEqual(yan.until("error")["text"], "Files can be up to 2 MB")

    def test_private_room_needs_its_password(self):
        bea, cal = self.peer("bea"), self.peer("cal")
        bea.until("joined")
        cal.until("joined")
        bea.send(type="join", room="secret", password="open-sesame")
        bea.until("joined", room="secret")
        while "secret" not in cal.until("rooms")["private"]:  # skip room lists sent before it was made
            pass
        cal.send(type="join", room="secret")
        self.assertEqual(cal.until("locked")["text"], "#secret is private: enter its password")
        cal.send(type="join", room="secret", password="wrong")
        self.assertEqual(cal.until("locked")["text"], "Wrong password for #secret")
        cal.send(type="join", room="secret", password="open-sesame")
        cal.until("joined", room="secret")
        cal.send(type="join", room="lobby")
        cal.until("joined", room="lobby")
        cal.send(type="join", room="secret")  # a member now: no password needed
        cal.until("joined", room="secret")

    def test_room_owner_can_moderate(self):
        dee, eli = self.peer("dee"), self.peer("eli")
        dee.until("joined")
        eli.until("joined")
        dee.send(type="join", room="dees-room")
        self.assertEqual(dee.until("joined", room="dees-room")["owner"], "dee")
        eli.send(type="join", room="dees-room")
        eli.until("joined", room="dees-room")
        eli.send(type="kick", user="dee")  # not the owner
        self.assertEqual(eli.until("error")["text"], "Only the room's owner can do that")

        eli.send(type="msg", text="spam spam")
        spam = dee.until("msg", text="spam spam")
        dee.send(type="delete", id=spam["id"])  # the owner deletes someone else's message
        self.assertEqual(eli.until("deleted")["id"], spam["id"])

        dee.send(type="mute", user="eli", on=True)
        self.assertEqual(eli.until("muted")["muted"], ["eli"])
        eli.send(type="msg", text="can I talk?")
        self.assertEqual(eli.until("error")["text"], "The owner of #dees-room has muted you here")
        dee.send(type="mute", user="eli", on=False)
        self.assertEqual(eli.until("muted")["muted"], [])

        dee.send(type="kick", user="eli")
        eli.until("joined", room="lobby")
        self.assertEqual(eli.until("error")["text"], "dee removed you from #dees-room")

    def test_rate_limit_stops_spam(self):
        fin, gil = self.peer("fin"), self.peer("gil")
        fin.until("joined")
        gil.until("joined")
        for n in range(6):
            fin.send(type="msg", text=f"spam {n}")
        self.assertEqual(fin.until("error")["text"], "Slow down: at most 5 messages every 5 seconds")
        got = [gil.until("msg", **{"from": "fin"})["text"] for _ in range(5)]
        self.assertEqual(got, [f"spam {n}" for n in range(5)])  # the 6th never went out
        gil.send(type="msg", text="others can still talk")
        gil.until("msg", text="others can still talk")

    def test_owner_invites_by_name(self):
        hana, ivy = self.peer("hana"), self.peer("ivy")
        hana.until("joined")
        ivy.until("joined")
        ivy.send(type="invite", user="hana")  # ivy owns nothing here
        self.assertEqual(ivy.until("error")["text"], "Only the room's owner can do that")
        hana.send(type="join", room="hanas-den", password="den-pass")
        hana.until("joined", room="hanas-den")
        hana.send(type="invite", user="nobody-here")
        self.assertEqual(hana.until("error")["text"], "No one is called nobody-here")
        hana.send(type="invite", user="IVY")  # any capitals
        self.assertEqual(ivy.until("invited"), {"type": "invited", "room": "hanas-den", "by": "hana"})
        ivy.send(type="join", room="hanas-den")  # no password needed now
        ivy.until("joined", room="hanas-den")
        ivy.send(type="join", room="pub-room")
        ivy.until("joined", room="pub-room")
        ivy.send(type="invite", user="hana")
        self.assertEqual(ivy.until("error")["text"], "#pub-room is public: anyone can already join")

    def test_owner_changes_password_and_deletes_room(self):
        jay, kat = self.peer("jay"), self.peer("kat")
        jay.until("joined")
        kat.until("joined")
        jay.send(type="join", room="jays-room", password="old-pass")
        jay.until("joined", room="jays-room")
        kat.send(type="room_delete")  # kat doesn't own the lobby
        self.assertEqual(kat.until("error")["text"], "Only the room's owner can do that")

        jay.send(type="room_password", password="new-pass")
        jay.until("system", text="jay set a new room password")
        kat.send(type="join", room="jays-room", password="old-pass")
        self.assertEqual(kat.until("locked")["text"], "Wrong password for #jays-room")
        kat.send(type="join", room="jays-room", password="new-pass")
        kat.until("joined", room="jays-room")

        kat.send(type="msg", text="soon gone")
        kat.until("msg", text="soon gone")
        jay.send(type="room_delete")
        kat.until("joined", room="lobby")
        self.assertEqual(kat.until("error")["text"], "jay deleted #jays-room")
        while "jays-room" in kat.until("rooms")["rooms"]:  # skip room lists sent before the delete
            pass
        jay.send(type="join", room="jays-room")  # the name is free again, with no old messages
        self.assertEqual(jay.until("joined", room="jays-room")["history"], [])

    def test_find_messages_in_this_chat_only(self):
        lou, max_ = self.peer("lou"), self.peer("max")
        lou.until("joined")
        max_.until("joined")
        lou.send(type="join", room="find-room")
        lou.until("joined", room="find-room")
        lou.send(type="msg", text="The Meeting is at 5")
        lou.until("msg", text="The Meeting is at 5")
        lou.send(type="dm", to="max", text="secret meeting plans")
        lou.until("dm", text="secret meeting plans")

        lou.send(type="find", q="meeting")  # in my room: only the room's message
        self.assertEqual([r["text"] for r in lou.until("found")["results"]], ["The Meeting is at 5"])
        max_.send(type="find", q="meeting", **{"with": "lou"})  # in max's private chat with lou
        self.assertEqual([r["text"] for r in max_.until("found")["results"]], ["secret meeting plans"])
        max_.send(type="find", q="xyz-not-there")
        self.assertEqual(max_.until("found")["results"], [])

    def test_pin_messages(self):
        nora, oli = self.peer("nora"), self.peer("oli")
        nora.until("joined")
        oli.until("joined")
        nora.send(type="join", room="pin-room")
        nora.until("joined", room="pin-room")
        oli.send(type="join", room="pin-room")
        oli.until("joined", room="pin-room")
        oli.send(type="msg", text="rules: be kind")
        rules = nora.until("msg", text="rules: be kind")
        oli.send(type="pin", id=rules["id"])  # not the owner
        self.assertEqual(oli.until("error")["text"], "Only the room's owner can pin messages")
        nora.send(type="pin", id=rules["id"])
        self.assertEqual(oli.until("pinned"), {"type": "pinned", "key": "pin-room",
                                               "message": {"id": rules["id"], "from": "oli", "text": "rules: be kind"}})
        oli.send(type="join", room="lobby")
        oli.until("joined", room="lobby")
        oli.send(type="join", room="pin-room")  # the pin is remembered
        self.assertEqual(oli.until("joined", room="pin-room")["pinned"]["id"], rules["id"])
        nora.send(type="pin", id=rules["id"])  # pinning the pinned message unpins it
        self.assertIsNone(oli.until("pinned")["message"])

        oli.send(type="dm", to="nora", text="our plan")
        plan = oli.until("dm", text="our plan")
        oli.send(type="pin", id=plan["id"])  # either person may pin in a private chat
        self.assertEqual(nora.until("pinned", key="dm:nora|oli")["message"]["text"], "our plan")
        oli.send(type="delete", id=plan["id"])
        oli.until("deleted")
        oli.send(type="dm_open", **{"with": "nora"})
        self.assertIsNone(oli.until("dm_history")["pinned"])  # deleting the message removed the pin

    def test_group_chat_is_only_for_its_members(self):
        pam, quin, rob = self.peer("pam"), self.peer("quin"), self.peer("rob")
        for p in (pam, quin, rob):
            p.until("joined")
        pam.send(type="group", name="trip", members=["nobody-x"])
        self.assertEqual(pam.until("error")["text"], "No one is called nobody-x")
        pam.send(type="group", name="trip", members=["quin"])
        pam.until("joined", room="trip")
        self.assertEqual(quin.until("invited"), {"type": "invited", "room": "trip", "by": "pam"})
        while "trip" not in quin.until("rooms")["groups"]:  # quin's room list now shows the group
            pass
        rooms = rob.until("rooms")
        self.assertNotIn("trip", rooms["rooms"])  # rob doesn't even see it
        rob.send(type="join", room="trip")
        self.assertEqual(rob.until("error")["text"], "#trip is a group: only people its owner added can go in")
        quin.send(type="join", room="trip")
        quin.until("joined", room="trip")
        pam.send(type="room_password", password="abcd")
        self.assertEqual(pam.until("error")["text"], "Groups have no password: add people by name")

    def test_polls(self):
        sue, tim = self.peer("sue"), self.peer("tim")
        sue.until("joined")
        tim.until("joined")
        sue.send(type="poll", question="Lunch?", options=["pizza"])
        self.assertEqual(sue.until("error")["text"], "A poll needs a question and 2-6 options")
        sue.send(type="poll", question="Lunch?", options=["pizza", "rice", "  "])  # blank options are dropped
        poll = tim.until("msg", text="Lunch?")
        self.assertEqual(poll["poll"], {"options": ["pizza", "rice"], "votes": [[], []]})
        tim.send(type="vote", id=poll["id"], choice=1)
        self.assertEqual(sue.until("poll")["votes"], [[], ["tim"]])
        sue.send(type="vote", id=poll["id"], choice=1)
        self.assertEqual(tim.until("poll", votes=[[], ["tim", "sue"]])["id"], poll["id"])
        tim.send(type="vote", id=poll["id"], choice=0)  # change my vote
        sue.until("poll", votes=[["tim"], ["sue"]])
        tim.send(type="vote", id=poll["id"], choice=0)  # same choice again: take it back
        sue.until("poll", votes=[[], ["sue"]])
        tim.send(type="vote", id=poll["id"], choice=7)  # no such option: ignored
        tim.send(type="join", room="lobby-2")
        tim.until("joined", room="lobby-2")
        tim.send(type="join", room="lobby")  # votes are saved
        history = tim.until("joined", room="lobby")["history"]
        self.assertEqual(next(m for m in history if m["id"] == poll["id"])["poll"]["votes"], [[], ["sue"]])

    def test_mention_reaches_someone_in_another_room(self):
        mena, menb = self.peer("mena"), self.peer("menb")
        mena.until("joined")
        menb.until("joined")
        menb.send(type="join", room="games")
        menb.until("joined", room="games")
        mena.send(type="msg", text="hey @MENB look")  # any case
        self.assertEqual(menb.until("mention"), {"type": "mention", "room": "lobby", "from": "mena", "text": "hey @MENB look"})

    def test_older_messages_page_by_page(self):
        olda, oldb = self.peer("olda"), self.peer("oldb")
        olda.until("joined")
        oldb.until("joined")
        key = "dm:olda|oldb"
        ids = [self.server.db.save_message(key, "olda", f"old {n}", time.time()) for n in range(60)]
        olda.send(type="dm_open", **{"with": "oldb"})
        newest = olda.until("dm_history")["messages"]
        self.assertEqual([m["id"] for m in newest], ids[10:])  # the last 50
        olda.send(type="older", **{"with": "oldb"}, before=newest[0]["id"])
        older = olda.until("older")
        self.assertEqual((older["key"], [m["id"] for m in older["messages"]]), (key, ids[:10]))
        self.assertEqual(older["messages"][0]["to"], "oldb")
        oldb.send(type="older", before=ids[0])  # oldb's room (lobby): only messages older than that id
        self.assertTrue(all(m["id"] < ids[0] for m in oldb.until("older")["messages"]))

    def test_seen_by_in_a_group(self):
        seena, seenb, seenc = self.peer("seena"), self.peer("seenb"), self.peer("seenc")
        for p in (seena, seenb, seenc):
            p.until("joined")
        seena.send(type="group", name="seen-grp", members=["seenb", "seenc"])
        seena.until("joined", room="seen-grp")
        seena.send(type="msg", text="did you all see?")
        sent = seena.until("msg", text="did you all see?")
        seena.send(type="seen", id=sent["id"])
        self.assertEqual(seena.until("seen_by")["names"], [])
        seenb.send(type="join", room="seen-grp")
        seenb.until("joined", room="seen-grp")
        seena.send(type="seen", id=sent["id"])
        self.assertEqual(seena.until("seen_by")["names"], ["seenb"])
        seenc.send(type="seen", id=sent["id"])  # not in the group's room, but a member: may ask
        self.assertEqual(seenc.until("seen_by")["names"], ["seenb"])

    def test_disappearing_messages(self):
        gonea, goneb = self.peer("gonea"), self.peer("goneb")
        gonea.until("joined")
        goneb.until("joined")
        gonea.send(type="dm", to="goneb", text="bye soon", ttl=12345)  # not an offered time: kept forever
        self.assertIsNone(goneb.until("dm", text="bye soon")["expires"])
        gonea.send(type="dm", to="goneb", text="gone in 30", ttl=30)
        msg = goneb.until("dm", text="gone in 30")
        self.assertAlmostEqual(msg["expires"], msg["ts"] + 30)
        self.server.db.query("UPDATE messages SET expires = ? WHERE id = ?", (time.time() - 1, msg["id"]))  # time's up
        self.assertEqual(gonea.until("deleted")["id"], msg["id"])
        self.assertIsNone(self.server.db.get_message(msg["id"]))

    def test_save_messages(self):
        stara, starb = self.peer("stara"), self.peer("starb")
        self.assertEqual(stara.until("saved")["messages"], [])
        stara.until("joined")
        starb.until("joined")
        starb.send(type="dm", to="stara", text="keep this")
        msg = stara.until("dm", text="keep this")
        stara.send(type="star", id=msg["id"])
        saved = stara.until("saved")["messages"]
        self.assertEqual([(s["id"], s["where"], s["from"], s["text"]) for s in saved], [(msg["id"], "starb", "starb", "keep this")])
        stara.send(type="star", id=msg["id"])  # again: unsaved
        self.assertEqual(stara.until("saved")["messages"], [])
        starc = self.peer("starc")
        starc.until("joined")
        starc.send(type="star", id=msg["id"])  # someone else's private chat
        self.assertEqual(starc.until("error")["text"], "No such message")

    def test_scheduled_messages(self):
        scha, schb = self.peer("scha"), self.peer("schb")
        self.assertEqual(scha.until("scheduled")["items"], [])
        scha.until("joined")
        schb.until("joined")
        scha.send(type="schedule", text="too late", at=time.time() - 5)
        self.assertEqual(scha.until("error")["text"], "Pick a time within the next 7 days")
        scha.send(type="schedule", text="cancel me", at=time.time() + 600)
        cancel = scha.until("scheduled")["items"][0]
        self.assertEqual((cancel["to"], cancel["text"]), ("#lobby", "cancel me"))
        scha.send(type="unschedule", id=cancel["id"])
        self.assertEqual(scha.until("scheduled")["items"], [])
        scha.send(type="schedule", text="later, privately", to="schb", at=time.time() + 600)
        self.assertEqual(scha.until("scheduled")["items"][0]["to"], "schb")
        self.server.db.query("UPDATE scheduled SET at = ? WHERE sender = 'scha'", (time.time() - 1,))  # time's up
        self.assertEqual(schb.until("dm", text="later, privately")["from"], "scha")
        self.assertEqual(scha.until("scheduled")["items"], [])

    def test_export_a_whole_chat(self):
        expa, expb = self.peer("expa"), self.peer("expb")
        expa.until("joined")
        expb.until("joined")
        for n in range(60):  # more than the 50 a chat opens with
            self.server.db.save_message("dm:expa|expb", "expb", f"line {n}", time.time())
        expa.send(type="export", **{"with": "expb"})
        got = expa.until("export")
        self.assertEqual((got["key"], len(got["messages"]), got["messages"][-1]["text"]), ("dm:expa|expb", 60, "line 59"))

    def test_group_call_members_and_setup(self):
        gca, gcb, gcc = self.peer("gca"), self.peer("gcb"), self.peer("gcc")
        for p in (gca, gcb, gcc):
            p.until("joined")
        gca.send(type="gcall", on=True)  # the lobby isn't a group
        self.assertEqual(gca.until("error")["text"], "Group calls are for groups: open one first")
        gca.send(type="group", name="call-grp", members=["gcb"])
        gca.until("joined", room="call-grp")
        gca.send(type="gcall", on=True)
        self.assertEqual(gcb.until("gcall"), {"type": "gcall", "room": "call-grp", "members": ["gca"]})  # members are told
        gcb.send(type="join", room="call-grp")
        gcb.until("joined", room="call-grp")
        gcb.send(type="gcall", on=True)
        gca.until("gcall", members=["gca", "gcb"])
        gca.send(type="call", to="gcb", data={"kind": "offer", "sdp": "x", "g": "call-grp"})
        self.assertEqual(gcb.until("call")["data"]["g"], "call-grp")
        gcc.send(type="call", to="gcb", data={"kind": "offer", "sdp": "x", "g": "call-grp"})  # not in the call: dropped
        gcb.send(type="gcall", on=False)
        self.assertEqual(gcb.first_of("call", "gcall")["members"], ["gca"])  # gcc's offer never arrived
        gca.until("gcall", members=["gca"])
        gca.send(type="call", to="gcb", data={"kind": "ice", "g": "call-grp"})  # gcb left: not passed on
        gca.sock.shutdown(socket.SHUT_RDWR)  # leaving by disconnecting ends the call
        self.assertEqual(gcb.first_of("call", "gcall")["members"], [])  # and gca's late ice never arrived

    def test_link_preview_reads_public_pages_only(self):
        with mock.patch.object(sys, "argv", ["client.py"]):
            import client
        for url in ("http://127.0.0.1:8000/", "http://localhost/", "http://192.168.0.1/admin", "http://[::1]/",
                    "file:///C:/Windows/win.ini", "ftp://example.com/", "javascript:alert(1)"):
            self.assertFalse(client.public_url(url), url)
        page = ('<html><head><title> Plain title </title><meta property="og:title" content="Big &amp; Bold">'
                '<meta name="description" content="What it is\n about"></head></html>')
        self.assertEqual(client.parse_preview(page), {"title": "Big & Bold", "site": "", "description": "What it is about"})
        self.assertEqual(client.parse_preview("<title>Only a title</title>")["title"], "Only a title")
        self.assertIsNone(client.parse_preview("<p>no title</p>"))

    def test_register_rules(self):
        self.peer("dave").until("welcome")
        self.assertEqual(self.peer("dave").until("error")["text"], "That email is already registered")
        self.assertEqual(self.peer("x", password="short").until("error")["text"], "Password must be 8-128 characters")

    def test_new_sign_in_replaces_old_session(self):
        first = self.peer("erin")
        first.until("joined")
        self.peer("erin", register=False).until("welcome")
        self.assertEqual(first.until("error")["text"], "You signed in somewhere else")

    def test_messages_stay_in_their_room(self):
        bob, carl = self.peer("bob"), self.peer("carl")
        bob.until("joined", room="lobby")
        carl.until("joined", room="lobby")
        carl.send(type="join", room="games")
        carl.until("joined", room="games")

        bob.send(type="msg", text="lobby only")
        bob.until("msg", text="lobby only")
        carl.send(type="msg", text="games only")
        got = carl.until("msg")
        self.assertEqual((got["room"], got["text"]), ("games", "games only"))  # lobby msg never reached carl

    def test_direct_message_reaches_only_the_target(self):
        fay, gus, hal = self.peer("fay"), self.peer("gus"), self.peer("hal")
        for p in (fay, gus, hal):
            p.until("joined")
        fay.send(type="dm", to="GUS", text="psst")  # names match without caring about case
        self.assertEqual(gus.until("dm")["text"], "psst")
        fay.send(type="msg", text="public")  # hal must see this public message, never the dm
        self.assertEqual(hal.first_of("msg", "dm")["text"], "public")
        hal.send(type="dm_open", **{"with": "fay"})
        self.assertEqual(hal.until("dm_history")["messages"], [])  # hal can't read fay+gus's chat
        gus.send(type="dm_open", **{"with": "fay"})
        self.assertEqual([m["text"] for m in gus.until("dm_history")["messages"]], ["psst"])

    def test_typing_is_relayed(self):
        ida, jon = self.peer("ida"), self.peer("jon")
        ida.until("joined")
        jon.until("joined")
        jon.send(type="typing")
        self.assertEqual(ida.until("typing")["from"], "jon")
        jon.send(type="typing", to="ida")
        self.assertIsNone(ida.until("typing")["room"])  # room None = typing in a private chat

    def test_edit_and_delete_own_messages_only(self):
        kim, lee = self.peer("kim"), self.peer("lee")
        kim.until("joined")
        lee.until("joined")
        kim.send(type="msg", text="typo here")
        msg_id = lee.until("msg", text="typo here")["id"]

        lee.send(type="edit", id=msg_id, text="hacked")  # not lee's message
        self.assertEqual(lee.until("error")["text"], "You can only change your own messages")

        kim.send(type="edit", id=msg_id, text="fixed")
        self.assertEqual(lee.until("edited", id=msg_id)["text"], "fixed")
        lee.send(type="join", room="study")  # rejoining shows the saved, edited text
        lee.send(type="join", room="lobby")
        saved = [m for m in lee.until("joined", room="lobby")["history"] if m["id"] == msg_id][0]
        self.assertEqual((saved["text"], saved["edited"]), ("fixed", True))

        kim.send(type="delete", id=msg_id)
        lee.until("deleted", id=msg_id)
        kim.send(type="join", room="study")
        kim.send(type="join", room="lobby")
        history = kim.until("joined", room="lobby")["history"]
        self.assertNotIn(msg_id, [m["id"] for m in history])

    def test_search_finds_people_by_part_of_name(self):
        zara = self.peer("zara_moon")  # kept in a variable so the connection stays open (online)
        zara.until("joined")
        mia = self.peer("mia")
        mia.until("joined")
        mia.send(type="search", q="MOO")
        self.assertEqual(mia.until("search_results")["users"], [{"name": "zara_moon", "online": True, "last_seen": None}])
        mia.send(type="search", q="nobody-like-this")
        self.assertEqual(mia.until("search_results")["users"], [])

    def test_reactions_toggle_and_are_shared(self):
        ned, ola = self.peer("ned"), self.peer("ola")
        ned.until("joined")
        ola.until("joined")
        ned.send(type="msg", text="react to me")
        msg_id = ola.until("msg", text="react to me")["id"]

        def both_see(expected):  # every update goes to both people, including whoever reacted
            for p in (ned, ola):
                self.assertEqual(p.until("reactions", id=msg_id)["reactions"], expected)

        ola.send(type="react", id=msg_id, emoji="🔥")
        both_see({"🔥": ["ola"]})
        ned.send(type="react", id=msg_id, emoji="🔥")
        both_see({"🔥": ["ola", "ned"]})
        ola.send(type="react", id=msg_id, emoji="🔥")  # second click takes it back
        both_see({"🔥": ["ned"]})

        ola.send(type="react", id=msg_id, emoji="💩")  # not on the allowed list: ignored
        ola.send(type="join", room="study")
        ola.send(type="join", room="lobby")
        saved = [m for m in ola.until("joined", room="lobby")["history"] if m["id"] == msg_id][0]
        self.assertEqual(saved["reactions"], {"🔥": ["ned"]})

    def test_history_survives_restart(self):
        db_path = Path(self.tmp.name) / "restart.db"
        first = start_server(db_path)
        ana = Peer(first.port, "ana")
        ana.until("joined", room="lobby")
        ana.send(type="msg", text="still here?")
        ana.until("msg", text="still here?")
        again = start_server(db_path)  # a fresh server reading the same database file
        history = Peer(again.port, "ana", register=False).until("joined", room="lobby")["history"]
        self.assertEqual([m["text"] for m in history], ["still here?"])

    def test_forward_copies_a_message(self):
        fwda, fwdb, fwdc = self.peer("fwda"), self.peer("fwdb"), self.peer("fwdc")
        for p in (fwda, fwdb, fwdc):
            p.until("joined")
        fwdb.send(type="join", room="games")
        fwdb.until("joined", room="games")
        fwda.send(type="msg", text="hello all")
        msg_id = fwda.until("msg", text="hello all")["id"]
        fwda.send(type="forward", id=msg_id, to="fwdb")
        self.assertEqual(fwdb.until("dm")["text"], "↪ fwda: hello all")
        fwda.send(type="forward", id=msg_id, to="#games")
        self.assertEqual(fwdb.until("msg", room="games")["text"], "↪ fwda: hello all")
        self.send_file(fwda, b"picture bytes")
        photo = fwda.until("msg", text="photo.png")
        fwda.send(type="forward", id=photo["id"], to="fwdb")
        copy = fwdb.until("dm", text="photo.png")["file"]
        self.assertNotEqual(copy["id"], photo["file"]["id"])  # its own copy of the file
        self.assertEqual(self.fetch_file(fwdb, copy["id"]), b"picture bytes")
        fwdb.send(type="dm", to="fwda", text="just us")  # from fwdb: fwda has used up the rate limit
        secret = fwda.until("dm", text="just us")["id"]
        fwdc.send(type="forward", id=secret, to="#lobby")  # fwdc can't see fwda and fwdb's private chat
        self.assertEqual(fwdc.until("error")["text"], "No such message")

    def test_unread_counts_for_rooms_i_am_not_in(self):
        unra, unrb = self.peer("unra"), self.peer("unrb")
        for p in (unra, unrb):
            p.until("joined")
        for p in (unra, unrb):
            p.send(type="join", room="news")
            p.until("joined", room="news")
        unrb.send(type="join", room="lobby")  # leaving news: all of it counts as read
        unrb.until("joined", room="lobby")
        unra.send(type="msg", text="one")
        unra.send(type="msg", text="two")
        self.assertEqual(unrb.until("unread"), {"type": "unread", "room": "news"})
        unrb.send(type="join", room="study")  # any move sends everyone a new room list
        while unrb.until("rooms")["unread"].get("news") != 2:  # the count comes with the room list too
            pass
        unrb.send(type="join", room="news")
        unrb.until("joined", room="news")
        while "news" in unrb.until("rooms")["unread"]:  # opened: nothing unread any more
            pass

    def test_leave_a_group(self):
        grpa, grpb = self.peer("grpa"), self.peer("grpb")
        for p in (grpa, grpb):
            p.until("joined")
        grpb.send(type="leave")
        self.assertEqual(grpb.until("error")["text"], "Only private rooms and groups can be left: just pick another room")
        grpa.send(type="group", name="club", members=["grpb"])
        grpa.until("joined", room="club")
        grpb.send(type="join", room="club")
        grpb.until("joined", room="club")
        grpa.send(type="leave")
        self.assertEqual(grpa.until("error")["text"], "You own #club: delete it instead")
        grpb.send(type="leave")
        grpb.until("joined", room="lobby")
        while "club" in grpb.until("rooms")["groups"]:
            pass
        grpb.send(type="join", room="club")
        self.assertEqual(grpb.until("error")["text"], "#club is a group: only people its owner added can go in")

    def test_avatar_colors(self):
        cola = self.peer("cola")
        cola.until("joined")
        cola.send(type="color", color="#123456")
        self.assertEqual(cola.until("error")["text"], "Pick one of the colors shown")
        cola.send(type="color", color="#5fd69a")
        self.assertEqual(cola.until("colors")["colors"], {"cola": "#5fd69a"})
        self.assertEqual(self.peer("colb").until("colors")["colors"].get("cola"), "#5fd69a")  # sent at sign-in

    def test_call_setup_is_passed_on(self):
        gia, hux = self.peer("gia"), self.peer("hux")
        for p in (gia, hux):
            p.until("joined")
        gia.send(type="call", to="hux", data={"kind": "offer", "sdp": "v=0..."})
        self.assertEqual(hux.until("call"), {"type": "call", "from": "gia", "data": {"kind": "offer", "sdp": "v=0..."}})
        gia.send(type="call", to="hux", data="not an object")
        self.assertEqual(gia.until("error")["text"], "That call message isn't valid")
        gia.send(type="call", to="nobody-x", data={})
        self.assertEqual(gia.until("error")["text"], "No such user")
        hux.send(type="block", user="gia", on=True)
        hux.until("blocked")
        gia.send(type="call", to="hux", data={"kind": "offer"})
        self.assertEqual(gia.until("error")["text"], "hux isn't accepting calls from you")

    def test_server_console(self):
        kel, lux = self.peer("kel"), self.peer("lux")
        for p in (kel, lux):
            p.until("joined")
        run = self.server.console_command
        self.assertIn("kick", run("help"))
        self.assertIn("kel  in lobby", run("who"))
        self.assertIn("#lobby", run("rooms"))
        self.assertIn("online", run("stats"))
        run("say maintenance at 5")
        self.assertEqual(lux.until("announce")["text"], "maintenance at 5")
        self.assertEqual(run("kick nobody-z"), "nobody-z isn't online")
        self.assertEqual(run("kick LUX"), "kicked lux")
        self.assertTrue(lux.until("error")["replaced"])
        self.assertEqual(lux.lines.readline(), b"")  # connection closed
        self.assertIn("unknown command", run("dance"))

    def test_encrypted_private_messages(self):
        eve, fox = self.peer("eve"), self.peer("fox")
        for p in (eve, fox):
            p.until("joined")
        fox.send(type="pubkey", key="not a key")
        self.assertEqual(fox.until("error")["text"], "That encryption key isn't valid")
        key = base64.b64encode(b"\x04" + bytes(64)).decode()  # the shape of a raw P-256 public key
        fox.send(type="pubkey", key=key)
        eve.send(type="dm_open", **{"with": "fox"})
        self.assertEqual(eve.until("dm_history")["key"], key)  # eve can now encrypt for fox
        secret = "e2e:" + "A" * 2000  # longer than 500: encrypted text is allowed to be
        eve.send(type="dm", to="fox", text=secret)
        msg = fox.until("dm")
        self.assertEqual(msg["text"], secret)  # the server passes it on untouched
        eve.send(type="msg", text="e2e:" + "B" * 600)  # rooms aren't encrypted: still cut to 500
        self.assertEqual(len(eve.until("msg")["text"]), 500)
        eve.send(type="forward", id=msg["id"], to="#lobby")
        self.assertEqual(eve.until("error")["text"], "Encrypted messages can't be forwarded")

    def test_profile_pictures(self):
        pic, vid = self.peer("pic"), self.peer("vid")
        for p in (pic, vid):
            p.until("joined")
        jpeg = base64.b64encode(b"\xff\xd8\xff\xe0" + b"x" * 100).decode()
        pic.send(type="picture", data=base64.b64encode(b"\x89PNG not a jpeg").decode())
        self.assertEqual(pic.until("account")["text"], "Profile pictures must be a JPEG up to 32 KB")
        pic.send(type="picture", data=base64.b64encode(b"\xff\xd8\xff" + b"x" * 40_000).decode())
        self.assertEqual(pic.until("account")["text"], "Profile pictures must be a JPEG up to 32 KB")
        pic.send(type="picture", data=jpeg)
        self.assertEqual(pic.until("account")["text"], "Profile picture saved")
        self.assertEqual(vid.until("pictures")["pictures"], {"pic": jpeg})
        self.assertEqual(self.peer("wyn").until("pictures")["pictures"].get("pic"), jpeg)  # sent at sign-in
        pic.send(type="picture", data="")
        self.assertEqual(vid.until("pictures")["pictures"], {"pic": None})

    def test_block_private_messages(self):
        blka, blkb = self.peer("blka"), self.peer("blkb")
        self.assertEqual(blkb.until("blocked")["names"], [])
        blka.until("joined")
        blkb.send(type="block", user="BLKA", on=True)
        self.assertEqual(blkb.until("blocked")["names"], ["blka"])
        blka.send(type="dm", to="blkb", text="hi?")
        self.assertEqual(blka.until("error")["text"], "blkb isn't accepting private messages from you")
        blkb.send(type="block", user="blka", on=False)
        blkb.until("blocked", names=[])
        blka.send(type="dm", to="blkb", text="hi again")
        blkb.until("dm", text="hi again")

    def test_load_test_counts_every_delivery(self):
        r = loadtest.run(self.server.port, clients=3, messages=2, interval=1.2, prefix="ltbot", log=lambda *a: None)
        self.assertEqual((r["sent"], r["delivered"], r["expected"]), (6, 18, 18))  # 3 bots x 2 messages, each seen by 3
        self.assertEqual(r["errors"], [])
        self.assertTrue(0 < r["min"] <= r["p50"] <= r["max"])

    def test_ping_echoes_its_time(self):
        pip = self.peer("pip")
        pip.until("joined", room="lobby")
        pip.send(type="ping", t=12345.5)
        self.assertEqual(pip.until("pong")["t"], 12345.5)

    def test_stats_count_people_and_traffic(self):
        sam = self.peer("sam")
        sam.until("joined", room="lobby")
        sam.send(type="msg", text="counting")
        sam.until("msg", text="counting")
        sam.send(type="stats")
        stats = sam.until("stats")
        self.assertIn("sam", stats["online"])
        self.assertGreaterEqual(stats["messages"], 1)
        self.assertGreaterEqual(stats["accounts"], 1)
        self.assertGreater(stats["bytes_in"], 0)
        self.assertGreater(stats["bytes_out"], stats["bytes_in"] // 100)
        sam.sock.close()  # a closed connection's traffic still counts
        before = stats["bytes_out"]
        ted = self.peer("ted")
        ted.until("joined", room="lobby")
        ted.send(type="stats")
        self.assertGreater(ted.until("stats")["bytes_out"], before)

    def test_plain_tcp_client_is_dropped(self):
        with socket.create_connection(("127.0.0.1", self.server.port), timeout=3) as plain:
            plain.sendall(b'{"type":"login","email":"a@b.cd","password":"x"}\n')
            try:
                data = plain.recv(1024)
            except ConnectionError:
                data = b""
            self.assertNotIn(b"welcome", data)  # no chat data without TLS


if __name__ == "__main__":
    unittest.main()
