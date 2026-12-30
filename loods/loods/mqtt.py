"""Publish Loods to Home Assistant through MQTT discovery: one device, a handful of entities."""

from __future__ import annotations

import asyncio
import json
import logging

import aiomqtt

from . import __version__, i18n
from .engine import BadInput, Engine

log = logging.getLogger("loods.mqtt")
BASE = "loods"


def discovery(lang: str) -> dict:
    """Names follow the language; entity ids do not, so automations survive a change."""
    names, modes = i18n.ENTITIES[lang], i18n.MODES[lang]

    def entity(platform, key, **kw):
        return {"p": platform, "unique_id": f"loods_{key}", "default_entity_id": f"{platform}.loods_{key}", "name": names[key], **kw}

    def sensor(key, field, **kw):
        return entity("sensor", key, value_template="{{ value_json.%s }}" % field, **kw)

    power = {"device_class": "power", "unit_of_measurement": "W", "state_class": "measurement"}
    return {
        "dev": {"ids": ["loods"], "name": "Loods", "mf": "Loods", "mdl": names["model"], "sw": __version__},
        "o": {"name": "loods", "sw": __version__},
        "state_topic": f"{BASE}/state", "availability_topic": f"{BASE}/online",
        "cmps": {
            "mode": entity("select", "mode", options=list(modes.values()), command_topic=f"{BASE}/mode/set",
                           value_template="{{ value_json.mode_name }}", icon="mdi:ev-station"),
            "control": entity("switch", "control", command_topic=f"{BASE}/armed/set",
                              value_template="{{ 'ON' if value_json.armed else 'OFF' }}", icon="mdi:ship-wheel"),
            "plan": entity("switch", "plan", command_topic=f"{BASE}/plan/set",
                           value_template="{{ 'ON' if value_json.plan else 'OFF' }}", icon="mdi:clock-end"),
            "reason": sensor("reason", "reason_name", icon="mdi:information-outline", json_attributes_topic=f"{BASE}/state",
                             json_attributes_template="{{ {'code': value_json.reason} | tojson }}"),
            "target": sensor("target", "target_a", device_class="current", unit_of_measurement="A", state_class="measurement"),
            "phases": sensor("phases", "phases", icon="mdi:sine-wave"),
            "surplus": sensor("surplus", "surplus_w", **power),
            "car": sensor("car", "car_w", **power),
            "solar_share": sensor("solar_share", "solar_pct", unit_of_measurement="%", icon="mdi:solar-power"),
            "relay": sensor("relay", "relay_left", icon="mdi:counter"),
        },
    }


def payload(e: Engine) -> str:
    v, s, lang = e.view(), e._session, e.lang
    share = round(100 * s["solar_kwh"] / s["kwh"]) if s and s["kwh"] > 0.05 else None
    (used, usable), code = v["charger"]["relay"], v["reason"]["code"]
    return json.dumps({
        "mode": v["mode"], "mode_name": i18n.MODES[lang][v["mode"]], "armed": v["armed"], "plan": v["plan"]["enabled"],
        "reason": code, "reason_name": i18n.REASONS[lang].get(code, code), "target_a": v["target"]["amps"], "phases": v["target"]["phases"],
        "surplus_w": v["surplus_w"], "car_w": v["car_w"], "solar_pct": share, "relay_left": max(0, usable - used)})


async def run(e: Engine, host: str, port: int = 1883, user: str | None = None, password: str | None = None) -> None:
    while True:
        try:
            will = aiomqtt.Will(f"{BASE}/online", "offline", qos=1, retain=True)
            async with aiomqtt.Client(host, port, username=user, password=password, will=will, identifier="loods") as c:
                await c.publish(f"{BASE}/online", "online", qos=1, retain=True)
                await c.subscribe(f"{BASE}/+/set", qos=1)
                log.info("Publishing to MQTT at %s", host)
                listen = asyncio.create_task(_listen(e, c))
                ev = asyncio.Event()
                e.listeners.add(ev)
                last = lang = ""
                try:
                    while not listen.done():
                        ev.clear()
                        if e.lang != lang:
                            lang = e.lang
                            await c.publish("homeassistant/device/loods/config", json.dumps(discovery(lang)), qos=1, retain=True)
                        if (text := payload(e)) != last:
                            last = text
                            await c.publish(f"{BASE}/state", text, retain=True)
                        await asyncio.sleep(5)
                        await asyncio.wait({asyncio.create_task(ev.wait()), listen}, timeout=60, return_when=asyncio.FIRST_COMPLETED)
                finally:
                    e.listeners.discard(ev)
                    listen.cancel()
        except aiomqtt.MqttError as err:
            log.warning("MQTT: %s; trying again in 30 s", err)
        await asyncio.sleep(30)


async def _listen(e: Engine, c: aiomqtt.Client) -> None:
    async for m in c.messages:
        if m.retain:
            continue  # a stale retained command must never move the charger
        what, text = str(m.topic).split("/")[1], (m.payload or b"").decode()
        try:
            if what == "mode":
                e.set_mode(i18n.mode_code(text))
            elif what == "plan":
                e.set_plan({"enabled": text == "ON"})
            elif what == "armed":
                await e.arm(text == "ON")
        except BadInput as err:
            log.warning("Ignored MQTT %s=%r (%s)", what, text, err)
