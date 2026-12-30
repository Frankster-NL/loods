"""Settings (JSON, private file) and history (SQLite)."""

from __future__ import annotations

import json
import os
import sqlite3
import time
from copy import deepcopy
from pathlib import Path

DEFAULTS: dict = {
    "mode": "solar",
    "lang": "",  # empty: follow Home Assistant
    "armed": False,  # False = observe only: decide and explain, never write to the charger
    "original": None,  # charger settings found when taking control, restored on release
    "control": {},
    "source": {"charger": None, "grid": None, "solar": [], "battery": [], "soc": None, "price": {}},
    "vehicle": {"capacity_kwh": 60.0},
    "plan": {"enabled": False, "time": "07:30", "days": [0, 1, 2, 3, 4], "target": "kwh", "value": 20},
    "price": {"import": 0.25, "export": 0.05, "dynamic": ""},
    "state": {},
}


def _merge(base: dict, extra: dict) -> dict:
    out = deepcopy(base)
    for k, v in extra.items():
        out[k] = _merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) and out[k] else v
    return out


class Store:
    def __init__(self, folder: str | Path) -> None:
        self.dir = Path(folder)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.path = self.dir / "settings.json"
        self.settings = deepcopy(DEFAULTS)
        if self.path.exists():
            try:
                self.settings = _merge(DEFAULTS, json.loads(self.path.read_text()))
            except ValueError:
                self.path.rename(self.path.with_suffix(".broken"))
        self.db = sqlite3.connect(self.dir / "loods.db")
        self.db.executescript(
            """
            pragma journal_mode=wal;
            create table if not exists samples(ts integer primary key, grid real, solar real, car real, home real, amps real, phases int);
            create table if not exists sessions(id text primary key, start real, end real, kwh real, solar_kwh real,
                cost real, saved real, ops int, mode text);
            create table if not exists events(ts real, kind text, args text);
            create index if not exists events_ts on events(ts);
            """
        )

    def save(self) -> None:
        tmp = self.path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(self.settings, f, indent=1)
        tmp.replace(self.path)

    def sample(self, ts: int, row: tuple) -> None:
        self.db.execute("insert or replace into samples values(?,?,?,?,?,?,?)", (ts, *row))
        if ts % 3600 < 60:
            self.db.execute("delete from samples where ts < ?", (ts - 60 * 86400,))
            self.db.execute("delete from events where ts < ?", (ts - 60 * 86400,))
        self.db.commit()

    def event(self, ts: float, kind: str, args: dict) -> None:
        self.db.execute("insert into events values(?,?,?)", (ts, kind, json.dumps(args)))
        self.db.commit()

    def events(self, limit: int = 60) -> list[dict]:
        rows = self.db.execute("select ts, kind, args from events order by ts desc limit ?", (limit,))
        return [{"ts": a, "kind": b, "args": json.loads(c)} for a, b, c in rows]

    def session(self, s: dict) -> None:
        keys = ("id", "start", "end", "kwh", "solar_kwh", "cost", "saved", "ops", "mode")
        self.db.execute("insert or replace into sessions values(?,?,?,?,?,?,?,?,?)", tuple(s[k] for k in keys))
        self.db.commit()

    def get_session(self, sid: str) -> dict | None:
        rows = self.sessions(1, sid)
        return rows[0] if rows else None

    def sessions(self, limit: int = 100, sid: str | None = None) -> list[dict]:
        keys = ("id", "start", "end", "kwh", "solar_kwh", "cost", "saved", "ops", "mode")
        where, args = ("where id=?", [sid]) if sid else ("where kwh > 0.05", [])
        rows = self.db.execute(f"select {','.join(keys)} from sessions {where} order by start desc limit ?", (*args, limit))
        return [dict(zip(keys, r)) for r in rows]

    def history(self, hours: float, now: float | None = None) -> list[tuple]:
        since = (now or time.time()) - hours * 3600
        step = 60 if hours <= 6 else 300
        return self.db.execute(
            "select (ts/?)*? t, avg(grid), avg(solar), avg(car), avg(home) from samples where ts>=? group by t order by t",
            (step, step, since),
        ).fetchall()
