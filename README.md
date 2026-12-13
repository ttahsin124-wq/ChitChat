# ChitChat: multi-room TCP chat with a 3D UI

A computer-networking project: chat rooms over **raw TCP sockets** (Python standard library only),
with a Three.js interface where every room is a planet you can click to enter.

```
browser ──HTTP/SSE──▶ client.py (bridge) ──TCP──▶ server.py ◀──TCP── other clients
```

Browsers can't open raw TCP sockets, so `client.py` keeps one real TCP connection per browser tab
and relays it to the page with Server-Sent Events.

## Run

```bash
python server.py                 # terminal 1: chat server on 127.0.0.1:55555
python client.py                 # terminal 2: then open http://127.0.0.1:8000
```

Open two browser tabs with different names to chat with yourself.

**Across a LAN:** run `python server.py 0.0.0.0` on one PC. Copy that PC's `cert.pem` (never `key.pem`)
into each other PC's ChitChat folder, then run `python client.py <server-ip>` there and open
http://127.0.0.1:8000. Allow port 55555 through the firewall.

## TLS encryption

All traffic between `client.py` and `server.py` is encrypted with TLS (Python's `ssl` module).
The server uses a self-signed certificate, and the client trusts only that exact certificate
(certificate pinning). If a plain TCP client connects, the server drops it before it receives any chat data.

Make a new certificate (valid for one year):

```bash
openssl req -x509 -newkey rsa:2048 -nodes -keyout key.pem -out cert.pem -days 365 -subj "/CN=ChitChat"
```

`key.pem` is the server's secret, and `.gitignore` keeps it out of git. To see the encryption
for yourself, capture port 55555 in Wireshark: you'll see TLS records, not readable JSON.

## Protocol (one JSON object per line over TCP)

| Direction | Message |
|---|---|
| client → server | `{"type":"nick","name":"nisa"}` (first), `{"type":"join","room":"games"}`, `{"type":"msg","text":"hi"}` |
| server → client | `welcome`, `error`, `joined` (+ last 50 messages), `msg`, `system` (+ users in room), `rooms` (online count per room) |

Newline framing solves the classic `recv(1024)` bug, where two messages arrive glued together
or one message arrives split in two.

## Test

```bash
python -m unittest test_server.py
```

The 3D scene loads Three.js from a CDN, so it needs internet. Without it, the chat still works with a plain background.
