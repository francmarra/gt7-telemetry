"""Tyre configuration: temperature windows per compound and slip thresholds."""

import tomllib
from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path
from typing import Any

LOCAL_FILE = "tyres.toml"


@dataclass(frozen=True, slots=True)
class TempWindow:
    low_c: float
    high_c: float


@dataclass(frozen=True, slots=True)
class TyreConfig:
    windows: dict[str, TempWindow]
    lockup_slip: float
    wheelspin_slip: float


def load_tyre_config(path: Path | None = None) -> TyreConfig:
    """Load `path`, else ./tyres.toml if present, else the packaged defaults."""
    if path is None and Path(LOCAL_FILE).is_file():
        path = Path(LOCAL_FILE)
    if path is not None:
        text = path.read_text(encoding="utf-8")
    else:
        text = files("gt7telemetry").joinpath("default_tyres.toml").read_text(encoding="utf-8")
    data: dict[str, Any] = tomllib.loads(text)
    windows = {
        name.upper(): TempWindow(float(lo), float(hi)) for name, (lo, hi) in data["windows"].items()
    }
    return TyreConfig(
        windows=windows,
        lockup_slip=float(data["slip"]["lockup"]),
        wheelspin_slip=float(data["slip"]["wheelspin"]),
    )
