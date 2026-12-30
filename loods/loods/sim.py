"""A simulated house, sun, car and Go 2, quirks included. Drives the tests and demo mode."""

from __future__ import annotations

import random

from .model import VOLT, Charger, Command, Grid, Op


class SimCar:
    def __init__(self, need_kwh: float = 40.0, max_a: float = 16.0, phases: int = 3) -> None:
        self.need_kwh, self.max_a, self.phases = need_kwh, max_a, phases


class SimWorld:
    """Steps physical reality; `charger()` returns only what the cloud would have told us."""

    def __init__(
        self,
        start: float,
        pv_peak: float = 4500.0,
        clouds: float = 0.3,
        base_load: float = 350.0,
        seed: int = 1,
        l1_on: int = 0,
        cloud_lag: float = 4.0,
        telemetry: float = 360.0,
        midnight: float | None = None,
        loads: list[tuple[float, float, int, float]] | None = None,
    ) -> None:
        self.now = start
        self.midnight = midnight if midnight is not None else start - start % 86400
        self.pv_peak, self.clouds, self.base = pv_peak, clouds, base_load
        self.rng = random.Random(seed)
        self.l1_on, self.cloud_lag, self.telemetry = l1_on, cloud_lag, telemetry
        self.loads = loads or []  # (start, end, phase, watts)
        self.car: SimCar | None = None
        self.max_current, self.switch_current = 16.0, 0.0
        self.available = 25.0
        self.amps = 0.0
        self.ph = 3
        self.kwh = 0.0
        self.session = 0
        self.relay_ops = 0
        self.switched_under_load = 0
        self.stand_alone = False
        self.soft_start = True  # seen on a real Go 2: limit drops to 6 A for the first 30 s
        self._soft: tuple[float, float] | None = None
        self.offline = False
        self.queue: list[tuple[float, Command]] = []
        self.shade = 1.0
        self.commands: list[tuple[float, str, float]] = []
        self.totals = {"import": 0.0, "export": 0.0, "car": 0.0, "pv": 0.0}
        self.peak = [0.0, 0.0, 0.0]
        self._tele = ((0.0, 0.0, 0.0), 0.0, start, Op.DISCONNECTED, 0.0)
        self._start_at: float | None = None
        self._events: list[tuple[float, tuple]] = []

    # -- actions ------------------------------------------------------------

    def plug(self, car: SimCar) -> None:
        self.car, self.kwh, self.session, self.relay_ops = car, 0.0, self.session + 1, 0
        self._start_at = self.now + 8

    def unplug(self) -> None:
        self.car, self.amps = None, 0.0

    def send(self, c: Command) -> None:
        self.commands.append((self.now, c.kind, c.value))
        self.queue.append((self.now + self.cloud_lag, c))

    # -- physics --------------------------------------------------------------

    def pv(self) -> float:
        h = (self.now - self.midnight) / 3600 % 24
        x = (h - 13.3) / 6.2
        return max(0.0, self.pv_peak * (1 - x * x)) * self.shade if abs(x) < 1 else 0.0

    def op(self) -> Op:
        if not self.car:
            return Op.DISCONNECTED
        if self.amps > 0:
            return Op.CHARGING
        return Op.FINISHED if self.kwh >= self.car.need_kwh else Op.REQUESTING

    def tick(self, dt: float) -> None:
        self.now += dt
        if self.rng.random() < dt / 240:
            self.shade = 1.0 if self.rng.random() > self.clouds else self.rng.uniform(0.15, 0.7)
        for _, c in [q for q in self.queue if q[0] <= self.now]:
            if not self.stand_alone and not self.offline:
                if c.kind == "current":
                    self.max_current = c.value
                else:
                    self.switch_current = 32.0 if c.value == 1 else 0.0
        self.queue = [q for q in self.queue if q[0] > self.now]

        if self._soft and self.now >= self._soft[0]:
            if self.max_current == 6.0:
                self.max_current = self._soft[1]
            self._soft = None
        want_ph = 1 if self.switch_current >= 32 else 3
        limit = min(self.max_current, self.available)
        if self.amps > 0 and want_ph != self.ph:
            self.amps, self._start_at = 0.0, self.now + 15
            self.relay_ops += 1
            self.switched_under_load += 1
        if self.amps == 0:
            self.ph = want_ph
        can = self.car and self.kwh < self.car.need_kwh and limit >= 6
        if self.amps > 0 and not can:
            self.amps, self._start_at = 0.0, None
            self.relay_ops += 1
        elif can and self.amps == 0:
            if self._start_at is None:
                self._start_at = self.now + 8
            elif self.now >= self._start_at:
                self.amps, self._start_at = 6.0, None
                if self.soft_start and self.max_current > 6:
                    self._soft, self.max_current = (self.now + 30, self.max_current), 6.0
        if self.amps > 0:
            goal = min(limit, self.car.max_a)
            self.amps += max(-6 * dt, min(1.5 * dt, goal - self.amps))
            self.kwh += self.car_w() * dt / 3.6e6

        g = self.grid().power
        self.totals["import"] += max(0, g) * dt / 3.6e6
        self.totals["export"] += max(0, -g) * dt / 3.6e6
        self.totals["car"] += self.car_w() * dt / 3.6e6
        self.totals["pv"] += self.pv() * dt / 3.6e6
        self._report()

    def _lanes(self) -> list[int]:
        if self.amps <= 0:
            return []
        n = min(self.ph, self.car.phases)
        return [(self.l1_on + i) % 3 for i in range(n)]

    def car_w(self) -> float:
        return self.amps * VOLT * len(self._lanes())

    def grid(self) -> Grid:
        pv = self.pv() / 3
        w = [self.base * k - pv for k in (0.2, 0.5, 0.3)]
        for a, b, i, load in self.loads:
            if a <= self.now < b:
                w[i] += load
        for i in self._lanes():
            w[i] += self.amps * VOLT
        noise = [self.rng.gauss(0, 15) for _ in range(3)]
        w = [a + b for a, b in zip(w, noise)]
        self.peak = [max(p, x / VOLT) for p, x in zip(self.peak, w)]
        return Grid(self.now, sum(w), tuple(w))

    # -- the cloud's delayed view ------------------------------------------------

    def _report(self) -> None:
        cur = tuple(self.amps if i < len(self._lanes()) else 0.0 for i in range(3))
        last = self._events[-1][1] if self._events else self._tele
        big = abs(max(cur) - max(last[0])) > 3 or self.op() != last[3]
        if big or self.now - last[2] > self.telemetry:
            self._events.append((self.now + self.cloud_lag, (cur, self.car_w(), self.now, self.op(), self.kwh)))
        while self._events and self._events[0][0] <= self.now:
            self._tele = self._events.pop(0)[1]

    def charger(self) -> Charger:
        cur, power, ts, op, kwh = self._tele
        return Charger(
            online=not self.offline, op=op, currents=cur, power=power, measured_ts=ts,
            max_current=self.max_current, allocated=min(self.max_current, self.available),
            switch_current=self.switch_current, available=self.available, installation_max=25.0,
            session_id=f"sim-{self.session}" if self.car else "", session_kwh=kwh,
            can_switch=True, stop_limit=10, step=1.0,
        )
