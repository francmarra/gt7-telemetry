"""Per-lap fuel use and a grip-loss indicator, for export to bop-radar.

GT7 does not send tyre wear, so grip loss is an indicator: how much the mean radius of the
lap's g-g envelope falls per lap during the first stint.
"""

from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from gt7telemetry.analysis.grip import MIN_SPEED_MS, add_body_accel, build_envelope
from gt7telemetry.analysis.laps import add_distance, add_lap_ids, lap_table
from gt7telemetry.analysis.tyres import detect_pit_stops, pit_lap_ids
from gt7telemetry.recorder.session import Stint, read_meta
from gt7telemetry.replay.reader import load_frames

MIN_CLEAN_LAPS = 5
MAX_LOSS_PCT = 1.0
MIN_FUEL_PCT = 0.01  # below this the race had fuel use off


@dataclass(frozen=True)
class SessionMeasures:
    car_id: int
    track: str
    compound: str
    date: str
    laps: int
    fuel_pct_per_lap: float
    fuel_pct_per_km: float
    grip_loss_pct_per_lap: float | None
    parser_version: int


def _lap_grip(lap: pd.DataFrame) -> float:
    moving = lap[lap["on_track"] & (lap["speed_ms"] > MIN_SPEED_MS)]
    env = build_envelope(moving["a_long_g"].to_numpy(), moving["a_lat_g"].to_numpy(), sessions=1)
    radii = env.radii_g[np.isfinite(env.radii_g)]
    return float(radii.mean()) if len(radii) else float("nan")


def _stint_of(lap_id: int, stops: list[int], manual: list[Stint]) -> int:
    if manual:  # stints corrected by hand on the Stints page win over detection
        return next(
            (n for n, st in enumerate(manual, 1) if st.first_lap_id <= lap_id <= st.last_lap_id), 0
        )
    return 1 + sum(s < lap_id for s in stops)


def lap_measures(frames: pd.DataFrame, stints: list[Stint] | None = None) -> pd.DataFrame:
    """One row per clean lap of frames that already have lap ids and distance. `stints`: the
    session's manual stints, if any; otherwise stints are split at detected pit stops."""
    lap_ids = sorted(int(i) for i in frames["lap_id"].unique())
    manual = sorted(
        (st for st in stints or [] if st.origin == "manual"), key=lambda st: st.first_lap_id
    )
    stops = detect_pit_stops(frames)
    excluded = pit_lap_ids(stops, lap_ids) | {st.first_lap_id for st in manual[1:]}
    laps = lap_table(frames, excluded)
    clean = laps[laps["valid"] & ~laps["suspect"]]
    accel = add_body_accel(frames)
    rows = []
    for _, lap in clean.iterrows():
        f = accel[accel["lap_id"] == lap["lap_id"]]
        fuel = 100.0 * (f["fuel"].iloc[0] - f["fuel"].iloc[-1]) / f["fuel_capacity"].iloc[0]
        rows.append({
            "lap_id": int(lap["lap_id"]), "lap": int(lap["lap"]),
            "length_m": float(lap["length_m"]),
            "fuel_pct": float(fuel), "fuel_pct_per_km": float(fuel / (lap["length_m"] / 1000)),
            "grip_radius_g": _lap_grip(f), "stint": _stint_of(int(lap["lap_id"]), stops, manual),
        })  # fmt: skip
    columns = ["lap_id", "lap", "length_m", "fuel_pct", "fuel_pct_per_km", "grip_radius_g", "stint"]
    return pd.DataFrame(rows, columns=columns)


def grip_loss_pct_per_lap(measures: pd.DataFrame) -> float | None:
    """Fall of the envelope radius per lap in stint 1 from lap 2 on, as % of its first value."""
    used = measures[(measures["stint"] == 1) & (measures["lap"] >= 2)]
    used = used[np.isfinite(used["grip_radius_g"])]
    if len(used) < MIN_CLEAN_LAPS:
        return None
    x = used["lap"].to_numpy(dtype=float)
    y = used["grip_radius_g"].to_numpy(dtype=float)
    slope = float(np.polyfit(x, y, 1)[0])
    return round(-slope / float(y[0]) * 100.0, 2)


def measure_session(session_dir: Path) -> SessionMeasures | str:
    """The session's measures, or the reason it cannot be used."""
    meta = read_meta(session_dir)
    if meta.fuel_mult != 1 or meta.wear_mult != 1:
        return "fuel/wear multiplier not x1"
    if meta.loss_pct > MAX_LOSS_PCT:
        return "packet loss above 1 %"
    if not meta.compound or meta.car_id is None:
        return "compound or car unknown"
    m = lap_measures(add_distance(add_lap_ids(load_frames(session_dir))), meta.stints)
    if len(m) < MIN_CLEAN_LAPS:
        return f"fewer than {MIN_CLEAN_LAPS} clean laps"
    fuel = float(m["fuel_pct"].median())
    if not np.isfinite(fuel) or fuel <= MIN_FUEL_PCT:
        return "no fuel use measured (fuel multiplier really x1?)"
    return SessionMeasures(
        car_id=meta.car_id, track=meta.track, compound=meta.compound,
        date=meta.started_at[:10], laps=len(m), fuel_pct_per_lap=round(fuel, 2),
        fuel_pct_per_km=round(float(m["fuel_pct_per_km"].median()), 2),
        grip_loss_pct_per_lap=grip_loss_pct_per_lap(m), parser_version=meta.parser_version,
    )  # fmt: skip
