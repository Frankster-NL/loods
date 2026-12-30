"""Plain data types shared by the controller, drivers and engine. No I/O here."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import IntEnum, StrEnum

VOLT = 230.0


class Mode(StrEnum):
    OFF = "off"
    SOLAR = "solar"  # sun only
    SOLAR_MIN = "solar_min"  # always the minimum, more when the sun allows it
    FAST = "fast"  # as fast as the main fuse allows


class Op(IntEnum):
    """ChargerOperationMode (observation 710) in Zaptec's documentation."""

    UNKNOWN = 0
    DISCONNECTED = 1
    REQUESTING = 2
    CHARGING = 3
    FINISHED = 5


@dataclass(slots=True)
class Grid:
    """One meter reading. Watts, import positive, export negative."""

    ts: float
    power: float
    phases: tuple[float, float, float] | None = None  # watts per phase, signed
    volts: tuple[float, float, float] = (VOLT, VOLT, VOLT)
    battery: float = 0.0  # home battery, watts, discharging positive

    @property
    def amps(self) -> tuple[float, float, float] | None:
        if self.phases is None:
            return None
        return tuple(p / (v if v > 100 else VOLT) for p, v in zip(self.phases, self.volts))


@dataclass(slots=True)
class Charger:
    """What the charger last told us. Cloud data: may be minutes old."""

    online: bool = False
    op: Op = Op.UNKNOWN
    currents: tuple[float, float, float] = (0.0, 0.0, 0.0)
    power: float = 0.0
    measured_ts: float = 0.0  # when currents/power last changed at the charger
    max_current: float | None = None  # charger setting (510)
    allocated: float | None = None  # current the cloud handed out (708)
    switch_current: float | None = None  # installation 3-to-1 threshold: 0 = 3 phases, 32 = 1
    available: float | None = None  # installation-level cap
    installation_max: float | None = None
    session_id: str = ""
    session_kwh: float = 0.0
    authorized: bool = True
    auth_required: bool = False
    can_switch: bool = False
    stop_limit: int | None = None  # session max stop count, if the installation has one
    step: float = 1.0  # finest current step the driver can write
    meter_kwh: float | None = None

    @property
    def connected(self) -> bool:
        return self.op in (Op.REQUESTING, Op.CHARGING, Op.FINISHED)


@dataclass(slots=True)
class Tuning:
    """User-facing control settings. Defaults suit a Dutch 3x25 A connection."""

    fuse_a: float = 25.0
    fuse_margin_a: float = 1.0
    max_a: float = 16.0
    min_a: float = 6.0
    phases: str = "auto"  # auto | 1 | 3
    solar_share: int = 100  # start when the sun covers this % of the minimum power
    buffer_w: float = 100.0  # surplus always left for the house
    battery_first: bool = True  # let a home battery fill before the car
    start_delay: float = 120.0
    stop_delay: float = 300.0
    up_delay: float = 600.0
    down_delay: float = 300.0
    phase_gap: float = 900.0  # Zaptec: change installation settings at most every 15 min
    update_interval: float = 60.0
    ops_limit: int = 20  # Go 2 mechanical limit per session
    ops_reserve: int = 2
    meter_timeout: float = 60.0


@dataclass(slots=True)
class Command:
    kind: str  # "current" | "phases"
    value: float


@dataclass(slots=True)
class Decision:
    amps: float
    phases: int
    reason: str  # machine code, translated by the UI
    args: dict = field(default_factory=dict)
    commands: list[Command] = field(default_factory=list)
    surplus_w: float | None = None
    draw_w: float = 0.0
    fuse_limit_a: float | None = None
