# ChitChat: multi-room TCP chat

A computer-networking project: a chat application over **TLS-encrypted TCP sockets**, using only
Python's standard library on the server. The web page shows a GPU particle cloud that you can stir with the cursor.

```
browser ──HTTP/SSE──▶ client.py (bridge) ──TLS over TCP──▶ server.py ──▶ chitchat.db (SQLite)
```

Browsers can't open raw TCP sockets, so `client.py` keeps one real TCP connection per browser tab
and relays it to the page with Server-Sent Events.

## Features

- **Accounts:** sign up with email, display name and password, then sign in. Passwords are stored only as salted PBKDF2 hashes.
- **Forgot password:** every account gets a one-time recovery code (shown once, at sign-up or the first sign-in after this feature). "Forgot password?" on the sign-in page takes your email, that code and a new password; the code is then used up and a new one is shown. Without the code, whoever runs the server can set a new password with `python reset_password.py`.
- **Rooms:** `#lobby`, `#games`, `#study`, plus any room you create. Each room shows how many people are online.
- **Saved history:** rooms and messages live in SQLite, so they survive a server restart. Joining a room shows its last 50 messages.
- **Private messages:** click someone's name to chat with just them. A `•` marks names with unread private messages.
- **Typing indicator:** shows "bob typing…" for the conversation on screen.
- **Edit and delete:** point at your own message to edit it (marked "edited") or delete it for everyone. The server checks that it's really yours.
- **Find people:** search by any part of a name. ● online, ○ offline. Click a result to chat privately.
- **Online and last seen:** a private chat shows "● online" or "last seen 5 min ago" under the name; search results show it too.
- **Read receipts:** your private messages show ✓ when sent and ✓✓ once the other person has read them.
- **Reply:** point at a message and click "reply"; your answer shows a short quote of it (click the quote to jump there).
- **Account page:** change your password, or get a new recovery code if you lost yours. Both ask for your current password.
- **Notifications:** while the tab is in the background its title counts new messages, like "(3) ChitChat", and a soft ding plays. A private message from someone whose chat isn't open also dings.
- **Files and pictures:** the 📎 button sends any file up to 2 MB. It travels over TCP in 48 KB base64 pieces (`file_start`, `file_chunk`…, `file_end`), and the server puts the pieces back together. Pictures (PNG, JPEG, GIF, WebP) show inside the chat; other files get a download button.
- **Private rooms:** give a new room a password to make it private (🔒). Others must type the password once; after that they are members and walk straight in.
- **Room owners:** whoever makes a room owns it, and can delete any message there, mute someone (they can't send messages there) or kick them back to the lobby (in a private room they then need the password again).
- **Add people by name:** the owner of a private room (or group) can add someone by name; they get a note and walk in with no password.
- **Room settings:** the owner can set or change the room's password (the old one stops working; people already in keep access) or delete the room with all its messages.
- **Group chats:** fill in "people" when making a room (`ana, bob`) to make a group. Only its members see it in their room list or can enter.
- **Search messages:** "search" finds words in the whole history of the room or private chat on screen; click a result to jump to it.
- **Pinned message:** pin one message to the top of a room (owner) or private chat (either person); click the 📌 bar to jump to it.
- **Polls:** 📊 asks a question with 2-6 options. One vote each; click your vote again to take it back. Bars show the results live.
- **Anti-spam:** each person can send at most 5 messages or files every 5 seconds (a sliding-window rate limit on the server).
- **Emoji:** react to any message with 👍 ❤️ 😂 😮 😢 🔥 (click again to take it back), or insert emoji from the 🙂 picker.
- **Log out**, and signing in from a new tab signs the old tab out.
- **TLS encryption** between the bridge and the server.
- **Ping:** the header shows the round trip to the server and back (browser → bridge → TLS TCP → server → back), measured every 5 seconds. It turns red above 300 ms.
- **Auto-reconnect:** if the connection drops (server restart, Wi-Fi blip, or three pings with no answer) the tab signs in again by itself, waiting 1, 2, 4 … up to 10 seconds between tries, then goes back to the room or private chat you had open and reloads its messages, so nothing sent meanwhile is missed.
- **Server stats:** "stats" in the header shows who is online, connections since start, bytes received and sent, accounts, rooms, stored messages and uptime, refreshed every 2 seconds.
- **Phones and laptops on the same Wi-Fi:** `python client.py --lan` (see below).
- **Voice messages:** 🎤 starts recording, click ⏹ to stop and send (at most 60 seconds). They travel like any file and play inside the chat.
- **Paste pictures:** Ctrl+V a screenshot into the message box to send it. Click any picture to see it big (Esc closes).
- **Clickable links:** web addresses in messages open in a new tab.
- **Forward:** "forward" on a message sends a copy to a person (their name) or a room you may post in (`#room`). Files are copied too.
- **Unread counts:** a room card shows how many messages came in since you were last there.
- **Leave a group:** "leave group" (or "leave room" for a private room) under the room name. Owners can "remove someone" by name.
- **Avatar colors:** each message has a colored circle with the sender's first letter. Pick your color on the account page.
- **Profile pictures:** "choose picture" on the account page. The page shrinks any photo to a 128×128 JPEG (center square) before sending, and it replaces the colored circle for everyone, live. "remove picture" brings the color back.
- **Block:** in a private chat, "block name" stops their private messages to you (and their typing signal). "unblock" undoes it.
- **Light theme:** switch on the account page; the browser remembers it.
- **Protocol inspector:** "watch the protocol →" on the stats page lists every JSON line live, ↑ sent and ↓ received, so you can see the protocol at work. Passwords and codes show as `***`; tick "hide ping/pong" to cut the noise.
- **Bandwidth chart:** the stats page draws bytes per second received and sent by the server over the last 2 minutes. Point at it to read exact values.
- **End-to-end encrypted private messages:** each browser makes an ECDH P-256 key pair and keeps the private half to itself; only the public half goes to the server. Private texts are sealed with AES-GCM under a key both sides derive, so the server stores and relays only `e2e:…` it can't read. 🔒 marks them. Files and polls are not encrypted, and a message can only be read in the browser that holds the key.
- **Voice calls:** "📞 call name" in a private chat. The server only passes the WebRTC setup (offer, answer, ICE candidates) along; the sound goes straight between the two browsers. No STUN/TURN server, so calls work on the same machine or LAN, not across the internet.
- **Server console:** type in the server's terminal: `who`, `rooms`, `stats`, `say <text>` (a 📢 note for everyone online), `kick <name>`, `help`.
- **@mention:** write `@name` and the name is highlighted; a message that mentions you gets a colored edge and a ding. If you're in another room, the server sends you a note saying who mentioned you and where.
- **Older messages:** a chat opens with its last 50 messages. Scroll to the top and the next 50 older ones load, until there are no more.
- **Seen by:** in a group, "seen by" on your own message lists who has seen it (everyone who was in the group's room after you sent it, or is there now).
- **Desktop notifications:** the browser asks once at sign-in. After that, new messages and mentions pop up on your computer while the ChitChat window isn't in front.
- **Disappearing messages:** pick ⏱ 30 s, 5 min, 1 h or 1 day next to the message box, and what you send (texts and files) is deleted for everyone when the time is up. The server checks once a second.
- **Saved messages:** "save" on any message keeps it in your "saved" list (in the header), from every chat. Click one to go to it.
- **Code:** wrap text in backticks, like `` `print(x)` ``, or three of them for a block, and it shows in a code font. Links and @names inside code stay plain text.
- **Link previews:** a message with a link gets a card with the page's title and description. The bridge (`client.py`) reads the page, since a browser isn't allowed to read other sites. It only opens public internet addresses: never this computer (`127.0.0.1`) or the home network (`192.168…`), even after a redirect.
- **Video calls:** "🎥 video call" in a private chat. It works like the voice call, with both cameras on; without a camera the call carries on as voice only.
- **Group voice calls:** in a group, "📞 start group call" (others see "join group call"). Everyone in the call connects straight to everyone else (a mesh), so a call holds at most 6 people. The server only keeps who is in the call and passes the setup messages between them.
- **Send later:** type a message, click 🕒 and pick a time (like `14:30`). The server keeps it and sends it then, even if you've closed ChitChat. Click 🕒 with nothing typed to see what's waiting and cancel one.
- **Export:** "export" in the header downloads the whole chat on screen (up to 5000 messages) as a `.txt` file. Encrypted private messages are decrypted in your browser first.
- **Load test:** `python loadtest.py` (see below).

## Run

```bash
python server.py                 # terminal 1: chat server on 127.0.0.1:55555
python client.py                 # terminal 2: then open http://127.0.0.1:8000
```

Create an account in one browser tab, and a second account in another tab, to chat with yourself.

**Across a LAN:** run `python server.py 0.0.0.0` on one PC. Copy that PC's `cert.pem` (never `key.pem`)
into each other PC's ChitChat folder, then run `python client.py <server-ip>` there and open
http://127.0.0.1:8000. Allow port 55555 through the firewall.

**From a phone (or any device) on the same Wi-Fi, with nothing installed:** run `python client.py --lan`
on the server PC. It prints an address like `https://192.168.0.141:8000`: open that on the phone. In this mode the
bridge listens on the network and serves HTTPS with the same `cert.pem`/`key.pem`, so passwords don't cross the
Wi-Fi in plain text. The certificate is self-signed, so the browser warns once: choose Advanced → Proceed.
Allow port 8000 through the firewall when Windows asks.

**Load test:** `python loadtest.py [--clients 20] [--messages 5] [--csv results.csv]` starts its own server on a
throwaway database, connects that many bots to one room and has each send messages. It reports how many
deliveries arrived, throughput, and latency (min, average, p50, p95, p99, max) with a small histogram.

## Files

| File | What it does |
|---|---|
| `server.py` | The chat server: sign-in, rooms, messages, private messages, typing |
| `db.py` | Everything stored on disk: users, rooms, messages (SQLite) |
| `client.py` | The bridge between the browser and the server, and the link-preview reader |
| `static/index.html` | The web page: UI, particle cloud, custom cursor |
| `reset_password.py` | Run on the server machine to set a new password for an account |
| `test_server.py` | Tests for the server |
| `loadtest.py` | Measures latency and throughput with many clients at once |

`chitchat.db` is created on the first run. It holds accounts and messages, so `.gitignore` keeps it out of git.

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

| Direction | Messages |
|---|---|
| client → server, first line | `{"type":"register","email":..,"password":..,"name":..}` or `{"type":"login","email":..,"password":..}` or `{"type":"reset","email":..,"code":..,"password":..}` |
| client → server, after that | `join` (room, optional password), `msg` (text, optional reply_to), `dm` (to, text, optional reply_to), `dm_open` (with), `typing` (optional to), `edit` (id, text), `delete` (id), `search` (q), `react` (id, emoji), `read` (with), `change_password` (old, new), `new_code` (password), `file_start` (name, mime, size, optional to / reply_to) + `file_chunk` (data) + `file_end`, `file_get` (id), `kick` (user), `mute` (user, on), `invite` (user), `room_password` (password), `room_delete`, `group` (name, members), `find` (q, optional with), `pin` (id), `poll` (question, options, optional to), `vote` (id, choice), `ping` (t), `stats`, `forward` (id, to: name or #room), `leave`, `color` (color), `picture` (data: base64 JPEG, or "" to remove), `block` (user, on), `pubkey` (key: base64 P-256 public key), `call` (to, data: WebRTC setup, passed on as-is), `older` (before, optional with), `seen` (id), `star` (id), `schedule` (text, at, optional to), `unschedule` (id), `export` (optional with), `gcall` (on); a `call` with `g` in its data sets up a group call; `msg`, `dm` and `file_start` may add `ttl` (30, 300, 3600 or 86400 seconds) |
| server → client | `welcome`, `error`, `joined` (+ last 50 messages, owner, muted, pinned), `msg`, `system` (+ users in room), `rooms` (online count per room, private rooms, my groups), `dm`, `dm_history`, `typing`, `edited`, `deleted`, `search_results`, `reactions`, `presence` (online, last_seen), `read` (by), `account` (ok, text, maybe a new code), `file_part` (id, data, last), `locked` (room needs a password), `muted` (room, names), `invited` (room, by), `found` (q, results), `pinned` (key, message), `poll` (id, votes), `pong` (t), `stats` (online, connections, accounts, messages, rooms, bytes_in, bytes_out, uptime), `unread` (room), `colors` ({name: color}), `pictures` ({name: base64 JPEG or null}), `blocked` (names), `call` (from, data), `announce` (text from the server console), `mention` (room, from, text), `older` (key, messages), `seen_by` (id, names), `saved` (messages), `scheduled` (items), `export` (key, messages), `gcall` (room, members); messages carry `expires` (null, or when they disappear); `dm_history` also carries the other person's `key`; `rooms` also carries unread counts |

Newline framing solves the classic `recv(1024)` bug, where two messages arrive glued together
or one message arrives split in two.

## Test

```bash
python -m unittest test_server.py
```

The particle cloud loads Three.js from a CDN, so it needs internet. Without it, the chat still works on a black background.
