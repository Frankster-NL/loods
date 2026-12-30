"""Stand-ins for Home Assistant and the Zaptec cloud, shaped like the real ones."""

from __future__ import annotations

import json
import time
from datetime import UTC, datetime

from aiohttp import WSMsgType, web

CH, INST = "11111111-aaaa-4bbb-8ccc-000000000001", "22222222-aaaa-4bbb-8ccc-000000000002"


def ent(eid, uid, platform, device, state, **attrs):
    return {"entity_id": eid, "unique_id": uid, "platform": platform, "device_id": device, "disabled_by": None}, {"s": state, "a": attrs}


def house():
    """One home: HomeWizard P1, Zaptec Go 2, panels, a car, and a stale entry in the Energy dashboard."""
    w = {"device_class": "power", "unit_of_measurement": "W"}
    caps = json.dumps({"DeviceType": "Go", "ProductVariant": "Go2"})
    rows = [
        ent("sensor.p1_power", "HWE-P1_aabb_active_power_w", "homewizard", "p1", "420.0", **w),
        ent("sensor.p1_l1", "HWE-P1_aabb_active_power_l1_w", "homewizard", "p1", "20.0", **w),
        ent("sensor.p1_l2", "HWE-P1_aabb_active_power_l2_w", "homewizard", "p1", "300.0", **w),
        ent("sensor.p1_l3", "HWE-P1_aabb_active_power_l3_w", "homewizard", "p1", "100.0", **w),
        ent("sensor.p1_v1", "HWE-P1_aabb_active_voltage_l1_v", "homewizard", "p1", "236.0", device_class="voltage"),
        ent("sensor.p1_v2", "HWE-P1_aabb_active_voltage_l2_v", "homewizard", "p1", "236.0", device_class="voltage"),
        ent("sensor.p1_v3", "HWE-P1_aabb_active_voltage_l3_v", "homewizard", "p1", "238.0", device_class="voltage"),
        ent("sensor.p1_import_t1", "HWE-P1_aabb_total_power_import_t1_kwh", "homewizard", "p1", "100", device_class="energy"),
        ent("sensor.p1_import_t2", "HWE-P1_aabb_total_power_import_t2_kwh", "homewizard", "p1", "100", device_class="energy"),
        ent("sensor.old_solar_power", "old_solar", "template", None, "0", **w),
        ent("sensor.pv", "pv_w", "modbus", None, "-1500", **w),
        ent("sensor.car_soc", "vin_sensor_state_of_charge", "audiconnect", "car", "55", device_class="battery", unit_of_measurement="%"),
        ent("sensor.car_target_soc", "vin_sensor_target_state_of_charge", "audiconnect", "car", "100", unit_of_measurement="%"),
        ent("input_number.tariff", "tariff", "input_number", None, "0.25"),
        ent("binary_sensor.zap", CH, "zaptec", "zap", "on", capabilities=caps, max_phases="3", session_identifier="s-1",
            charger_current_user_uuid="nfc-x", is_authorization_required=True, firmware_current_version="3.3.0.0"),
        ent("binary_sensor.zap_online", CH + "_is_online", "zaptec", "zap", "on"),
        ent("sensor.zap_mode", CH + "_charger_operation_mode", "zaptec", "zap", "connected_charging"),
        ent("sensor.zap_power", CH + "_total_charge_power", "zaptec", "zap", "6900", **w),
        ent("sensor.zap_i1", CH + "_current_phase1", "zaptec", "zap", "10"),
        ent("sensor.zap_i2", CH + "_current_phase2", "zaptec", "zap", "10"),
        ent("sensor.zap_i3", CH + "_current_phase3", "zaptec", "zap", "10"),
        ent("sensor.zap_alloc", CH + "_charge_current_set", "zaptec", "zap", "9.984"),
        ent("sensor.zap_kwh", CH + "_total_charge_power_session", "zaptec", "zap", "3.2", unit_of_measurement="kWh"),
        ent("number.zap_max", CH + "_charger_max_current", "zaptec", "zap", "10.0", step=1.0, min=0, max=25),
        ent("binary_sensor.inst", INST, "zaptec", "inst", "on", available_current=14.0, max_current=25.0, available_current_mode=0,
            authentication_type="Ocpp", property_session_max_stop_count=10),
        ent("number.inst_available", INST + "_available_current", "zaptec", "inst", "14.0", step=1.0),
        ent("number.inst_switch", INST + "_three_to_one_phase_switch_current", "zaptec", "inst", "0.0", step=1.0),
    ]
    prefs = {"energy_sources": [
        {"type": "solar", "stat_energy_from": "sensor.pv_total", "stat_rate": "sensor.pv"},
        {"type": "grid", "stat_energy_from": "sensor.p1_import_t1", "stat_rate": "sensor.p1_power", "entity_energy_price": "input_number.tariff"},
        {"type": "grid", "stat_energy_from": "sensor.p1_import_t2", "stat_rate": "sensor.old_solar_power", "number_energy_price": 0.25},
    ]}
    devices = [{"id": "p1", "model": "Wi-Fi P1 Meter", "name": "P1"}, {"id": "zap", "model": "Zaptec Go2", "name": "Lader", "via_device_id": "inst"},
               {"id": "inst", "model": "Installation", "name": "Thuis"}, {"id": "car", "model": "car", "name": "Car"}]
    return [r[0] for r in rows], {r[0]["entity_id"]: r[1] for r in rows}, prefs, devices


class FakeHA:
    def __init__(self):
        self.entities, self.states, self.prefs, self.devices = house()
        self.calls, self.sockets = [], []
        self.app = web.Application()
        self.app.router.add_get("/api/websocket", self.ws)

    async def push(self, eid, state=None, **attrs):
        st = self.states[eid]
        if state is not None:
            st["s"] = str(state)
        st["a"].update(attrs)
        for ws, sid in self.sockets:
            await ws.send_json({"id": sid, "type": "event", "event": {"c": {eid: {"+": {"s": st["s"], "lu": time.time(), "a": attrs}}}}})

    async def ws(self, req):
        ws = web.WebSocketResponse()
        await ws.prepare(req)
        await ws.send_json({"type": "auth_required"})
        ok = (await ws.receive_json()).get("access_token") == "good"
        await ws.send_json({"type": "auth_ok" if ok else "auth_invalid"})
        if not ok:
            await ws.close()
            return ws
        async for m in ws:
            if m.type != WSMsgType.TEXT:
                break
            d = m.json()
            t, res = d["type"], None
            if t == "get_config":
                res = {"version": "2026.12.3", "time_zone": "Europe/Amsterdam", "language": "en-GB", "country": "NL"}
            elif t == "config/entity_registry/list":
                res = self.entities
            elif t == "config/device_registry/list":
                res = self.devices
            elif t == "energy/get_prefs":
                res = self.prefs
            elif t == "call_service":
                self.calls.append((d["domain"], d["service"], d["service_data"]))
                data = d["service_data"]
                if data.get("entity_id") in self.states:
                    await self.push(data["entity_id"], float(data["value"]))
            await ws.send_json({"id": d["id"], "type": "result", "success": True, "result": res})
            if t == "subscribe_entities":
                self.sockets.append((ws, d["id"]))
                now = time.time()
                await ws.send_json({"id": d["id"], "type": "event", "event": {"a": {k: {"s": v["s"], "a": v["a"], "lc": now} for k, v in self.states.items()}}})
        return ws


class FakeZaptec:
    """The documented REST endpoints, with the documented quirks."""

    def __init__(self):
        self.tokens = 0
        self.reject_next = 0
        self.log = []
        self.body_auth = []
        self.state = {-2: "1", 100: json.dumps({"ProductVariant": "Go2"}), 120: "0", 507: "9.9", 508: "9.9", 509: "9.8", 510: "16",
                      513: "6800", 520: "3", 553: "1.5", 708: "16", 710: "3", 721: "abc"}
        self.inst = {"Id": INST, "MaxCurrent": 25.0, "AvailableCurrentPhase1": 25.0, "AvailableCurrentPhase2": 25.0, "AvailableCurrentPhase3": 20.0,
                     "AvailableCurrentMode": 0, "ThreeToOnePhaseSwitchCurrent": 0.0, "PropertySessionMaxStopCount": 10}
        a = self.app = web.Application()
        a.router.add_post("/oauth/token", self.token)
        a.router.add_route("*", "/api/{tail:.*}", self.api)

    async def token(self, req):
        d = await req.post()
        if d.get("grant_type") != "password" or d.get("password") != "0secret":
            return web.json_response({"error": "invalid_grant"}, status=400)
        self.tokens += 1
        return web.json_response({"access_token": f"t{self.tokens}", "expires_in": 86399})

    async def api(self, req):
        if req.headers.get("Authorization") != f"Bearer t{self.tokens}":
            return web.Response(status=401)
        if self.reject_next:
            self.reject_next -= 1
            return web.Response(status=429, headers={"Retry-After": "0"})
        p, body = req.match_info["tail"], await req.json() if req.can_read_body else None
        self.log.append((req.method, p, body))
        if p == "chargers":
            return web.json_response({"Pages": 1, "Data": [{"Id": CH, "Name": "Oprit", "InstallationId": INST}]})
        if p == f"chargers/{CH}":
            return web.json_response({"Id": CH, "Name": "Oprit", "InstallationId": INST})
        if p == f"chargers/{CH}/state":
            ts = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f") + "0"
            return web.json_response([{"ChargerId": CH, "StateId": k, "ValueAsString": v, "Timestamp": ts} for k, v in self.state.items()])
        if p == f"installation/{INST}":
            return web.json_response(self.inst)
        if p == f"chargers/{CH}/update":
            self.state[510] = str(body["maxChargeCurrent"])
            return web.Response(status=200)
        if p == f"installation/{INST}/update":
            self.inst["ThreeToOnePhaseSwitchCurrent"] = body["threeToOnePhaseSwitchCurrent"]
            return web.Response(status=200)
        return web.Response(status=404)
