"""Ties meter, charger, controller, planner and storage together."""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import asdict, fields
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import aiohttp

from . import __version__, i18n, prices
from .controller import Controller
from .discovery import discover
from .ha import HAError, HomeAssistant
from .meters import HAMeter, HomeWizardP1
from .model import VOLT, Charger, Command, Decision, Grid, Mode, Op, Tuning
from .planner import Plan, make_plan, price_at
from .store import Store

log = logging.getLogger("loods")
TUNABLE = {f.name: f.type for f in fields(Tuning)}
LIMITS = {
    "fuse_a": (10, 80), "fuse_margin_a": (0, 10), "max_a": (6, 32), "min_a": (6, 16), "solar_share": (0, 100), "buffer_w": (0, 2000),
    "start_delay": (30, 1800), "stop_delay": (30, 3600), "up_delay": (120, 3600), "down_delay": (60, 3600), "phase_gap": (300, 7200),
    "update_interval": (20, 900), "ops_limit": (4, 20), "ops_reserve": (1, 6), "meter_timeout": (15, 600),
}


class BadInput(ValueError):
    pass


class Engine:
    def __init__(self, store: Store, http: aiohttp.ClientSession, ha: HomeAssistant | None, tz: str = "Europe/Amsterdam") -> None:
        self.store, self.http, self.ha = store, http, ha
        self.tz = ZoneInfo(tz)
        self.ctl = Controller()
        self.ctl.load(store.settings.get("state") or {})
        self.meter = None
        self.driver = None
        self.found: dict = {}
        self.grid: Grid | None = None
        self.charger = Charger()
        self.decision = Decision(0, 1, "starting")
        self.plan = Plan()
        self.plan_info: dict = {}
        self.prices: list = []
        self.solar_w: float | None = None
        self.listeners: set[asyncio.Event] = set()
        self.wake = asyncio.Event()
        self.errors: dict[str, str] = {}
        self._acc: list = []
        self._acc_minute = 0
        self._session: dict | None = None
        self._last_tick = 0.0
        self._last_plan = self._last_prices = 0.0
        self._last_reason = ""
        self._soc: tuple[float, float, float] | None = None  # percent, session kWh then, entity timestamp
        self.clock = time.time

    @property
    def s(self) -> dict:
        return self.store.settings

    @property
    def lang(self) -> str:
        return i18n.pick(self.s.get("lang"), self.ha.config if self.ha else None, str(self.tz))

    def set_lang(self, lang: str) -> None:
        if lang not in i18n.LANGS:
            raise BadInput("lang")
        self.s["lang"] = lang
        self.store.save()
        self._notify()

    def tuning(self) -> Tuning:
        t = Tuning()
        for k, v in self.s["control"].items():
            if k in TUNABLE:
                setattr(t, k, v)
        return t

    # -- setup --------------------------------------------------------------------

    async def configure(self) -> None:
        """Build meter and driver from settings, filling gaps with what discovery finds."""
        from .chargers.zaptec_cloud import ZaptecCloud
        from .chargers.zaptec_ha import ZaptecHA

        src, changed = self.s["source"], False
        if self.ha and self.ha.connected.is_set():
            if zone := self.ha.config.get("time_zone"):
                self.tz = ZoneInfo(zone)
            self.found = await discover(self.ha)
            if not src["charger"] and self.found["chargers"]:
                src["charger"], changed = {"type": "ha", "id": self.found["chargers"][0]["id"]}, True
            for key in ("grid", "solar", "battery", "soc", "price"):
                if not src.get(key) and self.found.get(key):
                    src[key], changed = self.found[key], True
        g, c = src.get("grid"), src.get("charger")
        self.meter = self.driver = None
        if g and g.get("host"):
            self.meter = HomeWizardP1(self.http, g["host"])
        elif g and self.ha:
            self.meter = HAMeter(self.ha, g, src.get("solar") or [], src.get("battery") or [])
        if c and c["type"] == "ha" and self.ha:
            self.driver = ZaptecHA(self.ha, c["id"])
        elif c and c["type"] == "cloud":
            self.driver = ZaptecCloud(self.http, c["user"], c["password"], c.get("id") or "")
        if changed:
            self.store.save()
        self.wake.set()

    # -- main loop ------------------------------------------------------------------

    async def run(self) -> None:
        if self.ha:
            self.ha.on_change = lambda eid: self.wake.set() if self._relevant(eid) else None
            try:
                await asyncio.wait_for(self.ha.connected.wait(), 30)
            except asyncio.TimeoutError:
                log.warning("Home Assistant is not answering yet; still trying")
        configured = False
        while True:
            try:
                if not configured and (not self.ha or self.ha.connected.is_set()):
                    await self.configure()
                    configured = True
                await self.tick()
            except (HAError, aiohttp.ClientError, asyncio.TimeoutError) as err:
                log.warning("Tick failed: %s", err or type(err).__name__)
            except Exception:
                log.exception("Unexpected error; carrying on")
            self.wake.clear()
            try:
                await asyncio.wait_for(self.wake.wait(), 5)
                await asyncio.sleep(0.4)  # let the other phases of the same reading arrive
            except asyncio.TimeoutError:
                pass

    def _relevant(self, eid: str) -> bool:
        g = self.s["source"].get("grid") or {}
        return eid == g.get("net") or eid == g.get("imp") or eid in (g.get("phases") or []) or eid in getattr(self.driver, "ids", {}).values()

    async def tick(self) -> None:
        now = self.clock()
        if self.meter:
            try:
                await self.meter.poll()
                self.errors.pop("meter", None)
            except (aiohttp.ClientError, asyncio.TimeoutError, KeyError, ValueError) as err:
                self.errors["meter"] = type(err).__name__
            self.grid, self.solar_w = self.meter.read(), self.meter.solar()
        if self.driver:
            await self.driver.poll()
            self.charger = self.driver.read()
            if self.driver.last_error:
                self.errors["charger"] = self.driver.last_error
            else:
                self.errors.pop("charger", None)
        if not self.driver:
            self.decision = Decision(0, 1, "no_charger")
            self._notify()
            return
        await self._update_plan(now)
        dry = not self.s["armed"]
        boost = self.plan.active(now) and self.s["mode"] != Mode.OFF
        self.decision = self.ctl.step(now, Mode(self.s["mode"]), self.grid, self.charger, self.tuning(), boost, dry)
        if not dry:
            for c in self.decision.commands:
                await self._send(now, c)
        if self.decision.reason != self._last_reason:
            self._last_reason = self.decision.reason
            self.store.event(now, "reason", {"code": self.decision.reason, **self.decision.args, "observe": dry})
        self._account(now)
        self._notify()

    async def _send(self, now: float, c: Command) -> None:
        try:
            await self.driver.send(c)
            self.store.event(now, "command", {"kind": c.kind, "value": c.value})
            self.errors.pop("command", None)
        except Exception as err:
            # Forget what we thought we set; the next tick starts from the charger's own word.
            self.ctl.cmd_a = None
            self.errors["command"] = str(err) or type(err).__name__
            self.store.event(now, "command_failed", {"kind": c.kind, "value": c.value, "error": self.errors["command"]})
            log.warning("Command %s=%s failed: %s", c.kind, c.value, err)

    # -- control hand-over --------------------------------------------------------------

    async def arm(self, on: bool) -> None:
        if on and not self.s["armed"]:
            if not self.driver or not self.charger.online or self.charger.max_current is None:
                raise BadInput("charger_not_ready")
            self.s["original"] = {"max_current": self.charger.max_current, "switch_current": self.charger.switch_current}
            if "max_a" not in self.s["control"] and 8 <= self.charger.max_current < Tuning().max_a:
                self.s["control"]["max_a"] = self.charger.max_current  # respect a limit somebody chose
            self.ctl.cmd_a = None
        elif not on and self.s["armed"]:
            await self._restore()
        self.s["armed"] = on
        self.store.event(self.clock(), "armed" if on else "released", {})
        self.store.save()
        self.wake.set()

    async def _restore(self) -> None:
        o, now = self.s.get("original") or {}, self.clock()
        if self.driver and o.get("max_current"):
            if self.charger.can_switch and o.get("switch_current") in (0, 0.0, 32, 32.0):
                await self._send(now, Command("phases", 1 if o["switch_current"] >= 32 else 3))
            await self._send(now, Command("current", o["max_current"]))

    async def shutdown(self) -> None:
        """Never leave a car stranded at 0 A while Loods is not running."""
        self.s["state"] = self.ctl.dump()
        if self.s["armed"] and self.driver and self.ctl.cmd_a == 0:
            await self._send(self.clock(), Command("current", self.tuning().min_a))
        self._close_minute()
        if self._session:
            self.store.session(self._session)
        self.store.save()

    # -- planning --------------------------------------------------------------------------

    def soc(self) -> float | None:
        """Car battery %, moved along with the energy charged since the car last reported."""
        eid = self.s["source"].get("soc")
        if not (self.ha and eid):
            return None
        value, ts = self.ha.num(eid), self.ha.ts(eid)
        if value is None:
            return None
        if not self._soc or self._soc[2] != ts:
            before = self._session and ts < self._session["start"]  # reported before plugging in
            self._soc = (value, 0.0 if before else self.charger.session_kwh, ts)
        added = max(0.0, self.charger.session_kwh - self._soc[1]) * 0.9
        return min(100.0, value + added / max(5.0, self.s["vehicle"]["capacity_kwh"]) * 100)

    def departure(self, now: float) -> float | None:
        p = self.s["plan"]
        if not p["enabled"] or not p["days"]:
            return None
        h, m = map(int, p["time"].split(":"))
        today = datetime.fromtimestamp(now, self.tz)
        for add in range(8):
            d = (today + timedelta(days=add)).replace(hour=h, minute=m, second=0, microsecond=0)
            if d.timestamp() > now and d.weekday() in p["days"]:
                return d.timestamp()
        return None

    async def _update_plan(self, now: float) -> None:
        if self.ha and self.s["price"]["dynamic"] and now - self._last_prices > 900 and self.ha.connected.is_set():
            self._last_prices = now
            self.prices = await prices.fetch(self.ha, self.s["price"]["dynamic"])
        if now - self._last_plan < 30:
            return
        self._last_plan = now
        p, ch, t, dep = self.s["plan"], self.charger, self.tuning(), self.departure(now)
        if not dep or not ch.connected:
            self.plan, self.plan_info = Plan(), {"departure": dep}
            return
        soc = self.soc()
        if p["target"] == "soc" and soc is not None:
            need = max(0.0, (p["value"] - soc) / 100 * self.s["vehicle"]["capacity_kwh"]) * 1.1
        else:
            need = max(0.0, p["value"] - ch.session_kwh)
        amps = min(x for x in (t.max_a, ch.available, self.ctl.car_limit, t.fuse_a - t.fuse_margin_a) if x)
        phases = 1 if t.phases == "1" else self.ctl.car_phases
        kw = amps * VOLT * phases / 1000
        self.plan = make_plan(now, dep, need, kw, self.prices or None, self.plan.active(now))
        self.plan_info = {"departure": dep, "need_kwh": round(need, 1), "kw": round(kw, 1), "slots": self.plan.slots,
                          "feasible": self.plan.feasible, "cost": self.plan.cost, "priced": self.plan.priced}

    # -- bookkeeping -------------------------------------------------------------------------

    def tariff(self, now: float) -> tuple[float, float]:
        src, own = self.s["source"].get("price") or {}, self.s["price"]
        num = self.ha.num if self.ha else lambda _: None
        imp = price_at(self.prices, now) if self.prices else None
        for v in (num(src.get("entity")), src.get("number"), own["import"]):
            imp = v if imp is None else imp
        exp = own["export"]
        return float(imp or 0), float(exp or 0)

    def _account(self, now: float) -> None:
        dt, self._last_tick = min(30.0, now - self._last_tick) if self._last_tick else 0.0, now
        car, ch = self.decision.draw_w, self.charger
        g = self.grid.power if self.grid and now - self.grid.ts < 90 else None
        if g is not None:
            home = g + (self.solar_w or 0) - car + (self.grid.battery if self.grid else 0)
            minute = int(now // 60) * 60
            if minute != self._acc_minute:
                self._close_minute()
                self._acc_minute = minute
            self._acc.append((g, self.solar_w or 0.0, car, home))

        if ch.connected and not self._session:
            sid = ch.session_id or f"local-{int(now)}"
            self._session = self.store.get_session(sid) or {
                "id": sid, "start": now, "end": now, "kwh": 0.0, "solar_kwh": 0.0, "cost": 0.0, "saved": 0.0, "ops": 0, "mode": self.s["mode"]}
        s = self._session
        if not s:
            return
        if ch.op == Op.DISCONNECTED or (ch.session_id and s["id"] != ch.session_id and not s["id"].startswith("local-")):
            self.store.session(s)
            self._session = None
            return
        if car > 0 and dt > 0 and g is not None:
            kwh = car * dt / 3.6e6
            sun = kwh * max(0.0, min(1.0, 1 - max(0.0, g) / car))
            imp, exp = self.tariff(now)
            s["kwh"] += kwh
            s["solar_kwh"] += sun
            s["cost"] += (kwh - sun) * imp + sun * exp
            s["saved"] += sun * (imp - exp)
        s["end"], s["ops"], s["mode"] = now, self.ctl.ops, self.s["mode"]

    def _close_minute(self) -> None:
        if self._acc and self._acc_minute:
            n = len(self._acc)
            g, sol, car, home = (sum(r[i] for r in self._acc) / n for i in range(4))
            self.store.sample(self._acc_minute, (g, sol, car, home, self.ctl.cmd_a or 0, self.ctl.cmd_ph))
            if self._session and self._acc_minute % 300 == 0:
                self.store.session(self._session)
                self.s["state"] = self.ctl.dump()
                self.store.save()
        self._acc = []

    def _notify(self) -> None:
        for ev in self.listeners:
            ev.set()

    # -- changes from the UI or MQTT --------------------------------------------------------------

    def set_mode(self, mode: str) -> None:
        try:
            self.s["mode"] = Mode(mode).value
        except ValueError:
            raise BadInput("mode") from None
        self.store.event(self.clock(), "mode", {"mode": self.s["mode"]})
        self.store.save()
        self.wake.set()

    def set_plan(self, data: dict) -> None:
        p = dict(self.s["plan"])
        if "enabled" in data:
            p["enabled"] = bool(data["enabled"])
        if "time" in data:
            try:
                p["time"] = datetime.strptime(str(data["time"])[:5], "%H:%M").strftime("%H:%M")
            except ValueError:
                raise BadInput("time") from None
        if "days" in data:
            p["days"] = sorted({int(d) for d in data["days"] if 0 <= int(d) <= 6})
        if data.get("target") in ("kwh", "soc"):
            p["target"] = data["target"]
        if "value" in data:
            p["value"] = max(1.0, min(100.0 if p["target"] == "soc" else 200.0, float(data["value"])))
        self.s["plan"] = p
        self._last_plan = 0
        self.store.save()
        self.wake.set()

    def set_control(self, data: dict) -> None:
        new = dict(self.s["control"])
        for k, v in data.items():
            if k == "phases" and str(v) in ("auto", "1", "3"):
                new[k] = str(v)
            elif k == "battery_first":
                new[k] = bool(v)
            elif k in LIMITS:
                lo, hi = LIMITS[k]
                v = float(v)
                if not lo <= v <= hi:
                    raise BadInput(k)
                new[k] = int(v) if k in ("solar_share", "ops_limit", "ops_reserve") else v
            else:
                raise BadInput(k)
        if new.get("max_a", 16) < new.get("min_a", 6):
            raise BadInput("max_a")
        self.s["control"] = new
        self.store.save()
        self.wake.set()

    # -- what the UI sees -----------------------------------------------------------------------------

    def view(self) -> dict:
        now, ch, d, s = self.clock(), self.charger, self.decision, self.s
        used, usable = self.ctl.budget(ch, self.tuning())
        g = self.grid
        home = None
        if g:
            home = max(0.0, g.power + (self.solar_w or 0) - d.draw_w + g.battery)
        src = s["source"]
        warn = ["not_following"] if self.ctl.not_following else []
        if self.ctl.overridden(now):
            warn.append("overridden")
        checks = self.driver.checks() if self.driver else []
        warn += [c["code"] for c in checks if not c["ok"] and c["code"] != "online"]
        if g and g.phases is None:
            warn.append("no_phases")
        if ch.connected and self.plan_info.get("feasible") is False:
            warn.append("plan_late")
        return {
            "version": __version__, "lang": self.lang, "now": now, "mode": s["mode"], "armed": s["armed"], "tz": str(self.tz),
            "reason": {"code": d.reason, **d.args}, "target": {"amps": d.amps, "phases": d.phases},
            "grid": g and {"w": round(g.power), "amps": g.amps and [round(a, 1) for a in g.amps], "age": round(now - g.ts)},
            "solar_w": None if self.solar_w is None else round(self.solar_w), "home_w": home and round(home),
            "battery_w": round(g.battery) if g and (src.get("battery") or g.battery) else None, "car_w": round(d.draw_w),
            "surplus_w": None if d.surplus_w is None else round(d.surplus_w),
            "charger": {
                "ready": self.driver is not None, "online": ch.online, "op": int(ch.op), "session_kwh": round(ch.session_kwh, 2),
                "max_current": ch.max_current, "available": ch.available, "can_switch": ch.can_switch, "relay": [used, usable],
                "car_limit": self.ctl.car_limit, "l1_on": self.ctl.single_phase, **(self.driver.info if self.driver else {}),
            },
            "session": self._session, "soc": self.soc(), "plan": {**s["plan"], **self.plan_info}, "tariff": self.tariff(now),
            "control": asdict(self.tuning()), "checks": checks, "warnings": warn, "errors": self.errors,
            "setup": {
                "ha": self.ha is not None and self.ha.connected.is_set(), "driver": getattr(self.driver, "kind", None),
                "grid": src.get("grid"), "solar": src.get("solar"), "soc": src.get("soc"), "price": s["price"],
                "price_src": src.get("price"), "vehicle": s["vehicle"], "original": s.get("original"),
            },
        }
