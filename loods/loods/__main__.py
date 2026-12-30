"""Start Loods: inside Home Assistant (app), as a container, or as a demo."""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import logging
import os
import signal
from pathlib import Path

import aiohttp
from aiohttp import web

from . import __version__, mqtt
from .engine import Engine
from .ha import HomeAssistant
from .store import Store
from .web import build

log = logging.getLogger("loods")


async def _broker(http: aiohttp.ClientSession, supervisor: str | None) -> dict | None:
    env = os.environ
    if env.get("MQTT_HOST"):
        return {"host": env["MQTT_HOST"], "port": int(env.get("MQTT_PORT", 1883)), "user": env.get("MQTT_USER"), "password": env.get("MQTT_PASSWORD")}
    if not supervisor:
        return None
    try:
        async with http.get("http://supervisor/services/mqtt", headers={"Authorization": f"Bearer {supervisor}"}) as r:
            d = (await r.json()).get("data") or {}
        return {"host": d["host"], "port": int(d["port"]), "user": d.get("username"), "password": d.get("password")} if d.get("host") else None
    except (aiohttp.ClientError, KeyError, ValueError):
        return None


async def main() -> None:
    ap = argparse.ArgumentParser(prog="loods", description="Solar-first charging pilot for the Zaptec Go 2")
    ap.add_argument("--data", default=os.environ.get("LOODS_DATA", "/data"))
    ap.add_argument("--port", type=int, default=int(os.environ.get("LOODS_PORT", 8099)))
    ap.add_argument("--demo", action="store_true", help="simulated house, sun, car and charger; touches nothing real")
    ap.add_argument("--version", action="version", version=__version__)
    args = ap.parse_args()
    level = os.environ.get("LOG_LEVEL", "info")
    with contextlib.suppress(OSError, ValueError):  # options from the Home Assistant app page
        level = json.loads((Path(args.data) / "options.json").read_text()).get("log_level", level)
    logging.basicConfig(level=level.upper(), format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")

    supervisor = os.environ.get("SUPERVISOR_TOKEN")
    url = "http://supervisor/core" if supervisor else os.environ.get("HA_URL")
    token = supervisor or os.environ.get("HA_TOKEN")
    async with aiohttp.ClientSession() as http:
        ha = HomeAssistant(url, token, http) if url and token and not args.demo else None
        engine = Engine(Store(args.data), http, ha, os.environ.get("TZ") or "Europe/Amsterdam")
        tasks = []
        if args.demo:
            from .demo import attach

            attach(engine)
        if ha:
            tasks.append(asyncio.create_task(ha.run()))
        loop_task = asyncio.create_task(engine.run())
        if not args.demo and (b := await _broker(http, supervisor)):
            tasks.append(asyncio.create_task(mqtt.run(engine, **b)))
        app = build(engine, os.environ.get("LOODS_PASSWORD", ""), "172.30.32.2" if supervisor else "")
        runner = web.AppRunner(app, access_log=None, shutdown_timeout=2)
        await runner.setup()
        await web.TCPSite(runner, "0.0.0.0", args.port).start()
        log.info("Loods %s on port %s", __version__, args.port)
        stop = asyncio.Event()
        for sig in (signal.SIGTERM, signal.SIGINT):
            asyncio.get_running_loop().add_signal_handler(sig, stop.set)
        await stop.wait()
        loop_task.cancel()  # no new decisions while handing the charger back
        with contextlib.suppress(asyncio.TimeoutError):
            await asyncio.wait_for(engine.shutdown(), 8)
        for t in tasks:
            t.cancel()
        await runner.cleanup()


if __name__ == "__main__":
    asyncio.run(main())
