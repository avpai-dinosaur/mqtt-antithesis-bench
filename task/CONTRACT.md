# MQTT Broker Behaviour Contract

You are implementing an MQTT broker that supports MQTT 3.1 (protocol name `MQIsdp`, level 3),
MQTT 3.1.1 (level 4) and MQTT 5.0 (level 5) over plain TCP. The OASIS specifications define
most of the protocol. This document lists the extra requirements your broker is judged on: the
process interface, configuration, and the places where the specs leave a choice open (or where
the expected behaviour departs from the spec). Where this document and the spec disagree,
follow this document.

Clients compare packets **byte for byte**. Whenever a packet layout, property order, reason code
or packet identifier is given here, it is exact.

Notation: `v3` means both MQTT 3.1 and 3.1.1, `v5` means MQTT 5.0. Hex bytes are written as
`20 02 00 00`. "Close" means close the TCP connection **without sending anything** (not even a
DISCONNECT). "DISCONNECT 0xNN" means send the v5 packet `E0 01 NN` and then close.

---

## 1. Process interface

### 1.1 Build and executable
- Your implementation directory may contain `build.sh`. It runs once with
  `bash build.sh` in that directory and has 20 minutes. After it finishes there must be an
  executable file named `mosquitto` at the root of the directory.
- The executable is called through a symlink at a different path, with the **current working
  directory set to the directory holding the test files**, not your implementation directory.
  Do not rely on the cwd or on `argv[0]` to find your own files. Resolve the symlink
  (`/proc/self/exe` or `realpath(argv[0])`) if you need them.
- The process that is started must itself be the broker. If `./mosquitto` is a wrapper script,
  it must `exec` the real broker so the PID stays the same. Memory is measured on that PID.

### 1.2 Command line
Your broker must accept these invocations, with options in any order:
```
mosquitto -v -p PORT
mosquitto -v -c FILE.conf
mosquitto -v -c FILE.conf -p PORT
```
- `-v` turns on verbose logging. You may treat it as a no-op.
- `-p PORT` may be given several times. See §2.2 for how it interacts with `-c`.
- `-c FILE` names a configuration file, relative to the cwd.

### 1.3 Startup, readiness, signals
- **Readiness.** The harness polls a TCP connect to `localhost:PORT` every 0.1 s and gives up
  after about 2 s. Accept connections within 2 s of launch. The readiness probe connects and
  closes without sending anything, and that must not upset the broker.
- **Addresses.** Clients connect to `127.0.0.1` (and to `localhost`), so IPv4 loopback is
  mandatory. IPv6 is optional.
- **Port reuse.** Set `SO_REUSEADDR`. A test often stops the broker and immediately starts a new
  one on the same ports, for example to check persistence.
- **SIGTERM.** Shut down promptly (well under a second), write the persistence file if
  persistence is enabled (§12), and **exit with status 0**. The harness waits on the process
  with no timeout.
- **SIGHUP.** Reload the configuration's reloadable settings, and in particular re-read
  `acl_file` and `password_file` (§3). Keep running and keep all clients connected. The new
  rules must apply to every connection accepted after the signal arrives. A client may connect
  immediately after the signal, so do the reload before handling any further network events.
- **Many instances run at once.** Several brokers (one per test, each on its own ports) may run
  concurrently, and some of them share a cwd. Do not create files in the cwd unless the
  configuration says so (only the persistence file). Do not bind ports that you were not
  configured to bind.

### 1.4 Output
- stderr is connected to a pipe that **is not read until the broker exits**. If you write more
  than about 64 KB to stderr, the broker blocks and the test fails. Log very little, or make
  stderr writes non-blocking and drop output when the pipe is full.
- stdout may be used freely, but it is unnecessary.

### 1.5 Resource and performance limits
- **Virtual memory.** The broker's virtual memory size (VMS, as `/proc/PID/statm` or psutil
  reports it) must stay below **25,000,000 bytes**, including while clients misbehave as
  described below. Runtimes that reserve large virtual address ranges violate this
  (the JVM, Go, Node, and multiple threads that each reserve their own stack and malloc arena).
  A single-threaded event loop in a natively compiled language fits comfortably.
- **Garbage first packets.** If the first byte on a new connection is not a CONNECT packet type
  (`0x1?`), close the connection immediately. Do not read or allocate the announced remaining
  length. Clients may announce lengths of about 240 MB and then stream data.
- **Large CONNECT.** A CONNECT containing about 5000 User Property pairs (about 75 KB) must be
  processed in about the same time as a minimal CONNECT: within 20 times as long, and in
  practice a few milliseconds. Parse properties in linear time. Client identifiers of 65,000
  bytes are legal.
- **Latency.** Respond to packets promptly. When this document says a connection is closed,
  close it within 1 s. Clients wait at most 2 s before treating silence as a failure.

---

## 2. Configuration

### 2.1 File syntax
- The file is line based. Lines may end in `\n` or `\r\n`. Strip trailing whitespace, including
  `\r`. Ignore blank lines and lines starting with `#`.
- Each line is `directive value...`, separated by spaces. Booleans are `true` and `false`.
- **Unknown directives:** log a warning and ignore them. They are never fatal, and the same
  goes for directives for features you don't implement, such as TLS, bridges, plugins,
  websockets and `mount_point`.

### 2.2 Listeners and `-p`
- `listener PORT [HOST]` creates a listener and makes it the **current listener**. With no
  HOST, it binds all interfaces, so `127.0.0.1` must work.
- `port PORT` creates or sets the **default listener** on PORT. Settings that appear before any
  `listener` line apply to this default listener.
- If the configuration contains at least one `listener` or `port`, those are the only listening
  sockets and **any `-p` options are ignored**.
- If there is no configuration file, or the file defines no `listener` and no `port`, the broker
  runs in **local-only mode**. It listens on 127.0.0.1 (and ::1 if it can) on each `-p` port,
  or on 1883 when no `-p` is given.
- `allow_anonymous` defaults to **true** in local-only mode and to **false** for any
  configuration that defines a `listener` or `port`. An explicit `allow_anonymous` always wins.
  In local-only mode, global settings from the file such as `allow_anonymous false` still
  apply.

### 2.3 `per_listener_settings`
- Default is `false`. It should appear before the other settings.
- When `false`, the security settings `allow_anonymous`, `password_file`, `acl_file`,
  `allow_zero_length_clientid` and `auto_id_prefix` are **global**, wherever they appear in
  the file. If one is set more than once, the last value wins.
- When `true`, each security setting applies to the current listener: the most recent
  `listener`, or the default `port` listener if it appears before any `listener` line. Each
  listener gets its own anonymous default, password file and ACL. A listener with no
  `acl_file` applies no ACL.
- `max_connections`, `maximum_qos` and `max_topic_alias` are always per-listener and apply to
  the current listener, whatever `per_listener_settings` says.

### 2.4 Directives

| Directive | Scope | Default | Meaning |
|---|---|---|---|
| `allow_anonymous B` | security | see §2.2 | Whether clients without a username are accepted (§3.1). |
| `password_file PATH` | security | none | Username/password file (§3.2). |
| `acl_file PATH` | security | none | Access control file (§3.3). |
| `allow_zero_length_clientid B` | security | `true` | See §4.3. |
| `auto_id_prefix S` | security | `auto-` | Prefix for generated client identifiers. |
| `max_connections N` | listener | unlimited (-1) | Maximum simultaneous TCP connections on the listener, counted from accept, before CONNECT. A connection beyond the limit is accepted and closed at once. A slot is freed as soon as its socket closes. |
| `maximum_qos Q` | listener | 2 | Highest QoS the listener allows (§5, §6, §7). |
| `max_topic_alias N` | listener | 10 | Topic Alias Maximum advertised to v5 clients. |
| `max_keepalive N` | global | 0 (no limit) | See §4.4. |
| `max_packet_size N` | global | 0 (no limit) | Largest packet accepted from clients (§10). Advertised in CONNACK. |
| `message_size_limit N` | global | 0 (no limit) | Largest PUBLISH or will **payload** in bytes (§6.5, §8). |
| `max_inflight_messages N` | global | 20 | Server Receive Maximum, and the outgoing in-flight limit for clients that send no Receive Maximum (§9). 0 means unlimited. |
| `max_inflight_bytes N` | global | 0 (unlimited) | Outgoing in-flight payload byte limit (§9). |
| `max_queued_messages N` | global | 1000 | Per-client queue length limit (§9). 0 means unlimited. |
| `max_queued_bytes N` | global | 0 (unlimited) | Per-client queue payload byte limit. |
| `retain_available B` | global | `true` | When false, retained messages are refused (§6.2, §4.6). |
| `upgrade_outgoing_qos B` | global | `false` | When true, messages are delivered at the subscription's QoS instead of min(publish QoS, subscription QoS). |
| `check_retain_source B` | global | `false` | See §11.3. |
| `persistence B` | global | `false` | See §12. |
| `persistence_file NAME` | global | `mosquitto.db` | See §12. |
| `persistence_location DIR` | global | empty | Directory prefix for `persistence_file`. When empty, the path is relative to the cwd. |
| `autosave_interval S` | global | 1800 | Seconds between periodic persistence saves. 0 means only at shutdown. |
| `sys_interval S` | global | 10 | `$SYS` update interval. Publishing `$SYS` topics is optional. |
| `per_listener_settings B` | global | `false` | See §2.3. |

Integer values outside their valid range, such as ports outside 1..65535, may be rejected at
startup with a non-zero exit.

---

## 3. Authentication and access control

### 3.1 Accepting a CONNECT
All of the following use the client's listener settings when `per_listener_settings` is true,
and the global settings otherwise.
- **No `password_file`:** accept every client if `allow_anonymous` is true. Usernames are not
  checked. If `allow_anonymous` is false, reject every client, **including clients that supply
  a username**.
- **`password_file` present:**
  - A client with a username is accepted only if the username is in the file and the CONNECT
    carries a password that matches. A missing password is rejected, and so is an unknown
    username, even when `allow_anonymous` is true.
  - A client without a username is accepted only if `allow_anonymous` is true.
- **Rejection:** send CONNACK with return code `0x05` (v3) or reason `0x87` Not authorized
  (v5; not `0x86`), then close. A rejected CONNECT has no effect on an existing session or
  connection with the same client identifier. In particular, it does not take that session over
  and does not trigger its will.

### 3.2 Password file format
- Each line is `username:HASH`. Ignore blank lines and lines starting with `#`.
- `HASH` is one of:
  - `$6$<salt-b64>$<hash-b64>`, where salt is 12 bytes and hash = SHA-512(password bytes ‖ salt
    bytes), 64 bytes. Both parts are standard base64 with padding.
  - `$7$<iterations>$<salt-b64>$<hash-b64>`, where hash = PBKDF2-HMAC-SHA512(password, salt,
    iterations, 64 bytes).
- Skip entries whose hash does not have one of these forms. Such a user can never log in.

### 3.3 ACL file format and semantics
- `# comment` and blank lines are ignored.
- `user NAME` makes the following `topic` lines apply to the client with username NAME.
- `topic [read|write|readwrite|deny] FILTER` adds a rule. If no access word is given, it means
  `readwrite`.
- `topic` lines that appear before any `user` line apply **only to clients without a username**.
- `pattern [access] FILTER` adds a rule for every client, with `%c` replaced by the client id and
  `%u` by the username. This is optional, since it is barely exercised.

When an ACL file applies to a client:
- **write** (publishing, including wills) and **read** (receiving a message, including retained
  messages, checked at delivery time) are denied unless a matching rule grants them. A matching
  `deny` rule denies.
- A topic that starts with `$` matches only rules whose filter also starts with `$`.
- SUBSCRIBE and UNSUBSCRIBE are **never** checked against the ACL file. They always succeed,
  and access is enforced on each delivery instead.
- With no ACL file in effect, all access is allowed except for the built-in rules below.

Built-in rules, which apply always, even without an ACL file:
- Publishing to any topic starting with `$SYS` is denied, except topics matching
  `$SYS/broker/connection/+/state`.
- Publishing to any topic starting with `$share` is denied.
- Other `$` topics may be published to, for example `$test/x`.

Denied publishes are acknowledged and dropped:
- QoS 0 messages are dropped silently.
- QoS 1 messages get a PUBACK: `0x87` for v5, a normal PUBACK for v3.
- QoS 2 messages get a PUBREC: `0x87` for v5, a normal PUBREC for v3.

Messages a subscriber may not read are skipped for that subscriber.

---

## 4. CONNECT handling

### 4.1 Validation order and outcomes
Process a CONNECT with these checks, in this order. Unless a CONNACK is specified, "close"
means close without sending anything, for every protocol version.

1. A remaining length above **100,000** bytes: close.
2. A protocol name length other than 4 or 6: close.
3. Protocol name and level:
   - `MQIsdp` with level&0x7F ≠ 3, or `MQTT` with level&0x7F not in {4, 5}: send the
     **2-byte** CONNACK `20 02 00 01` and close. Use this form for every client, including ones
     that look like v5.
   - Any other protocol name: close.
   - Bit 0x80 of the level (the bridge flag) is accepted. Bridges are out of scope, so you
     need not give it any special meaning.
4. For `MQTT` levels 4 and 5, fixed-header flags other than 0 (first byte ≠ `0x10`): close.
   **MQTT 3.1 (`MQIsdp`) accepts any fixed-header flag bits.**
5. For levels 4 and 5, the reserved connect-flag bit 0 set: close. MQTT 3.1 ignores this bit.
6. Will QoS = 3: close.
7. Will flag and Will Retain set while `retain_available` is false: v5 gets CONNACK `0x9A`,
   v3 is closed.
8. Read Keep Alive. For v5, read the properties. Any property error (unknown, malformed,
   duplicate, not allowed in CONNECT, or Receive Maximum = 0 or Maximum Packet Size = 0):
   close.
9. Will flag set and will QoS > the listener's `maximum_qos`: v5 gets CONNACK `0x9B`, v3 is
   closed.
10. Client identifier: see §4.3.
11. Will, if the flag is set:
    - v5 will properties: anything other than Payload Format Indicator, Content Type,
      Correlation Data, Response Topic, User Property, Will Delay Interval and Message Expiry
      Interval closes the connection.
    - A will topic that is empty, invalid (bad UTF-8, contains `+` or `#`, or has more than 200
      `/`), or starts with `$CONTROL/`: close.
    - Will payload length > `message_size_limit` (when set): CONNACK `20 03 00 95 00` for v5
      or `20 02 00 05` for v3, then close.
12. Will flag clear but will QoS or will retain set (levels 4 and 5): close.
13. Username flag set but the username is missing or invalid: close. MQTT 3.1 ignores the flag
    instead. Password flag set without the username flag: **close for v3**, allowed for v5.
    A zero-length username is valid.
14. Password flag set but the password is missing: close. MQTT 3.1 ignores the flag instead.
    Passwords are binary and never UTF-8 checked, so they may contain 0x00.
15. Bytes remaining after the last field: close.

    15a. A v5 CONNECT carrying an Authentication Method: extended authentication is not
    supported. Send CONNACK `20 03 00 8C 00` (Bad authentication method) and close.
16. Username/password authentication (§3.1).
17. Session handling and takeover (§13), then keep-alive limits (§4.4), then CONNACK (§4.5).

A second CONNECT on an established connection: close, without a DISCONNECT even for v5.

### 4.2 String validation (all versions)
These rules apply to every UTF-8 string field: client identifier, username, will topic, topic
names, topic filters and string properties.
- Reject: U+0000; U+0001–U+001F; U+007F–U+009F; surrogates (U+D800–U+DFFF); overlong
  encodings; code points above U+10FFFF; bytes 0xC0, 0xC1 and 0xF5–0xFF; stray or missing
  continuation bytes; and the non-characters U+FDD0–U+FDEF and any U+xxFFFE or U+xxFFFF.
- Accept everything else, including 4-byte sequences such as U+2A6D4.
- A zero-length string is always valid UTF-8.
- An invalid string in CONNECT closes the connection. For other packets, see §5.

### 4.3 Client identifiers
- There is no maximum length other than the 65,535-byte string limit, and any valid UTF-8 is
  accepted.
- **Zero-length client id:**
  - MQTT 3.1: CONNACK `20 02 00 02`, then close.
  - MQTT 3.1.1: if clean session = 0, or `allow_zero_length_clientid` is false, send CONNACK
    `20 02 00 02` and close. Otherwise accept with a generated id.
  - MQTT 5.0: if `allow_zero_length_clientid` is false, send CONNACK `20 03 00 80 00`
    (Unspecified error, not `0x85`) and close. Otherwise accept with a generated id **whatever
    the value of Clean Start**, and return the id in Assigned Client Identifier.
- **Generated ids** are `auto_id_prefix` followed by 36 characters of uppercase hexadecimal in
  `8-4-4-4-12` groups, random, for example `auto-1A2B3C4D-5E6F-7081-92A3-B4C5D6E7F809`. With
  the default prefix the id is exactly 41 bytes.

### 4.4 Keep alive
- With `max_keepalive N` set (N > 0), a client whose Keep Alive is greater than N **or is 0**
  is handled as follows:
  - v5: accepted with keep alive N, and CONNACK carries Server Keep Alive = N.
  - v3: CONNACK `20 02 00 02` (identifier rejected), then close.
- Enforcement: when no packet has arrived from a client for more than 1.5 × keep alive
  seconds, close the connection without sending a DISCONNECT, even to v5 clients, and publish
  the will. Keep alive 0 disables enforcement. One-second granularity is fine.

### 4.5 CONNACK format
- **v3**: `20 02 FLAGS RC`. FLAGS is `01` (session present) only for MQTT 3.1.1 when an
  existing session was resumed. **MQTT 3.1 always gets 00.**
- **v5 success**: `20 RL FLAGS 00 PROPLEN PROPS`. Include properties in exactly this order,
  each only when its condition holds:
  1. Server Keep Alive (0x13): when `max_keepalive` changed the client's keep alive (§4.4).
  2. Topic Alias Maximum (0x22) = the listener's `max_topic_alias`, when > 0. The default 10
     gives `22 00 0A`.
  3. Assigned Client Identifier (0x12): when the id was generated.
  4. Retain Available (0x25) = 0: only when `retain_available` is false.
  5. Maximum Packet Size (0x27) = `max_packet_size`: only when it is set.
  6. Receive Maximum (0x21) = `max_inflight_messages`, when > 0. The default 20 gives
     `21 00 14`.
  7. Maximum QoS (0x24) = the listener's `maximum_qos`: only when it is below 2.

  Never send any other CONNACK property (no Session Expiry Interval, no wildcard, shared or
  subscription-id availability flags, no Reason String). With defaults, a v5 CONNACK is
  exactly `20 09 00 00 06 22 00 0A 21 00 14`.
- **v5 failure** (reason ≥ 0x80): `20 03 00 RC 00`, with no properties, except that Maximum
  QoS is still appended when the listener's `maximum_qos` is below 2. After it, close.
- If the client's v5 Maximum Packet Size is too small for the CONNACK (see §10 for the size
  formula), send nothing and close.
- After a successful CONNACK on a resumed session, send any pending messages (§13.3).

---

## 5. Error handling after CONNECT

General rule:
- **v3 clients:** any protocol violation closes the connection silently.
- **v5 clients:** most violations produce a DISCONNECT with a reason code and then a close. The
  table below gives the exact choice.
- A packet that arrives before a successful CONNECT closes the connection silently in all
  versions. This includes the very first packet not being a CONNECT.

**Closed silently, even for v5:**
- A remaining-length field longer than 4 bytes.
- PINGREQ or PINGRESP with remaining length ≠ 0.
- v3 only: PUBACK, PUBREC, PUBREL, PUBCOMP or UNSUBACK with remaining length ≠ 2;
  DISCONNECT with remaining length ≠ 0.
- A second CONNECT.
- Invalid UTF-8 inside a v5 property value.

**v5 reason codes:**

| Code | Condition |
|---|---|
| `0x95` | Remaining length + 1 > `max_packet_size`, when it is set. Check this as soon as the remaining length is decoded, before reading the body. |
| `0x82` | Packet type 0 (reserved), checked on the first byte. |
| `0x82` | CONNACK, PINGRESP or AUTH received from the client, whatever its flags or contents. |
| `0x82` | SUBACK or UNSUBACK with fixed-header flags = 0, whatever its contents. |
| `0x81` | SUBACK or UNSUBACK with non-zero fixed-header flags. |
| `0x81` | Wrong fixed-header flags: PUBLISH with QoS 3, or DUP=1 with QoS 0; SUBSCRIBE, UNSUBSCRIBE or PUBREL whose flags are not `0010`; PUBACK, PUBREC, PUBCOMP, PINGREQ or DISCONNECT whose flags are not `0000`. |
| `0x81` | Truncated fields, a missing property-length byte, or bytes left over after the packet's contents. |
| `0x81` | Unknown property identifier (including 0, and multi-byte identifiers), a truncated property value, or a non-minimal or longer-than-4-byte variable byte integer (for example `80 00`). |
| `0x82` | A known property that is not allowed in this packet type, or a duplicate of a property that may appear only once. This applies to PUBLISH, PUBACK, PUBREC, PUBREL, PUBCOMP and DISCONNECT; for SUBSCRIBE and UNSUBSCRIBE see below. |
| `0x82` | An invalid property value: Payload Format Indicator > 1, Topic Alias = 0, or a Response Topic that is not a valid topic name (for example containing wildcards). |
| `0x81` | SUBSCRIBE or UNSUBSCRIBE: a disallowed property, an invalid property value, or Subscription Identifier = 0. **A duplicated property is still `0x82`.** |
| `0x82` | Packet identifier 0 in PUBLISH (QoS > 0), PUBACK, PUBREC, PUBREL or PUBCOMP. |
| `0x81` | Packet identifier 0 in SUBSCRIBE or UNSUBSCRIBE. |
| `0x81` | PUBLISH: an empty topic name with no Topic Alias, a topic containing `+` or `#`, more than 200 `/` characters, or an invalid UTF-8 topic. |
| `0x94` | PUBLISH Topic Alias > Topic Alias Maximum (10 by default). |
| `0x82` | PUBLISH with an empty topic and a Topic Alias that has no mapping yet on this connection. |
| `0x9B` | PUBLISH QoS > the listener's `maximum_qos`. |
| `0x9A` | PUBLISH with retain = 1 when `retain_available` is false. |
| `0x81` | SUBSCRIBE: no topic filters, an empty filter, an invalid filter (bad wildcard placement, more than 200 `/`, bad UTF-8), QoS 3, reserved option bits 6–7 set, or Retain Handling = 3. |
| `0x82` | SUBSCRIBE: a `$share` filter with No Local set, or a malformed share (`$share/NAME` with no filter, or `$share/NAME/` with an empty filter). |
| `0x81` | UNSUBSCRIBE: no filters, an empty filter, or an invalid filter. |
| `0x82` | PUBACK, PUBREC, PUBREL or PUBCOMP carrying a reason code that is not permitted for that packet type (§7.1). |
| `0x82` | An acknowledgement that does not fit the outgoing message's QoS or state (§7.1). |
| `0x82` | DISCONNECT with a non-zero Session Expiry Interval when the CONNECT's Session Expiry Interval was 0. |
| `0x82` | A third identical copy of an unreleased QoS 2 PUBLISH (§6.4). |

DISCONNECT packets that the server sends are always exactly `E0 01 RC`: no properties, no
Reason String.

For v3 clients, every condition in the table closes the connection silently instead, for
example QoS 0 with DUP, mid 0, a bad topic, `+` in a topic, or more than 200 levels.

---

## 6. Inbound PUBLISH

### 6.1 Check order
Apply the checks in this order, using the codes from §5:
1. DUP with QoS 0.
2. QoS 3.
3. QoS > `maximum_qos`.
4. Retain while retain is unavailable.
5. Read the topic.
6. For v3, an empty topic.
7. Packet identifier (0 is invalid).
8. v5 properties.
9. Topic Alias: 0, then > maximum, then unknown alias.
10. Topic validity.
11. Payload size (`message_size_limit`).
12. ACL write check.

### 6.2 Topic aliases (v5, inbound only)
- Aliases are per connection and range from 1 to the listener's `max_topic_alias`. A
  reconnection starts with no mappings.
- A PUBLISH with a non-empty topic and a Topic Alias sets or replaces that alias's mapping.
- A PUBLISH with an empty topic and a known alias uses the mapped topic.
- **The broker never sends Topic Alias properties to clients.** Outgoing PUBLISH packets always
  carry the full topic.

### 6.3 Properties
- A Subscription Identifier inside a client's PUBLISH is **accepted and ignored**. It is not
  forwarded.
- The Topic Alias is not forwarded.
- Payload Format Indicator is forwarded unchanged, and the payload is **not** validated against
  it.
- Message Expiry Interval = 0 is treated as having no expiry.
- Content Type, Correlation Data, Response Topic, User Properties and Payload Format Indicator
  are kept, in their original relative order, for forwarding.

### 6.4 QoS 2 receipt and duplicates
- A QoS 2 message is **routed to subscribers when its PUBREL arrives, not when the PUBLISH
  arrives**. A retained QoS 2 message is also stored at that point. Answer the PUBLISH with a
  PUBREC straight away.
- If a QoS 2 PUBLISH arrives with a packet identifier that is still waiting for PUBREL:
  - If the topic, QoS and payload are identical to the stored message, it is a duplicate.
    Answer with another PUBREC and do not deliver it twice. The **first** duplicate is
    accepted, but a **second** duplicate (the third identical copy) is a protocol error:
    DISCONNECT `0x82` for v5, close for v3. This happens whatever the DUP flag says, and the
    count carries over a reconnect.
  - If the topic, QoS or payload differ, discard the stored message and treat the new PUBLISH
    as a fresh message, answered with a PUBREC.
- PUBREL for an unknown packet identifier is still answered with PUBCOMP `70 02 MID`. A v5
  PUBREL carrying reason `0x92` gets the same answer.
- If the client exceeds the broker's Receive Maximum with unacknowledged QoS 2 messages,
  answer the excess message with PUBREC reason `0x97` (v5) and drop it.

### 6.5 Acknowledgement formats and reason codes
- A v5 PUBACK or PUBREC with reason 0 is `40 02 MID` or `50 02 MID`. With a non-zero reason it
  is `40 03 MID RC` or `50 03 MID RC`, with no property length. PUBCOMP is always
  `70 02 MID`. v3 acknowledgements never carry a reason code.
- **No matching subscribers (v5, QoS 1 only).** Send PUBACK reason `0x10` when no subscription
  of any client matches the topic.
  - A match that is then filtered out (by No Local or by ACL read denial) still counts as a
    match, so the reason is `0x00`.
  - Storing a retained message does not count as a subscriber, so a retained publish with no
    matching subscriptions also gets `0x10`.
  - **A QoS 2 PUBREC always uses `0x00`** for this case.
- **Payload over `message_size_limit`:** QoS 0 is dropped silently and the connection stays
  open. QoS 1 gets PUBACK `0x95` (v5) or a plain PUBACK (v3), and the message is dropped.
  QoS 2 gets PUBREC `0x95` or a plain PUBREC, and the message is dropped.
- Denied publishes are acknowledged as described in §3.3.

---

## 7. Acknowledgements from clients, and outbound delivery

### 7.1 PUBACK, PUBREC, PUBREL and PUBCOMP received
- **Allowed reason codes.** PUBACK and PUBREC: `00 10 80 83 87 90 91 97 99`. PUBREL and
  PUBCOMP: `00 92`. Anything else is `0x82`. The reason code byte and the properties are both
  optional (remaining length 2, 3, or ≥ 4).
- PUBACK or PUBCOMP for an unknown packet identifier: ignore it and stay connected.
- PUBREC for an unknown packet identifier with reason < 0x80: answer PUBREL `62 02 MID`.
- PUBREC with reason ≥ 0x80 (v5): discard the outgoing message, free its in-flight slot, and do
  not send a PUBREL.
- A repeated PUBREC (reason < 0x80) for a message already waiting for PUBCOMP: send the PUBREL
  again.
- Protocol errors (§5: `0x82` for v5, close for v3):
  - PUBACK for an outgoing QoS 2 message.
  - PUBREC or PUBCOMP for an outgoing QoS 1 message.
  - PUBCOMP for a QoS 2 message that is still waiting for PUBREC.
- PUBREL packets the server sends are always `62 02 MID`, including resends after a reconnect.
  The DUP bit is never set on PUBREL.

### 7.2 Outbound PUBLISH
- **QoS** is min(message QoS, subscription QoS). With `upgrade_outgoing_qos` it is the
  subscription QoS. It is then capped at the subscriber's listener `maximum_qos`.
- **Retain flag:**
  - Normal forwarding: retain = 0, unless the v5 subscription has Retain As Published, in which
    case the publisher's flag is kept.
  - Delivery of stored retained messages because of a SUBSCRIBE: retain = 1.
- **DUP** is 0 on first transmission and 1 on retransmission after a reconnect.
- **Packet identifiers** are per session:
  - A new session starts at 1. Each QoS > 0 message *queued or sent to that session* takes the
    next value (last + 1), wrapping 65535 → 1 and never 0. One counter covers live and
    retained messages.
  - **The id is assigned when the message is placed in the session**, even while the client is
    offline. A message that is later dropped still consumes its id, whether it expired, was too
    large for the client (§10), or was refused by the queue limit. For example, if an expired
    message took id 1, the next delivered message has id 2.
  - The counter is kept when a session is resumed and saved with persistence (§12). A new or
    clean session restarts at 1.
- **v5 property order** in an outgoing PUBLISH:
  1. Subscription Identifier, if the matching subscription has one (one property).
  2. The publisher's Payload Format Indicator, Content Type, Response Topic, Correlation Data
     and User Properties, in the order the publisher sent them.
  3. Message Expiry Interval set to the *remaining* lifetime (§11.2), if the message has an
     expiry.

  v3 subscribers receive no properties.
- **Several matching subscriptions of one client:**
  - v5: one copy per matching subscription, each with its own Subscription Identifier.
  - v3: only one copy of a given message.
- **No Local** compares client identifiers.
- **Shared subscriptions** (`$share/NAME/FILTER`) are supported for every protocol version.
  - Each message matching a group goes to exactly one member. Rotate round robin within each
    group: members are ordered by when they subscribed, the member at the head receives the
    message and then moves to the tail.
  - Groups are independent of each other and of normal subscriptions. A client may belong to
    several groups.
  - Retained messages are **never** sent on a shared subscription.
- When a QoS 1 PUBLISH is forwarded, the PUBACK to the publisher and the PUBLISH to a
  subscriber (possibly the same connection) may go out in either order.

---

## 8. SUBSCRIBE and UNSUBSCRIBE

- **SUBACK.** v5 is `90 RL MID 00 CODES...` (property length 0). v3 is `90 RL MID CODES...`.
  Each granted QoS is the requested QoS capped at the listener's `maximum_qos`. Requests are
  never refused: the ACL file does not apply to subscriptions, and `$SYS/...` and
  `$share/...` filters are granted.
- **v3 subscription options:** the option byte must be 0, 1 or 2. Anything else (QoS 3 or any
  higher bit) closes the connection.
- **Re-subscribing** to a filter the client already holds updates only the QoS and the
  Subscription Identifier. A missing identifier removes the old one. No Local and Retain As
  Published keep their **original** values.
- **Retained messages and SUBACK:**
  - Retained messages for a SUBSCRIBE are sent **after** the SUBACK.
  - v3 sends matching retained messages on every SUBSCRIBE, including a repeated one.
  - v5 follows Retain Handling: 0 sends always, 1 sends only if the subscription did not exist
    before, 2 never sends.
  - Each retained message carries the subscription's Subscription Identifier.
  - Order of delivery: depth-first, a topic level's own retained message before those of its
    sub-levels, and sibling levels in the order they were first created. For example, `#`
    yields `1`, then `1/2/3/4`, then `1/2/3/4/5/6/7`. One exception: for a filter `X/#`,
    the retained message on `X` itself comes after those of its sub-levels.
  - A topic beginning with `$` is not matched by a filter starting with `#` or `+`.
- **UNSUBACK.** v3.1.1 is `B0 02 MID`. v5 is `B0 RL MID 00 CODES...`, one code per filter:
  `0x00` if a subscription was removed, `0x11` if none existed. UNSUBSCRIBE of a `$share/...`
  filter removes that shared subscription.
- **Topic levels.** Topic names and filters may contain at most **200** `/` characters (201
  levels). One more is invalid: §5, close for v3.

---

## 9. Flow control and queues

- **Outgoing in-flight limit (QoS 1 and 2):**
  - A v5 client's Receive Maximum. If the CONNECT omits Receive Maximum, use
    `max_inflight_messages`, not 65535.
  - v3 clients use `max_inflight_messages`.
  - A message stays in flight until its PUBACK, or for QoS 2 until its **PUBCOMP**. Receiving
    PUBREC does not free the slot.
- **`max_inflight_bytes` (when > 0):** another QoS > 0 message may be sent only while the total
  payload bytes of the client's in-flight QoS 1/2 messages is **strictly less than**
  `max_inflight_bytes`, as well as within the count limit. For example, with a limit of 16
  bytes and 8-byte payloads, two messages are in flight and the third waits for a PUBCOMP.
- **Queueing:**
  - Messages that cannot be sent yet are queued in order and sent as soon as a slot frees up,
    straight after the PUBACK or PUBCOMP that freed it.
  - Up to `max_queued_messages` (and `max_queued_bytes`) QoS 1 and 2 messages may be queued per
    client. Further messages are dropped silently, after still consuming a packet identifier
    (§7.2).
  - QoS 0 messages are never queued for a client that is offline. They are dropped.
- **Offline sessions** (persistent session, client disconnected) receive QoS 1 and 2 messages
  into the queue, subject to the same limits.

---

## 10. Packet size limits

- **Inbound.** If `max_packet_size` is set and *remaining length + 1* > `max_packet_size`, send
  DISCONNECT `0x95` (v5) or close (v3).
- **Outbound.** A v5 client's Maximum Packet Size limits what the broker sends. The outgoing
  size is computed as **remaining length + the number of bytes in the remaining-length
  encoding**, which excludes the fixed-header byte. A packet is too large only if this value
  exceeds the client's maximum. So a client advertising 20 does receive a PUBLISH whose
  remaining length is 19, even though its true total size is 21 bytes.
  - An outgoing PUBLISH that is too large is **dropped silently**, at any QoS. It is not sent
    and not retried, and its packet identifier is consumed.
  - A CONNACK that is too large: see §4.5.

---

## 11. Retained messages and expiry

### 11.1 Retained messages
- A PUBLISH with retain = 1 replaces the retained message for its topic, and is stored even when
  there are no subscribers. A zero-length payload with retain = 1 deletes it.
- The retained copy keeps its QoS, payload, properties (§7.2 list) and expiry.
- The broker never stores retained messages for clients when `retain_available` is false,
  because such publishes are refused (§5).

### 11.2 Message expiry (v5)
- A message with Message Expiry Interval E received at wall-clock second T expires at
  T + E. It is discarded once the current second is **greater than** T + E.
- The value forwarded is (T + E) − now, in whole seconds. If that is 0, omit the property. A
  message forwarded within the same second still shows E.
- Expiry applies to queued and in-flight messages, to retained messages (an expired retained
  message is deleted and not delivered), to messages restored from persistence (the downtime
  counts), and to wills.
- A will's expiry starts when the will is published.

### 11.3 `check_retain_source`
- When true, a retained message is delivered to a subscriber only if the **original publisher**
  would still have write access to its topic under the current ACL. The original publisher is
  identified by its client id, its username, and the listener it published on, which matters
  for per-listener ACLs.
- The check happens at delivery time, so an ACL changed by SIGHUP takes effect, as does an
  ACL changed between a shutdown and a restart. Persist the publisher identity, including the
  listener's port, with the retained message so the check still works after a restart.

---

## 12. Persistence

- When `persistence true`:
  - Save the state to `persistence_location/persistence_file`, or just `persistence_file`
    relative to the cwd when no location is set, **at shutdown on SIGTERM** (always write the
    file) and every `autosave_interval` seconds.
  - Load it at startup, if the file exists.
  - The file format is up to you.
- **What to save:**
  - Retained messages, except `$SYS` ones, with properties, expiry time and publisher identity
    (§11.3).
  - Every non-clean session: v3 clean session = 0, and v5 sessions with Session Expiry > 0.
    Save its subscriptions (QoS, No Local, Retain As Published, Retain Handling, Subscription
    Identifier), queued and in-flight messages (packet identifiers, states, DUP), unfinished
    incoming QoS 2 state, the last used packet identifier, and its session expiry deadline.
  - Sessions of clients still connected at shutdown are saved as if they had just
    disconnected.
- After a restart, a client reconnecting with Clean Start / clean session = 0 gets session
  present = 1 and its saved state. Queued messages are delivered with the packet identifiers
  assigned before the restart, and later ones continue from the saved counter.
- When `persistence false`, write nothing.

---

## 13. Sessions

### 13.1 Lifetime
- v3 with clean session = 0: the session survives disconnection with no expiry.
- v3 with clean session = 1, or v5 with Session Expiry 0: the session ends at disconnection.
- v5: the session lasts Session Expiry Interval seconds after disconnection. 0xFFFFFFFF means
  never, and very large values such as 0xFFFFFFFE must not overflow. It expires once the
  current second is greater than disconnect time + interval.
- A v5 DISCONNECT may change Session Expiry Interval, but only if the CONNECT value was
  non-zero (see §5). Setting it to 0 ends the session at once.
- Clean Start = 1 / clean session = 1 discards any existing session. Session present is 1 only
  if Clean Start is 0 and the previous session had not expired.

### 13.2 Takeover
When a CONNECT is accepted for a client id that is currently connected:
1. If the old connection is v5, send it DISCONNECT `E0 01 8E`. Close it either way.
2. Handle the old connection's will (without delay):
   - publish it if the **old** session ends at disconnection (v5 expiry 0, or v3 clean
     session = 1) **or** the new CONNECT has Clean Start = 1;
   - otherwise discard it.

   A will with a non-zero Will Delay is always discarded on takeover.
3. Resume or discard the session as §13.1 describes, then send the CONNACK to the new
   connection.

### 13.3 Resuming
- After CONNACK, resend in-flight outgoing messages in their original order: QoS 1/2 PUBLISH
  with DUP = 1 and the same packet identifier, and PUBREL (`62 02 MID`) for messages waiting
  for PUBCOMP. Then send queued messages.
- Incoming QoS 2 state survives: a resent PUBLISH (DUP) is answered with a PUBREC (§6.4), and a
  PUBREL with a PUBCOMP.
- Messages that expired while the client was away are dropped (§11.2), after consuming their
  identifiers.

---

## 14. Wills

- A will is published when the connection ends without a client DISCONNECT: a socket close,
  a protocol error, keep-alive expiry, or takeover (§13.2). A v5 DISCONNECT with reason `0x04`
  also publishes it. Any other DISCONNECT discards the will. That covers v3 DISCONNECT and v5
  DISCONNECT with reason `0x00` or any other code; reason codes in a client's DISCONNECT are
  not validated, so even invalid ones are accepted.
- A will with a zero-length payload is published as an empty message.
- Will QoS and Retain are honoured. The will is subject to the ACL write check.
- Its properties are forwarded as described in §7.2: User Property, Response Topic, Correlation
  Data, Payload Format Indicator and Content Type in original order, with Message Expiry
  Interval (remaining) last. Will Delay Interval is never forwarded.
- **Will Delay Interval D > 0.** The will is published D seconds after the disconnect (with
  one-second granularity), **even if the session itself ends earlier**: a session expiry of 0 or
  a clean start do not shorten the delay. There are two exceptions:
  - If the session has a non-zero expiry that is shorter than D, the will is published when the
    session expires.
  - If a client with the same id connects before the will is published, with any Clean Start
    value, the pending will is discarded.

---

## 15. Miscellaneous

- PINGREQ (`C0 00`) is answered with `D0 00`.
- `$SYS` topics are optional. If you publish them, they must never reach subscribers of
  `#`- or `+`-leading filters (normal `$` rules), and they must not be persisted as retained
  messages.
- Topic `$CONTROL/...` is reserved: will topics starting with it are rejected (§4.1).
- The server never sends AUTH, Reason String or User Property, and never sends Topic Alias.
