"""Self-check for the room routing. Run: python -m unittest test_server.py"""
import json
import socket
import ssl
import threading
import unittest

from server import HERE, ChatServer

TLS = ssl.create_default_context(cafile=HERE / "cert.pem")
TLS.check_hostname = False


class Peer:
    def __init__(self, port, name):
        self.sock = TLS.wrap_socket(socket.create_connection(("127.0.0.1", port), timeout=3))
        self.lines = self.sock.makefile("rb")
        self.send(type="nick", name=name)

    def send(self, **msg):
        self.sock.sendall((json.dumps(msg) + "\n").encode())

    def until(self, kind, **match):
        """Read lines until one of this type (and matching fields) arrives; return it."""
        while True:
            msg = json.loads(self.lines.readline())
            if msg["type"] == kind and all(msg.get(k) == v for k, v in match.items()):
                return msg


class RoomTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ChatServer(port=0)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    def test_messages_stay_in_their_room(self):
        alice, bob = Peer(self.server.port, "alice"), Peer(self.server.port, "bob")
        alice.until("joined", room="lobby")
        bob.until("joined", room="lobby")
        bob.send(type="join", room="games")
        bob.until("joined", room="games")

        alice.send(type="msg", text="lobby only")
        alice.until("msg", text="lobby only")  # alice gets her own message
        bob.send(type="msg", text="games only")
        got = bob.until("msg")
        self.assertEqual((got["room"], got["text"]), ("games", "games only"))  # lobby msg never reached bob

        carol = Peer(self.server.port, "carol")
        carol.send(type="join", room="games")
        history = carol.until("joined", room="games")["history"]
        self.assertEqual([m["text"] for m in history], ["games only"])

    def test_duplicate_name_refused(self):
        dave = Peer(self.server.port, "dave")  # keep a reference so the socket stays open
        dave.until("welcome")
        self.assertEqual(Peer(self.server.port, "DAVE").until("error")["text"], "That name is taken")

    def test_plain_tcp_client_is_dropped(self):
        with socket.create_connection(("127.0.0.1", self.server.port), timeout=3) as plain:
            plain.sendall(b'{"type":"nick","name":"eve"}\n')
            try:
                data = plain.recv(1024)
            except ConnectionError:
                data = b""
            self.assertNotIn(b"welcome", data)  # no chat data without TLS


if __name__ == "__main__":
    unittest.main()
