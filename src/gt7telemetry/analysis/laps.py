"""Lap segmentation, distance, validity, resampling by distance, delta and corners."""

from collections.abc import Collection

import numpy as np
import pandas as pd

LAP_TIME_TOLERANCE_MS = 100.0
SUSPECT_LENGTH_RATIO = 0.02
LAST_LAP_SAMPLE_FRAMES = 30
NOMINAL_PERIOD_S = 1 / 60
COUNTER_RESET_JUMP = 600
CORNER_CURVATURE = 0.005  # 1/m, i.e. radius below 200 m
CORNER_SMOOTH_M = 20
CORNER_MIN_LENGTH_M = 15.0
CORNER_MERGE_GAP_M = 10.0


def add_lap_ids(frames: pd.DataFrame) -> pd.DataFrame:
    """Add `lap_id`: a new id every time `lap` changes, so a race restart never merges laps."""
    out = frames.copy()
    out["lap_id"] = (out["lap"] != out["lap"].shift()).cumsum() - 1
    return out


def packet_clock(frames: pd.DataFrame) -> np.ndarray:
    """De-jittered time: receive times fitted against the packet counter.

    Wi-Fi delivers packets in bursts, so t_recv differences are noisy; GT7 sends at a steady
    rate, so time is linear in packet_id within each run of the counter (it resets when the
    game restarts).
    """
    pid = frames["packet_id"].to_numpy(dtype=float)
    t = frames["t_recv"].to_numpy(dtype=float)
    out = np.empty(len(pid))
    jumps = np.diff(pid)
    breaks = np.flatnonzero((jumps <= 0) | (jumps > COUNTER_RESET_JUMP)) + 1
    for seg in np.split(np.arange(len(pid)), breaks):
        if len(seg) == 0:
            continue
        span = pid[seg[-1]] - pid[seg[0]]
        period = (t[seg[-1]] - t[seg[0]]) / span if span > 0 else NOMINAL_PERIOD_S
        if not 0.5 * NOMINAL_PERIOD_S < period < 2 * NOMINAL_PERIOD_S:
            period = NOMINAL_PERIOD_S
        offset = float(np.median(t[seg] - period * pid[seg]))
        out[seg] = offset + period * pid[seg]
    return out


def add_distance(frames: pd.DataFrame) -> pd.DataFrame:
    """Add `t_s` (de-jittered time), and `distance_m` and `lap_time_s` from each lap start."""
    out = frames.copy()
    out["t_s"] = packet_clock(out)
    step = (out["pos_x"].diff() ** 2 + out["pos_y"].diff() ** 2 + out["pos_z"].diff() ** 2).pow(0.5)
    step[out["lap_id"] != out["lap_id"].shift()] = 0.0
    out["distance_m"] = step.groupby(out["lap_id"]).cumsum()
    out["lap_time_s"] = out["t_s"] - out.groupby("lap_id")["t_s"].transform("first")
    return out


def lap_table(frames: pd.DataFrame, pit_lap_ids: Collection[int] = ()) -> pd.DataFrame:
    """One row per lap_id: time, length, max speed, mean brake, valid and suspect flags."""
    g = frames.groupby("lap_id", sort=True)
    t = pd.DataFrame(
        {
            "lap": g["lap"].first(),
            "t_start": g["t_s"].first(),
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


def resample_lap(lap_frames: pd.DataFrame, step_m: float = 1.0) -> pd.DataFrame:
    """Interpolate every numeric channel onto a regular distance grid (index `distance_m`)."""
    lap = lap_frames.drop_duplicates("distance_m")
    xp = lap["distance_m"].to_numpy(dtype=float)
    grid = np.arange(0.0, np.floor(xp.max()) + step_m / 2, step_m)
    out: dict[str, np.ndarray] = {}
    for name in lap.columns:
        if name == "distance_m":
            continue
        col = lap[name]
        if col.dtype == bool:
            out[name] = np.interp(grid, xp, col.to_numpy(dtype=float)) >= 0.5
        elif pd.api.types.is_numeric_dtype(col):
            out[name] = np.interp(grid, xp, col.to_numpy(dtype=float))
    return pd.DataFrame(out, index=pd.Index(grid, name="distance_m"))


def time_delta(ref: pd.DataFrame, cmp: pd.DataFrame) -> pd.Series:
    """Seconds the comparison lap is behind the reference at each metre (common range only)."""
    common = ref.index.intersection(cmp.index)
    delta: pd.Series = cmp.loc[common, "lap_time_s"] - ref.loc[common, "lap_time_s"]
    return delta


def _runs(mask: np.ndarray) -> list[tuple[int, int]]:
    """Inclusive (start, end) index pairs of consecutive True values."""
    edges = np.diff(np.concatenate([[0], mask.astype(int), [0]]))
    starts = np.flatnonzero(edges == 1)
    ends = np.flatnonzero(edges == -1) - 1
    return list(zip(starts.tolist(), ends.tolist(), strict=True))


def detect_corners(ref: pd.DataFrame) -> pd.DataFrame:
    """Corners of a resampled lap: stretches where the smoothed path curvature is high."""
    dist = ref.index.to_numpy(dtype=float)
    heading = np.unwrap(np.arctan2(np.gradient(ref["pos_x"]), np.gradient(ref["pos_z"])))
    curvature = np.gradient(heading, dist)
    step = float(np.median(np.diff(dist))) if len(dist) > 1 else 1.0
    window = max(1, round(CORNER_SMOOTH_M / step))
    smooth = pd.Series(curvature).rolling(window, center=True, min_periods=1).mean().to_numpy()
    runs: list[tuple[int, int]] = []
    for start, end in _runs(np.abs(smooth) > CORNER_CURVATURE):
        if runs and dist[start] - dist[runs[-1][1]] < CORNER_MERGE_GAP_M:
            runs[-1] = (runs[-1][0], end)
        else:
            runs.append((start, end))
    rows: list[dict[str, float]] = []
    for start, end in runs:
        if dist[end] - dist[start] < CORNER_MIN_LENGTH_M:
            continue
        apex = start + int(np.argmax(np.abs(smooth[start : end + 1])))
        rows.append(
            {
                "corner": len(rows) + 1,
                "start_m": dist[start],
                "end_m": dist[end],
                "apex_m": dist[apex],
            }
        )
    return pd.DataFrame(rows, columns=["corner", "start_m", "end_m", "apex_m"])
