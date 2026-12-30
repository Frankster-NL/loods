from __future__ import annotations

from ..model import Charger


def common_checks(ch: Charger, info: dict) -> list[dict]:
    """The things that stop solar charging on a Go 2, each with a plain verdict."""
    out = [{"code": "online", "ok": ch.online}, {"code": "go2", "ok": bool(info.get("go2")), "args": {"model": info.get("model", "?")}}]
    mode = info.get("available_mode")
    out.append({"code": "default_mode", "ok": mode in (0, None), "args": {"mode": mode}})
    out.append({"code": "three_phase", "ok": info.get("max_phases", 3) == 3})
    out.append({"code": "native_ocpp", "ok": not info.get("native_ocpp")})
    if ch.available is not None and ch.available < 16:
        out.append({"code": "available_cap", "ok": True, "warn": True, "args": {"a": ch.available}})
    if ch.auth_required:
        out.append({"code": "auth", "ok": True, "warn": True})
    return out
