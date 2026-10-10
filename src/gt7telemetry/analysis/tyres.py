"""Tyre analysis: per-wheel slip, temperature window, pit stops, stints and degradation."""

import numpy as np
import pandas as pd

from gt7telemetry.config import TempWindow, TyreConfig
from gt7telemetry.recorder.session import Stint

WHEELS = ("fl", "fr", "rl", "rr")
MIN_SLIP_SPEED_MS = 3.0
REFUEL_FRACTION = 0.01  # fuel rise > 1 % of capacity ...
REFUEL_WINDOW = "2s"  # ... within 2 s
TYRE_CHANGE_DROP_C = 15.0  # all four temperatures drop >= 15 °C ...
TYRE_CHANGE_WINDOW = "3s"  # ... within 3 s
STOP_MERGE_S = 30.0
RESTART_IGNORE_S = 10.0  # fuel/temperature resets right after a race restart are not stops
MIN_TREND_LAPS = 3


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


def detect_pit_stops(frames: pd.DataFrame) -> list[int]:
    """lap_ids where a pit stop happened: a refuel or a sudden drop of all four tyre temps.

    Only frames on track and not paused/loading are considered, and changes right after a
    race restart (lap counter going backwards) are ignored.
    """
    live = frames[frames["on_track"] & ~frames["paused"] & ~frames["loading"]]
    if live.empty:
        return []
    t = live["t_recv"].cummax()  # a backwards clock step must not break the rolling windows
    timed = live.set_index(pd.to_datetime(t, unit="s"))
    fuel = timed["fuel"]
    refuel = (fuel - fuel.rolling(REFUEL_WINDOW).min()) > REFUEL_FRACTION * timed["fuel_capacity"]
    tyre_change = pd.Series(True, index=timed.index)
    for w in WHEELS:
        temp = timed[f"tyre_temp_{w}"]
        tyre_change &= (temp.rolling(TYRE_CHANGE_WINDOW).max() - temp) >= TYRE_CHANGE_DROP_C
    times = t.to_numpy()
    restarts = times[(live["lap"] < live["lap"].shift()).to_numpy()]
    after_restart = np.zeros(len(times), dtype=bool)
    for r in restarts:
        after_restart |= (times >= r) & (times - r <= RESTART_IGNORE_S)
    events = (refuel | tyre_change).to_numpy() & ~after_restart
    stops: list[int] = []
    last_t = -np.inf
    for ts, lap_id in zip(times[events], live["lap_id"].to_numpy()[events], strict=True):
        if ts - last_t > STOP_MERGE_S and int(lap_id) not in stops:
            stops.append(int(lap_id))
        last_t = ts
    return stops


def pit_lap_ids(stop_lap_ids: list[int], all_lap_ids: list[int]) -> set[int]:
    """The in-lap of each stop plus the out-lap that follows it."""
    ordered = sorted(all_lap_ids)
    out: set[int] = set()
    for stop in stop_lap_ids:
        out.add(stop)
        later = [lap_id for lap_id in ordered if lap_id > stop]
        if later:
            out.add(later[0])
    return out


def build_stints(
    stop_lap_ids: list[int], all_lap_ids: list[int], initial_compound: str | None
) -> list[Stint]:
    """Split the session at each stop; only the first stint's compound is known."""
    ordered = sorted(all_lap_ids)
    stints: list[Stint] = []
    start = ordered[0]
    for stop in sorted(stop_lap_ids):
        stints.append(Stint(start, stop, initial_compound if not stints else None, "detected"))
        later = [lap_id for lap_id in ordered if lap_id > stop]
        if not later:
            return stints
        start = later[0]
    stints.append(Stint(start, ordered[-1], initial_compound if not stints else None, "detected"))
    return stints


def _slope(x: np.ndarray, y: np.ndarray) -> float:
    if len(x) < MIN_TREND_LAPS:
        return float("nan")
    return float(np.polyfit(x, y, deg=1)[0])


def stint_trends(laps: pd.DataFrame, frames: pd.DataFrame, stints: list[Stint]) -> pd.DataFrame:
    """Per stint: lap-time and mean-temperature slopes over valid laps, warm-up lap excluded."""
    temps = frames.groupby("lap_id")[[f"tyre_temp_{w}" for w in WHEELS]].mean()
    rows = []
    for n, stint in enumerate(stints, start=1):
        in_stint = laps[laps["lap_id"].between(stint.first_lap_id, stint.last_lap_id)]
        used = in_stint[
            in_stint["valid"] & ~in_stint["suspect"] & (in_stint["lap_id"] != stint.first_lap_id)
        ]
        x = used["lap_id"].to_numpy(dtype=float)
        row: dict[str, object] = {
            "stint": n,
            "compound": stint.compound,
            "laps": len(in_stint),
            "time_slope_s_per_lap": _slope(x, used["time_s"].to_numpy(dtype=float)),
        }
        for w in WHEELS:
            y = temps.reindex(used["lap_id"])[f"tyre_temp_{w}"].to_numpy(dtype=float)
            row[f"temp_slope_c_per_lap_{w}"] = _slope(x, y)
        rows.append(row)
    return pd.DataFrame(rows)
