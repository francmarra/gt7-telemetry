"""Tyre analysis: per-wheel slip, temperature window, pit stops, stints and degradation."""

import numpy as np
import pandas as pd

from gt7telemetry.config import TempWindow, TyreConfig

WHEELS = ("fl", "fr", "rl", "rr")
MIN_SLIP_SPEED_MS = 3.0


def add_slip(frames: pd.DataFrame) -> pd.DataFrame:
    """Longitudinal slip ratio per wheel: (|omega| * r - v) / v, NaN below 3 m/s."""
    out = frames.copy()
    speed = out["speed_ms"].where(out["speed_ms"] >= MIN_SLIP_SPEED_MS)
    for w in WHEELS:
        wheel_speed = out[f"wheel_rps_{w}"].abs() * out[f"tyre_radius_{w}"]
        out[f"slip_{w}"] = (wheel_speed - speed) / speed
    return out


def classify_slip(frames: pd.DataFrame, cfg: TyreConfig) -> pd.DataFrame:
    """Add lockup_<w> / wheelspin_<w> flags from the configured slip thresholds."""
    out = frames.copy()
    for w in WHEELS:
        slip = out[f"slip_{w}"]
        out[f"lockup_{w}"] = (slip < cfg.lockup_slip).fillna(False).astype(bool)
        out[f"wheelspin_{w}"] = (slip > cfg.wheelspin_slip).fillna(False).astype(bool)
    return out


def add_temp_state(frames: pd.DataFrame, window: TempWindow | None) -> pd.DataFrame:
    """Add temp_state_<w>: "below", "in" or "above" the window (None without a window)."""
    out = frames.copy()
    for w in WHEELS:
        if window is None:
            out[f"temp_state_{w}"] = None
            continue
        temp = out[f"tyre_temp_{w}"].to_numpy()
        out[f"temp_state_{w}"] = np.where(
            temp < window.low_c, "below", np.where(temp > window.high_c, "above", "in")
        )
    return out


def pct_in_window(frames: pd.DataFrame, window: TempWindow | None) -> dict[str, float]:
    """Per wheel, % of the distance travelled inside the window (needs temp_state_<w>)."""
    if window is None:
        return {}
    step = frames["distance_m"].diff().clip(lower=0).fillna(0.0)
    total = float(step.sum())
    if total == 0:
        return {w: float("nan") for w in WHEELS}
    return {w: 100.0 * float(step[frames[f"temp_state_{w}"] == "in"].sum()) / total for w in WHEELS}
