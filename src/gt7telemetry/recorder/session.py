"""Session metadata (meta.json) and directory naming."""

import json
import os
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

META_FILE = "meta.json"


@dataclass(slots=True)
class Stint:
    first_lap_id: int
    last_lap_id: int
    compound: str | None
    origin: Literal["detected", "manual"]


@dataclass(slots=True)
class SessionMeta:
    car_id: int | None
    track: str
    compound: str | None
    started_at: str
    parser_version: int
    heartbeat: str = "~"
    frames: int = 0
    laps: int = 0
    loss_pct: float = 0.0
    incomplete: bool = True
    stints: list[Stint] = field(default_factory=list)
    bop: str | None = None  # BoP version H/M/L, as given with --bop
    fuel_mult: float | None = None  # race fuel multiplier (GT7 does not send it); None = unknown
    wear_mult: float | None = None  # race tyre wear multiplier; None = unknown


def session_dir_name(started: datetime, car_id: int | None) -> str:
    car = f"car{car_id}" if car_id is not None else "car-unknown"
    return f"{started:%Y-%m-%d_%H%M}_{car}"


def write_meta(session_dir: Path, meta: SessionMeta) -> None:
    """Write meta.json atomically, so a crash never leaves it half-written."""
    tmp = session_dir / (META_FILE + ".tmp")
    tmp.write_text(json.dumps(asdict(meta), indent=2), encoding="utf-8")
    os.replace(tmp, session_dir / META_FILE)


def read_meta(session_dir: Path) -> SessionMeta:
    data: dict[str, Any] = json.loads((session_dir / META_FILE).read_text(encoding="utf-8"))
    data["stints"] = [Stint(**s) for s in data.get("stints", [])]
    return SessionMeta(**data)
