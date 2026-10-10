"""Run the whole analysis for one session; the app's single entry point."""

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from gt7telemetry.analysis.grip import (
    Envelope,
    add_body_accel,
    add_sideslip,
    add_understeer,
    load_envelope,
)
from gt7telemetry.analysis.laps import (
    add_distance,
    add_lap_ids,
    detect_corners,
    lap_table,
    resample_lap,
    time_delta,
)
from gt7telemetry.analysis.tyres import (
    WHEELS,
    add_slip,
    add_temp_state,
    build_stints,
    classify_slip,
    detect_pit_stops,
    pct_in_window,
    pit_lap_ids,
    stint_trends,
)
from gt7telemetry.config import TyreConfig
from gt7telemetry.recorder.session import SessionMeta, Stint, read_meta
from gt7telemetry.replay.reader import load_frames


@dataclass
class SessionAnalysis:
    session_dir: Path
    meta: SessionMeta
    frames: pd.DataFrame
    laps: pd.DataFrame
    stints: list[Stint]
    trends: pd.DataFrame
    envelope: Envelope
    resampled: dict[int, pd.DataFrame]


def _stint_of(lap_id: int, stints: list[Stint]) -> int:
    for n, s in enumerate(stints, start=1):
        if s.first_lap_id <= lap_id <= s.last_lap_id:
            return n
    return 0


def analyse_session(session_dir: Path, roots: Sequence[Path], cfg: TyreConfig) -> SessionAnalysis:
    meta = read_meta(session_dir)
    frames = add_distance(add_lap_ids(load_frames(session_dir)))
    frames = classify_slip(add_slip(frames), cfg)
    frames = add_understeer(add_sideslip(add_body_accel(frames)))

    lap_ids = sorted(int(i) for i in frames["lap_id"].unique())
    stops = detect_pit_stops(frames)
    if any(s.origin == "manual" for s in meta.stints):
        stints = list(meta.stints)
    else:
        stints = build_stints(stops, lap_ids, meta.compound) if lap_ids else []

    laps = lap_table(frames, pit_lap_ids(stops, lap_ids))
    laps["stint"] = [_stint_of(int(i), stints) for i in laps["lap_id"]]

    stint_by_frame = frames["lap_id"].map(dict(zip(laps["lap_id"], laps["stint"], strict=True)))
    parts = []
    pct_rows: dict[int, dict[str, float]] = {}
    for n in [0, *range(1, len(stints) + 1)]:
        sub = frames[stint_by_frame == n]
        if sub.empty:
            continue
        compound = stints[n - 1].compound if n else None
        window = cfg.windows.get(compound.upper()) if compound else None
        sub = add_temp_state(sub, window)
        parts.append(sub)
        for lap_id in sub["lap_id"].unique():
            pct_rows[int(lap_id)] = pct_in_window(sub[sub["lap_id"] == lap_id], window)
    if parts:
        frames = pd.concat(parts).sort_index()
    for w in WHEELS:
        laps[f"pct_in_window_{w}"] = [
            pct_rows.get(int(i), {}).get(w, np.nan) for i in laps["lap_id"]
        ]

    trends = stint_trends(laps, frames, stints)
    envelope = load_envelope(
        roots, meta.car_id or 0, meta.track, (frames, laps), current_dir=session_dir
    )
    frames["limit_pct"] = 100.0 * envelope.limit_fraction(
        frames["a_long_g"].to_numpy(), frames["a_lat_g"].to_numpy()
    )
    resampled = {
        int(i): resample_lap(frames[frames["lap_id"] == i])
        for i in laps.loc[laps["valid"], "lap_id"]
    }
    return SessionAnalysis(session_dir, meta, frames, laps, stints, trends, envelope, resampled)


def reference_candidates(a: SessionAnalysis) -> list[int]:
    """Laps that may be used as reference: valid and not suspect, fastest first."""
    good = a.laps[a.laps["valid"] & ~a.laps["suspect"]].sort_values("time_s")
    return [int(i) for i in good["lap_id"]]


def _rising_edges(flags: pd.Series) -> int:
    f = flags.astype(bool)
    return int((f & ~f.shift(fill_value=False)).sum())


def corner_table(a: SessionAnalysis, ref_lap_id: int, cmp_lap_id: int) -> pd.DataFrame:
    """Per corner of the reference lap: time lost by the comparison lap and its tyre events."""
    ref, cmp = a.resampled[ref_lap_id], a.resampled[cmp_lap_id]
    delta = time_delta(ref, cmp)
    rows = []
    for c in detect_corners(ref).itertuples():
        zone = delta.loc[c.start_m : c.end_m]
        seg = cmp.loc[c.start_m : c.end_m]
        if zone.empty:
            continue
        rows.append(
            {
                "corner": c.corner,
                "start_m": c.start_m,
                "end_m": c.end_m,
                "time_lost_s": float(zone.iloc[-1] - zone.iloc[0]),
                "max_limit_pct": float(seg["limit_pct"].max()),
                "lockups": sum(_rising_edges(seg[f"lockup_{w}"]) for w in WHEELS),
                "wheelspins": sum(_rising_edges(seg[f"wheelspin_{w}"]) for w in WHEELS),
                "peak_understeer": float(seg["understeer_idx"].max()),
            }
        )
    return pd.DataFrame(
        rows,
        columns=[
            "corner", "start_m", "end_m", "time_lost_s", "max_limit_pct",
            "lockups", "wheelspins", "peak_understeer",
        ],
    )  # fmt: skip
