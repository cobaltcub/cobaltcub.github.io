# Ditching the app: reversing the realme Buds T200 control protocol

> Project: [realme-buds-t200](https://github.com/cobaltcub/realme-buds-t200) (Python, MIT). This is the long version of the repo README — with the parts that aren't in the repo: the web page and the Android app.

## TL;DR (for non-technical readers)

The realme Buds T200 earbuds can only be configured through the Realme Link app, and that app wants an account, a login, and a cloud round trip for every tap, even though the earbuds are physically connected to my phone over Bluetooth. I didn't think hardware I own should need somebody else's server to switch off noise cancelling. So I worked out the earbuds' private command language myself and built my own software on top of it.

In plain terms:

- Recorded the traffic between the official app and the earbuds, using a standard Android developer feature, and wrote my own parser to decode it.
- Figured out the earbuds' hidden commands and documented them publicly: battery level, noise-cancellation modes, firmware info, the works.
- Built three tools that use those commands - a command-line tool, an Android app, and a small web page. None of them need an account, a login, or the internet.

If you're reading this as a recruiter: the transferable parts are protocol reverse engineering, parsing binary data, Bluetooth internals (HCI, RFCOMM, GATT), patient one-change-at-a-time debugging, and documenting research well enough that other people can actually build on it.

## The hardware (specs recap)

| Spec | realme Buds T200 |
|---|---|
| Driver | 12.4 mm dynamic bass |
| Noise control | 32 dB ANC + transparency mode |
| Bluetooth | 5.4, multipoint (two devices at once) |
| Battery | up to 50 h with the case |
| Latency | 45 ms |
| Rating | IP55 |
| Mics | quad |

The marketing sheet isn't what mattered, though. Two other things did. My pair runs firmware `1.1.0.47`, so that's the only version anything below is verified against. And the Realme Link APK ships the Airoha SDK (`com.airoha.android.lib`), which told me the buds are an Airoha design. This was one of the most imporatnt clues.

## Why bother

The T200 are good, cheap earbuds with one design decision I couldn't live with. Every control lives in Realme Link. Realme Link wants an account, so switching off noise cancelling on earbuds sitting thirty centimetres from me involves credentials on somebody else's server.

Goal, kept small on purpose: local, account-free control of my own earbuds.

## BLE

I assumed BLE GATT going in, turns out I was wrong. The entire control channel is Classic Bluetooth SPP: RFCOMM channel 1, UUID `00001101-0000-1000-8000-00805f9b34fb`, riding along on the normal audio pairing, so the buds don't require any separate auth, handshake, or login. Open the SPP port and the buds just start answering.

That's the best possible news, because it means the buds behave like a serial port. Windows shows the paired buds as a COM port; on Linux it's `/dev/rfcomm0` after `rfcomm connect`. Bytes in, bytes out. As reverse-engineering targets go, you don't get friendlier than this.

## Step 1 - capture, then diff

Android's **Bluetooth HCI snoop log** developer option records every HCI packet to `btsnoop_hci.log`. Turn it on, use Realme Link normally, pull the log (`adb shell bugreportz -p`, then dig through the zip for `FS/data/misc/bluetooth/logs/btsnoop_hci.log`).

The container format is easy : magic `btsnoop\x00`, H4 datalink `1002` — but the bytes I actually wanted were three layers down: HCI ACL → L2CAP → RFCOMM → UIH payloads. So I wrote `btsnoop_extract.py`: it walks the records, rebuilds that stream, and decodes every complete `aa` frame it finds, filterable by the buds' MAC.

Then I tried this : capture on, change **one** setting in Realme Link, capture off, diff. One setting, every time. I only replayed read-only frames against my own buds, and after each write I read the state back to make sure it took.

## Step 2 - the frame format

Everything, in both directions, fits one shape:

```text
AA | LEN | FLAG | 00 | CAT | SUB | SEQ | DLEN (u16le) | DATA
```

- The command number is `CAT | (SUB << 8)`. Battery query `0x0106` goes on the wire as `06 01`. Replies set bit 7 of `SUB`, so the answer comes back as `06 81` (`0x8106`).
- `FLAG` is `0x00` for commands/replies, `0x08` for things the buds send without being asked (battery pushes on `0x0204`).
- `SEQ` is whatever the host picks, echoed back. Free correlation ID.
- No checksum. At all. Corrupted data just looks like some other valid frame.

The length field is where I lost the most time. It's a **LEB128 varint**, not a byte. `LEN` equals `7 + len(DATA)` and counts everything after itself. Small frames never set the high bit, so the one-byte assumption works fine… until the settings table (`0x0401`) replied with a 165-byte payload. `LEN = 172`, which is `AC 01` on the wire, and the whole frame is 175 bytes. My first parser assumed one length byte and desynced on exactly the replies that carried the most information.

Battery query, real bytes from my unit:

```text
aa 07 00 00 06 01 11 00 00        # 0x0106, seq 0x11, no payload
```

The reply payload `00 03 02 3c 01 32 03 00` is three slot/percent pairs: `02:3c` → right 60%, `01:32` → left 50%, `03:00` → case 0%. ANC status works the same way — last byte of the reply is the mode, `0x08` = ANC on. Firmware is the friendliest of the lot: the payload is plain ASCII, `1, 2, 1.1.0.47, 2, 2, 1.1.0.47`.

And one write command to close the loop. ANC set (`0x0404`) takes three bytes, `01 01 <mode>` — `0x01` normal, `0x02` transparent, `0x08` ANC — and the buds ack with `0x8404` (`04 84` on the wire) plus a `00` status byte. Every controller I built sends the same 12 bytes: `aa 0a 00 00 04 04 01 03 00 01 01 <mode>`. I wrote that frame twice, once in Python and once in Kotlin, and they matched byte for byte. Small thing, but it means the spec table isn't lying.

## Step 3 - from frames to a tool

After that the Python basically wrote itself. The repo:

```text
t200/protocol.py       frame codec + verified command payloads
t200/spp.py            Classic Bluetooth SPP transport (pyserial)
t200/cli.py            python -m t200 ...
btsnoop_extract.py     HCI snoop log decoder
```

Commands verified on the T200:

| Command | Meaning |
|---|---|
| `0x0104` | device info |
| `0x0105` | firmware versions |
| `0x0106` / push `0x0204` | battery — query / unsolicited push |
| `0x0108` | touch gesture map |
| `0x010C` | ANC status |
| `0x0401` | settings table (partially decoded) |
| `0x0404` | ANC set: `off` / `transparent` / `on` |
| `0x050E` | heartbeat |

Real transcript from my buds:

```text
$ python -m t200 status
[*] ANC status
[>] aa0900000c011002000101
RESP ANC status    seq=0x10 len=4  00010108
mode=0x08 (ANC)
[*] Battery
[>] aa0700000601110000
RESP battery       seq=0x11 len=8  0003023c01320300
right 60%  left 50%  case 0%
[*] Firmware
RESP firmware      seq=0x12 len=27  0002312c322c312e312e302e34372c322c322c312e312e302e3437
1, 2, 1.1.0.47, 2, 2, 1.1.0.47
```

One correction from live use: the buds do multipoint, and control frames go through fine even with the phone and the laptop both connected. Audio routing between the two is the buds' own business and doesn't affect whether a control frame is accepted.

The codec and the CLI are what's in the repo. Two more things grew out of this work and aren't: a web page and an Android app.

## The web page

A browser can't open an RFCOMM socket since Web Serial is USB-only, Web Bluetooth speaks GATT. So the browser doesn't do the talking. `realme_t200_web.py` is ~220 lines of Python, stdlib except for pyserial, and it owns the buds' COM port; the page it serves is just buttons. Three big ones on a dark background that POST to `/api/mode`, a status line that shows the raw ACK hex (when something fails I want to see *what* failed, not just "error"), and a `/api/status` poll every 5 seconds to keep the active mode highlighted.

The protocol work is all server-side. It finds the buds' COM port by looking for their MAC plus `1101` (the SPP short UUID) in the port's hardware ID, falling back to `COM4`. A button press opens the port, writes the 12-byte frame, and waits up to 2.5 s for an ACK that gets validated byte by byte: starts with `AA`, at least 10 bytes, carries `04 84` (the `0x8404` reply), status byte `00`. If the reply looks weird, the UI says the mode may still have changed and to "listen for the thump" — the buds audibly clunk when ANC switches, and honestly that's as good as an ACK.

The server binds `0.0.0.0` and prints its LAN IPs at startup, so on the same WiFi my phone's browser controls the buds through the laptop. Away from the laptop the phone goes direct with the APK. Multipoint keeps both devices paired and streaming fine; it's just the SPP control port that acts like it wants one owner at a time, so every tool I built nags you to hand the buds over first.

The page picked up a second job along the way: `/api/app-version` and `/apk/latest` make it a tiny update server for the app. Version info comes straight out of `build.gradle`, the APK gets streamed with a proper `Content-Disposition`, and the app checks in and updates itself. The web page is its app store, basically.

## The APK

The Android app (`com.example.t200anc` — Kotlin, plain XML views, minSdk 26) is stateless on purpose. Press a button and one background thread does the whole transaction: find the buds in the bonded list by name (`T200` first, then `realme`, then anything with `Buds`), cancel discovery so connecting is fast, open a `BluetoothSocket` with `createRfcommSocketToServiceRecord(SPP_UUID)`, write the 12-byte frame, read the ACK, close. The status line shows the ACK hex, so a failed tap is debuggable on the spot.

One lesson worth writing down: `BluetoothSocket` has no read timeout, and a blocking read hangs forever on silent buds. The buds do go quiet sometimes. So the app polls `inputStream.available()` against a 2.5-second deadline — the same trick as the web server's pyserial loop, because neither platform gives you anything better by default.

The app has no cloud and no third-party endpoints. Its only network traffic goes to my laptop, the updater from the last section. It calls `/api/app-version`, compares `versionCode` with what's installed, downloads `/apk/latest`, and hands the file to the system installer through a `FileProvider`, "install unknown apps" prompt and all.

## Dead ends (the part I wish someone else had published)

- **RACE over SPP: silent.** The Realme Link APK has `com.airoha.android.lib` in it — RACE, FOTA, MMI, flash-read, the whole kit — which made a firmware dump look like an afternoon of work. It was not an afternoon of work. RACE got no answer on any channel. A scan of the RFCOMM channels found only 1, 5 and 6 open, and channel 5 is broadcast-only: it spits `03 00` hello triples on connect and ignores everything you write to it.
- **Pre-bond BLE GATT is a tease.** Before bonding, the buds expose Google Fast Pair (`FE2C`) and a vendor service (`000008a4`) with a static identity blob. No Airoha MMI service (`5052494D-…`, `"PRIM"` in ASCII). The RACE-over-BLE path needs the bond first — which is exactly where this story picks back up.
- **OTA is auth-walled, by design.** The app calls `POST /api/v3/ota/checkUpdate` on `iot-{cn,in,eu,us}-ota.realme.com`, and the endpoint wants a HeyTap SSO session (`X-Authorization`, `otoken`). Anonymous requests get rejected. I didn't try to get around that.
- **BLE identity trivia.** Fast Pair advertises a rotating private address ending in `-GFP`. The main LE identity is one byte off the Classic MAC. And it only advertises while Classic is disconnected. Fun for fingerprinting; not much else.

## RACE, take two: bond first

Bonding is what the repo notes didn't have yet. Bond the buds' LE side once in the phone's Bluetooth settings and the Airoha MMI service shows up. The UUIDs are practically a confession: `5052494D-2DAB-0341-6972-6F6861424C45` spells `PRIM` + `irohaBLE` in ASCII, with a write characteristic `43484152-…3241-…` (`CHAR`) and a notify one at `…3141…`. My unit's LE address ends in `BC:7D` where the Classic side ends in `BC:28` — the one-byte difference the research notes mentioned, except now it's actually useful, because it's how you find the right device to bond.

The app grew a second screen for this: `RaceGattActivity`, a firmware recon console. Connect with `TRANSPORT_LE`, discover services, request MTU 517, subscribe to notifications through the CCCD, then speak RACE: `05 <type> <len16LE> <id16LE> <payload>`. Commands go out as type `0x5A`; answers come back as `5B`/`5D`, and they can arrive split across several notifications, so the parser reassembles by the length in the header. Four buttons for the interesting ids:

- `GetBuildInfo` (`0x1E08`) — the answer carries ASCII software version, build time and hardware revision at fixed offsets, and the parser digs them out
- `GetFwInfo` (`0x1C09`)
- `GetDumpAddress` (`0x1E02`)
- `FlashRead` (`0x0403`) — 1–16 pages from a flash address, default `0x08000000`

There's a raw box for sending whatever RACE id I feel like poking, and every TX/RX gets hex-dumped with timestamps into an on-screen log that can save itself to a file.

RACE over SPP: silent. RACE over post-bond GATT: answers. Same chip, same firmware, wrong doorbell the first time.

## Limitations and future work

Everything above is one model, one firmware (`1.1.0.47`). Other realme/OPPO buds probably share the `aa` protocol — the frame shape looks generic — but every command is unverified until you've tried it on your own pair. The settings table (`0x0401`) is only partly decoded. Beyond ANC (`0x0404`) I haven't verified any writes; gesture remapping and EQ are the obvious next ones.

The RACE console opened the firmware door without walking through it. `FlashRead` can pull pages, but a real dump means walking the flash map chunk by chunk, and the MMI id space is much bigger than the four ids I use — `0x1E08`, `0x1C09`, `0x1E02`, `0x0403` are four out of dozens. Two things I'd like to answer someday: does the `aa` control protocol also work over the post-bond MMI channel? (If yes, Web Bluetooth could do all of this, no laptop needed.) And can the auth-walled OTA metadata be reached through the buds' own FOTA path instead of realme's servers? Then the usual wish list: a reconnecting daemon that feeds battery levels into Home Assistant, a per-model compatibility table, and turning `docs/PROTOCOL.md` into the reference I wish I'd had.

## Try it

Requirements: Python 3.10+, `pyserial`, buds paired and connected for audio; Windows COM port or `/dev/rfcomm0`.

```bash
python -m venv .venv && .venv\Scripts\activate
pip install -r requirements.txt
python -m t200 ports
python -m t200 status --mac AA:BB:CC:DD:EE:FF
python -m t200 anc on --mac AA:BB:CC:DD:EE:FF
python realme_t200_web.py        # browser UI on :8765 (not in the repo — yet)
```

Repo: [github.com/cobaltcub/realme-buds-t200](https://github.com/cobaltcub/realme-buds-t200) (MIT). Full protocol spec in [`docs/PROTOCOL.md`](https://github.com/cobaltcub/realme-buds-t200/blob/main/docs/PROTOCOL.md), research notes and dead ends in [`docs/NOTES.md`](https://github.com/cobaltcub/realme-buds-t200/blob/main/docs/NOTES.md).
