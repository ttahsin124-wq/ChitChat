"""ChitChat load test: many fake clients chat in one room at once; measures latency and throughput.

It starts its own chat server on a throwaway database, so the real chitchat.db stays clean.
Every bot sends a message every --interval seconds (the server allows 5 per 5 seconds) and every bot
receives everyone's messages, so the server sends clients x messages x clients lines in total.

Latency = from the moment a bot sends a message to the moment another bot (or itself) receives it.
All bots run in this one process, so they share one clock.

Run:  python loadtest.py [--clients 20] [--messages 10] [--interval 1.2] [--csv latencies.csv]
"""
import argparse
import json
import socket
import ssl
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

HERE = Path(__file__).parent
TLS = ssl.create_default_context(cafile=HERE / "cert.pem")
TLS.check_hostname = False
ROOM = "loadtest"


class Bot:
    def __init__(self, port, name):
        self.name = name
        self.sock = TLS.wrap_socket(socket.create_connection(("127.0.0.1", port), timeout=60))
        self.lines = self.sock.makefile("rb")
        self.write({"type": "register", "email": f"{name}@load.test", "password": "load-test-pass", "name": name})
        self.received = []  # (sender, message number, time received)
        self.errors = []

    def write(self, msg):
        self.sock.sendall((json.dumps(msg) + "\n").encode())

    def wait_for(self, kind, **match):
        while True:
            msg = json.loads(self.lines.readline() or b'{"type": "closed"}')
            if msg["type"] == "error" or msg["type"] == "closed":
                raise RuntimeError(f"{self.name}: {msg.get('text', 'connection closed')}")
            if msg["type"] == kind and all(msg.get(k) == v for k, v in match.items()):
                return msg

    def listen(self, expected, done):
        """Collect load-test messages until `expected` have arrived (or the socket closes)."""
        try:
            for line in self.lines:
                now = time.perf_counter()
                msg = json.loads(line)
                if msg["type"] == "msg" and msg["text"].startswith("lt|"):
                    _, sender, number = msg["text"].split("|")
                    self.received.append((sender, int(number), now))
                    if len(self.received) >= expected:
                        break
                elif msg["type"] == "error":
                    self.errors.append(msg["text"])
        except (OSError, ValueError):
            pass
        done.release()


def run(port, clients=20, messages=10, interval=1.2, prefix="bot", log=print):
    """Run the test against the server on `port`. Returns a dict of results."""
    log(f"connecting {clients} bots (each one registers an account, which takes a moment)...")
    bots = []
    for i in range(clients):
        bot = Bot(port, f"{prefix}{i}")
        bot.wait_for("welcome")
        bot.write({"type": "join", "room": ROOM})
        bot.wait_for("joined", room=ROOM)
        bots.append(bot)
    sent = {}  # (sender, number) -> time sent
    expected = clients * messages  # every bot receives every message, including its own
    done = threading.Semaphore(0)
    for bot in bots:
        threading.Thread(target=bot.listen, args=(expected, done), daemon=True).start()

    def talk(bot):
        for number in range(messages):
            sent[(bot.name, number)] = time.perf_counter()
            bot.write({"type": "msg", "text": f"lt|{bot.name}|{number}"})
            if number < messages - 1:
                time.sleep(interval)

    log(f"sending: {clients} bots x {messages} messages, one every {interval:g} s each...")
    start = time.perf_counter()
    talkers = [threading.Thread(target=talk, args=(bot,)) for bot in bots]
    for t in talkers:
        t.start()
    for t in talkers:
        t.join()
    deadline = time.monotonic() + 15  # time for the last messages to arrive
    finished = sum(done.acquire(timeout=max(0, deadline - time.monotonic())) for _ in bots)
    elapsed = time.perf_counter() - start
    for bot in bots:
        bot.sock.close()

    latencies = [(receiver.name, sender, (t - sent[(sender, n)]) * 1000)
                 for receiver in bots for sender, n, t in receiver.received if (sender, n) in sent]
    ms = sorted(lat for _, _, lat in latencies)
    pick = lambda q: ms[min(len(ms) - 1, int(q * len(ms)))] if ms else 0
    return {
        "clients": clients, "sent": len(sent), "expected": expected * clients, "delivered": len(ms),
        "bots_finished": finished, "seconds": elapsed,
        "in_per_s": len(sent) / elapsed, "out_per_s": len(ms) / elapsed,
        "min": ms[0] if ms else 0, "avg": statistics.fmean(ms) if ms else 0, "p50": pick(.5), "p95": pick(.95),
        "p99": pick(.99), "max": ms[-1] if ms else 0, "latencies": latencies,
        "errors": [e for bot in bots for e in bot.errors],
    }


def report(r):
    print(f"\nclients {r['clients']}   messages sent {r['sent']}   delivered {r['delivered']}/{r['expected']}"
          f" ({100 * r['delivered'] / max(1, r['expected']):.1f}%)   in {r['seconds']:.1f} s")
    print(f"throughput: {r['in_per_s']:.1f} messages/s in, {r['out_per_s']:.1f} messages/s out (each one fans out to every bot)")
    print(f"latency ms: min {r['min']:.1f}   avg {r['avg']:.1f}   p50 {r['p50']:.1f}   p95 {r['p95']:.1f}"
          f"   p99 {r['p99']:.1f}   max {r['max']:.1f}")
    ms = sorted(lat for _, _, lat in r["latencies"])
    if ms:
        print("\nlatency histogram:")
        edges = [1, 2, 5, 10, 20, 50, 100, 200, 500, 1000, float("inf")]
        low = 0
        for high in edges:
            count = sum(low <= m < high for m in ms)
            label = f"{low:g}-{high:g} ms" if high != float("inf") else f"{low:g}+ ms"
            if count:
                print(f"  {label:>12} {'#' * max(1, round(50 * count / len(ms)))} {count}")
            low = high
    if r["errors"]:
        print(f"\n{len(r['errors'])} errors from the server, e.g.: {r['errors'][0]}")


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--clients", type=int, default=20)
    ap.add_argument("--messages", type=int, default=10)
    ap.add_argument("--interval", type=float, default=1.2, help="seconds between one bot's messages (rate limit: 5 per 5 s)")
    ap.add_argument("--csv", help="also save every delivery's latency here, for a graph")
    args = ap.parse_args()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        # the server runs in its own process, so the bots' threads don't slow it down
        code = ("import sys; from server import ChatServer; s = ChatServer('127.0.0.1', 0, db_path=sys.argv[1]); "
                "print(s.port, flush=True); s.serve_forever()")
        server = subprocess.Popen([sys.executable, "-c", code, str(Path(tmp) / "load.db")], cwd=HERE,
                                  stdout=subprocess.PIPE, text=True)
        try:
            port = int(server.stdout.readline())
            result = run(port, args.clients, args.messages, args.interval)
        finally:
            server.terminate()
            server.wait()
    report(result)
    if args.csv:
        with open(args.csv, "w", encoding="utf-8") as f:
            f.write("receiver,sender,latency_ms\n")
            f.writelines(f"{a},{b},{lat:.3f}\n" for a, b, lat in result["latencies"])
        print(f"\nsaved {len(result['latencies'])} rows to {args.csv}")


if __name__ == "__main__":
    main()
