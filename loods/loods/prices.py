"""Hourly or quarter-hourly prices from Home Assistant, whatever integration supplies them."""

from __future__ import annotations

from datetime import datetime

from .ha import HAError, HomeAssistant

START = ("start", "start_time", "timestamp", "from", "time", "hour", "datetime", "startsAt", "start_timestamp")
VALUE = ("price", "value", "total", "price_per_kwh", "electricity_price", "price_ct_per_kwh", "tariff")


def _stamp(v) -> float | None:
    if isinstance(v, datetime):
        return v.timestamp()
    if isinstance(v, (int, float)):
        return float(v) / (1000 if v > 1e11 else 1)
    try:
        return datetime.fromisoformat(str(v).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def parse(obj, scale: float = 1.0) -> list[tuple[float, float, float]]:
    """Find every list of {time, price} rows in obj and return (start, end, euro per kWh)."""
    rows: dict[float, float] = {}

    def walk(x) -> None:
        if isinstance(x, dict):
            for v in x.values():
                walk(v)
        elif isinstance(x, list) and x and isinstance(x[0], dict):
            for r in x:
                a = next((_stamp(r[k]) for k in START if r.get(k) is not None), None)
                p = next((r[k] for k in VALUE if isinstance(r.get(k), (int, float))), None)
                if a is not None and p is not None:
                    rows[a] = float(p) * scale
        elif isinstance(x, list):
            for v in x:
                walk(v)

    walk(obj)
    keys = sorted(rows)
    if len(keys) < 2:
        return []
    gaps = sorted(b - a for a, b in zip(keys, keys[1:]))
    step = min(3600.0, max(900.0, gaps[len(gaps) // 2]))
    return [(k, min(k + step, n), rows[k]) for k, n in zip(keys, [*keys[1:], keys[-1] + step])]


def _scale(unit: str) -> float:
    u = (unit or "").lower()
    if "mwh" in u:
        return 0.001
    return 0.01 if u.startswith(("ct", "cent", "c€", "¢", "c/")) else 1.0


def candidates(ha: HomeAssistant) -> list[str]:
    """Sensors whose attributes carry a price list."""
    out = []
    for eid, st in ha.states.items():
        unit = st["a"].get("unit_of_measurement") or ""
        if eid.startswith("sensor.") and "wh" in unit.lower() and "/" in unit and len(parse(st["a"])) >= 12:
            out.append(eid)
    return out


async def fetch(ha: HomeAssistant, source: str) -> list[tuple[float, float, float]]:
    """source: a sensor entity id, or 'tibber' / 'energyzero' for the integration's own action."""
    if source.startswith("sensor."):
        a = (ha.states.get(source) or {}).get("a", {})
        return parse(a, _scale(a.get("unit_of_measurement") or ""))
    try:
        if source == "tibber":
            return parse(await ha.service("tibber", "get_prices", {}, response=True))
        if source == "energyzero":
            entries = await ha.call("config_entries/get", domain="energyzero")
            data = {"config_entry": entries[0]["entry_id"], "incl_vat": True}
            return parse(await ha.service("energyzero", "get_energy_prices", data, response=True))
    except (HAError, IndexError, KeyError):
        return []
    return []
