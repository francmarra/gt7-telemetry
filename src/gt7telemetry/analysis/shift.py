"""Ideal upshift RPM per car, learned from full-throttle samples of the driver's own sessions.

Every gear drives the same engine, so one force curve F(rpm) explains all of them:
    a = k_g * F(rpm) - c2 * v² - c0        (k_g = rpm per m/s in gear g)
fitted by linear least squares with F piecewise linear on NODE_RPM nodes. The ideal shift from
g to g+1 is the lowest rpm at which g+1, at the same speed, pushes at least as hard.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow as pa

from gt7telemetry.analysis.grip import G, add_body_accel
from gt7telemetry.analysis.laps import add_distance, add_lap_ids
from gt7telemetry.analysis.tyres import WHEELS, add_slip
from gt7telemetry.recorder.session import read_meta
from gt7telemetry.recorder.writer import FRAMES_FILE
from gt7telemetry.replay.reader import list_sessions, load_frames

MIN_THROTTLE = 0.98
MAX_LAT_G = 0.3
MIN_SPEED_MS = 8.0
SETTLE_S = 0.3
NODE_RPM = 250.0
MIN_NODE_SAMPLES = 30
SEARCH_STEP_RPM = 25.0
MAX_SESSIONS = 20
MAX_FIT_SLIP = 0.05  # any wheel: above this the tyres, not the engine, limit the push
LIFT_FRAMES = 5  # add_body_accel smooths over 9 frames: keep clear of lifts and shifts
LIMITER_MARGIN_RPM = 100.0


@dataclass(frozen=True)
class EngineFit:
    rpm_nodes: np.ndarray
    force: np.ndarray  # NaN where a node has too few samples
    ratios: dict[int, float]
    c2: float
    c0: float


@dataclass(frozen=True)
class ShiftPoints:
    points: dict[int, float | None]  # gear shifted from -> rpm, None = not enough data
    top_gear: int | None
    source: str


def useful_samples(frames: pd.DataFrame, wheelspin_slip: float) -> pd.DataFrame:
    """Full throttle, straight, settled in gear, no wheelspin: gear, rpm, speed and the
    engine's share of the acceleration (slope added back), in m/s²."""
    f = add_slip(add_body_accel(add_distance(add_lap_ids(frames))))
    changed = f["gear"].ne(f["gear"].shift())
    since_shift = f["t_s"] - f["t_s"].where(changed).ffill()
    spin = f[[f"slip_{w}" for w in WHEELS]].max(axis=1) > wheelspin_slip
    lift = (f["throttle"] < MIN_THROTTLE) | changed
    near_lift = lift.rolling(2 * LIFT_FRAMES + 1, center=True, min_periods=1).max().astype(bool)
    limiter = (f["rpm_alert_max"] > 0) & (f["rpm"] >= f["rpm_alert_max"] - LIMITER_MARGIN_RPM)
    mask = (
        (f["throttle"] >= MIN_THROTTLE)
        & (f["brake"] == 0)
        & (f["a_lat_g"].abs() < MAX_LAT_G)
        & (f["speed_ms"] > MIN_SPEED_MS)
        & (since_shift >= SETTLE_S)
        & f["on_track"]
        & ~f["paused"]
        & ~f["loading"]
        & ~spin
        & ~near_lift
        & ~limiter
        & (f["gear"] > 0)
    )
    out = f.loc[mask, ["gear", "rpm", "speed_ms"]].copy()
    out["a_ms2"] = (f.loc[mask, "a_long_g"] + f.loc[mask, "vel_y"] / f.loc[mask, "speed_ms"]) * G
    return out


def fit_engine(sessions: Sequence[pd.DataFrame], wheelspin_slip: float) -> EngineFit | None:
    parts = [useful_samples(s, wheelspin_slip) for s in sessions if len(s)]
    return fit_samples(pd.concat(parts, ignore_index=True)) if parts else None


def fit_samples(s: pd.DataFrame) -> EngineFit | None:
    """Least-squares engine curve from useful_samples() rows (gear, rpm, speed_ms, a_ms2)."""
    if s.empty:
        return None
    gear = s["gear"].to_numpy(dtype=int)
    rpm_per_ms = (s["rpm"] / s["speed_ms"]).to_numpy(dtype=float)
    ratios = {
        int(g): float(np.median(rpm_per_ms[gear == g]))
        for g in np.unique(gear)
        if (gear == g).sum() >= MIN_NODE_SAMPLES
    }
    if len(ratios) < 2:
        return None
    s = s[s["gear"].isin(list(ratios))]
    rpm = s["rpm"].to_numpy(dtype=float)
    lo = np.floor(rpm.min() / NODE_RPM) * NODE_RPM
    nodes = np.arange(lo, rpm.max() + NODE_RPM, NODE_RPM)
    j = np.minimum(((rpm - lo) // NODE_RPM).astype(int), len(nodes) - 2)
    w = (rpm - nodes[j]) / NODE_RPM
    support = np.bincount(j, minlength=len(nodes)) + np.bincount(j + 1, minlength=len(nodes))
    keep = support >= MIN_NODE_SAMPLES
    # only the contiguous run of dense nodes with the most samples: a detached block (slow-corner
    # exits in 1st) cannot inform a shift point and made the system rank-deficient on real data
    dense = np.flatnonzero(keep)
    runs = np.split(dense, np.flatnonzero(np.diff(dense) > 1) + 1)
    main = max(runs, key=lambda r: int(support[r].sum()))
    keep = np.zeros(len(nodes), dtype=bool)
    keep[main] = True
    rows = keep[j] & keep[j + 1]  # a sample touching a sparse node would bias its neighbour
    touched = np.zeros(len(nodes), dtype=bool)
    touched[j[rows]] = touched[j[rows] + 1] = True
    keep &= touched  # a dense node whose rows were all dropped would be an all-zero column
    if rows.sum() < MIN_NODE_SAMPLES:
        return None
    k = s["gear"].map(ratios).to_numpy(dtype=float)[rows]
    v = s["speed_ms"].to_numpy(dtype=float)[rows]
    jj, ww = j[rows], w[rows]
    n_nodes = len(nodes)
    a_mat = np.zeros((len(k), n_nodes + 2))
    idx = np.arange(len(k))
    a_mat[idx, jj] += k * (1 - ww)
    a_mat[idx, jj + 1] += k * ww
    a_mat[:, n_nodes] = -(v**2)
    a_mat[:, n_nodes + 1] = -1.0
    cols = np.concatenate([keep, [True, True]])
    a_mat = a_mat[:, cols]
    scale = np.linalg.norm(a_mat, axis=0)
    if np.any(scale == 0):
        return None
    sol, _, rank, _ = np.linalg.lstsq(
        a_mat / scale, s["a_ms2"].to_numpy(dtype=float)[rows], rcond=None
    )
    if rank < a_mat.shape[1]:
        return None
    sol = sol / scale
    force = np.full(n_nodes, np.nan)
    force[keep] = sol[:-2]
    return EngineFit(nodes, force, ratios, float(sol[-2]), float(sol[-1]))


def _force_at(fit: EngineFit, rpm: float) -> float:
    """F interpolated between two defined nodes; NaN outside the data."""
    nodes = fit.rpm_nodes
    if not nodes[0] <= rpm <= nodes[-1]:
        return float("nan")
    j = min(int((rpm - nodes[0]) // NODE_RPM), len(nodes) - 2)
    w = (rpm - nodes[j]) / NODE_RPM
    return float(fit.force[j] * (1 - w) + fit.force[j + 1] * w)


def shift_points(fit: EngineFit, rev_limit: float) -> dict[int, float | None]:
    out: dict[int, float | None] = {}
    defined = fit.rpm_nodes[np.isfinite(fit.force)]
    if len(defined) == 0:
        return out
    for g, k in sorted(fit.ratios.items()):
        k_next = fit.ratios.get(g + 1)
        if k_next is None:
            continue
        r = max(float(defined.min()), float(defined.min()) * k / k_next)
        point: float | None = rev_limit
        while r <= rev_limit:
            here, there = _force_at(fit, r), _force_at(fit, r * k_next / k)
            if not (np.isfinite(here) and np.isfinite(there)) or here <= 0 or there <= 0:
                point = None
                break
            if k_next * there >= k * here:
                point = r
                break
            r += SEARCH_STEP_RPM
        out[g] = point
    return out


def learn_shift_points(roots: Sequence[Path], car_id: int, bop: str | None) -> ShiftPoints:
    """Shift points for this car from its completed sessions: same BoP first, else any BoP."""
    car = [
        p
        for p in list_sessions(*roots)
        if (p / FRAMES_FILE).exists() and read_meta(p).car_id == car_id
    ]
    same = [p for p in car if bop is not None and read_meta(p).bop == bop]
    chosen, label = (same, f"BoP {bop}") if same else (car, "any BoP")
    frames = []
    for p in chosen[:MAX_SESSIONS]:
        try:
            df = load_frames(p)
        except (OSError, pa.ArrowException):
            continue  # unreadable session: learn from the others
        df = df[df["car_id"] == car_id]  # GT7's autopilot can swap cars mid-recording
        if len(df):
            frames.append(df.reset_index(drop=True))
    fit = fit_engine(frames, MAX_FIT_SLIP) if frames else None
    if fit is None:
        return ShiftPoints({}, None, f"no shift data for car {car_id}")
    alerts = [int(f["rpm_alert_max"].max()) for f in frames]
    rev_limit = (
        float(max(alerts)) if max(alerts) > 0 else float(max(f["rpm"].max() for f in frames))
    )
    return ShiftPoints(
        shift_points(fit, rev_limit),
        max(int(f["gear"].max()) for f in frames),  # gears never driven flat out count too
        f"car {car_id}, {label}, {len(frames)} sessions",
    )
