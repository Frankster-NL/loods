"""The control loop, free of I/O so every rule can be tested.

Three facts about the Zaptec Go 2 drive the design:

1. Its cloud telemetry is slow. While charging steadily, power is refreshed about
   every six minutes. A P1 meter reports every few seconds. So the grid meter is
   the truth, and the car's own draw is *predicted* from the last command until
   fresh telemetry confirms or corrects it.
2. Its relays allow 20 switching operations per charging session, and some
   installations are set lower. Every pause and phase switch is counted, and the
   controller gets more patient as the budget runs out.
3. A phase switch must never be combined with raising the current, or the car may
   start at full power. Order is always: pause, switch, resume.
"""

from __future__ import annotations

import math
from collections import deque
from statistics import median

from .model import VOLT, Charger, Command, Decision, Grid, Mode, Op, Tuning

SETTLE_STEP = 25.0  # seconds until the meter reflects a change of current
SETTLE_START = 45.0  # ... or a start, stop or phase switch
STALE_AFTER = 420.0  # telemetry repeats about every 6 min; after this, believe it
START_TIMEOUT = 180.0


class Controller:
    def __init__(self) -> None:
        self.cmd_a: float | None = None
        self.cmd_ph = 3
        self.cmd_ts = 0.0
        self.settle_until = 0.0
        self.last_phase_ts = 0.0
        self.last_cut_ts = 0.0
        self.ops = 0
        self.session = ""
        self.car_limit: float | None = None  # amps the car actually takes
        self.car_phases = 3
        self.phase_votes = [0, 0, 0]
        self.net: deque = deque(maxlen=400)  # (ts, watts of house minus solar)
        self.raw: deque = deque(maxlen=60)  # (ts, watts, amps per phase, car amps the cloud reported)
        self._since: dict[str, float] = {}
        self._pre: tuple | None = None
        self._last_mode: Mode | None = None
        self._last_boost = False
        self._resume_ph: int | None = None
        self._switch_ready = 0.0
        self._probed = True
        self._probe_ts = 0.0
        self._probe_a = 0.0
        self._was_charging = False
        self._dry = False
        self._loaded = False
        self.not_following = False
        self._overrides: deque = deque(maxlen=10)
        self._confirmed = True  # the charger has reported our last value back
        self._ignored = 0
        self.car = 0.0  # amps per phase the car takes, followed on the meter
        self._synced = False
        self._doubt: float | None = None  # since when cloud and meter disagree
        self._was_a = 0.0  # our value before the last command
        self._room: deque = deque(maxlen=20)  # (ts, amps the car could have had, busiest phase without the car)
        self._fuse_paused = False

    # -- persistence: the relay budget must survive a restart ------------------

    def dump(self) -> dict:
        return {
            "session": self.session,
            "ops": self.ops,
            "last_phase_ts": self.last_phase_ts,
            "phase_votes": self.phase_votes,
        }

    def load(self, data: dict) -> None:
        self.session = data.get("session", "")
        self.ops = int(data.get("ops", 0))
        self.last_phase_ts = float(data.get("last_phase_ts", 0))
        self.phase_votes = list(data.get("phase_votes", [0, 0, 0]))[:3]

    # -- small helpers ---------------------------------------------------------

    def _held(self, now: float, key: str, cond: bool, delay: float) -> tuple[bool, float]:
        """True once cond has held for delay seconds; also the seconds still to go."""
        if not cond:
            self._since.pop(key, None)
            return False, delay
        start = self._since.setdefault(key, now)
        return now - start >= delay, max(0.0, delay - (now - start))

    @property
    def single_phase(self) -> int | None:
        """Grid phase (0-2) the charger's L1 is wired to, once seen twice."""
        best = max(range(3), key=lambda i: self.phase_votes[i])
        rest = sum(self.phase_votes) - self.phase_votes[best]
        return best if self.phase_votes[best] >= 2 and self.phase_votes[best] > 2 * rest else None

    def _phases_used(self, ph: int) -> int:
        return min(ph, self.car_phases)

    def budget(self, ch: Charger, t: Tuning) -> tuple[int, int]:
        limit = min(t.ops_limit, ch.stop_limit or t.ops_limit)
        return self.ops, max(1, limit - t.ops_reserve)

    # -- estimating what the car draws right now -------------------------------

    def _follow(self, now: float, ch: Charger) -> None:
        """Follow a two- or three-phase car on the meter, reading by reading.

        A car changes evenly on its phases, almost every appliance on just one. So the
        middle one of the three changes is the car. Zaptec's own figures come seconds to a
        minute later, sometimes fall back to an old value, and only serve to stay calibrated.
        """
        told = max(ch.currents) if ch.op == Op.CHARGING else 0.0
        if not self._synced:
            self.car, self._synced = told, True
        elif len(self.raw) > 1 and self.raw[-1][2] and self.raw[-2][2]:
            change = sorted(a - b for a, b in zip(self.raw[-1][2], self.raw[-2][2]))[1]
            if abs(change) > 0.8:
                self.car = max(0.0, self.car + change)
        top = max(self.cmd_a or 0.0, self._was_a if now - self.cmd_ts < 20 else 0.0) + 0.5
        if self.car > top >= told:
            self.car = top if self.cmd_a else 0.0
        if abs(told - self.car) <= 1.5:
            self.car, self._doubt = told, None
        else:
            self._doubt = self._doubt or now
            if now - self._doubt > 90 and now - self.cmd_ts > 60:
                self.car, self._doubt = told, None

    def _draw(self, now: float, ch: Charger, grid: Grid | None) -> tuple[float, float, float]:
        cmd, n = self.cmd_a or 0.0, self._phases_used(self.cmd_ph)
        if n > 1 and grid and grid.amps:
            return tuple(self.car if i < n else 0.0 for i in range(3))
        fresh = ch.measured_ts > self.cmd_ts + 8 or now - self.cmd_ts > STALE_AFTER
        if fresh:
            told = ch.currents if ch.op == Op.CHARGING else (0.0, 0.0, 0.0)
            seen = self._seen_on_meter(now, ch, max(told))
            return told if seen is None else tuple(seen if i < self._phases_used(self.cmd_ph) else 0.0 for i in range(3))
        expect = min(cmd, self.car_limit or cmd)
        predicted = tuple(expect if i < n else 0.0 for i in range(3))
        if ch.op == Op.CHARGING or cmd == 0:
            return predicted
        # Told to start, cloud still says it is not charging: believe the meter.
        if grid and self._pre and now - self.cmd_ts < START_TIMEOUT:
            if grid.power - self._pre[0] > 0.6 * expect * n * VOLT:
                return predicted
        return (0.0, 0.0, 0.0)

    def _seen_on_meter(self, now: float, ch: Charger, told: float) -> float | None:
        """What the car takes according to the meter, when that is clearly more than the cloud says.

        A car that starts by itself, or that leaves the soft start of the charger, shows up
        on the meter seconds before Zaptec reports it. Without this its own draw looks like
        house load, and the fuse guard pauses a session that has only just begun.
        """
        if not self.cmd_a or not ch.connected or told > self.cmd_a - 2 or not self.raw or not self.raw[-1][2]:
            return None
        old = [x for x in self.raw if now - 75 < x[0] < now - 14 and x[2]]
        n = self._phases_used(self.cmd_ph)
        if len(old) < 3 or (n == 1 and told > 2):
            return None  # on one phase a kettle looks just like a car, so only accept a fresh start
        more = [self.raw[-1][2][i] - median(x[2][i] - x[3][i] for x in old) for i in range(3)]
        # The car loads its phases evenly: the least risen one is free of other appliances.
        seen = sorted(more, reverse=True)[n - 1]
        return min(self.cmd_a, seen) if seen > told + 2.5 else None

    def _learn(self, now: float, ch: Charger) -> None:
        """Learn the car's own limit and phase count from trustworthy telemetry."""
        if ch.op != Op.CHARGING or ch.measured_ts < self.cmd_ts + 60 or not self.cmd_a:
            return
        active = [a for a in ch.currents if a > 2.0]
        if not active or (self.car_phases > 1 and self.cmd_ph == 3 and len(active) > 1 and abs(max(active) - self.car) > 1.5):
            return
        if self.cmd_ph == 3:
            self.car_phases = len(active)
        peak = max(active)
        if peak < self.cmd_a - max(1.2, 0.08 * self.cmd_a):  # cars take about 5% less than offered
            self.car_limit = math.ceil(peak)
        elif self.car_limit and peak >= self.car_limit - 0.3:
            self.car_limit = None

    def _baseline(self, start: float, end: float) -> None:
        rows = [r for r in self.raw if start < r[0] <= end]
        amps = [r[2] for r in rows if r[2]]
        self._pre = (
            median(r[1] for r in rows) if rows else 0.0,
            [median(a[i] for a in amps) for i in range(3)] if amps else None,
        )

    def _learn_phase(self, now: float, ch: Charger) -> None:
        """After a single-phase start, see which grid phase rose."""
        charging = ch.op == Op.CHARGING
        if charging and not self._was_charging and self._probed:
            # The car started by itself on the parked minimum; use the minute before it.
            self._baseline(now - 90, now - 20)
            self._probe_ts, self._probe_a, self._probed = now, self.cmd_a or 0.0, False
        self._was_charging = charging
        if self._probed or not self._pre or self._pre[1] is None or self.cmd_ph != 1:
            return
        if not self.cmd_a or now - self._probe_ts < SETTLE_START:
            return
        self._probed = True
        after = [r[2] for r in self.raw if r[0] > self._probe_ts + 20 and r[2]]
        if len(after) < 3:
            return
        delta = [median(a[i] for a in after) - self._pre[1][i] for i in range(3)]
        best = max(range(3), key=lambda i: delta[i])
        others = max(abs(delta[i]) for i in range(3) if i != best)
        if delta[best] > 0.6 * self._probe_a > 0 and others < 0.35 * self._probe_a:
            self.phase_votes[best] += 1

    # -- main entry ------------------------------------------------------------

    def step(
        self,
        now: float,
        mode: Mode,
        grid: Grid | None,
        ch: Charger,
        t: Tuning,
        boost: bool = False,
        dry_run: bool = False,
    ) -> Decision:
        """Decide what the charger should do. boost: a departure plan wants full power."""
        self._dry = dry_run
        if self.cmd_a is None or dry_run:
            self._adopt(now, ch)
        self._track_session(ch)
        if not dry_run:
            self._reconcile(now, ch)
        if mode != self._last_mode or boost != self._last_boost:
            self._since.clear()
        urgent = mode != self._last_mode or boost != self._last_boost
        self._last_mode, self._last_boost = mode, boost

        news = grid is not None and (not self.raw or grid.ts > self.raw[-1][0])
        if news:
            self.raw.append((grid.ts, grid.power, grid.amps, ch.currents if ch.op == Op.CHARGING else (0.0, 0.0, 0.0)))
            if ch.connected:
                self._follow(now, ch)
            else:
                self.car, self._doubt, self._fuse_paused = 0.0, None, False
        draw = self._draw(now, ch, grid)
        if self._phases_used(self.cmd_ph) == 1:
            self.car = max(draw)
        self._loaded = ch.op == Op.CHARGING or sum(draw) > 0
        self._learn(now, ch)
        if news and now >= self.settle_until:
            # A discharging battery is not surplus. What a battery charges with only
            # counts as surplus when the car goes first.
            bat = max(0.0, grid.battery) if t.battery_first else grid.battery
            self.net.append((grid.ts, grid.power + bat - sum(draw) * VOLT))
        self._learn_phase(now, ch)

        d = self._decide(now, mode, grid, ch, t, boost, draw, urgent)
        d.draw_w = sum(draw) * VOLT
        self._watch_following(now, ch, t)
        if not dry_run:
            for c in d.commands:
                self._sent(now, c)
        return d

    def _adopt(self, now: float, ch: Charger) -> None:
        """Take over the charger as we find it, without sending anything."""
        a = ch.max_current if ch.max_current is not None else 0.0
        ph = 1 if (ch.switch_current or 0) >= 32 else 3
        if a != self.cmd_a or ph != self.cmd_ph:
            self.cmd_a, self.cmd_ph = a, ph
            if ch.measured_ts:
                self.cmd_ts = min(now, ch.measured_ts) - 60

    def _reconcile(self, now: float, ch: Charger) -> None:
        """Something else may write the current: the charger's soft start, the app, an OCPP provider.

        If the charger keeps reporting another value than ours, accept that as the
        starting point. The next decision then corrects it instead of assuming all is well.
        """
        if not ch.online:
            return
        other = ch.max_current is not None and abs(ch.max_current - (self.cmd_a or 0)) > 0.6 and now - self.cmd_ts > 20
        if ch.max_current is not None and abs(ch.max_current - (self.cmd_a or 0)) <= 0.6:
            self._confirmed, self._ignored = True, 0
        # The cloud can show an old value for a minute, unless the car itself confirms it.
        real = ch.op == Op.CHARGING and max(ch.currents) > (self.cmd_a or 0) + 1.5
        if self._held(now, "override", other, 15 if real else 100)[0]:
            self.cmd_a, self.cmd_ts = ch.max_current, now - 60
            if self._confirmed:
                self._overrides.append(now)
            else:
                self._ignored += 1
            self._since.pop("override", None)
        ph = None if ch.switch_current is None else 1 if ch.switch_current >= 32 else 3
        moved = ph is not None and ph != self.cmd_ph and now - self.last_phase_ts > 30
        if self._held(now, "override_ph", moved, 60)[0]:
            self.cmd_ph = ph

    def overridden(self, now: float) -> bool:
        return sum(ts > now - 3600 for ts in self._overrides) >= 3

    def _track_session(self, ch: Charger) -> None:
        if ch.op == Op.DISCONNECTED:
            if self.session or self.ops:
                self.session, self.ops = "", 0
            self.car_limit, self.car_phases = None, 3
            self._resume_ph = None
            self._since.clear()  # patience built up for one car says nothing about the next
        elif ch.session_id and ch.session_id != self.session:
            if self.session:
                self.ops = 0
            self.session = ch.session_id

    def _sent(self, now: float, c: Command) -> None:
        if c.kind == "phases":
            self.cmd_ph = int(c.value)
            self.last_phase_ts = now
            return
        before, self.cmd_a = self.cmd_a or 0.0, c.value
        self._was_a = before
        self._confirmed = False
        if before > 0 and c.value == 0 and self._loaded:
            self.ops += 1
        if c.value < before:
            self.last_cut_ts = now
        if (before == 0) != (c.value == 0):
            self._baseline(now - 30, now)
            self._probe_ts, self._probe_a, self._probed = now, c.value, c.value == 0
            self.settle_until = now + SETTLE_START
        else:
            self.settle_until = max(self.settle_until, now + SETTLE_STEP)
        self.cmd_ts = now

    def _watch_following(self, now: float, ch: Charger, t: Tuning) -> None:
        """Flag a charger that accepts our commands but does not act on them."""
        if not ch.online or ch.op != Op.CHARGING or ch.allocated is None or self.cmd_a is None:
            self._since.pop("follow", None)
            self.not_following = self._ignored >= 2
            return
        want = min(self.cmd_a, ch.available if ch.available is not None else self.cmd_a)
        off = abs(ch.allocated - want) > 1.5
        self.not_following = self._held(now, "follow", off, 180)[0] or self._ignored >= 2

    # -- the rules -------------------------------------------------------------

    def _decide(self, now, mode, grid, ch, t, boost, draw, urgent) -> Decision:
        cmd_a, cmd_ph = self.cmd_a or 0.0, self.cmd_ph
        cap = min(x for x in (t.max_a, t.fuse_a - t.fuse_margin_a, ch.available, ch.installation_max) if x)
        fixed = {"1": 1, "3": 3}.get(t.phases)
        hold = lambda reason, **kw: Decision(cmd_a, cmd_ph, reason, kw)  # noqa: E731

        if not ch.online:
            return hold("charger_offline")

        full_power = mode == Mode.FAST or boost
        if ch.op == Op.DISCONNECTED or not ch.connected:
            # Park at the minimum on one phase, so a newly plugged-in car starts gently
            # instead of at 11 kW, and authorisation is never blocked by a 0 A limit.
            a, ph = (cap, fixed or 3) if full_power else (t.min_a, fixed or 1)
            if mode == Mode.OFF:
                a = t.min_a
            return self._emit(now, Decision(a, ph, "no_car"), ch, t, True)

        if ch.auth_required and not ch.authorized:
            return hold("needs_auth")

        if grid is None or now - grid.ts > t.meter_timeout:
            # Blind: never above the minimum, never a surprise start.
            if cmd_a > t.min_a:
                return self._emit(now, Decision(t.min_a, cmd_ph, "meter_lost"), ch, t, True)
            return hold("meter_lost")

        fuse, house = self._fuse(now, grid, t, draw, cmd_a, cmd_ph) if grid.amps else (None, 0.0)
        if fuse is not None:
            cap = min(cap, fuse)

        if mode == Mode.OFF and not boost:
            return self._emit(now, Decision(0, cmd_ph, "off"), ch, t, True)

        if ch.op == Op.FINISHED and cmd_a > 0 and now - self.cmd_ts > 90 and self.car < 2:
            return hold("car_finished")

        # Above fuse minus margin we throttle. We only pause above the fuse itself: every pause
        # wears a relay, and some cars give up after a few. A fuse carries a small excess for minutes.
        least = house + t.min_a
        used, usable = self.budget(ch, t)
        patience = 1.0 + 3.0 * min(1.0, used / usable)
        if cmd_a > 0:
            long, _ = self._held(now, "over", least > t.fuse_a, 30)
            if long or least > 1.2 * t.fuse_a:
                self._since.pop("over", None)
                self._since.pop("calm", None)
                self._fuse_paused = True
                return self._emit(now, Decision(0, cmd_ph, "fuse_pause", {"limit": t.fuse_a}, fuse_limit_a=fuse), ch, t, True)
        elif self._fuse_paused:
            calm, _ = self._held(now, "calm", least <= t.fuse_a - 2, 1800 if used >= usable else 120 * patience)
            if not calm:
                return Decision(0, cmd_ph, "fuse_pause", {"limit": t.fuse_a}, fuse_limit_a=fuse)
            self._fuse_paused = False
        elif least > t.fuse_a:
            return Decision(0, cmd_ph, "fuse_pause", {"limit": t.fuse_a}, fuse_limit_a=fuse)
        cap = max(cap, t.min_a)

        surplus = self._surplus(now, t)
        if full_power:
            ph = fixed or (3 if ch.can_switch or cmd_ph == 3 else cmd_ph)
            a = self._quantize(cap, cap, ch, t, slack=0.0)
            d = Decision(a, ph, "plan" if boost else "fast", surplus_w=surplus, fuse_limit_a=fuse)
            if a < min(t.max_a, ch.available or 99, ch.installation_max or 99) - 0.5:
                d.reason, d.args = "fuse_limited", {"limit": t.fuse_a, "margin": t.fuse_margin_a}
            return self._emit(now, d, ch, t, urgent)

        if surplus is None:
            return hold("measuring")

        d = self._solar(now, mode, ch, t, surplus, cap, fixed, used, usable, patience)
        d.surplus_w, d.fuse_limit_a = surplus, fuse
        return self._emit(now, d, ch, t, urgent)

    def _fuse(self, now, grid, t, draw, cmd_a, cmd_ph) -> tuple[float | None, float]:
        """The current the fuse leaves for the car, and the busiest phase without the car."""
        lanes = [self.single_phase] if cmd_ph == 1 and self.single_phase is not None else range(3)
        limit, car = t.fuse_a - t.fuse_margin_a, max(draw)
        busiest = max(grid.amps[i] for i in lanes)
        if cmd_a > 0 and now < self.settle_until and self._phases_used(cmd_ph) == 1:
            car = cmd_a  # one phase: the meter may not show the car yet, so only ever go down
            return min(cmd_a, cmd_a + limit - busiest), max(0.0, busiest - car)
        if not self._room or grid.ts > self._room[-1][0]:
            self._room.append((grid.ts, car + limit - busiest, max(0.0, busiest - car)))
        near = [x for x in self._room if x[0] > now - 12] or [self._room[-1]]
        return min(x[1] for x in near), min(x[2] for x in near[-2:])

    def _surplus(self, now: float, t: Tuning) -> float | None:
        vals = [w for ts, w in self.net if ts > now - 90]
        if len(vals) < 3:
            vals = [w for ts, w in list(self.net)[-5:] if ts > now - 300]
        return -median(vals) - t.buffer_w if vals else None

    def _solar(self, now, mode, ch, t, surplus, cap, fixed, used, usable, patience) -> Decision:
        cmd_a, cmd_ph = self.cmd_a or 0.0, self.cmd_ph
        always = mode == Mode.SOLAR_MIN
        min1 = VOLT * t.min_a
        three = self._phases_used(3)
        min3 = min1 * three
        share = max(0.0, min(1.0, t.solar_share / 100))
        may_switch = ch.can_switch and fixed is None and three > 1

        if cmd_a == 0 and self._resume_ph:
            return self._solar_amps(ch, t, surplus, cap, self._resume_ph, str(mode))
        if cmd_a == 0:
            ph = fixed or (cmd_ph if not ch.can_switch else (3 if may_switch and surplus >= min3 * 1.1 else 1))
            need = min1 * self._phases_used(ph) * share
            if always:
                return self._solar_amps(ch, t, surplus, cap, ph, "solar_min")
            if used >= usable:
                return Decision(0, cmd_ph, "budget_spent", {"used": used, "usable": usable})
            ok, left = self._held(now, "start", surplus >= need, t.start_delay * patience)
            if not ok:
                if surplus >= need:
                    return Decision(0, cmd_ph, "starting_soon", {"seconds": round(left)})
                return Decision(0, cmd_ph, "waiting_sun", {"need": round(need), "have": round(surplus)})
            return self._solar_amps(ch, t, surplus, cap, ph, "solar")

        ph, reason, args = fixed or cmd_ph, "solar_min" if always else "solar", {}
        if may_switch and cmd_ph == 1:
            room = used < usable and now - self.last_phase_ts >= t.phase_gap
            ok, left = self._held(now, "up", surplus >= min3 * 1.05, t.up_delay * patience)
            if ok and room and cap >= t.min_a:
                ph = 3
        elif may_switch and cmd_ph == 3:
            room = now - self.last_phase_ts >= t.phase_gap
            ok, left = self._held(now, "down", surplus < min3, t.down_delay * patience)
            if ok and room:
                # Go to one phase if that can keep running, or if we may not pause anyway.
                if always or (used < usable and surplus >= min1 * share * 0.8):
                    ph = 1
            elif surplus < min3:
                reason, args = "bridging", {"seconds": round(left)}

        if not always:
            floor = min1 * self._phases_used(ph) * max(0.0, share - 0.2)
            low = surplus < floor and (ph == 1 or not may_switch or surplus < min1 * share * 0.8)
            ok, left = self._held(now, "stop", low, t.stop_delay * patience)
            if ok:
                return Decision(0, cmd_ph, "waiting_sun", {"need": round(floor), "have": round(surplus)})
            if low:
                reason, args = "bridging", {"seconds": round(left)}
        d = self._solar_amps(ch, t, surplus, cap, ph, reason)
        d.args = args
        return d

    def _solar_amps(self, ch, t, surplus, cap, ph, reason) -> Decision:
        want = surplus / (VOLT * self._phases_used(ph))
        if self.cmd_ph != ph:
            return Decision(max(t.min_a, math.floor(min(cap, want))), ph, reason)
        return Decision(self._quantize(want, cap, ch, t, slack=0.3), ph, reason)

    def _quantize(self, want, cap, ch, t, slack) -> float:
        """Round down to a writable step, with a dead band so noise does not cause writes."""
        cmd = self.cmd_a or 0.0
        top = min(x for x in (t.max_a, ch.available, ch.installation_max) if x)
        if cmd < top <= min(cap, want) + 0.01:
            return max(t.min_a, math.floor(top / ch.step + 1e-6) * ch.step)  # room for the full limit: take it
        if cmd and cmd <= cap + 0.01 and cmd - slack <= want < cmd + 1.3:
            return cmd
        return max(t.min_a, math.floor(min(cap, want) / ch.step + 1e-6) * ch.step)

    # -- turning a wish into safe, rate-limited commands -----------------------

    def _emit(self, now, d: Decision, ch: Charger, t: Tuning, urgent: bool) -> Decision:
        cmd_a, cmd_ph = self.cmd_a or 0.0, self.cmd_ph
        since = now - self.cmd_ts
        if d.phases != cmd_ph:
            if not ch.can_switch:
                d.phases = cmd_ph
            elif ch.op == Op.DISCONNECTED or not ch.connected:
                d.commands.append(Command("phases", d.phases))
            elif cmd_a > 0:
                # Never switch under load: pause first, then switch, then resume. Also when the
                # cloud says the car is not charging yet: that news is seconds old.
                if since > 12:
                    if not self._dry:
                        self._resume_ph = d.phases
                    d.commands.append(Command("current", 0.0))
                d.reason, d.args = "switching", {"to": d.phases}
                return d
            elif since < 15 and self._resume_ph:
                d.reason, d.args = "switching", {"to": d.phases}
                return d
            else:
                d.commands.append(Command("phases", d.phases))
                if d.amps > 0:
                    if not self._dry and cmd_a == 0:
                        self._resume_ph, self._switch_ready = d.phases, now + 10
                    d.reason, d.args = "switching", {"to": d.phases}
                    return d
        if d.amps == cmd_a:
            return d
        if cmd_a == 0 and self._resume_ph:
            if now < self._switch_ready:
                d.reason, d.args = "switching", {"to": d.phases}
                return d
            self._resume_ph = None
        change = abs(d.amps - cmd_a)
        if d.amps == 0 or cmd_a == 0:
            go = urgent or since >= 15
        elif d.amps < cmd_a and d.fuse_limit_a is not None and cmd_a > d.fuse_limit_a + 0.01:
            go = now - self.last_cut_ts > 12 or d.amps <= t.min_a  # protecting the fuse does not wait
        else:
            go = urgent or (change >= max(1.0, ch.step) and since >= t.update_interval)
        if go:
            d.commands.append(Command("current", d.amps))
        return d
