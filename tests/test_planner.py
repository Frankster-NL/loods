import random

from loods.planner import SLOT, make_plan
from loods.prices import parse

H = 3600.0
T0 = 1_780_000_200.0 - 1_780_000_200.0 % H


def hourly(vals, t0=T0):
    return [(t0 + i * H, t0 + (i + 1) * H, v) for i, v in enumerate(vals)]


def total(p):
    return sum(b - a for a, b in p.slots) / H


def test_picks_the_cheap_night():
    prices = hourly([0.35, 0.34, 0.30, 0.20, 0.12, 0.10, 0.11, 0.13, 0.28, 0.33])
    p = make_plan(T0, T0 + 10 * H, 22, 11, prices)
    assert p.slots == [(T0 + 4 * H, T0 + 6 * H)] or p.slots == [(T0 + 5 * H, T0 + 7 * H)]
    assert p.priced and p.feasible and p.cost < 22 * 0.12


def test_prefers_few_starts_over_tiny_savings():
    r = random.Random(4)
    prices = [(T0 + i * SLOT, T0 + (i + 1) * SLOT, 0.20 + r.uniform(-0.01, 0.01)) for i in range(48)]
    p = make_plan(T0, T0 + 12 * H, 33, 11, prices)
    assert len(p.slots) <= 3 and total(p) >= 3


def test_flat_tariff_charges_late_with_margin():
    p = make_plan(T0, T0 + 10 * H, 11, 11, hourly([0.25] * 10))
    (a, b), = p.slots
    assert b == T0 + 10 * H and 1.2 <= (b - a) / H <= 1.5


def test_too_little_time_starts_now_and_says_so():
    p = make_plan(T0, T0 + 1 * H, 30, 11)
    assert p.slots[0][0] == T0 and not p.feasible


def test_done_means_no_plan():
    assert not make_plan(T0, T0 + H, 0, 11).slots


def test_price_parser_shapes():
    tib = {"prices": {"Thuis": [{"start_time": f"2026-12-28T{h:02d}:00:00+01:00", "price": 0.2 + h / 100} for h in range(24)]}}
    assert len(parse(tib)) == 24 and parse(tib)[0][1] - parse(tib)[0][0] == H
    raw = {"raw_today": [{"start": f"2026-12-28T{h:02d}:{m:02d}:00+01:00", "end": "x", "value": 21.0} for h in range(24) for m in (0, 15, 30, 45)]}
    rows = parse(raw, 0.01)
    assert len(rows) == 96 and rows[0][1] - rows[0][0] == 900 and abs(rows[0][2] - 0.21) < 1e-9
    assert parse({"x": 1}) == []
