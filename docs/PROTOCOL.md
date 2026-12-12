# NOVO K25 (Xiaomi BLE Mesh) — local protocol notes

Field notes from black-box reverse engineering of a NOVO / 乐屋 K25 tubular curtain motor
(`novo.curtain.k25`, Mi Home name “高端AI智能卷帘”). Documented for interoperability.

- MIoT spec: `urn:miot-spec-v2:device:curtain:0000A00C:novo-k25:1:0000C817`
- BLE: Xiaomi BLE Mesh, advertiser service `FE95`. Radio SoC reported as **Silicon Labs EFR32BG22**.
- Connection: active GATT (BLE), reachable through an ESPHome / Kiosk Satellite proxy.

All values below are protocol constants and frame layouts. **No device secrets are included.**

## 1. GATT layout (Xiaomi FE95 service `0000fe95-0000-1000-8000-00805f9b34fb`)

| Char | Properties | Role |
|---|---|---|
| `0004` | read | firmware/protocol string, e.g. `2.1.1_0180` |
| `0005` | read, notify | — |
| `0010` | write, notify | **auth / login channel** (also result codes) |
| `0016` | write, notify | **transport** (parcel framing for the login handshake) |
| `0017` | write, notify | — |
| `0018` | write, notify | — |
| `001a` | write, notify | **uplink** encrypted data (App → device) |
| `001b` | notify | **downlink** encrypted data (device → App) |
| `001c` | write, notify | device-info query |

Characteristic **handles differ per connection** — discover them each time, never hardcode.

## 2. Login handshake

```
write 0010 : a4                          # MTU/version init
notify 0016: 00 00 04 00 06 f2           # device proposes MTU payload 0xf2 (242)
write 0016 : 00 00 05 00 06 f2 ...       # echo 242 bytes of 0xf2 (both directions)
write 0010 : 50 00 00 00                 # mesh login, step 3
# ECDH (secp256r1):
parcel pkg3 : 01 00 <64-byte client public key>   # uncompressed point WITHOUT the 0x04 prefix
notify      : 00 00 02 03 <64-byte device public key>
parcel pkg5 : 01 00 <8-byte confirm>
notify 0010 : 51 00 00 00                # LOGIN OK   (52 00 00 00 = rejected)
```

Session key derivation:

```
shared   = ECDH_secp256r1(client_priv, device_pub)          # 32 bytes
ikm      = shared || static_login_key                       # static_login_key = 32 bytes
session  = HKDF-SHA256(ikm, salt=b"miot-mesh-login-salt",
                        info=b"miot-mesh-login-info", L=64)
confirm  = AES-CCM(
             key   = session[16:32],
             nonce = bytes 0x10..0x1b (12 bytes),
             plaintext = CRC32_LE(device_pub_64),            # standard CRC32, little-endian
             tag   = 4 bytes)
```

Session key split:

| slice | meaning |
|---|---|
| `session[0:16]` | decryption key (device → App) |
| `session[16:32]` | encryption key (App → device) |
| `session[32:36]` | decryption IV/nonce prefix |
| `session[36:40]` | encryption IV/nonce prefix |

> The `static_login_key` is a per-device **32-byte** key. It is **not** the cloud `LTMK`
> (also 32 bytes, but rejected by the device) and **not** the 16-byte `bindkey`.
> See [GET_LOGIN_KEY.md](GET_LOGIN_KEY.md).

## 3. Transport framing (characteristic `0016`)

```
START : 00 00 00 <pkg> <count> 00
ACK   : 00 00 01 <status>
SINGLE: 00 00 02 <pkg> <payload...>
SACK  : 00 00 03 00
```
Data frames follow START: `<index> 00 <up to 18-byte chunk>` each; no per-frame ACK on data frames.

## 4. Encrypted data frames

Uplink on `001a`, one record per frame:

```
record = ctr_lo_16LE || AES-CCM(enc_key, nonce=enc_iv(4) || 00 00 00 00 || ctr_32LE, pt) || tag4
```

Downlink on `001b`:

```
record = AES-CCM(dec_key, nonce=dec_iv(4) || 00 00 00 00 || seq_16LE, ct) || tag4
```

## 5. MIoT-BLE Spec v2 payload

```
byte 0..1 : uint16LE( (version << 12) | total_len )   # version = 2, total_len = whole frame length
byte 2..3 : tid (uint16LE, incrementing)
byte 4    : opcode
```

| opcode | meaning | body |
|---|---|---|
| `0x00` | set_properties | count, then per item: siid(1), piid(2 LE), type_len(2 LE), value |
| `0x01` | set_properties rsp | per item: siid, piid(2), code(2), type_len(2), value |
| `0x02` | get_properties | count, then per item: siid(1), piid(2 LE) |
| `0x03` | get_properties rsp | per item: siid, piid(2), code(2), type_len(2), value |
| `0x04` | properties_changed | per item: siid, piid(2), type_len(2), value |
| `0xF0` | protocol exchange | keep-alive/negotiation, send once after login |

`type_len = (value_type << 12) | byte_length`; value types: 0 bool, 1 uint8, 3 uint16,
5 uint32, 10 string, 15 raw.

## 6. Curtain properties (MIoT service 2)

| property | name | type | access | values |
|---|---|---|---|---|
| `2.p.1` | Motor Control | uint8 | write | 0 = close, 1 = open, 2 = pause |
| `2.p.2` | Target Position | uint8 | read/write/notify | 0–100 (0 = fully closed / 全遮, 100 = fully open / 全开) |
| `2.p.3` | Motor Reverse | bool | read/write/notify | |
| `2.p.4` | Status | uint8 | read/notify | 0 = closing, 1 = opening, 2 = stop |
| `2.p.5` | Device Fault | uint8 | read/notify | 0 = no fault |

Typical control sequence after login: `0xF0` exchange → `set_properties(2.p.1 = 0/1/2)` or
`set_properties(2.p.2 = n)` → `get_properties(2.p.2, 2.p.4, 2.p.5)` to read back state.
`2.p.1` is write-only, so query `2.p.2/2.p.3/2.p.4` for status.
