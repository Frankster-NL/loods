"""Work out which Home Assistant entities are the grid meter, sun, car and prices.

The Energy dashboard says which *meter* is the grid. Its power fields are not
trusted blindly: people leave old sensors there. So we go from the energy total to
the physical device that provides it, and take the live power from that device.
"""

from __future__ import annotations

import json
import re

from .ha import HAError, HomeAssistant

PHASE = re.compile(r"(?:_l|phase_?|_p)([123])(?:_|$)", re.I)
EXPORT = re.compile(r"export|return|deliver|produc|negative|teruglever|injection|feed_?in", re.I)
IMPORT = re.compile(r"import|usage|consum|positive|afname", re.I)
SKIP = re.compile(r"reactive|apparent|average|peak|demand|max|factor|forecast", re.I)
CARS = {
    "audiconnect", "vag_connect", "volkswagencarnet", "volkswagen_we_connect_id", "myskoda", "skodaconnect",
    "seatconnect", "cupra_we_connect", "tesla_fleet", "teslemetry", "tessie", "tesla_custom", "bmw_connected_drive",
    "kia_uvo", "renault", "volvo", "volvooncall", "polestar_api", "mbapi2020", "fordpass", "stellantis_vehicles",
    "nissan_leaf", "psa_car_controller", "toyota", "smarthashtag", "byd_vehicle", "xpeng",
}
SOC = re.compile(r"state_of_charge|(^|_)soc($|_)|battery_level|charge_level|batterypercent", re.I)


def _key(e: dict) -> str:
    return f"{e.get('unique_id') or ''} {e['entity_id'].split('.', 1)[1]}"


def _power_entities(ha: HomeAssistant, device_id: str) -> list[dict]:
    return [
        e for e in ha.entities
        if e.get("device_id") == device_id and e["entity_id"].startswith("sensor.") and not e.get("disabled_by")
        and ha.states.get(e["entity_id"], {}).get("a", {}).get("device_class") == "power" and not SKIP.search(_key(e))
    ]


def _phase(e: dict) -> int | None:
    for text in (str(e.get("unique_id") or ""), e["entity_id"]):
        if m := PHASE.search(text):
            return int(m[1]) - 1
    return None


def grid_from_device(ha: HomeAssistant, device_id: str) -> dict | None:
    """Map one meter device to net power, or import/export pairs, with phases if present."""
    out: dict = {"net": None, "imp": None, "exp": None, "phases": [None] * 3, "imp_phases": [None] * 3,
                 "exp_phases": [None] * 3, "volts": [None] * 3}
    for e in _power_entities(ha, device_id):
        key, i = _key(e), _phase(e)
        kind = "exp" if EXPORT.search(key) else "imp" if IMPORT.search(key) else "net"
        if i is None:
            out[kind] = out[kind] or e["entity_id"]
        else:
            slot = {"net": "phases", "imp": "imp_phases", "exp": "exp_phases"}[kind]
            out[slot][i] = out[slot][i] or e["entity_id"]
    for e in ha.entities:
        if e.get("device_id") == device_id and not e.get("disabled_by"):
            if ha.states.get(e["entity_id"], {}).get("a", {}).get("device_class") == "voltage":
                i = _phase(e)
                if i is not None and "sag" not in _key(e) and "swell" not in _key(e):
                    out["volts"][i] = out["volts"][i] or e["entity_id"]
    if not out["net"] and not (out["imp"] and out["exp"]):
        return None
    return {k: v for k, v in out.items() if v and (not isinstance(v, list) or all(v))}


async def find_grid(ha: HomeAssistant, prefs: dict) -> tuple[dict | None, dict]:
    reg = {e["entity_id"]: e for e in ha.entities}
    sources = [s for s in prefs.get("energy_sources", []) if s.get("type") == "grid"]
    price: dict = {}
    for s in sources:
        flows = [s, *s.get("flow_from", [])]
        for f in flows:
            dev = (reg.get(f.get("stat_energy_from") or "") or {}).get("device_id")
            found = grid_from_device(ha, dev) if dev else None
            if found:
                price = {
                    "entity": f.get("entity_energy_price"), "number": f.get("number_energy_price"),
                    "export_entity": f.get("entity_energy_price_export"), "export_number": f.get("number_energy_price_export"),
                }
                return found, price
    # No usable Energy dashboard: look for a P1 meter ourselves.
    for d in ha.devices.values():
        text = f"{d.get('model') or ''} {d.get('model_id') or ''} {d.get('name') or ''}".lower()
        if re.search(r"\bp1\b|hwe-p1|dsmr|smart meter|slimme meter|electricity meter", text):
            if found := grid_from_device(ha, d["id"]):
                return found, price
    return None, price


def find_solar(ha: HomeAssistant, prefs: dict) -> list[str]:
    reg, out = {e["entity_id"]: e for e in ha.entities}, []
    for s in prefs.get("energy_sources", []):
        if s.get("type") != "solar":
            continue
        eid = s.get("stat_rate")
        if eid not in ha.states:
            dev = (reg.get(s.get("stat_energy_from") or "") or {}).get("device_id")
            eid = next((e["entity_id"] for e in _power_entities(ha, dev)), None) if dev else None
        if eid and eid not in out:
            out.append(eid)
    return out


def find_battery(ha: HomeAssistant, prefs: dict) -> list[str]:
    return [s["stat_rate"] for s in prefs.get("energy_sources", [])
            if s.get("type") == "battery" and s.get("stat_rate") in ha.states]


def find_soc(ha: HomeAssistant) -> str | None:
    hits = []
    for e in ha.entities:
        if e.get("platform") in CARS and e["entity_id"].startswith("sensor.") and SOC.search(_key(e)):
            if "target" not in _key(e) and ha.num(e["entity_id"]) is not None:
                hits.append((0 if "state_of_charge" in _key(e) else 1, e["entity_id"]))
    return min(hits)[1] if hits else None


def find_chargers(ha: HomeAssistant) -> list[dict]:
    """Chargers known to the Zaptec integration, Go 2 first."""
    out = []
    for e in ha.entities:
        uid = str(e.get("unique_id") or "")
        if e.get("platform") != "zaptec" or not e["entity_id"].startswith("sensor.") or not uid.endswith("_charger_operation_mode"):
            continue
        dev = ha.devices.get(e.get("device_id") or "", {})
        info = next((x for x in ha.entities if x.get("platform") == "zaptec" and x.get("unique_id") == uid[: -len("_charger_operation_mode")]
                     and x["entity_id"].startswith("binary_sensor.")), None)
        attrs = ha.states.get(info["entity_id"], {}).get("a", {}) if info else {}
        try:
            variant = json.loads(attrs.get("capabilities") or "{}").get("ProductVariant", "")
        except ValueError:
            variant = ""
        model = dev.get("model") or variant
        out.append({"id": uid[: -len("_charger_operation_mode")], "name": dev.get("name_by_user") or dev.get("name") or "Zaptec",
                    "model": model, "go2": "go2" in f"{model}{variant}".lower().replace(" ", "")})
    return sorted(out, key=lambda c: not c["go2"])


async def discover(ha: HomeAssistant) -> dict:
    try:
        prefs = await ha.call("energy/get_prefs")
    except HAError:
        prefs = {}
    grid, price = await find_grid(ha, prefs or {})
    return {
        "chargers": find_chargers(ha), "grid": grid, "solar": find_solar(ha, prefs or {}),
        "battery": find_battery(ha, prefs or {}), "soc": find_soc(ha), "price": price,
    }
