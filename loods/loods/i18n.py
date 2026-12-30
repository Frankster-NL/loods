"""Texts outside the web page: Home Assistant entities and the CSV export.

The page has its own dictionary, because its sentences carry live numbers.
"""

from __future__ import annotations

LANGS = ("nl", "en")

MODES = {
    "nl": {"solar": "Alleen zon", "solar_min": "Zon plus minimum", "fast": "Snel", "off": "Uit"},
    "en": {"solar": "Sun only", "solar_min": "Sun plus minimum", "fast": "Fast", "off": "Off"},
}

ENTITIES = {
    "nl": {
        "mode": "Laadstand", "control": "Aan het roer", "plan": "Vertrekplan", "reason": "Status", "target": "Ingestelde stroom",
        "phases": "Fasen", "surplus": "Zonneoverschot", "car": "Laadvermogen (live schatting)",
        "solar_share": "Zonaandeel van de sessie", "relay": "Schakelingen over", "model": "Laadregelaar op zonnestroom",
    },
    "en": {
        "mode": "Mode", "control": "In control", "plan": "Departure plan", "reason": "Status", "target": "Target current",
        "phases": "Phases", "surplus": "Solar surplus", "car": "Charge power (live estimate)",
        "solar_share": "Session solar share", "relay": "Relay operations left", "model": "Solar charging pilot",
    },
}

REASONS = {
    "nl": {
        "starting": "Aan het opstarten", "no_charger": "Geen laadpaal gevonden", "charger_offline": "Laadpaal offline",
        "no_car": "Geen auto aan de lader", "needs_auth": "Wacht op laadpas", "meter_lost": "Geen meterdata", "off": "Uit",
        "car_finished": "Auto neemt geen stroom", "fuse_pause": "Pauze voor de hoofdzekering", "fuse_limited": "Snel, begrensd door de hoofdzekering",
        "fast": "Laadt snel", "plan": "Laadt volgens plan", "measuring": "Meet eerst het huis", "budget_spent": "Pauze tot loskoppelen",
        "starting_soon": "Genoeg zon, start zo", "waiting_sun": "Wacht op zon", "solar": "Laadt op zon",
        "solar_min": "Laadt, minimum of meer", "bridging": "Overbrugt een wolk", "switching": "Wisselt van fase",
    },
    "en": {
        "starting": "Starting up", "no_charger": "No charger found", "charger_offline": "Charger offline",
        "no_car": "No car plugged in", "needs_auth": "Waiting for card", "meter_lost": "No meter data", "off": "Off",
        "car_finished": "Car takes no power", "fuse_pause": "Paused for the main fuse", "fuse_limited": "Fast, held back by the main fuse",
        "fast": "Charging fast", "plan": "Charging on plan", "measuring": "Measuring the house", "budget_spent": "Paused until unplugged",
        "starting_soon": "Enough sun, starting soon", "waiting_sun": "Waiting for sun", "solar": "Charging on sun",
        "solar_min": "Charging, minimum or more", "bridging": "Bridging a cloud", "switching": "Switching phases",
    },
}

CSV = {
    "nl": ["start", "einde", "kWh", "kWh zon", "kWh net", "kosten EUR", "bespaard EUR", "schakelingen"],
    "en": ["start", "end", "kWh", "kWh solar", "kWh grid", "cost EUR", "saved EUR", "relay operations"],
}


def pick(chosen: str | None, ha_config: dict | None = None, tz: str = "") -> str:
    """The chosen language, else what the Home Assistant language, country or time zone suggests."""
    if chosen in LANGS:
        return chosen
    cfg = ha_config or {}
    if str(cfg.get("language") or "").lower().startswith("nl") or cfg.get("country") == "NL":
        return "nl"
    return "nl" if not cfg and tz == "Europe/Amsterdam" else "en"


def mode_code(text: str) -> str:
    """Accept a mode code or its name in any language."""
    for names in MODES.values():
        for code, name in names.items():
            if text.strip().lower() in (code, name.lower()):
                return code
    return text


def number(value: float, lang: str) -> str:
    text = f"{value:.2f}"
    return text.replace(".", ",") if lang == "nl" else text
