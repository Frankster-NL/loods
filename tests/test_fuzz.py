"""Random days with random people: the promises must hold anyway."""

import random

import pytest

from loods.controller import Controller
from loods.model import Mode, Tuning
from loods.sim import SimCar, SimWorld

DAY = 1_780_000_000 - 1_780_000_000 % 86400


@pytest.mark.parametrize("seed", range(60))
def test_random_day(seed):
    r = random.Random(seed)
    loads = []
    for _ in range(10):
        a = DAY + r.uniform(6, 23) * 3600
        loads.append((a, a + r.uniform(120, 3600), r.randrange(3), r.choice([800, 2000, 3500])))
    w = SimWorld(DAY + 6 * 3600, pv_peak=r.choice([0, 3000, 6000, 9000]), clouds=r.random(), seed=seed, midnight=DAY,
                 loads=loads, l1_on=r.randrange(3), cloud_lag=r.uniform(1, 12))
    ctl, t, mode, boost = Controller(), Tuning(), Mode.SOLAR, False
    over = worst = hot = hottest = changes = 0
    off_since, plugged, seen = None, 0.0, 0
    while w.now < DAY + 24 * 3600:
        w.tick(5)
        if r.random() < 1 / 1500:
            w.unplug() if w.car else w.plug(SimCar(r.uniform(5, 60), r.choice([10, 16, 32]), r.choice([1, 3, 3])))
            changes, plugged = 0, w.now
        if w.switched_under_load > seen:
            # Only possible when somebody changes the mode in the seconds before the
            # cloud reports the car. Nothing on our side can see that.
            seen = w.switched_under_load
            assert w.now - plugged < 45
        if r.random() < 1 / 2000:
            mode, changes = r.choice(list(Mode)), changes + 1
        if r.random() < 1 / 2500:
            boost, changes = not boost, changes + 1
        if r.random() < 1 / 4000:
            w.max_current = r.choice([0.0, 10.0, 16.0])  # somebody else fiddles
            changes += 1
        if r.random() < 1 / 6000:
            ctl2 = Controller()  # restart
            ctl2.load(ctl.dump())
            ctl = ctl2
        g = w.grid()
        house = max(a - (w.amps if i in w._lanes() else 0) for i, a in enumerate(g.amps))
        over = over + 5 if max(g.amps) > 25.5 and house < 24 and w.amps else 0
        worst = max(worst, over)
        hot = hot + 5 if max(g.amps) > 30 and house < 24 and w.amps else 0
        hottest = max(hottest, hot)
        for c in ctl.step(w.now, mode, g, w.charger(), t, boost).commands:
            assert c.kind == "phases" and c.value in (1, 3) or c.value == 0 or 6 <= c.value <= t.max_a
            w.send(c)
        off = mode == Mode.OFF and not boost and w.car
        off_since = (off_since or w.now) if off else None
        if off_since and w.now - off_since > 240:
            assert w.amps == 0 or w.max_current == 0 or changes, (w.now - DAY) / 3600
        assert w.relay_ops <= 10 + 2 * changes
    # A fuse carries 1.2 times its rating for many minutes.
    assert hottest <= 45 and worst <= 90, (hottest, worst)
