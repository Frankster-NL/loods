"""HTTP API and the single-page interface. All paths are relative, so HA ingress works."""

from __future__ import annotations

import asyncio
import base64
import csv
import hmac
import io
import json
from datetime import datetime
from pathlib import Path

from aiohttp import web

from . import i18n
from .chargers.zaptec_cloud import ZaptecCloud, ZaptecError
from .engine import BadInput, Engine

STATIC = Path(__file__).parent / "static"


def build(e: Engine, password: str = "", only_from: str = "") -> web.Application:
    @web.middleware
    async def guard(req: web.Request, handler):
        if only_from and req.remote not in (only_from, "127.0.0.1"):
            raise web.HTTPForbidden
        if password:
            given = req.headers.get("Authorization", "")
            want = "Basic " + base64.b64encode(f"loods:{password}".encode()).decode()
            if not hmac.compare_digest(given, want):
                return web.Response(status=401, headers={"WWW-Authenticate": 'Basic realm="Loods"'})
        if req.method == "POST" and req.headers.get("X-Loods") != "1":
            raise web.HTTPForbidden(text="missing X-Loods header")  # stops cross-site posts
        try:
            res = await handler(req)
        except (BadInput, ZaptecError) as err:
            return web.json_response({"error": str(err)}, status=400)
        except (ValueError, TypeError, KeyError, AttributeError):
            return web.json_response({"error": "bad_request"}, status=400)
        if not res.prepared:
            res.headers.setdefault("Cache-Control", "no-store")
        return res

    app = web.Application(middlewares=[guard], client_max_size=64 * 1024)
    r = app.router

    async def index(_):
        return web.FileResponse(STATIC / "index.html")

    async def _font(req):
        return web.FileResponse(STATIC / req.match_info["font"], headers={"Cache-Control": "max-age=604800"})

    async def state(_):
        return web.json_response(e.view())

    async def events(req):
        res = web.StreamResponse(headers={"Content-Type": "text/event-stream", "Cache-Control": "no-store", "X-Accel-Buffering": "no"})
        await res.prepare(req)
        ev = asyncio.Event()
        e.listeners.add(ev)
        try:
            while True:
                await res.write(f"data: {json.dumps(e.view())}\n\n".encode())
                ev.clear()
                await asyncio.sleep(1)
                try:
                    await asyncio.wait_for(ev.wait(), 15)
                except asyncio.TimeoutError:
                    pass
        except (ConnectionResetError, asyncio.CancelledError):
            return res
        finally:
            e.listeners.discard(ev)

    async def mode(req):
        e.set_mode((await req.json())["mode"])
        return web.json_response({"ok": True})

    async def plan(req):
        e.set_plan(await req.json())
        return web.json_response({"ok": True})

    async def control(req):
        e.set_control(await req.json())
        return web.json_response({"ok": True})

    async def arm(req):
        await e.arm(bool((await req.json())["armed"]))
        return web.json_response({"ok": True})

    async def setup(req):
        d, src = await req.json(), e.s["source"]
        if e.s["armed"] and ("charger" in d or "grid" in d):
            raise BadInput("release_first")
        if c := d.get("charger"):
            if c.get("type") == "cloud":
                test = ZaptecCloud(e.http, str(c["user"]), str(c["password"]))
                found = await test.list_chargers()
                if not found:
                    raise ZaptecError("no_charger")
                src["charger"] = {"type": "cloud", "user": c["user"], "password": c["password"], "id": found[0]["id"]}
            else:
                src["charger"] = None
        if "grid" in d:
            g = d["grid"]
            src["grid"] = {"host": str(g["host"])} if g and g.get("host") else None
        if "lang" in d:
            e.set_lang(str(d["lang"]))
        if "soc" in d:
            src["soc"] = d["soc"] or None
        if "capacity_kwh" in d:
            e.s["vehicle"]["capacity_kwh"] = max(5.0, min(250.0, float(d["capacity_kwh"])))
        for k in ("import", "export"):
            if k in d:
                e.s["price"][k] = max(-1.0, min(5.0, float(d[k])))
        if "dynamic" in d:
            e.s["price"]["dynamic"], e._last_prices, e.prices = str(d["dynamic"] or ""), 0, []
        e.store.save()
        if "charger" in d or "grid" in d:
            await e.configure()
        return web.json_response({"ok": True})

    async def options(_):
        from . import prices

        out = {"dynamic": [], "soc": []}
        if e.ha and e.ha.connected.is_set():
            out["dynamic"] = prices.candidates(e.ha)
            for name in ("tibber", "energyzero"):
                if any(x.get("platform") == name for x in e.ha.entities):
                    out["dynamic"].append(name)
            out["soc"] = [{"id": k, "name": e.ha.name(k)} for k, v in e.ha.states.items()
                          if k.startswith("sensor.") and v["a"].get("device_class") == "battery" and "phone" not in k][:80]
        return web.json_response(out)

    async def history(req):
        hours = max(1.0, min(72.0, float(req.query.get("hours", 24))))
        return web.json_response([[round(x) if x is not None else None for x in row] for row in e.store.history(hours, e.clock())])

    async def sessions(_):
        return web.json_response(e.store.sessions())

    async def sessions_csv(_):
        buf, lang = io.StringIO(), e.lang
        buf.write("\ufeff")  # lets Excel read it as UTF-8
        w = csv.writer(buf, delimiter=";")
        w.writerow(i18n.CSV[lang])
        for s in e.store.sessions(10000):
            t = [datetime.fromtimestamp(s[k], e.tz).strftime("%Y-%m-%d %H:%M") for k in ("start", "end")]
            w.writerow([*t, *(i18n.number(x, lang) for x in (s["kwh"], s["solar_kwh"], s["kwh"] - s["solar_kwh"], s["cost"], s["saved"])), s["ops"]])
        name = "loods-sessies.csv" if lang == "nl" else "loods-sessions.csv"
        return web.Response(text=buf.getvalue(), content_type="text/csv", headers={"Content-Disposition": f"attachment; filename={name}"})

    async def log(_):
        return web.json_response(e.store.events(100))

    async def health(_):
        return web.json_response({"ok": e.clock() - e._last_tick < 120 or e._last_tick == 0})

    r.add_get("/", index)
    r.add_get("/{font:barlow-(?:400|600)\\.woff2}", _font)
    for path, fn in (("state", state), ("events", events), ("options", options), ("history", history), ("sessions", sessions),
                     ("sessions.csv", sessions_csv), ("log", log), ("health", health)):
        r.add_get(f"/api/{path}", fn)
    for path, fn in (("mode", mode), ("plan", plan), ("control", control), ("arm", arm), ("setup", setup)):
        r.add_post(f"/api/{path}", fn)
    return app
