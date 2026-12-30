"""Zaptec through the existing Home Assistant integration: no login needed here."""

from __future__ import annotations

import json
import time

from ..ha import BAD, HAError, HomeAssistant
from ..model import Charger, Command, Op
from .common import common_checks

OPS = {
    "disconnected": Op.DISCONNECTED, "connected_requesting": Op.REQUESTING,
    "connected_charging": Op.CHARGING, "connected_finished": Op.FINISHED,
}


class ZaptecHA:
    kind = "ha"

    def __init__(self, ha: HomeAssistant, charger_id: str) -> None:
        self.ha, self.id = ha, charger_id
        self.ids: dict[str, str] = {}
        self._measured, self._measured_ts = None, 0.0
        self.last_error = ""
        self._map()

    def _map(self) -> None:
        mine = [e for e in self.ha.entities if e.get("platform") == "zaptec"]
        by_uid = {(e["entity_id"].split(".")[0], str(e.get("unique_id"))): e for e in mine}
        want = {
            "info": ("binary_sensor", ""), "op": ("sensor", "_charger_operation_mode"), "power": ("sensor", "_total_charge_power"),
            "i1": ("sensor", "_current_phase1"), "i2": ("sensor", "_current_phase2"), "i3": ("sensor", "_current_phase3"),
            "allocated": ("sensor", "_charge_current_set"), "session_kwh": ("sensor", "_total_charge_power_session"),
            "online": ("binary_sensor", "_is_online"), "max": ("number", "_charger_max_current"),
            "meter": ("sensor", "_signed_meter_value_kwh"),
        }
        self.ids = {k: by_uid[(d, self.id + s)]["entity_id"] for k, (d, s) in want.items() if (d, self.id + s) in by_uid}
        dev = by_uid.get(("sensor", self.id + "_charger_operation_mode"), {}).get("device_id")
        parent = (self.ha.devices.get(dev or "") or {}).get("via_device_id")
        for e in mine:
            uid = str(e.get("unique_id"))
            if e.get("device_id") != parent:
                continue
            if e["entity_id"].startswith("number.") and uid.endswith("_three_to_one_phase_switch_current"):
                self.ids["switch"] = e["entity_id"]
            elif e["entity_id"].startswith("binary_sensor.") and "_" not in uid:
                self.ids["inst"] = e["entity_id"]

    def _attrs(self, key: str) -> dict:
        return (self.ha.states.get(self.ids.get(key, "")) or {}).get("a", {})

    @property
    def info(self) -> dict:
        a, inst = self._attrs("info"), self._attrs("inst")
        try:
            caps = json.loads(a.get("capabilities") or "{}")
        except ValueError:
            caps = {}
        return {
            "name": a.get("name") or "Zaptec", "model": "Go 2" if caps.get("ProductVariant") == "Go2" else caps.get("ProductVariant") or "Zaptec",
            "go2": caps.get("ProductVariant") == "Go2", "firmware": a.get("firmware_current_version"),
            "available_mode": inst.get("available_current_mode"), "max_phases": int(float(a.get("max_phases") or 3)),
            "native_ocpp": str(a.get("ocpp_native_connected")) == "1", "authentication": inst.get("authentication_type"),
        }

    async def poll(self) -> None:
        if self.ha.connected.is_set() and "op" not in self.ids:
            self._map()

    def read(self) -> Charger:
        n, a, inst = self.ha.num, self._attrs("info"), self._attrs("inst")
        op_state = (self.ha.states.get(self.ids.get("op", "")) or {}).get("s")
        currents = tuple(n(self.ids.get(k)) or 0.0 for k in ("i1", "i2", "i3"))
        power = n(self.ids.get("power")) or 0.0
        if (currents, power) != self._measured:
            stamps = [self.ha.ts(self.ids.get(k)) for k in ("i1", "i2", "i3", "power")]
            self._measured, self._measured_ts = (currents, power), max(stamps) or time.time()
        online = (self.ha.states.get(self.ids.get("online", "")) or {}).get("s") == "on"
        info, sid = self.info, str(a.get("session_identifier") or "")
        number = self._attrs("max")
        return Charger(
            online=online and self.ha.connected.is_set() and op_state not in BAD, op=OPS.get(op_state, Op.UNKNOWN),
            currents=currents, power=power, measured_ts=self._measured_ts, max_current=n(self.ids.get("max")),
            allocated=n(self.ids.get("allocated")), switch_current=n(self.ids.get("switch")),
            available=inst.get("available_current"), installation_max=inst.get("max_current"),
            session_id=sid, session_kwh=n(self.ids.get("session_kwh")) or 0.0,
            authorized=bool(a.get("charger_current_user_uuid") or sid) or op_state == "connected_charging",
            auth_required=bool(a.get("is_authorization_required") or a.get("authentication_required")),
            can_switch="switch" in self.ids and info["go2"] and info["available_mode"] in (0, None)
            and info["max_phases"] == 3 and not info["native_ocpp"],
            stop_limit=inst.get("property_session_max_stop_count"), step=float(number.get("step") or 1),
            meter_kwh=n(self.ids.get("meter")),
        )

    async def send(self, c: Command) -> None:
        key, value = ("max", c.value) if c.kind == "current" else ("switch", 32 if c.value == 1 else 0)
        if key not in self.ids:
            raise HAError(f"no entity for {c.kind}")
        await self.ha.service("number", "set_value", {"entity_id": self.ids[key], "value": value})

    def checks(self) -> list[dict]:
        return common_checks(self.read(), self.info)
