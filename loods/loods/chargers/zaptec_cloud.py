"""Zaptec Go 2 straight from the Zaptec cloud, written from docs.zaptec.com.

Used when there is no Home Assistant integration to borrow. Polling is gentle on
purpose: Zaptec says the state endpoint is not for real-time tracking, and the grid
meter already covers the seconds.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from datetime import datetime

import aiohttp

from .. import __version__
from ..model import Charger, Command, Op
from .common import common_checks

log = logging.getLogger("loods.zaptec")
API = "https://api.zaptec.com"

# Observation ids from the state observation reference and API constants.
CAPABILITIES, I1, I2, I3, MAX_CURRENT, POWER = 100, 507, 508, 509, 510, 513
MAX_PHASES, SESSION_KWH, ALLOCATED, OP_MODE, SESSION_ID, USER_UUID, ONLINE = 520, 553, 708, 710, 721, 722, -2
AUTH_REQUIRED = 120


class ZaptecError(Exception):
    pass


def _lower(obj):
    if isinstance(obj, dict):
        return {k.lower(): _lower(v) for k, v in obj.items()}
    return [_lower(x) for x in obj] if isinstance(obj, list) else obj


def _ts(text: str | None) -> float:
    if not text:
        return 0.0
    text = text.replace("Z", "+00:00")
    if "." in text:  # Zaptec sends up to seven decimals
        head, tail = text.split(".", 1)
        digits = "".join(c for c in tail.split("+")[0].split("-")[0] if c.isdigit())
        zone = tail[len(digits):]
        text = f"{head}.{digits[:6].ljust(6, '0')}{zone}"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return 0.0
    return dt.timestamp() if dt.tzinfo else datetime.fromisoformat(text + "+00:00").timestamp()


class ZaptecCloud:
    kind = "cloud"

    def __init__(self, http: aiohttp.ClientSession, user: str, password: str, charger_id: str = "", api: str = API) -> None:
        self.http, self.user, self._password, self.id, self.api = http, user, password, charger_id, api
        self._token, self._expires = "", 0.0
        self._lock = asyncio.Lock()
        self.obs: dict[int, tuple[str, float]] = {}
        self.charger: dict = {}
        self.inst: dict = {}
        self._next = self._next_inst = 0.0
        self._soon: list[float] = []
        self._fails = 0
        self.last_error = ""

    # -- HTTP -----------------------------------------------------------------

    async def _auth(self) -> None:
        async with self._lock:
            if time.time() < self._expires - 120:
                return
            form = {"grant_type": "password", "username": self.user, "password": self._password, "scope": "openid"}
            async with self.http.post(f"{self.api}/oauth/token", data=form, headers=self._headers(False)) as r:
                if r.status in (400, 401, 403):
                    raise ZaptecError("login_refused")
                if r.status != 200:
                    raise ZaptecError(f"login_http_{r.status}")
                body = await r.json(content_type=None)
            self._token, self._expires = body["access_token"], time.time() + float(body.get("expires_in") or 3600)

    def _headers(self, auth: bool = True) -> dict:
        h = {"User-Agent": f"Loods/{__version__}", "Accept": "application/json"}
        return h | {"Authorization": f"Bearer {self._token}"} if auth else h

    async def _req(self, method: str, path: str, body: dict | None = None):
        for attempt in range(4):
            await self._auth()
            async with self.http.request(method, f"{self.api}/api/{path}", json=body, headers=self._headers(),
                                         timeout=aiohttp.ClientTimeout(total=20)) as r:
                if r.status == 401 and attempt == 0:
                    self._expires = 0
                    continue
                if (r.status == 429 or r.status in (502, 503, 504)) and attempt < 3:
                    await asyncio.sleep(float(r.headers.get("Retry-After") or 1) * 2**attempt)
                    continue
                text = await r.text()
                if r.status >= 400:
                    raise ZaptecError(f"http_{r.status}")
                return _lower(json.loads(text)) if text.strip() else {}
        raise ZaptecError("retry_exhausted")

    async def list_chargers(self) -> list[dict]:
        rows = (await self._req("GET", "chargers")).get("data", [])
        out = []
        for c in rows:
            state = {o["stateid"]: o.get("valueasstring") for o in await self._req("GET", f"chargers/{c['id']}/state")}
            variant = self._caps(state.get(CAPABILITIES)).get("productvariant", "")
            out.append({"id": c["id"], "name": c.get("name") or "Zaptec", "model": variant, "go2": variant.lower() == "go2"})
        return sorted(out, key=lambda c: not c["go2"])

    @staticmethod
    def _caps(text: str | None) -> dict:
        try:
            return _lower(json.loads(text or "{}"))
        except ValueError:
            return {}

    # -- polling ----------------------------------------------------------------

    async def poll(self) -> None:
        now = time.time()
        due = now >= self._next or any(t <= now for t in self._soon)
        if not due:
            return
        self._soon = [t for t in self._soon if t > now]
        try:
            if not self.id:
                found = await self.list_chargers()
                if not found:
                    raise ZaptecError("no_charger")
                self.id = found[0]["id"]
            if not self.charger or now >= self._next_inst:
                self.charger = await self._req("GET", f"chargers/{self.id}")
                self.inst = await self._req("GET", f"installation/{self.charger['installationid']}")
                self._next_inst = now + 600
            state = await self._req("GET", f"chargers/{self.id}/state")
            self.obs = {int(o["stateid"]): (o.get("valueasstring") or "", _ts(o.get("timestamp"))) for o in state}
            self._fails, self.last_error = 0, ""
            self._next = now + (30 if self._op() == Op.CHARGING else 60 if self._op() != Op.DISCONNECTED else 90)
        except (ZaptecError, aiohttp.ClientError, asyncio.TimeoutError, KeyError) as err:
            self._fails += 1
            self.last_error = str(err) or type(err).__name__
            self._next = now + min(600, 15 * 2 ** min(self._fails, 6))
            log.warning("Zaptec poll failed: %s", self.last_error)

    def _num(self, key: int) -> float | None:
        try:
            return float(self.obs[key][0])
        except (KeyError, ValueError):
            return None

    def _flag(self, key: int) -> bool:
        return self.obs.get(key, ("", 0))[0].lower() in ("1", "true")

    def _op(self) -> Op:
        try:
            return Op(int(self._num(OP_MODE) or 0))
        except ValueError:
            return Op.UNKNOWN

    @property
    def info(self) -> dict:
        variant = self._caps(self.obs.get(CAPABILITIES, ("", 0))[0]).get("productvariant", "")
        return {
            "name": self.charger.get("name") or "Zaptec", "model": "Go 2" if variant.lower() == "go2" else variant or "Zaptec",
            "go2": variant.lower() == "go2", "available_mode": self.inst.get("availablecurrentmode"),
            "max_phases": int(self._num(MAX_PHASES) or 3), "native_ocpp": False,
        }

    def read(self) -> Charger:
        info, sid = self.info, self.obs.get(SESSION_ID, ("", 0))[0]
        caps = [self.inst.get(f"availablecurrentphase{i}") for i in (1, 2, 3)]
        caps = [c for c in caps if c is not None]
        op = self._op()
        return Charger(
            online=self._fails < 4 and bool(self.obs) and self._flag(ONLINE), op=op,
            currents=tuple(self._num(k) or 0.0 for k in (I1, I2, I3)), power=self._num(POWER) or 0.0,
            measured_ts=max((self.obs.get(k, ("", 0.0))[1] for k in (I1, I2, I3, POWER)), default=0.0),
            max_current=self._num(MAX_CURRENT), allocated=self._num(ALLOCATED),
            switch_current=self.inst.get("threetoonephaseswitchcurrent"), available=min(caps) if caps else None,
            installation_max=self.inst.get("maxcurrent"), session_id=sid, session_kwh=self._num(SESSION_KWH) or 0.0,
            authorized=bool(sid or self.obs.get(USER_UUID, ("", 0))[0]) or op == Op.CHARGING, auth_required=self._flag(AUTH_REQUIRED),
            can_switch=info["go2"] and info["available_mode"] in (0, None) and info["max_phases"] == 3,
            stop_limit=self.inst.get("propertysessionmaxstopcount"), step=0.5,
        )

    async def send(self, c: Command) -> None:
        if not self.id or not self.charger:
            raise ZaptecError("not_ready")
        if c.kind == "current":
            await self._req("POST", f"chargers/{self.id}/update", {"maxChargeCurrent": c.value})
            self.obs[MAX_CURRENT] = (str(c.value), time.time())
        else:
            value = 32 if c.value == 1 else 0
            await self._req("POST", f"installation/{self.charger['installationid']}/update", {"threeToOnePhaseSwitchCurrent": value})
            self.inst["threetoonephaseswitchcurrent"] = value
        now = time.time()
        self._soon = [now + 3, now + 8, now + 20, now + 45]

    def checks(self) -> list[dict]:
        return common_checks(self.read(), self.info)
