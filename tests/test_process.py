"""The real program, start to finish: Home Assistant, a real MQTT broker, SIGTERM."""

import asyncio
import json
import os
import shutil
import signal
import socket
import sys

import aiohttp
import aiomqtt
import pytest
from aiohttp.test_utils import TestServer
from fakes import FakeHA


def port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.mark.skipif(not shutil.which("mosquitto") and not os.path.exists("/usr/sbin/mosquitto"), reason="needs mosquitto")
def test_whole_program(tmp_path):
    async def go():
        fake = FakeHA()
        server = TestServer(fake.app)
        await server.start_server()
        mq, web = port(), port()
        conf = tmp_path / "m.conf"
        conf.write_text(f"listener {mq} 127.0.0.1\nallow_anonymous true\n")
        broker = await asyncio.create_subprocess_exec(shutil.which("mosquitto") or "/usr/sbin/mosquitto", "-c", str(conf), stderr=asyncio.subprocess.DEVNULL)
        env = {**os.environ, "HA_URL": str(server.make_url("/")), "HA_TOKEN": "good", "MQTT_HOST": "127.0.0.1", "MQTT_PORT": str(mq)}
        env.pop("SUPERVISOR_TOKEN", None)
        proc = await asyncio.create_subprocess_exec(sys.executable, "-m", "loods", "--data", str(tmp_path / "d"), "--port", str(web), env=env)
        try:
            async with aiohttp.ClientSession() as http:
                for _ in range(60):
                    await asyncio.sleep(0.25)
                    try:
                        async with http.get(f"http://127.0.0.1:{web}/api/state") as r:
                            v = await r.json()
                        if v["charger"].get("go2"):
                            break
                    except aiohttp.ClientError:
                        continue
                assert v["charger"]["go2"] and not v["armed"] and v["grid"]["w"] == 420

                async with aiomqtt.Client("127.0.0.1", mq) as c:
                    await c.subscribe("homeassistant/device/loods/config")
                    await c.subscribe("loods/state")
                    seen = {}

                    async def listen():
                        async for m in c.messages:
                            seen[str(m.topic)] = json.loads(m.payload)
                            if len(seen) == 2 and seen["loods/state"]["mode"] == "off" and seen["loods/state"]["armed"]:
                                return

                    task = asyncio.create_task(listen())
                    await asyncio.sleep(1)
                    await c.publish("loods/mode/set", "Uit")  # the Dutch option name, as Home Assistant sends it
                    await c.publish("loods/armed/set", "ON")
                    await asyncio.wait_for(task, 20)
                conf = seen["homeassistant/device/loods/config"]["cmps"]
                assert conf["mode"]["name"] == "Laadstand" and "Alleen zon" in conf["mode"]["options"]
                assert conf["mode"]["default_entity_id"] == "select.loods_mode"
                assert seen["loods/state"]["mode_name"] in conf["mode"]["options"]
                for _ in range(40):
                    if fake.calls:
                        break
                    await asyncio.sleep(0.25)
                assert fake.calls[0][2] == {"entity_id": "number.zap_max", "value": 0}

            proc.send_signal(signal.SIGTERM)
            assert await asyncio.wait_for(proc.wait(), 12) == 0
            assert fake.calls[-1][2] == {"entity_id": "number.zap_max", "value": 6.0}  # not left at 0 A
        finally:
            if proc.returncode is None:
                proc.kill()
            broker.terminate()
            await broker.wait()
            await server.close()

    asyncio.run(go())
