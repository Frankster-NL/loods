import asyncio
import json
import stat
import time

import aiohttp
import pytest
from aiohttp.test_utils import TestClient, TestServer
from fakes import CH, INST, FakeHA, FakeZaptec

from loods.chargers.zaptec_cloud import ZaptecCloud, ZaptecError
from loods.engine import BadInput, Engine
from loods.ha import HomeAssistant
from loods.model import Command, Op
from loods.store import Store
from loods.web import build


def arun(coro):
    return asyncio.run(coro)


class Rig:
    async def __aenter__(self):
        self.fake = FakeHA()
        self.server = TestServer(self.fake.app)
        await self.server.start_server()
        self.http = aiohttp.ClientSession()
        self.ha = HomeAssistant(str(self.server.make_url("/")).rstrip("/"), "good", self.http)
        self.task = asyncio.create_task(self.ha.run())
        await asyncio.wait_for(self.ha.connected.wait(), 5)
        await asyncio.sleep(0.05)
        self.engine = Engine(Store(self.tmp), self.http, self.ha)
        await self.engine.configure()
        return self

    def __init__(self, tmp):
        self.tmp = tmp

    async def __aexit__(self, *_):
        self.task.cancel()
        await self.http.close()
        await self.server.close()


def test_everything_is_found_without_configuration(tmp_path):
    async def go():
        async with Rig(tmp_path) as r:
            src = r.engine.s["source"]
            assert src["charger"] == {"type": "ha", "id": CH}
            assert src["grid"]["net"] == "sensor.p1_power"  # and not the stale solar sensor
            assert src["grid"]["phases"] == ["sensor.p1_l1", "sensor.p1_l2", "sensor.p1_l3"]
            assert src["grid"]["volts"][2] == "sensor.p1_v3"
            assert src["solar"] == ["sensor.pv"]
            assert src["soc"] == "sensor.car_soc"
            await r.engine.tick()
            v = r.engine.view()
            assert v["grid"]["w"] == 420 and v["solar_w"] == 1500  # sign corrected
            assert v["charger"]["go2"] and v["charger"]["can_switch"] and v["charger"]["available"] == 14
            assert v["tariff"][0] == 0.25
            assert v["warnings"] == []
            json.dumps(v)

    arun(go())


def test_observe_mode_never_writes_and_arming_does(tmp_path):
    async def go():
        async with Rig(tmp_path) as r:
            e = r.engine
            e.set_mode("off")
            for _ in range(3):
                await e.tick()
            assert r.fake.calls == [] and e.decision.reason == "off"
            await e.arm(True)
            assert e.s["original"] == {"max_current": 10.0, "switch_current": 0.0}
            assert e.tuning().max_a == 10  # the limit found on the charger is kept
            await e.tick()
            assert r.fake.calls == [("number", "set_value", {"entity_id": "number.zap_max", "value": 0})]
            await e.arm(False)
            assert r.fake.calls[-1][2] == {"entity_id": "number.zap_max", "value": 10.0}
            assert not e.s["armed"]

    arun(go())


def test_shutdown_does_not_strand_the_car(tmp_path):
    async def go():
        async with Rig(tmp_path) as r:
            await r.engine.tick()
            await r.engine.arm(True)
            r.engine.set_mode("off")
            await r.engine.tick()
            await r.engine.shutdown()
            assert r.fake.calls[-1][2]["value"] == 6

    arun(go())


def test_reconnects_after_home_assistant_restart(tmp_path):
    async def go():
        async with Rig(tmp_path) as r:
            for ws, _ in r.fake.sockets:
                await ws.close()
            r.fake.sockets.clear()
            await asyncio.sleep(0.1)
            assert r.engine.meter.read() is None  # no old data while disconnected
            await asyncio.wait_for(r.ha.connected.wait(), 5)

    arun(go())


def test_web_api(tmp_path):
    async def go():
        async with Rig(tmp_path) as r:
            await r.engine.tick()
            async with TestClient(TestServer(build(r.engine))) as c:
                h = {"X-Loods": "1"}
                assert (await c.get("/")).status == 200
                assert (await c.post("/api/mode", json={"mode": "fast"})).status == 403
                assert (await c.post("/api/mode", json={"mode": "fast"}, headers=h)).status == 200
                assert (await c.post("/api/mode", json={"mode": "warp"}, headers=h)).status == 400
                assert (await c.post("/api/control", json={"fuse_a": 500}, headers=h)).status == 400
                assert (await c.post("/api/control", json={"max_a": 13}, headers=h)).status == 200
                assert (await c.post("/api/plan", json={"enabled": True, "time": "07:15", "days": [0, 1, 2, 3, 4, 5, 6], "value": 25}, headers=h)).status == 200
                r.engine._last_plan = 0
                await r.engine.tick()
                s = await (await c.get("/api/state")).json()
                assert s["mode"] == "fast" and s["control"]["max_a"] == 13
                assert s["plan"]["need_kwh"] == pytest.approx(21.8, abs=0.1) and s["plan"]["slots"]
                res = await c.get("/api/events")
                assert (await res.content.readline()).startswith(b"data: {")
                assert (await c.get("/api/sessions.csv")).status == 200
            async with TestClient(TestServer(build(r.engine, password="x"))) as c:
                assert (await c.get("/api/state")).status == 401

    arun(go())


def test_secrets_file_is_private_and_not_exposed(tmp_path):
    async def go():
        async with Rig(tmp_path) as r:
            r.engine.s["source"]["charger"] = {"type": "cloud", "user": "me@example.com", "password": "0secret", "id": CH}
            r.engine.store.save()
            assert stat.S_IMODE((tmp_path / "settings.json").stat().st_mode) == 0o600
            assert "0secret" not in json.dumps(r.engine.view()) and "me@example.com" not in json.dumps(r.engine.view())

    arun(go())


async def cloud(password="0secret"):
    fake = FakeZaptec()
    server = TestServer(fake.app)
    await server.start_server()
    http = aiohttp.ClientSession()
    return fake, server, http, ZaptecCloud(http, "me@example.com", password, api=str(server.make_url("/")).rstrip("/"))


def test_cloud_driver_with_only_a_login():
    async def go():
        fake, server, http, z = await cloud()
        await z.poll()
        ch = z.read()
        assert z.last_error == "" and ch.online and ch.op == Op.CHARGING and ch.can_switch
        assert ch.currents == (9.9, 9.9, 9.8) and ch.available == 20 and ch.stop_limit == 10
        assert abs(ch.measured_ts - time.time()) < 5
        fake.reject_next = 1  # rate limited once
        await z.send(Command("phases", 1))
        await z.send(Command("current", 7.5))
        assert fake.inst["ThreeToOnePhaseSwitchCurrent"] == 32 and fake.state[510] == "7.5"
        fake.tokens += 1  # token revoked server side
        z._next = 0
        await z.poll()
        assert z.last_error == "" and z.read().max_current == 7.5
        await http.close()
        await server.close()

    arun(go())


def test_cloud_driver_wrong_password_is_reported_and_backs_off():
    async def go():
        fake, server, http, z = await cloud("wrong")
        await z.poll()
        assert z.last_error == "login_refused" and not z.read().online and z._next > time.time() + 20
        with pytest.raises(ZaptecError):
            await z.list_chargers()
        await http.close()
        await server.close()

    arun(go())


def test_bad_plan_time_is_refused(tmp_path):
    async def go():
        async with Rig(tmp_path) as r:
            with pytest.raises(BadInput):
                r.engine.set_plan({"time": "25:99"})

    arun(go())


assert INST
