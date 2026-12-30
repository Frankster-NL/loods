"""Grid meters: anything in Home Assistant, or a HomeWizard P1 read directly."""

from __future__ import annotations

import time

import aiohttp

from .ha import HomeAssistant
from .model import VOLT, Grid


class HAMeter:
    def __init__(self, ha: HomeAssistant, spec: dict, solar: list[str], battery: list[str]) -> None:
        self.ha, self.spec, self.solar_ids, self.battery_ids = ha, spec, solar, battery

    async def poll(self) -> None:
        return

    def _phases(self) -> tuple | None:
        n = self.ha.num
        if ids := self.spec.get("phases"):
            vals = [n(e) for e in ids]
        elif self.spec.get("imp_phases") and self.spec.get("exp_phases"):
            pairs = [(n(a), n(b)) for a, b in zip(self.spec["imp_phases"], self.spec["exp_phases"])]
            vals = [None if a is None or b is None else a - b for a, b in pairs]
        else:
            return None
        return None if any(v is None for v in vals) else tuple(vals)

    def read(self) -> Grid | None:
        n, s = self.ha.num, self.spec
        if s.get("net"):
            power, ids = n(s["net"]), [s["net"]]
        else:
            a, b = n(s.get("imp")), n(s.get("exp"))
            power, ids = (None if a is None or b is None else a - b), [s.get("imp"), s.get("exp")]
        phases = self._phases()
        if power is None and phases:
            power = sum(phases)
        if power is None or not self.ha.connected.is_set():
            return None
        ids += [e for k in ("phases", "imp_phases", "exp_phases") for e in s.get(k) or []]
        volts = tuple(n(e) or VOLT for e in s["volts"]) if s.get("volts") else (VOLT,) * 3
        battery = sum(n(e) or 0.0 for e in self.battery_ids)
        # A quiet phase does not update, so the newest of the set is the reading's age.
        return Grid(max(self.ha.ts(e) for e in ids if e), power, phases, volts, battery)

    def solar(self) -> float | None:
        vals = [v for e in self.solar_ids if (v := self.ha.num(e)) is not None]
        # Some meters count production as negative; panels never consume more than standby.
        return abs(sum(vals)) if vals else None


class HomeWizardP1:
    """Local API v1 of the HomeWizard P1 meter. Enable 'Local API' in its app."""

    def __init__(self, http: aiohttp.ClientSession, host: str) -> None:
        self.http, self.url, self._last = http, f"http://{host}/api/v1/data", None

    async def poll(self) -> None:
        async with self.http.get(self.url, timeout=aiohttp.ClientTimeout(total=4)) as r:
            r.raise_for_status()
            d = await r.json(content_type=None)
        ph = [d.get(f"active_power_l{i}_w") for i in (1, 2, 3)]
        phases = tuple(float(p) for p in ph) if all(p is not None for p in ph) else None
        volts = tuple(float(d.get(f"active_voltage_l{i}_v") or VOLT) for i in (1, 2, 3))
        self._last = Grid(time.time(), float(d["active_power_w"]), phases, volts)

    def read(self) -> Grid | None:
        return self._last

    def solar(self) -> float | None:
        return None
