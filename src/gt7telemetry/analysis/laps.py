"""Lap segmentation, distance, validity, resampling by distance, delta and corners."""

from collections.abc import Collection

import pandas as pd

LAP_TIME_TOLERANCE_MS = 100.0
SUSPECT_LENGTH_RATIO = 0.02
LAST_LAP_SAMPLE_FRAMES = 30


def add_lap_ids(frames: pd.DataFrame) -> pd.DataFrame:
    """Add `lap_id`: a new id every time `lap` changes, so a race restart never merges laps."""
    out = frames.copy()
    out["lap_id"] = (out["lap"] != out["lap"].shift()).cumsum() - 1
    return out


def add_distance(frames: pd.DataFrame) -> pd.DataFrame:
    """Add `distance_m` and `lap_time_s`, both measured from the start of each lap."""
    out = frames.copy()
    step = (out["pos_x"].diff() ** 2 + out["pos_y"].diff() ** 2 + out["pos_z"].diff() ** 2).pow(0.5)
    step[out["lap_id"] != out["lap_id"].shift()] = 0.0
    out["distance_m"] = step.groupby(out["lap_id"]).cumsum()
    out["lap_time_s"] = out["t_recv"] - out.groupby("lap_id")["t_recv"].transform("first")
    return out


def lap_table(frames: pd.DataFrame, pit_lap_ids: Collection[int] = ()) -> pd.DataFrame:
    """One row per lap_id: time, length, max speed, mean brake, valid and suspect flags."""
    g = frames.groupby("lap_id", sort=True)
    t = pd.DataFrame(
        {
            "lap": g["lap"].first(),
            "t_start": g["t_recv"].first(),
            "length_m": g["distance_m"].max(),
            "max_speed_ms": g["speed_ms"].max(),
            "mean_brake": g["brake"].mean(),
            "interrupted": g["paused"].any() | g["loading"].any(),
            "reported_ms": frames.groupby("lap_id")["last_lap_ms"].apply(
                lambda s: float(s.iloc[:LAST_LAP_SAMPLE_FRAMES].median())
            ),
        }
    ).reset_index()
    nxt = t.shift(-1)
    t["time_s"] = nxt["t_start"] - t["t_start"]
    completed = nxt["lap"] == t["lap"] + 1
    time_ok = (nxt["reported_ms"] >= 0) & (
        (nxt["reported_ms"] - t["time_s"] * 1000).abs() <= LAP_TIME_TOLERANCE_MS
    )
    t["valid"] = (
        completed
        & time_ok
        & (t["lap"] >= 1)
        & ~t["interrupted"]
        & ~t["lap_id"].isin(list(pit_lap_ids))
    ).astype(bool)
    median = t.loc[t["valid"], "length_m"].median()
    t["suspect"] = (
        t["valid"] & ((t["length_m"] - median).abs() / median > SUSPECT_LENGTH_RATIO)
    ).astype(bool)
    return t[
        ["lap_id", "lap", "time_s", "length_m", "max_speed_ms", "mean_brake", "valid", "suspect"]
    ]
