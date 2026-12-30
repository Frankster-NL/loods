"""Record one simulated day per mode with the real engine, for the browser preview."""

import asyncio
import json
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).parents[1] / "loods"))
from loods.demo import DemoCharger, DemoMeter
from loods.engine import Engine
from loods.sim import SimCar, SimWorld
from loods.store import Store

MID = datetime(2027, 4, 14, tzinfo=ZoneInfo("Europe/Amsterdam")).timestamp()


def diff(a, b):
    out = {}
    for k, v in b.items():
        if a.get(k) != v:
            out[k] = {x: y for x, y in v.items() if a[k].get(x) != y} if isinstance(v, dict) and isinstance(a.get(k), dict) and set(a[k]) == set(v) else v
    return out


async def day(mode, plan):
    h = 3600
    loads = [(MID + 7 * h, MID + 7.4 * h, 1, 1800), (MID + 17.6 * h, MID + 18.4 * h, 1, 3400), (MID + 17.8 * h, MID + 18.2 * h, 0, 2600)]
    w = SimWorld(MID + 6 * h, pv_peak=6800, clouds=0.42, seed=11, midnight=MID, loads=loads, base_load=380)
    e = Engine(Store(tempfile.mkdtemp()), None, None)
    e.meter, e.driver, e.clock = DemoMeter(w), DemoCharger(w), lambda: w.now
    e.s.update(armed=True, mode=mode)
    e.s["vehicle"]["capacity_kwh"] = 75
    e.s["plan"].update(enabled=plan, time="17:30", value=45, days=[0, 1, 2, 3, 4])
    e.s["price"].update({"import": 0.23, "export": 0.05})
    frames, last, n = [], {}, 0
    while w.now < MID + 22 * h:
        w.tick(5.0)
        if not w.car and w.now > MID + 8.5 * h:
            w.plug(SimCar(62))
        await e.tick()
        n += 1
        if n % 60 == 0:
            v = json.loads(json.dumps(e.view()))
            frames.append(diff(last, v))
            last = v
    e._close_minute()
    hist = [[round(x) for x in r] for r in e.store.history(26, w.now)]
    log = [x for x in e.store.events(400) if x["kind"] != "mode"]
    print(mode, plan, {k: round(v, 1) for k, v in w.totals.items()}, "relays", w.relay_ops, "peak A", [round(p, 1) for p in w.peak], "session", {k: round(v, 2) for k, v in e._session.items() if isinstance(v, float)})
    return {"frames": frames, "hist": hist, "log": log}


async def main(out):
    tracks = {}
    for mode, plan in (("solar", False), ("solar_min", False), ("fast", False), ("off", False), ("solar", True)):
        tracks[mode + ("+plan" if plan else "")] = await day(mode, plan)
    Path(out).write_text(json.dumps(tracks, separators=(",", ":")))
    print(Path(out).stat().st_size // 1000, "kB")


asyncio.run(main(sys.argv[1]))
