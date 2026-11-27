"""Small local web app for controlling Smitch bulbs/plugs over the LAN.

Run:
    uvicorn server:app --host 0.0.0.0 --port 8080

Then open http://<this-machine-ip>:8080
"""

from __future__ import annotations

from pathlib import Path
from typing import List, Optional

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

import smitch_protocol as proto

BASE = Path(__file__).resolve().parent
app = FastAPI(title="Smitch Local Control")


class Target(BaseModel):
    host: str = Field(..., description="Bulb IP on the LAN, or 192.168.4.1 in AP mode")
    port: int = 80
    model: str = "RGB"  # RGB | RGBCCT | CCT | SC | SPA | SPE


class PowerReq(BaseModel):
    target: Target
    on: bool


class BrightnessReq(BaseModel):
    target: Target
    value: int = Field(..., ge=0, le=100)


class ColorReq(BaseModel):
    target: Target
    r: int = Field(..., ge=0, le=255)
    g: int = Field(..., ge=0, le=255)
    b: int = Field(..., ge=0, le=255)


class TempReq(BaseModel):
    target: Target
    kelvin: int = Field(..., ge=2000, le=8000)


class EffectReq(BaseModel):
    target: Target
    effect: str
    on: bool


class RawReq(BaseModel):
    target: Target
    command: str
    read: bool = False


class ProvisionReq(BaseModel):
    ssid: str
    password: str
    host: str = proto.AP_GATEWAY
    port: int = 80


def _run(commands: List[str], target: Target, read: bool = False) -> dict:
    try:
        results = proto.send_many(target.host, commands, port=target.port, read=read)
        return {"ok": True, "commands": commands, "results": results}
    except OSError as exc:
        raise HTTPException(status_code=502, detail=f"device unreachable: {exc}") from exc


@app.get("/", response_class=HTMLResponse)
def index() -> str:
    return (BASE / "index.html").read_text(encoding="utf-8")


@app.get("/api/discover")
def discover() -> dict:
    try:
        devices = proto.discover(timeout=4.0)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return {"devices": devices}


@app.get("/api/scan")
def scan(subnet: Optional[str] = None, port: int = 80) -> dict:
    try:
        hosts = proto.scan(subnet=subnet, port=port)
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"hosts": hosts}


@app.post("/api/power")
def power(req: PowerReq) -> dict:
    return _run([proto.power_command(req.on, req.target.model)], req.target)


@app.post("/api/brightness")
def brightness(req: BrightnessReq) -> dict:
    return _run([proto.brightness_command(req.value, req.target.model)], req.target)


@app.post("/api/color")
def color(req: ColorReq) -> dict:
    return _run([proto.color_command(req.r, req.g, req.b)], req.target)


@app.post("/api/temperature")
def temperature(req: TempReq) -> dict:
    return _run([proto.temperature_command(req.kelvin, req.target.model)], req.target)


@app.post("/api/effect")
def effect(req: EffectReq) -> dict:
    try:
        cmds = proto.effect_command(req.effect, req.on, req.target.model)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _run(cmds, req.target)


@app.post("/api/query")
def query(req: Target) -> dict:
    return _run([proto.query_command()], req, read=True)


@app.post("/api/raw")
def raw(req: RawReq) -> dict:
    return _run([req.command], req.target, read=req.read)


@app.post("/api/factory-reset")
def factory_reset(req: Target) -> dict:
    return _run([proto.factory_reset_command()], req)


@app.post("/api/provision")
def provision(req: ProvisionReq) -> dict:
    try:
        results = proto.provision(req.ssid, req.password, host=req.host, port=req.port)
    except OSError as exc:
        raise HTTPException(status_code=502, detail=f"bulb AP unreachable: {exc}") from exc
    return {"ok": True, "results": results}
