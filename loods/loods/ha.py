"""Small Home Assistant WebSocket client with reconnect and live states."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import Callable

import aiohttp

log = logging.getLogger("loods.ha")
BAD = {"unavailable", "unknown", "", None}


class HAError(Exception):
    pass


class HomeAssistant:
    def __init__(self, url: str, token: str, session: aiohttp.ClientSession) -> None:
        url = url.rstrip("/")
        self.ws_url = url.replace("http", "ws", 1) + ("/websocket" if url.endswith("/core") else "/api/websocket")
        self._token, self._http = token, session
        self._ws: aiohttp.ClientWebSocketResponse | None = None
        self._id = 0
        self._wait: dict[int, asyncio.Future] = {}
        self.states: dict[str, dict] = {}  # entity_id -> {"s", "a", "ts"}
        self.entities: list[dict] = []
        self.devices: dict[str, dict] = {}
        self.config: dict = {}
        self.connected = asyncio.Event()
        self.on_change: Callable[[str], None] | None = None

    async def run(self) -> None:
        delay = 1.0
        while True:
            try:
                await self._session()
                delay = 1.0
            except (aiohttp.ClientError, HAError, asyncio.TimeoutError, OSError) as err:
                log.warning("Home Assistant connection lost: %s", err or type(err).__name__)
            finally:
                self.connected.clear()
                for fut in self._wait.values():
                    if not fut.done():
                        fut.set_exception(HAError("disconnected"))
                self._wait.clear()
            await asyncio.sleep(delay)
            delay = min(delay * 2, 60)

    async def _session(self) -> None:
        async with self._http.ws_connect(self.ws_url, heartbeat=30, max_msg_size=0) as ws:
            self._ws = ws
            if (await ws.receive_json(timeout=15)).get("type") == "auth_required":
                await ws.send_json({"type": "auth", "access_token": self._token})
                if (await ws.receive_json(timeout=15)).get("type") != "auth_ok":
                    raise HAError("token refused")
            ready = asyncio.create_task(self._bootstrap())
            try:
                async for msg in ws:
                    if msg.type != aiohttp.WSMsgType.TEXT:
                        break
                    data = msg.json()
                    for item in data if isinstance(data, list) else [data]:
                        self._handle(item)
            finally:
                ready.cancel()
                with contextlib.suppress(asyncio.CancelledError, HAError):
                    await ready

    async def _bootstrap(self) -> None:
        self.config = await self.call("get_config")
        self.entities = await self.call("config/entity_registry/list")
        self.devices = {d["id"]: d for d in await self.call("config/device_registry/list")}
        await self.call("subscribe_entities")
        log.info("Connected to Home Assistant %s", self.config.get("version"))
        self.connected.set()

    def _handle(self, m: dict) -> None:
        if m.get("type") == "result":
            fut = self._wait.pop(m["id"], None)
            if fut and not fut.done():
                if m.get("success"):
                    fut.set_result(m.get("result"))
                else:
                    fut.set_exception(HAError((m.get("error") or {}).get("message", "failed")))
        elif m.get("type") == "event":
            ev = m["event"]
            for eid, st in (ev.get("a") or {}).items():
                self.states[eid] = {"s": st.get("s"), "a": dict(st.get("a") or {}), "ts": st.get("lu") or st.get("lc") or time.time()}
                self._changed(eid)
            for eid, diff in (ev.get("c") or {}).items():
                cur, plus = self.states.setdefault(eid, {"s": None, "a": {}, "ts": 0}), diff.get("+") or {}
                cur["s"] = plus.get("s", cur["s"])
                cur["ts"] = plus.get("lu") or plus.get("lc") or time.time()
                cur["a"].update(plus.get("a") or {})
                for key in (diff.get("-") or {}).get("a", []):
                    cur["a"].pop(key, None)
                self._changed(eid)
            for eid in ev.get("r") or []:
                self.states.pop(eid, None)

    def _changed(self, eid: str) -> None:
        if self.on_change:
            self.on_change(eid)

    async def call(self, kind: str, **data):
        if not self._ws or self._ws.closed:
            raise HAError("not connected")
        self._id += 1
        mid, fut = self._id, asyncio.get_running_loop().create_future()
        self._wait[mid] = fut
        await self._ws.send_json({"id": mid, "type": kind, **data})
        return await asyncio.wait_for(fut, 30)

    async def service(self, domain: str, service: str, data: dict, response: bool = False):
        extra = {"return_response": True} if response else {}
        out = await self.call("call_service", domain=domain, service=service, service_data=data, **extra)
        return (out or {}).get("response") if response else None

    # -- reading -------------------------------------------------------------

    def num(self, eid: str | None) -> float | None:
        """Numeric state in base units (kW becomes W)."""
        st = self.states.get(eid or "")
        if not st or st["s"] in BAD:
            return None
        try:
            value = float(st["s"])
        except (TypeError, ValueError):
            return None
        return value * {"kW": 1000.0, "MW": 1e6}.get(st["a"].get("unit_of_measurement"), 1.0)

    def ts(self, eid: str | None) -> float:
        return float((self.states.get(eid or "") or {}).get("ts") or 0)

    def name(self, eid: str) -> str:
        return (self.states.get(eid) or {}).get("a", {}).get("friendly_name") or eid
