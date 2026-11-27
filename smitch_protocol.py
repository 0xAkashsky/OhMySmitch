"""
Smitch smart bulb / plug local protocol library.

Recovered from the My Smitch Android app (com.mysmitch.android 2.9.7) by
decompiling the APK. The bulb exposes a plain TCP command server on port 80
(the AP-mode gateway is 192.168.4.1; on a normal LAN it is discovered through
mDNS `_http._tcp` and talks on the same port).

Every command is an ASCII frame terminated by a carriage return ("\r"):

    0001xx<opcode><payload>\r

Control opcodes (bulbs):
    01  set colour      0001xx01RRRGGGBBB   (3-digit zero padded per channel)
        or set CCT temp 0001xx01<kelvin>    (CCT / White bulbs)
    02  brightness     0001xx02<bbb>        (CCT / White bulbs, 3-digit)
    07  brightness     0001xx07<bbb>        (RGB / RGBCCT bulbs, 3-digit)
    10  set CCT temp   0001xx10<kelvin>     (RGB / RGBCCT bulbs)
    09  power          0001xx09xxx1|0       (bulbs)
    04  strobe         0001xx041|0
    05  random/beat    0001xx051|0
    06  candle         0001xx061|0
    03  query state    0001xx03

Smart plug (SPA) power uses the alternate frame:
    00010501000<1|0>

Provisioning frames (sent while joined to the bulb's `Smitch_v1` AP at
192.168.4.1:80, each on its own connection, CR terminated):
    0000xx01<SSID>
    0000xx05SMTH
    0000xx02<PASSWORD>
    0000xx0S11
    0000xx03

Maintenance frames:
    0000xx07   factory reset
    0000xx08   firmware/OTA handshake
"""

from __future__ import annotations

import concurrent.futures
import ipaddress
import json
import socket
import subprocess
import time
from typing import Dict, List, Optional

CR = "\r"

# ---------------------------------------------------------------------------
# Command builders
# ---------------------------------------------------------------------------

# The device's own model strings (from MqttData.model) are "White Bulb" and
# "White Bulb SC". "CCT"/"SC" are kept as aliases for the web UI.
WHITE_MODELS = {"CCT", "SC", "WHITE BULB", "WHITE BULB SC"}
PLUG_MODELS = {"SPA", "SPE"}


def is_white_model(model: str) -> bool:
    """True for white-only bulbs, which use the 02/01 frames instead of 07/10."""
    return (model or "").strip().upper() in WHITE_MODELS


def is_plug_model(model: str) -> bool:
    return (model or "").strip().upper() in PLUG_MODELS


def _frame(command: str) -> bytes:
    if not command.endswith(CR):
        command += CR
    return command.encode("utf-8")


def power_command(on: bool, model: str = "RGB") -> str:
    val = 1 if on else 0
    if is_plug_model(model):
        return f"00010501000{val}"
    return f"0001xx09xxx{val}"


def brightness_command(value: int, model: str = "RGB") -> str:
    # The app clips anything below 5 up to 5.
    value = max(5, min(100, int(value)))
    prefix = "0001xx02" if is_white_model(model) else "0001xx07"
    return f"{prefix}{value:03d}"


def color_command(r: int, g: int, b: int) -> str:
    r, g, b = (max(0, min(255, int(x))) for x in (r, g, b))
    return f"0001xx01{r:03d}{g:03d}{b:03d}"


def temperature_command(kelvin: int, model: str = "RGB") -> str:
    kelvin = int(kelvin)
    prefix = "0001xx01" if is_white_model(model) else "0001xx10"
    return f"{prefix}{kelvin}"


EFFECT_OPCODES = {
    "strobe": "0001xx04",
    "random": "0001xx05",
    "beat": "0001xx05",
    "candle": "0001xx06",
}

# The app seeds a colour before enabling these effects.
EFFECT_PRESET = {
    "strobe": "0001xx01000255000",   # RGB(0,255,0)
    "candle": "0001xx01255070000",   # RGB(255,70,0)
}


def effect_command(effect: str, on: bool, model: str = "RGB") -> List[str]:
    key = effect.lower()
    if key not in EFFECT_OPCODES:
        raise ValueError(f"unknown effect {effect!r}; expected one of {sorted(EFFECT_OPCODES)}")
    cmds: List[str] = []
    if on and key in EFFECT_PRESET:
        cmds.append(EFFECT_PRESET[key])
    cmds.append(f"{EFFECT_OPCODES[key]}{1 if on else 0}")
    return cmds


def query_command() -> str:
    return "0001xx03"


def factory_reset_command() -> str:
    return "0000xx07"


def firmware_command() -> str:
    return "0000xx08"


def parse_state(text) -> Optional[dict]:
    """Extract the useful fields from a state reply (a JSON MqttData blob).

    The bulb sometimes answers `0001xx03` with a JSON body (over TCP) and
    always publishes it over MQTT. Returns None when there is no JSON.
    """
    if not text:
        return None
    text = text if isinstance(text, str) else text.decode("utf-8", "replace")
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end <= start:
        return None
    try:
        data = json.loads(text[start:end + 1])
    except (ValueError, TypeError):
        return None
    if not isinstance(data, dict):
        return None
    values = data.get("values") or []
    v = values[0] if values and isinstance(values[0], dict) else {}
    return {
        "model": data.get("model"),
        "device_type": data.get("device_type"),
        "device_sub_type": data.get("device_sub_type"),
        "power_state": v.get("powerState"),
        "brightness": v.get("brightness"),
        "temp": v.get("temp"),
        "r": v.get("r"),
        "g": v.get("g"),
        "b": v.get("b"),
    }


# ---------------------------------------------------------------------------
# Transport
# ---------------------------------------------------------------------------

def send(
    host: str,
    command: str,
    port: int = 80,
    timeout: float = 4.0,
    read: bool = False,
) -> dict:
    """Open a TCP connection, write one CR-terminated frame, optionally read a reply.

    Returns a dict with what was sent and (when read=True) whatever the device
    sent back within the timeout.
    """
    payload = _frame(command)
    result = {"host": host, "port": port, "sent": payload.decode("utf-8").rstrip(CR), "response": None}
    with socket.create_connection((host, port), timeout=timeout) as sock:
        sock.sendall(payload)
        if read:
            sock.settimeout(timeout)
            chunks = []
            try:
                while True:
                    chunk = sock.recv(4096)
                    if not chunk:
                        break
                    chunks.append(chunk)
            except (socket.timeout, TimeoutError):
                pass
            raw = b"".join(chunks)
            if raw:
                result["response"] = raw.decode("utf-8", errors="replace")
    return result


def send_many(host: str, commands: List[str], port: int = 80, delay: float = 0.4,
              timeout: float = 4.0, read: bool = False) -> List[dict]:
    """Send several frames, each on its own connection (mirrors the app)."""
    out = []
    for i, cmd in enumerate(commands):
        out.append(send(host, cmd, port=port, timeout=timeout, read=read))
        if delay and i < len(commands) - 1:
            time.sleep(delay)
    return out


# ---------------------------------------------------------------------------
# Provisioning (AP mode)
# ---------------------------------------------------------------------------

AP_GATEWAY = "192.168.4.1"


def provision(ssid: str, password: str, host: str = AP_GATEWAY, port: int = 80,
              delay: float = 0.7, timeout: float = 6.0) -> List[dict]:
    """Join the bulb's own Wi-Fi (SSID `Smitch_v1`) then hand it your home Wi-Fi.

    Mirrors PreparingBulbFragment: SSID -> password -> magic -> commit -> query.
    Each frame goes out on its own connection; the app allows 25 s for the lot.
    """
    commands = [
        f"0000xx01{ssid}",
        f"0000xx02{password}",
        "0000xx05SMTH",
        "0000xx0S11",
        "0000xx03",
    ]
    return send_many(host, commands, port=port, delay=delay, timeout=timeout)


# ---------------------------------------------------------------------------
# Discovery
# ---------------------------------------------------------------------------

def discover(timeout: float = 4.0) -> List[dict]:
    """Find devices advertising `_http._tcp` on the LAN via mDNS.

    Uses the optional `zeroconf` package. Returns a list of
    {name, host, port, addresses}. Devices whose service name contains
    'smitch' (case-insensitive) are flagged with is_smitch=True.
    """
    try:
        from zeroconf import ServiceBrowser, ServiceListener, Zeroconf
    except ImportError as exc:  # pragma: no cover - runtime guard
        raise RuntimeError(
            "zeroconf is not installed; run `pip install zeroconf` or enter the bulb IP manually"
        ) from exc

    found: Dict[str, dict] = {}

    class Listener(ServiceListener):
        def add_service(self, zc: Zeroconf, service_type: str, name: str) -> None:
            info = zc.get_service_info(service_type, name, timeout=2000)
            if not info:
                return
            addresses = info.parsed_addresses()
            found[name] = {
                "name": name,
                "host": info.server or (addresses[0] if addresses else None),
                "port": info.port,
                "addresses": addresses,
                "is_smitch": "smitch" in name.lower(),
            }

        def update_service(self, zc: Zeroconf, service_type: str, name: str) -> None:
            self.add_service(zc, service_type, name)

        def remove_service(self, zc: Zeroconf, service_type: str, name: str) -> None:
            found.pop(name, None)

    zc = Zeroconf()
    try:
        ServiceBrowser(zc, "_http._tcp.local.", Listener())
        time.sleep(timeout)
    finally:
        zc.close()

    # Smitch devices first, then everything else.
    return sorted(found.values(), key=lambda d: (not d["is_smitch"], d["name"]))


def _primary_ipv4() -> str:
    """Best-effort local IP of the interface that reaches the internet."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("8.8.8.8", 80))  # no packets are sent
        return sock.getsockname()[0]
    finally:
        sock.close()


def _arp_table() -> Dict[str, str]:
    """Map IP -> MAC from the kernel neighbour table, when available."""
    table: Dict[str, str] = {}
    try:
        out = subprocess.run(["ip", "neigh"], capture_output=True, text=True, timeout=3).stdout
    except (OSError, subprocess.SubprocessError):
        return table
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 5 and parts[3] == "lladdr":
            table[parts[0]] = parts[4]
    return table


def probe_host(ip: str, port: int = 80, timeout: float = 0.4) -> Optional[dict]:
    """Return info if `ip:port` accepts a TCP connection, else None.

    Sends the state-query frame and flags the host as a Smitch device when the
    reply looks like the bulb's JSON state.
    """
    try:
        with socket.create_connection((ip, port), timeout=timeout) as sock:
            sock.settimeout(1.2)
            sock.sendall(_frame(query_command()))
            response = b""
            try:
                response = sock.recv(1024)
            except (socket.timeout, TimeoutError):
                pass
    except OSError:
        return None

    text = response.decode("utf-8", errors="replace")
    state = parse_state(text)
    return {
        "ip": ip,
        "port": port,
        "open": True,
        "smitch": ("powerState" in text) or ('"values"' in text) or ("device_type" in text),
        "model": state.get("model") if state else None,
        "device_type": state.get("device_type") if state else None,
        "state": state,
        "response": text[:300],
    }


def probe_ap(host: str = AP_GATEWAY, port: int = 80, timeout: float = 0.8) -> Optional[dict]:
    """Probe the bulb's AP-mode gateway (192.168.4.1).

    A factory-reset / unprovisioned bulb is not on your LAN: it broadcasts the
    `Smitch_v1` Wi-Fi and lives at 192.168.4.1. This only answers once the
    computer has joined that Wi-Fi.
    """
    info = probe_host(host, port=port, timeout=timeout)
    if info:
        info["ap"] = True
    return info


def scan(subnet: Optional[str] = None, port: int = 80, timeout: float = 0.4,
         workers: int = 64) -> List[dict]:
    """Sweep a /24 for hosts with `port` open (and probe for Smitch state).

    With no subnet, uses the machine's primary private /24. Refuses to sweep a
    non-private range unless one is passed explicitly. The AP-mode gateway
    (192.168.4.1) is always probed too, so a reset bulb shows up when you have
    joined its `Smitch_v1` Wi-Fi.
    """
    if subnet is None:
        ip = _primary_ipv4()
        if not ipaddress.ip_address(ip).is_private:
            raise RuntimeError(
                f"primary interface {ip} is not on a private LAN; pass an explicit "
                "subnet such as 192.168.1.0/24"
            )
        subnet = ip.rsplit(".", 1)[0] + ".0/24"

    net = ipaddress.ip_network(subnet, strict=False)
    hosts = [str(h) for h in net.hosts()]

    results: List[dict] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(probe_host, h, port, timeout): h for h in hosts}
        ap_future = pool.submit(probe_ap, AP_GATEWAY, port, timeout)
        for fut in concurrent.futures.as_completed(futures):
            info = fut.result()
            if info:
                results.append(info)
        ap_info = ap_future.result()

    if ap_info and not any(r["ip"] == ap_info["ip"] for r in results):
        results.append(ap_info)

    arp = _arp_table()
    for info in results:
        info["mac"] = arp.get(info["ip"])

    results.sort(key=lambda r: (not r["smitch"], r["ip"]))
    return results
