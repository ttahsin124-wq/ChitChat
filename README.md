<div align="center">

# 💬 ChitChat

**A multi-room chat over TLS-encrypted TCP sockets, with a 3D particle-cloud web UI.**

A computer-networking course project. The server uses only Python's standard library:
raw sockets, threads, TLS and SQLite. No web framework and no WebSockets.

![Python](https://img.shields.io/badge/Python-3-3776AB?logo=python&logoColor=white)
![Transport](https://img.shields.io/badge/transport-TCP%20%2B%20TLS-aa88ff)
![Database](https://img.shields.io/badge/storage-SQLite-003B57?logo=sqlite&logoColor=white)
![WebRTC](https://img.shields.io/badge/calls-WebRTC-333333?logo=webrtc)
![Three.js](https://img.shields.io/badge/UI-Three.js-000000?logo=threedotjs)
![Tests](https://img.shields.io/badge/tests-48%20passing-2ea44f)
![License](https://img.shields.io/badge/license-MIT-blue)

[Demo video](#-demo-video) · [Screenshots](#-screenshots) · [Quick start](#-quick-start) · [Features](#-features) ·
[Architecture](#-architecture) · [How it works](#-how-it-works) · [Database](#-database) · [Protocol](#-protocol) · [Tests](#-tests)

</div>

---

## 🎬 Demo video

<!-- TODO: replace VIDEO_LINK_HERE (twice) with the YouTube or Google Drive link of the demo video -->
<div align="center">

[![Watch the ChitChat demo](docs/screenshots/demo-thumbnail.jpg)](VIDEO_LINK_HERE)

**[▶ Watch the full demo (7 min)](VIDEO_LINK_HERE)**: rooms, private chats, files, polls, calls,
disappearing messages, send later and more.

</div>

---

## 📸 Screenshots

<table>
  <tr>
    <td width="50%"><img src="docs/screenshots/sign-in.png" alt="Sign-in page over the 3D particle cloud"><br><sub><b>Sign in</b>: the form sits over the GPU particle cloud, which the cursor stirs.</sub></td>
    <td width="50%"><img src="docs/screenshots/chat-room.png" alt="The lobby room with messages, a code snippet, reactions and a poll"><br><sub><b>Chat room</b>: bubbles (others left, yours right), inline code, reactions and a live poll.</sub></td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/screenshots/private-chat.png" alt="An end-to-end encrypted private chat with read receipts"><br><sub><b>Private chat</b>: end-to-end encrypted (🔒), read receipts (✓✓), voice and video call buttons.</sub></td>
    <td width="50%"><img src="docs/screenshots/server-stats.png" alt="Server stats page with a bandwidth chart"><br><sub><b>Server stats</b>: who is online, bytes in and out, and a live bandwidth chart.</sub></td>
  </tr>
  <tr>
    <td colspan="2"><img src="docs/screenshots/protocol-inspector.png" alt="Protocol inspector listing the JSON lines between the tab and the server"><br><sub><b>Protocol inspector</b>: every JSON line between the tab and the server, live. The <code>dm</code> line shows the server only ever sees encrypted <code>e2e:…</code> text.</sub></td>
  </tr>
</table>

---

## 🚀 Quick start

```bash
python server.py                 # terminal 1: chat server on 127.0.0.1:55555
python client.py                 # terminal 2: then open http://127.0.0.1:8000
```

Create an account in one browser tab and a second account in another tab, to chat with yourself.
Nothing needs installing besides Python 3.

---

## ✨ Features

### Accounts and safety

| Feature | What it does |
|---|---|
| **Accounts** | Sign up with email, display name and password. Passwords are stored only as salted PBKDF2 hashes. |
| **Forgot password** | Every account gets a one-time recovery code (shown once). "Forgot password?" takes your email, that code and a new password; then a new code is shown. Without the code, whoever runs the server can use `python reset_password.py`. |
| **Account page** | Change your password, get a new recovery code, pick an avatar color, set a profile picture (shrunk to a 128×128 JPEG in the browser) or switch to the light theme. |
| **Log out** | Signing in from a new tab signs the old tab out. |
| **Block** | In a private chat, "block name" stops their private messages and typing signal. "unblock" undoes it. |
| **Anti-spam** | At most 5 messages or files per person every 5 seconds (a sliding-window rate limit on the server). |
| **TLS** | Everything between the bridge and the server is encrypted, with certificate pinning. |
| **End-to-end encryption** | Private texts are sealed in the browser (ECDH P-256 + AES-GCM). The server stores and relays only `e2e:…` it can't read. 🔒 marks them. |

### Rooms and groups

| Feature | What it does |
|---|---|
| **Rooms** | `#lobby`, `#games`, `#study`, plus any room you create, each with its online count. |
| **Saved history** | Rooms and messages live in SQLite and survive a restart. A chat opens with its last 50 messages; scroll to the top for 50 older ones. |
| **Private rooms** | Give a room a password (🔒). Others type it once and are members from then on. |
| **Group chats** | Fill in "people" (`ana, bob`) when making a room. Only members see or enter it. |
| **Room owners** | Delete any message, mute or kick someone, add people by name, change the password, remove members or delete the room. |
| **Leave a group** | "leave group" (or "leave room" for a private room). |
| **Unread counts** | A room card shows how many messages came in since you were last there. |

### Messaging

| Feature | What it does |
|---|---|
| **Private messages** | Click a name to chat one to one. `•` marks unread private chats. |
| **Typing, online, last seen** | "bob typing…", "● online" or "last seen 5 min ago". |
| **Read receipts** | ✓ sent, ✓✓ read. |
| **Edit and delete** | Your own messages only; the server checks. Edited ones say "edited". |
| **Reply and forward** | Reply with a quote (click it to jump), or forward to a person or `#room` (files too). |
| **Reactions and emoji** | 👍 ❤️ 😂 😮 😢 🔥 on any message, plus an emoji picker. |
| **Search** | Find words in the whole chat on screen, or find people by any part of a name. |
| **Pinned message** | One per room (owner) or private chat (either person). |
| **Polls** | 📊 a question with 2-6 options, one vote each, live bars. |
| **@mention** | Highlighted; a mention of you gets a colored edge and a ding. If you're in another room, the server tells you who mentioned you and where. |
| **Seen by** | In a group, see who has seen your message. |
| **Disappearing messages** | ⏱ 30 s, 5 min, 1 h or 1 day. The server deletes them for everyone when time is up. |
| **Saved messages** | "save" keeps a message in your "saved" list, from every chat. |
| **Code** | `` `inline` `` or triple backticks for a block, in a code font. |
| **Links and previews** | Links are clickable and get a card with the page's title and description. |
| **Send later** | 🕒 a time like `14:30`; the server sends it then, even if you've closed ChitChat. |
| **Export** | Download the whole chat on screen (up to 5000 messages) as a `.txt` file. |

### Files, media and calls

| Feature | What it does |
|---|---|
| **Files and pictures** | 📎 any file up to 2 MB, sent in 48 KB pieces. Pictures show inside the chat (click to enlarge). |
| **Paste pictures** | Ctrl+V a screenshot into the message box. |
| **Voice messages** | 🎤 record up to 60 seconds. |
| **Voice and video calls** | 📞 or 🎥 in a private chat. Without a camera, a video call carries on as voice only. |
| **Group voice calls** | Up to 6 people in a group, everyone connected straight to everyone else. |

### Networking tools

| Feature | What it does |
|---|---|
| **Ping** | Round trip browser → bridge → server → back, every 5 seconds. Red above 300 ms. |
| **Auto-reconnect** | After a drop, signs in again (waiting 1, 2, 4 … 10 s), reopens your chat and reloads it. |
| **Server stats** | Who is online, connections, bytes in and out, accounts, rooms, messages and uptime, refreshed every 2 s. |
| **Bandwidth chart** | Bytes per second in and out over the last 2 minutes. |
| **Protocol inspector** | Every JSON line live, ↑ sent and ↓ received. Passwords and codes show as `***`. |
| **Notifications** | Tab title count like "(3) ChitChat", a soft ding, and desktop notifications. |
| **Server console** | In the server's terminal: `who`, `rooms`, `stats`, `say <text>`, `kick <name>`, `help`. |
| **Phones on Wi-Fi** | `python client.py --lan` serves HTTPS to any device on the same network. |
| **Load test** | `python loadtest.py` measures throughput and latency with many clients. |

---

## 🏗 Architecture

Browsers can't open raw TCP sockets, so `client.py` (the bridge) keeps **one real TLS TCP connection per browser tab**
and relays it to the page with HTTP POST (page → server) and Server-Sent Events (server → page).

```mermaid
flowchart LR
    subgraph Browser["🌐 Browser tab (static/index.html)"]
        UI["Chat UI<br/>+ Three.js particle cloud"]
        E2E["Web Crypto<br/>ECDH + AES-GCM"]
        RTC["WebRTC<br/>voice / video"]
    end

    subgraph Bridge["🔁 client.py (bridge, port 8000)"]
        HTTP["HTTP server<br/>POST /login /send /logout"]
        SSE["GET /events<br/>Server-Sent Events"]
        PREV["GET /preview<br/>link-preview reader"]
    end

    subgraph Server["🖥 server.py (port 55555)"]
        ACC["accept loop"]
        TH["one thread per client"]
        SW["sweep thread<br/>expiry + send later"]
        CON["console thread"]
    end

    DB[("🗄 chitchat.db<br/>SQLite")]
    WEB["🌍 public web pages"]

    UI -- "HTTP POST (JSON)" --> HTTP
    SSE -- "event stream" --> UI
    HTTP -- "TLS over TCP<br/>one JSON per line" --> ACC
    ACC --> TH
    TH -- "TLS over TCP" --> SSE
    TH <--> DB
    SW <--> DB
    PREV -- "HTTPS, public IPs only" --> WEB
    RTC <-. "audio / video, peer to peer" .-> RTC2["other browser"]
```

### Project structure

```mermaid
flowchart TB
    root["📁 ChitChat/"]
    root --> server["server.py<br/>chat server: sign-in, rooms, messages,<br/>files, calls signaling, rate limit"]
    root --> db["db.py<br/>all SQL: users, rooms, messages,<br/>files, polls, stars, scheduled"]
    root --> client["client.py<br/>browser ↔ server bridge,<br/>link previews, --lan HTTPS"]
    root --> static["static/index.html<br/>whole web UI: HTML + CSS + JS,<br/>particle cloud, custom cursor"]
    root --> reset["reset_password.py<br/>admin password reset"]
    root --> tests["test_server.py<br/>48 end-to-end tests"]
    root --> load["loadtest.py<br/>latency + throughput"]
    root --> certs["cert.pem (public)<br/>key.pem (secret, not in git)"]
    server --> db
    client -. "TLS, pinned cert.pem" .-> server
```

| File | What it does |
|---|---|
| `server.py` | The chat server: sign-in, rooms, messages, private messages, files, calls, scheduling |
| `db.py` | Everything stored on disk (SQLite), behind one lock so all threads can share it |
| `client.py` | The bridge between the browser and the server, and the link-preview reader |
| `static/index.html` | The web page: UI, particle cloud, custom cursor |
| `reset_password.py` | Run on the server machine to set a new password for an account |
| `test_server.py` | Tests for the server |
| `loadtest.py` | Measures latency and throughput with many clients at once |

`chitchat.db` is created on the first run. It holds accounts and messages, so `.gitignore` keeps it out of git.

### Network layers

```mermaid
flowchart TB
    A["Application: ChitChat JSON protocol<br/>(one JSON object per line)"]
    B["Security: TLS (Python ssl), pinned self-signed certificate"]
    C["Transport: TCP port 55555 (reliable, ordered byte stream)"]
    D["Network: IP (127.0.0.1, or the LAN)"]
    A --> B --> C --> D
```

Calls use a different path: WebRTC sends audio and video over **UDP** straight between the browsers. The server only
passes the setup messages along.

---

## 🔍 How it works

### Sending a message

```mermaid
sequenceDiagram
    autonumber
    participant A as Ana's browser
    participant BA as Bridge (Ana's tab)
    participant S as server.py
    participant D as SQLite
    participant BB as Bridge (Bob's tab)
    participant B as Bob's browser

    A->>BA: POST /send {"type":"msg","text":"hi"}
    BA->>S: {"type":"msg","text":"hi"}\n over TLS
    S->>S: rate limit + checks (room, mute, length)
    S->>D: save_message()
    S-->>BA: {"type":"msg", id, sender, text, ts}\n
    S-->>BB: same line to everyone in the room
    BA-->>A: SSE event
    BB-->>B: SSE event
```

Newline framing solves the classic `recv(1024)` bug, where two messages arrive glued together or one arrives split in two.

### A connection's life

```mermaid
stateDiagram-v2
    [*] --> Connecting: open page / sign in
    Connecting --> TLSHandshake: TCP connect to :55555
    TLSHandshake --> SigningIn: certificate matches cert.pem
    TLSHandshake --> [*]: wrong certificate or plain TCP
    SigningIn --> Chatting: welcome
    SigningIn --> [*]: error (bad password)
    Chatting --> Chatting: msg / dm / ping / pong
    Chatting --> Reconnecting: drop, or 3 pings unanswered
    Reconnecting --> Connecting: wait 1, 2, 4 … 10 s
    Chatting --> [*]: log out, or signed in elsewhere
```

### Sending a file

```mermaid
sequenceDiagram
    participant A as Sender
    participant S as server.py
    participant D as SQLite
    participant B as Others in the chat
    A->>S: file_start (name, mime, size ≤ 2 MB)
    loop every 48 KB of base64
        A->>S: file_chunk (data)
    end
    A->>S: file_end
    S->>S: join pieces, check size
    S->>D: save file + message
    S-->>B: msg with file_id
    B->>S: file_get (id)
    S-->>B: file_part … (last = true)
```

### Voice and video calls (WebRTC)

```mermaid
sequenceDiagram
    participant A as Ana's browser
    participant S as server.py (relay only)
    participant B as Bob's browser
    A->>S: call {to: bob, data: offer (SDP)}
    S->>B: call {from: ana, data: offer}
    B->>S: call {to: ana, data: answer (SDP)}
    S->>A: call {from: bob, data: answer}
    A-)B: ICE candidates (through the server)
    Note over A,B: then audio / video flows straight between the browsers (UDP)
```

There is no STUN/TURN server, so calls work on the same machine or LAN, not across the internet.

### Group voice calls (mesh)

```mermaid
flowchart LR
    ana((ana)) <--> bob((bob))
    ana <--> cara((cara))
    ana <--> dev((dev))
    bob <--> cara
    bob <--> dev
    cara <--> dev
```

Everyone connects straight to everyone else, so a call holds at most 6 people. In each pair the name that sorts
first sends the offer. The server keeps who is in each call and only relays setup messages between its members.

### End-to-end encrypted private messages

```mermaid
sequenceDiagram
    participant A as Ana's browser
    participant S as server.py
    participant B as Bob's browser
    A->>A: make ECDH P-256 key pair (private half stays here)
    B->>B: make ECDH P-256 key pair
    A->>S: pubkey (public half)
    B->>S: pubkey (public half)
    S-->>A: Bob's public key (with dm_history)
    A->>A: shared key = ECDH(Ana private, Bob public)
    A->>S: dm "e2e:…" (AES-GCM sealed)
    S->>S: stores text it cannot read
    S-->>B: dm "e2e:…"
    B->>B: same shared key → decrypt
```

Files and polls are not encrypted, and a message can only be read in the browser that holds the key.

### Link previews (and why they are safe)

```mermaid
flowchart LR
    M["message with a link"] --> P["page asks bridge:<br/>GET /preview?url=…"]
    P --> C{"address public?<br/>(every resolved IP)"}
    C -- "no: 127.x, 192.168.x, 10.x …" --> X["refuse"]
    C -- yes --> F["fetch page (6 s timeout)"]
    F --> R{"redirect?"}
    R -- yes --> C
    R -- no --> T["read og:title / title,<br/>description, site name"]
    T --> K["card in the chat<br/>(cached, 500 entries)"]
```

The bridge reads the page because browsers may not read other sites. It never opens this computer or the home network,
even after a redirect.

### Background work on the server

```mermaid
flowchart LR
    T(["every 1 second"]) --> E["delete expired messages"]
    E --> N["tell everyone who could see them<br/>(deleted)"]
    T --> Q["take due scheduled messages"]
    Q --> SEND["send them as their sender<br/>(even if offline)"]
```

---

## 🗄 Database

```mermaid
erDiagram
    users ||--o{ messages : sends
    rooms ||--o{ messages : holds
    messages |o--o| files : carries
    messages ||--o{ reactions : gets
    messages ||--o| polls : "is a"
    polls ||--o{ votes : gets
    rooms ||--o{ members : has
    rooms ||--o{ mutes : has
    rooms ||--o| pins : has
    users ||--o{ stars : saves
    messages ||--o{ stars : "saved as"
    users ||--o{ scheduled : waits
    users ||--o{ blocks : blocks
    users ||--o{ room_reads : "has read up to"

    users {
        TEXT email PK
        TEXT name
        BLOB salt
        BLOB pw_hash
        BLOB recovery
        REAL last_seen
        TEXT color
        BLOB picture
        TEXT pubkey
    }
    rooms {
        TEXT name PK
        TEXT owner
        BLOB pw_hash
        INTEGER is_group
    }
    messages {
        INTEGER id PK
        TEXT room
        TEXT sender
        TEXT text
        REAL ts
        INTEGER edited
        INTEGER seen
        INTEGER reply_to
        INTEGER file_id
        REAL expires
    }
    files {
        INTEGER id PK
        TEXT name
        TEXT mime
        INTEGER size
        BLOB data
    }
    scheduled {
        INTEGER id PK
        TEXT sender
        TEXT target
        TEXT text
        REAL at
    }
```

Private chats are stored like a room named `dm:ana|bob`, a name no real room can have. Older databases get new
columns added on start, so they keep working.

---

## 🔐 TLS encryption

All traffic between `client.py` and `server.py` is encrypted with TLS (Python's `ssl` module).
The server uses a self-signed certificate, and the client trusts only that exact certificate
(certificate pinning). If a plain TCP client connects, the server drops it before it receives any chat data.

Make a new certificate (valid for one year):

```bash
openssl req -x509 -newkey rsa:2048 -nodes -keyout key.pem -out cert.pem -days 365 -subj "/CN=ChitChat"
```

`key.pem` is the server's secret, and `.gitignore` keeps it out of git. To see the encryption
for yourself, capture port 55555 in Wireshark: you'll see TLS records, not readable JSON.

---

## 🌐 Running across a network

```mermaid
flowchart LR
    subgraph PC1["Server PC"]
        S["server.py 0.0.0.0:55555"]
        L["client.py --lan<br/>HTTPS :8000"]
    end
    PC2["Other PC<br/>client.py server-ip"] -- "TLS :55555" --> S
    Phone["📱 Phone on the same Wi-Fi"] -- "HTTPS :8000" --> L
    L --> S
```

**Across a LAN:** run `python server.py 0.0.0.0` on one PC. Copy that PC's `cert.pem` (never `key.pem`)
into each other PC's ChitChat folder, then run `python client.py <server-ip>` there and open
http://127.0.0.1:8000. Allow port 55555 through the firewall.

**From a phone (or any device) on the same Wi-Fi, with nothing installed:** run `python client.py --lan`
on the server PC. It prints an address like `https://192.168.0.141:8000`: open that on the phone. In this mode the
bridge listens on the network and serves HTTPS with the same `cert.pem`/`key.pem`, so passwords don't cross the
Wi-Fi in plain text. The certificate is self-signed, so the browser warns once: choose Advanced → Proceed.
Allow port 8000 through the firewall when Windows asks.

---

## 📡 Protocol

One JSON object per line over TCP.

| Direction | Messages |
|---|---|
| client → server, first line | `{"type":"register","email":..,"password":..,"name":..}` or `{"type":"login","email":..,"password":..}` or `{"type":"reset","email":..,"code":..,"password":..}` |
| client → server, after that | `join` (room, optional password), `msg` (text, optional reply_to), `dm` (to, text, optional reply_to), `dm_open` (with), `typing` (optional to), `edit` (id, text), `delete` (id), `search` (q), `react` (id, emoji), `read` (with), `change_password` (old, new), `new_code` (password), `file_start` (name, mime, size, optional to / reply_to) + `file_chunk` (data) + `file_end`, `file_get` (id), `kick` (user), `mute` (user, on), `invite` (user), `room_password` (password), `room_delete`, `group` (name, members), `find` (q, optional with), `pin` (id), `poll` (question, options, optional to), `vote` (id, choice), `ping` (t), `stats`, `forward` (id, to: name or #room), `leave`, `color` (color), `picture` (data: base64 JPEG, or "" to remove), `block` (user, on), `pubkey` (key: base64 P-256 public key), `call` (to, data: WebRTC setup, passed on as-is), `older` (before, optional with), `seen` (id), `star` (id), `schedule` (text, at, optional to), `unschedule` (id), `export` (optional with), `gcall` (on); a `call` with `g` in its data sets up a group call; `msg`, `dm` and `file_start` may add `ttl` (30, 300, 3600 or 86400 seconds) |
| server → client | `welcome`, `error`, `joined` (+ last 50 messages, owner, muted, pinned), `msg`, `system` (+ users in room), `rooms` (online count per room, private rooms, my groups), `dm`, `dm_history`, `typing`, `edited`, `deleted`, `search_results`, `reactions`, `presence` (online, last_seen), `read` (by), `account` (ok, text, maybe a new code), `file_part` (id, data, last), `locked` (room needs a password), `muted` (room, names), `invited` (room, by), `found` (q, results), `pinned` (key, message), `poll` (id, votes), `pong` (t), `stats` (online, connections, accounts, messages, rooms, bytes_in, bytes_out, uptime), `unread` (room), `colors` ({name: color}), `pictures` ({name: base64 JPEG or null}), `blocked` (names), `call` (from, data), `announce` (text from the server console), `mention` (room, from, text), `older` (key, messages), `seen_by` (id, names), `saved` (messages), `scheduled` (items), `export` (key, messages), `gcall` (room, members); messages carry `expires` (null, or when they disappear); `dm_history` also carries the other person's `key`; `rooms` also carries unread counts |

The protocol inspector on the stats page shows these lines live.

---

## 🧪 Tests

```bash
python -m unittest test_server.py
```

The tests start a real server on a throwaway database and connect real TLS clients, so each feature is tested end to end.

**Load test:** `python loadtest.py [--clients 20] [--messages 5] [--csv results.csv]` starts its own server on a
throwaway database, connects that many bots to one room and has each send messages. It reports how many
deliveries arrived, throughput, and latency (min, average, p50, p95, p99, max) with a small histogram.

---

## 🎨 The UI

A full-screen black page with a GPU particle cloud (Three.js): about 262,000 points shaped like a twisted ring.
Moving the cursor stirs them through a small fluid simulation, and they settle back within a second or two.
A custom cursor (a dot and a trailing ring) changes over links and text fields. Chats use bubbles: others on the left,
yours on the right.

The particle cloud loads Three.js from a CDN, so it needs internet. Without it, the chat still works on a black background.

---

<div align="center">

MIT License · © 2026 Anisa Tahsin Nisa

</div>
