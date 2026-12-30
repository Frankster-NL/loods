import pytest

from loods.controller import Controller
from loods.model import Mode, Op, Tuning
from loods.sim import SimCar, SimWorld

DAY = 1_780_000_000 - 1_780_000_000 % 86400


def run(world, hours, mode=Mode.SOLAR, tuning=None, ctl=None, boost=None, hook=None, dt=5.0, dry=False):
    ctl, t = ctl or Controller(), tuning or Tuning()
    log, end, last = [], world.now + hours * 3600, None
    while world.now < end:
        world.tick(dt)
        if hook:
            hook(world)
        d = ctl.step(world.now, mode, world.grid(), world.charger(), t, bool(boost and boost(world.now)), dry)
        if not dry:
            for c in d.commands:
                world.send(c)
        if d.reason != last:
            log.append((round((world.now - world.midnight) / 3600, 2), d.reason, d.amps, d.phases))
            last = d.reason
    return ctl, log


def world(hour=8.0, **kw):
    return SimWorld(DAY + hour * 3600, midnight=DAY, **kw)


def test_plug_in_without_sun_never_starts_at_full_power():
    w = world(20, seed=3)
    run(w, 0.2)
    w.plug(SimCar())
    peak = []
    run(w, 1, hook=lambda s: peak.append(s.car_w()))
    assert max(peak) <= 6 * 230 + 1
    assert w.op() != Op.CHARGING
    assert w.totals["car"] < 0.15


def test_sunny_day_charges_almost_only_solar():
    w = world(7, pv_peak=6500, clouds=0.0)
    run(w, 0.1)
    w.plug(SimCar(60))
    run(w, 13)
    assert w.totals["car"] > 0.75 * w.totals["pv"]
    assert w.totals["import"] < 0.12 * w.totals["car"] + 0.35 * 13
    assert w.switched_under_load == 0
    assert w.relay_ops <= 4


@pytest.mark.parametrize("seed", range(12))
def test_cloudy_day_stays_inside_relay_budget(seed):
    w = world(7, pv_peak=5500, clouds=0.75, seed=seed)
    run(w, 0.1)
    w.plug(SimCar(60))
    ctl, _ = run(w, 13)
    assert w.relay_ops <= 9  # installation limit is 10
    assert w.switched_under_load == 0
    assert abs(ctl.ops - w.relay_ops) <= 1


def longest(flags, dt=5):
    best = cur = 0
    for f in flags:
        cur = cur + dt if f else 0
        best = max(best, cur)
    return best


def test_fuse_guard_holds_when_the_oven_turns_on():
    """22 A of cooking next to the car: a fuse carries 1.2 times its rating for minutes, not more."""
    t0 = DAY + 20 * 3600
    loads = [(t0 + 1800, t0 + 3600, 1, 3600), (t0 + 2000, t0 + 3600, 1, 1400)]
    w = world(20, pv_peak=0, loads=loads)
    run(w, 0.05, Mode.FAST)
    w.plug(SimCar(60))
    amps = []
    run(w, 2, Mode.FAST, hook=lambda s: amps.append(max(s.grid().amps)))
    assert longest(a > 30 for a in amps) <= 15
    assert longest(a > 25.3 for a in amps) <= 60
    assert w.totals["car"] > 14


def test_phase_switch_order_is_pause_switch_resume():
    w = world(9, pv_peak=7000, clouds=0)
    run(w, 0.1)
    w.plug(SimCar(60))
    run(w, 5)
    kinds = [(k, v) for _, k, v in w.commands]
    i = max(n for n, c in enumerate(kinds) if c == ("phases", 3))
    assert kinds[i - 1] == ("current", 0.0)
    assert kinds[i + 1][0] == "current" and kinds[i + 1][1] >= 6
    assert w.ph == 3


def test_car_limit_is_learned_and_no_windup():
    w = world(9, pv_peak=9000, clouds=0)
    run(w, 0.1)
    w.plug(SimCar(60, max_a=10))
    ctl, _ = run(w, 4)
    assert ctl.car_limit == 10


def test_single_phase_car_is_not_switched_up_once_known():
    w = world(9, pv_peak=9000, clouds=0)
    run(w, 0.1, Mode.FAST)
    w.plug(SimCar(60, phases=1))
    ctl, _ = run(w, 0.5, Mode.FAST)
    assert ctl.car_phases == 1
    w.commands.clear()
    run(w, 3, Mode.SOLAR, ctl=ctl)
    assert ("phases", 3) not in [(k, v) for _, k, v in w.commands]
    assert w.amps >= 14


def test_learns_which_grid_phase_the_car_uses():
    w = world(8, pv_peak=5000, clouds=0, l1_on=1)
    ctl = Controller()
    run(w, 0.1, ctl=ctl)
    for _ in range(3):
        w.plug(SimCar(1.0))
        run(w, 1.5, ctl=ctl)
        w.unplug()
        run(w, 0.1, ctl=ctl)
    assert ctl.single_phase == 1


def test_meter_loss_drops_to_minimum():
    w = world(20, pv_peak=0)
    run(w, 0.05, Mode.FAST)
    w.plug(SimCar(60))
    ctl, _ = run(w, 0.5, Mode.FAST)
    old = w.grid()
    for _ in range(30):
        w.tick(5)
        for c in ctl.step(w.now, Mode.FAST, old, w.charger(), Tuning()).commands:
            w.send(c)
    assert w.max_current == 6


def test_ignored_commands_are_noticed():
    w = world(20, pv_peak=0)
    w.stand_alone = True
    w.plug(SimCar(60))
    ctl, _ = run(w, 1, Mode.SOLAR_MIN)
    assert ctl.not_following


def test_dry_run_sends_nothing():
    w = world(9, pv_peak=6000, clouds=0)
    w.plug(SimCar(20))
    run(w, 2, dry=True)
    assert not w.commands


def test_off_means_off_and_fast_is_immediate():
    w = world(20, pv_peak=0)
    run(w, 0.05)
    w.plug(SimCar(60))
    ctl, _ = run(w, 0.3, Mode.OFF)
    assert w.amps == 0
    run(w, 0.04, Mode.FAST, ctl=ctl)
    assert w.amps > 10 and w.ph == 3


def test_solar_share_half_starts_earlier():
    got = []
    for share in (100, 50):
        w = world(7, pv_peak=2200, clouds=0)
        run(w, 0.1, tuning=Tuning(solar_share=share))
        w.plug(SimCar(60))
        run(w, 13, tuning=Tuning(solar_share=share))
        got.append(w.totals["car"])
    assert got[1] > got[0] * 1.2


def test_a_foreign_write_is_noticed_and_corrected():
    w = world(20, pv_peak=0)
    run(w, 0.05)
    w.plug(SimCar(60))
    ctl, _ = run(w, 0.5)
    assert w.max_current == 0
    before = w.totals["car"]
    for i in range(3):  # a provider's schedule raises the limit behind our back
        w.max_current = 10.0
        run(w, 0.25, ctl=ctl)
        assert w.max_current == 0, i
    assert ctl.overridden(w.now)
    assert w.totals["car"] - before < 0.5


@pytest.mark.parametrize("lag", [2, 4, 8, 12])
@pytest.mark.parametrize("margin", [1.0, 3.0, 8.0])
def test_a_car_that_starts_is_not_mistaken_for_house_load(lag, margin):
    """From a first real session: the P1 meter saw the car seconds before Zaptec reported it."""
    w = world(20, pv_peak=0, base_load=1700, cloud_lag=lag)
    w.available = 14.0
    t = Tuning(max_a=14, fuse_margin_a=margin)
    ctl, _ = run(w, 0.1, Mode.FAST, t)
    w.commands.clear()
    w.plug(SimCar(60))
    run(w, 0.3, Mode.FAST, t, ctl)
    assert ("current", 0.0) not in [(k, v) for _, k, v in w.commands]
    assert w.amps >= 12


def test_house_load_before_the_car_starts_still_counts():
    t0 = DAY + 20 * 3600
    w = world(20, pv_peak=0, loads=[(t0 + 300, t0 + 7200, 0, 3000)])
    ctl, _ = run(w, 0.15, Mode.FAST)
    w.plug(SimCar(60))
    peak = []
    run(w, 0.2, Mode.FAST, ctl=ctl, hook=lambda s: peak.append(max(s.grid().amps)))
    over = [p for p in peak if p > 25]
    assert len(over) * 5 <= 20


def test_returns_to_the_full_limit_after_a_dip():
    t0 = DAY + 20 * 3600
    w = world(20, pv_peak=0, loads=[(t0 + 1200, t0 + 1500, 1, 2240)])
    w.available = 14.0
    ctl, _ = run(w, 0.05, Mode.FAST)
    w.plug(SimCar(60))
    run(w, 0.35, Mode.FAST, ctl=ctl)
    assert w.max_current == 13
    run(w, 0.3, Mode.FAST, ctl=ctl)
    assert w.max_current == 14


def test_short_kitchen_peaks_throttle_but_do_not_pause():
    """From a real day: a boiling-water tap switches 2.2 kW on for half a minute, over and over."""
    t0 = DAY + 20 * 3600
    taps = [(t0 + 900 + i * 420, t0 + 930 + i * 420, 0, 2200) for i in range(20)]
    w = world(20, pv_peak=0, base_load=900, loads=taps)
    w.available = 14.0
    t = Tuning(max_a=14, fuse_margin_a=8)
    ctl, _ = run(w, 0.05, Mode.FAST, t)
    w.plug(SimCar(80))
    seen = []
    run(w, 2.5, Mode.FAST, t, ctl, hook=lambda s: seen.append((max(s.grid().amps), s.amps)))
    assert w.relay_ops == 0  # never opened under way
    assert max(a for a, _ in seen) <= 25
    assert min(amps for _, amps in seen[120:]) >= 6


def test_a_long_overload_pauses_once_and_resumes():
    t0 = DAY + 20 * 3600
    w = world(20, pv_peak=0, loads=[(t0 + 1200, t0 + 3000, 1, 5000)])
    ctl, _ = run(w, 0.05, Mode.FAST)
    w.plug(SimCar(80))
    amps = []
    run(w, 2, Mode.FAST, ctl=ctl, hook=lambda s: amps.append(max(s.grid().amps)))
    assert longest(a > 25.3 for a in amps) <= 60
    assert w.relay_ops == 1  # one pause
    assert w.amps > 12


def test_an_outdated_cloud_value_changes_nothing():
    """Seen on a real Go 2: for up to 40 s the cloud says 'finished, 0 A' about a charging car."""
    from dataclasses import replace

    w = world(20, pv_peak=0)
    ctl, _ = run(w, 0.05, Mode.FAST)
    w.plug(SimCar(80))
    run(w, 0.3, Mode.FAST, ctl=ctl)
    w.commands.clear()
    until = w.now + 40
    while w.now < until:
        w.tick(5)
        ch = replace(w.charger(), op=Op.FINISHED, currents=(0.0, 0.0, 0.0), power=0.0, max_current=0.0)
        for c in ctl.step(w.now, Mode.FAST, w.grid(), ch, Tuning()).commands:
            w.send(c)
    run(w, 0.1, Mode.FAST, ctl=ctl)
    assert not [v for _, k, v in w.commands if k == "current" and v < 14]
    assert w.amps >= 14
