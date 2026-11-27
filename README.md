# OhMySmitch

Local web app for controlling legacy **My Smitch** bulbs and plugs over your LAN after the original Smitch cloud services went offline.

This project talks directly to the device on TCP port `80` using protocol behavior recovered from the Android app. It includes a small web UI, a zero-dependency Python server, and an optional FastAPI server.

> **Status:** Reverse-engineered and best-effort. Behavior can vary by device model and firmware.

## Screenshots

<p align="center">
  <img src="app_image_1.PNG" alt="Smitch Local app screenshot 1" width="45%" />
  <img src="app_image_2.PNG" alt="Smitch Local app screenshot 2" width="45%" />
</p>

## Features

- Local-only control: no cloud account, no MQTT broker required
- Web UI for power, brightness, color, color temperature, and effects
- Device discovery via mDNS (`_http._tcp`) and local subnet scanning
- Manual device targeting by IP/port
- AP-mode provisioning flow for bulbs broadcasting `Smitch_v1`
- Raw command sender for protocol debugging
- Two server options:
  - `stdlib_server.py` - zero dependencies, Python 3.7+
  - `server.py` - FastAPI/uvicorn, Python 3.10+ recommended

## Quick Start

### Option A: Zero-dependency server (recommended)

Works with the standard Python library. No `pip install` required.

```bash
git clone <your-repo-url>
cd smitch-bulb-web
python stdlib_server.py
```

Open:

```text
http://localhost:8080
```

Optional custom port:

```bash
python stdlib_server.py 9000
```

### Option B: FastAPI server

Use this if you prefer FastAPI/uvicorn.

```bash
git clone <your-repo-url>
cd smitch-bulb-web
python -m venv .venv
# Windows
.venv\Scripts\activate
# macOS/Linux
# source .venv/bin/activate

pip install -r requirements.txt
uvicorn server:app --host 0.0.0.0 --port 8080
```

Open `http://localhost:8080` (or `http://<your-computer-ip>:8080` from another device on the same network).

## Setup Guide

### 1. Requirements

- A Smitch bulb/plug reachable on your local network
- Your computer and device on the same trusted LAN
- Python 3.7+ for `stdlib_server.py`
- Python 3.10+ recommended for `server.py` + FastAPI

### 2. Start the server

Pick Option A or B above and open the web UI.

### 3. Find your device

Use one of these methods in the UI:

1. **Discover** - uses mDNS/Zeroconf. `stdlib_server.py` can use it if `zeroconf` is installed; otherwise it may report discovery unavailable.
2. **Scan network** - sweeps the local private `/24` for hosts with TCP port 80 open and probes them with the Smitch state query.
3. **Manual entry** - enter the device IP and port (`80`) directly. Check your router's DHCP/client list if needed.

### 4. Select the correct model

Model selection matters because brightness and color-temperature opcodes differ by device type:

| UI Model | Typical device | Brightness | Temperature |
|---|---|---:|---:|
| `RGB Bulb` | RGB bulb | `0001xx07` | `0001xx10` |
| `RGB CCT Bulb` | RGB+CCT bulb | `0001xx07` | `0001xx10` |
| `White Bulb` | CCT/white bulb | `0001xx02` | `0001xx01` |
| `White Bulb SC` | SC white bulb | `0001xx02` | `0001xx01` |
| `Smart Plug` / `SPA` | Smart plug | N/A | N/A |

If **Query state** returns a model, the UI auto-selects it.

### 5. Control the device

Use the UI controls for:

- Power on/off
- Brightness
- RGB color
- Color temperature
- Effects: Beat, Random, Strobe, Candle
- Raw command frames (Advanced section)

## AP Mode vs LAN Mode

| Mode | Address | When to use |
|---|---|---|
| AP / provisioning | `192.168.4.1:80` | Device is broadcasting `Smitch_v1` after reset or before provisioning |
| LAN | Router-assigned device IP, port `80` | Normal control after device is on your home Wi-Fi |

A factory-reset bulb is **not** discoverable by LAN scan until you join its `Smitch_v1` Wi-Fi and provision it.

## Provisioning a Reset Bulb

1. Power/reset the bulb so it broadcasts `Smitch_v1`.
2. Connect your computer/phone to the `Smitch_v1` Wi-Fi network.
3. Open the app and use the **Provision** panel.
4. Enter your home 2.4 GHz Wi-Fi SSID/password.
5. Send provisioning. The bulb should reboot and join your home network.
6. Reconnect your computer to your home Wi-Fi.
7. Use **Scan network** or **Discover** to find the bulb's new LAN IP.

## Project Structure

```text
.
├── index.html              # Web UI (vanilla JS, no build step)
├── server.py               # FastAPI server (same API as stdlib server)
├── stdlib_server.py        # Zero-dependency HTTP server
├── smitch_protocol.py      # Protocol frames, TCP transport, discovery, scan, provision
├── mock_bulb.py            # Local mock TCP bulb for development/testing
├── requirements.txt        # Optional FastAPI dependencies
├── research/               # Local protocol research artifacts (APKs ignored by git)
└── README.md
```

## API

All control endpoints except discovery/scan/provision expect a target object:

```json
{
  "host": "192.168.1.42",
  "port": 80,
  "model": "RGB"
}
```

### Endpoints

| Method | Path | Body | Description |
|---|---|---|---|
| `GET` | `/api/discover` | - | mDNS discovery for `_http._tcp` devices |
| `GET` | `/api/scan?subnet=192.168.1.0/24&port=80` | - | Scan subnet for open TCP port and probe Smitch state |
| `POST` | `/api/power` | `{ "target": ..., "on": true }` | Power on/off |
| `POST` | `/api/brightness` | `{ "target": ..., "value": 80 }` | Set brightness (`5-100`) |
| `POST` | `/api/color` | `{ "target": ..., "r": 255, "g": 0, "b": 0 }` | Set RGB color |
| `POST` | `/api/temperature` | `{ "target": ..., "kelvin": 4000 }` | Set color temperature |
| `POST` | `/api/effect` | `{ "target": ..., "effect": "strobe", "on": true }` | Toggle effect |
| `POST` | `/api/query` | target object | Query device state |
| `POST` | `/api/raw` | `{ "target": ..., "command": "0001xx09xxx1", "read": true }` | Send raw frame |
| `POST` | `/api/factory-reset` | target object | Send factory reset frame |
| `POST` | `/api/provision` | `{ "ssid": "...", "password": "...", "host": "192.168.4.1" }` | Provision device in AP mode |

## Protocol Notes

Recovered from `com.mysmitch.android` v2.9.7. Transport is plain TCP on port `80`, ASCII frames terminated by `\r`. The app typically opens a new connection per frame.

### Control frames

```text
0001xx01 RRR GGG BBB   Set color (RGB/RGBCCT), 3-digit zero-padded channels
0001xx01 <kelvin>      Set color temperature (White/CCT bulbs)
0001xx02 <bbb>         Brightness 0-100, 3-digit (White/CCT bulbs)
0001xx07 <bbb>         Brightness 0-100, 3-digit (RGB/RGBCCT bulbs)
0001xx10 <kelvin>      Set color temperature (RGB/RGBCCT bulbs)
0001xx09xxx<1|0>       Power on/off (bulbs)
0001xx041|0            Strobe effect on/off
0001xx051|0            Random/beat effect on/off
0001xx061|0            Candle effect on/off
0001xx03               Query state
00010501000<1|0>       Smart plug power
```

### Provisioning frames (AP mode, `192.168.4.1:80`)

Sent in order, each on its own connection:

```text
0000xx01<SSID>
0000xx02<PASSWORD>
0000xx05SMTH
0000xx0S11
0000xx03
```

### Maintenance frames

```text
0000xx07   Factory reset
0000xx08   Firmware / OTA handshake
```

## Local Testing

Run the mock bulb:

```bash
python mock_bulb.py 9090
```

Then point the UI at `127.0.0.1:9090` and use **Query state** / controls to inspect frames.

## Troubleshooting

- **Device not found by Discover/Scan**: A reset bulb is likely in AP mode (`Smitch_v1`, `192.168.4.1`). Join that Wi-Fi and provision it first.
- **Power works but brightness/temperature does not**: The selected model is probably wrong. Use **Query state** or manually select the correct model.
- **Query state returns nothing**: Some firmware may not reply to TCP state queries. Control frames may still work; set model manually.
- **Discovery unavailable**: `zeroconf` may not be installed. Use Scan network or enter the IP manually. For FastAPI option, install dependencies from `requirements.txt`.
- **Device unreachable**: Confirm IP/port, same LAN/subnet, and no firewall blocking local TCP connections.

## Security Notes

- The device command port has no authentication. Anyone on the same LAN can send commands.
- Keep bulbs/plugs on a trusted network.
- Do not expose this server directly to the public internet.

## Research Artifacts

The original APK used for protocol recovery is kept locally in `research/` and ignored by git (`research/*.apk`). The recovery was based on jadx/apktool analysis of `com.mysmitch.android` v2.9.7.

## Disclaimer

This is an unofficial, community reverse-engineering project and is not affiliated with Smitch. Use at your own risk, especially for provisioning/reset/firmware-related frames.
