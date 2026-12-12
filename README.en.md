# NOVO K25 Curtain — Home Assistant local integration

> [简体中文](README.md) | English

Local control for the **NOVO / 乐屋 K25** tubular curtain motor (Xiaomi BLE Mesh,
`novo.curtain.k25`, Mi Home name “高端AI智能卷帘”) from Home Assistant — **no Xiaomi
cloud, no extra Xiaomi Mesh gateway**. It talks to the device directly over BLE through an
existing ESPHome / Kiosk Satellite Bluetooth proxy.

> This is a community reverse-engineering project. It is not affiliated with, endorsed by,
> or supported by NOVO or Xiaomi. Use at your own risk.

## Features

- `cover` entity with **Open / Close / Stop**
- **Set position** (0–100; 0 = fully closed, 100 = fully open)
- **Read** current position, running state
- Fully local; polled over a short BLE connection each cycle

## Requirements

- Home Assistant 2024.1 or newer.
- An ESPHome / Kiosk Satellite Bluetooth proxy reachable from HA, with **active GATT
  connections** enabled (Kiosk Satellite ≥ 2026.8.53, or any ESP32 proxy).
- The 32-byte **login key** for your curtain (see [docs/GET_LOGIN_KEY.md](docs/GET_LOGIN_KEY.md)).
- `aioesphomeapi` (already provided by HA's ESPHome integration; declared in `manifest.json`).

## Installation

### Manual
1. Copy `custom_components/novo_curtain/` into your HA `config/custom_components/` folder.
2. Restart Home Assistant.
3. **Settings → Devices & Services → Add Integration → “NOVO K25 Curtain”**.

### HACS (custom repository)
1. HACS → Integrations → ⋮ → Custom repositories → add this repo URL, category *Integration*.
2. Install “NOVO K25 Curtain”, then restart and add the integration as above.

## Configuration

| Field | Description | Example |
|---|---|---|
| host | Bluetooth proxy IP | `<YOUR_PROXY_IP>` |
| port | ESPHome API port | `6053` |
| psk | ESPHome API encryption key (empty if none) | |
| mac | Curtain BLE MAC | `<DEVICE_MAC>` |
| login_key | 32-byte login key, 64 hex chars | `<LOGIN_KEY_HEX>` |
| address_type | 0 = public address | `0` |
| scan_interval | Polling interval (seconds) | `30` |

The form validates by performing a real login before the entry is created.

## How it works

Short connection each cycle: BLE connect → discover the Xiaomi FE95 service handles
(`0x0010` auth channel, `0x0016` transport) → ECDH (secp256r1) + HKDF login → carry
**MIoT-BLE Spec v2** frames (`set_properties` / `get_properties`) encrypted with AES-128-CCM
on `0x001a` / `0x001b`. Full protocol notes: [docs/PROTOCOL.md](docs/PROTOCOL.md).

## Limitations

- Older Android Bluetooth proxies (Android ≤ 11, e.g. a repurposed tablet) support at most
  **2 concurrent BLE links**. Don't keep the Mi Home app or a phone connected at the same time.
- Two connections in quick succession can trip a short device/proxy cooldown. The integration
  retries with backoff; raising `scan_interval` helps.
- State is polled. Real-time push via `properties_changed` on `0x001b` could be added later.

## Disclaimer

Reverse-engineered for interoperability with hardware you own. No warranty. Do not use this to
access devices you are not authorised to control.

## License

MIT — see [LICENSE](LICENSE).
