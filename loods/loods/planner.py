"""Departure planning: which quarter-hours to charge in, given prices or none."""

from __future__ import annotations

import math
from dataclasses import dataclass, field

SLOT = 900.0


@dataclass(slots=True)
class Plan:
    slots: list[tuple[float, float]] = field(default_factory=list)  # merged (start, end)
    energy_kwh: float = 0.0
    cost: float | None = None
    feasible: bool = True
    priced: bool = False

    def active(self, now: float) -> bool:
        return any(a <= now < b for a, b in self.slots)

    @property
    def next_start(self) -> float | None:
        return self.slots[0][0] if self.slots else None


def price_at(prices: list[tuple[float, float, float]], ts: float) -> float | None:
    for start, end, value in prices:
        if start <= ts < end:
            return value
    return None


def make_plan(
    now: float,
    departure: float,
    energy_kwh: float,
    power_kw: float,
    prices: list[tuple[float, float, float]] | None = None,
    charging: bool = False,
    start_penalty: float = 0.03,
) -> Plan:
    """Cheapest set of quarter-hours that delivers energy_kwh before departure.

    Every extra start costs start_penalty euro in the comparison, which keeps the
    plan in a few long blocks: each start uses up relay operations of the charger.
    Without prices (or a flat tariff) the plan is one block, as late as is safe,
    so any sun before that still counts.
    """
    if energy_kwh <= 0.05 or departure <= now:
        return Plan()
    hours = energy_kwh / max(power_kw, 0.1)
    if now + hours * 3600 >= departure - SLOT:
        return Plan([(now, departure)], energy_kwh, None, now + hours * 3600 <= departure)

    first = math.floor(now / SLOT) * SLOT
    grid = [first + i * SLOT for i in range(math.ceil((departure - first) / SLOT))]
    grid = [s for s in grid if s + SLOT <= departure + 1]
    value = [price_at(prices, max(s, now) + 1) for s in grid] if prices else []
    known = [v for v in value if v is not None]

    if not known or max(known) - min(known) < 0.005:
        margin = min(1800.0, max(SLOT, hours * 3600 * 0.15))
        start = max(now, departure - margin - hours * 3600)
        cost = known[0] * energy_kwh if known else None
        return Plan([(start, departure)], energy_kwh, cost, True, bool(known))

    # Hours without a published price count as the dearest known one.
    value = [max(known) if v is None else v for v in value]
    need = min(len(grid), math.ceil(hours * 3600 / SLOT + (1 if grid[0] < now else 0)))
    per_slot = power_kw * SLOT / 3600
    inf = float("inf")
    # best[k][on]: lowest cost with k slots chosen so far; keep choices for the way back.
    best = [[inf, inf] for _ in range(need + 1)]
    best[0][1 if charging else 0] = 0.0
    back = []
    for v in value:
        nxt = [[inf, inf] for _ in range(need + 1)]
        came = [[0, 0] for _ in range(need + 1)]
        for k in range(need + 1):
            came[k][0] = 0 if best[k][0] <= best[k][1] else 1
            nxt[k][0] = min(best[k])
            if k:
                stay, start = best[k - 1][1], best[k - 1][0] + start_penalty
                came[k][1] = 1 if stay <= start else 0
                nxt[k][1] = min(stay, start) + v * per_slot
        best = nxt
        back.append(came)
    on, k, chosen = (0 if best[need][0] <= best[need][1] else 1), need, []
    for i in range(len(value) - 1, -1, -1):
        prev = back[i][k][on]
        if on:
            chosen.append(i)
            k -= 1
        on = prev
    chosen.reverse()
    slots: list[tuple[float, float]] = []
    for i in chosen:
        a, b = grid[i], grid[i] + SLOT
        if slots and abs(slots[-1][1] - a) < 1:
            slots[-1] = (slots[-1][0], b)
        else:
            slots.append((max(a, now), b))
    cost = energy_kwh * sum(value[i] for i in chosen) / len(chosen)
    return Plan(slots, energy_kwh, cost, True, True)
