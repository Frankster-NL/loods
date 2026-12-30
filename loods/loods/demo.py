"""Demo mode: the real engine and controller against the simulated world, sped up."""

from __future__ import annotations

import time

from .engine import Engine
from .sim import SimCar, SimWorld


class DemoMeter:
    def __init__(self, w: SimWorld) -> None:
        self.w = w

    async def poll(self) -> None:
        return

    def read(self):
        return self.w.grid()

    def solar(self):
        return self.w.pv()


class DemoCharger:
    kind = "demo"
    last_error = ""
    info = {"name": "Zaptec", "model": "Go 2", "go2": True, "firmware": "demo", "available_mode": 0, "max_phases": 3, "native_ocpp": False}

    def __init__(self, w: SimWorld) -> None:
        self.w = w

    async def poll(self) -> None:
        return

    def read(self):
        return self.w.charger()

    async def send(self, c) -> None:
        self.w.send(c)

    def checks(self):
        from .chargers.common import common_checks

        return common_checks(self.read(), self.info)


def attach(e: Engine, speed: float = 60.0) -> SimWorld:
    """One real second is one simulated minute."""
    start = time.time()
    midnight = start - start % 86400
    w = SimWorld(midnight + 8 * 3600, pv_peak=6200, clouds=0.45, seed=5, midnight=midnight)
    w.plug(SimCar(45))
    e.meter, e.driver = DemoMeter(w), DemoCharger(w)
    e.s["armed"] = True
    e.clock = lambda: w.now
    tick = e.tick

    async def fast_tick() -> None:
        for _ in range(int(speed * 0.4 / 5) or 1):
            w.tick(5.0)
            await tick()
        e.wake.set()

    async def nothing() -> None:
        return

    e.tick, e.configure = fast_tick, nothing
    return w
