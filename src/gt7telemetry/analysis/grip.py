"""Grip analysis: body-frame acceleration, sideslip, understeer and the g-g envelope."""

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

from gt7telemetry.analysis.laps import add_distance, add_lap_ids, lap_table
from gt7telemetry.analysis.tyres import WHEELS, detect_pit_stops, pit_lap_ids
from gt7telemetry.recorder.session import read_meta
from gt7telemetry.recorder.writer import FRAMES_FILE
from gt7telemetry.replay.reader import list_sessions

G = 9.80665
# Car body axes in GT7's frame (y up): the car faces -z. Pinned on a real frame in
# test_grip_dynamics.py; RIGHT = +x was checked on Spa's La Source (a right-hand hairpin).
FORWARD = np.array([0.0, 0.0, -1.0])
UP = np.array([0.0, 1.0, 0.0])
RIGHT = np.cross(FORWARD, UP)

MIN_SPEED_MS = 3.0
MIN_STEERING_RAD = 0.02
CALIBRATION_MAX_LAT_G = 0.3
ENVELOPE_SECTORS = 36
ENVELOPE_QUANTILE = 0.95
MIN_SECTOR_POINTS = 20
MIN_SECTOR_RADIUS_G = 0.05  # smaller radii are noise, not a grip limit

_VEL = ["vel_x", "vel_y", "vel_z"]
_QUAT = ["rot_qx", "rot_qy", "rot_qz", "rot_qw"]


def _rotate(vec: np.ndarray, quat: np.ndarray, inverse: bool) -> np.ndarray:
    u = quat[:, :3] * (-1.0 if inverse else 1.0)
    w = quat[:, 3:4]
    uv = np.cross(u, vec)
    result: np.ndarray = vec + 2.0 * w * uv + 2.0 * np.cross(u, uv)
    return result


def rotate_to_body(vec: np.ndarray, quat: np.ndarray) -> np.ndarray:
    """World vectors (N, 3) into the car's body frame, quaternions (N, 4) as (x, y, z, w)."""
    return _rotate(vec, quat, inverse=True)


def rotate_to_world(vec: np.ndarray, quat: np.ndarray) -> np.ndarray:
    return _rotate(vec, quat, inverse=False)


def add_body_accel(frames: pd.DataFrame, smooth_frames: int = 9) -> pd.DataFrame:
    """Add a_long_g / a_lat_g: smoothed acceleration in the car frame, in g, per lap.
    Needs `t_s` (de-jittered time, from add_distance)."""
    out = frames.copy()
    accel = np.zeros((len(out), 3))
    positions = np.arange(len(out))
    for _, idx in out.groupby("lap_id").indices.items():
        if len(idx) < 2:
            continue
        t = out["t_s"].to_numpy()[idx]
        vel = out[_VEL].to_numpy(dtype=float)[idx]
        raw = np.gradient(vel, t, axis=0)
        smooth = pd.DataFrame(raw).rolling(smooth_frames, center=True, min_periods=1).mean()
        accel[positions[idx]] = smooth.to_numpy()
    body = rotate_to_body(accel, out[_QUAT].to_numpy(dtype=float))
    out["a_long_g"] = body @ FORWARD / G
    out["a_lat_g"] = body @ RIGHT / G
    return out


def add_sideslip(frames: pd.DataFrame) -> pd.DataFrame:
    """Add sideslip_deg: signed angle, in the ground plane, from the car's nose to its velocity."""
    out = frames.copy()
    n = len(out)
    forward = rotate_to_world(np.tile(FORWARD, (n, 1)), out[_QUAT].to_numpy(dtype=float))
    vel = out[_VEL].to_numpy(dtype=float)
    forward_h = forward - np.outer(forward @ UP, UP)
    vel_h = vel - np.outer(vel @ UP, UP)
    angle = np.degrees(
        np.arctan2(np.cross(forward_h, vel_h) @ UP, np.einsum("ij,ij->i", forward_h, vel_h))
    )
    out["sideslip_deg"] = np.where(out["speed_ms"] >= MIN_SPEED_MS, angle, np.nan)
    return out


def add_understeer(frames: pd.DataFrame) -> pd.DataFrame:
    """Add understeer_idx = 1 - yaw / expected_yaw (positive = understeer, relative to the
    session's own low-g behaviour). Needs a_lat_g; NaN without steering data."""
    out = frames.copy()
    steer = pd.to_numeric(out["steering"], errors="coerce").to_numpy(dtype=float)
    speed = out["speed_ms"].to_numpy(dtype=float)
    yaw = out["ang_vel_y"].to_numpy(dtype=float)
    usable = (np.abs(np.nan_to_num(steer)) > MIN_STEERING_RAD) & (speed > MIN_SPEED_MS)
    calibration = usable & (np.abs(out["a_lat_g"].to_numpy()) < CALIBRATION_MAX_LAT_G)
    idx = np.full(len(out), np.nan)
    if calibration.any():
        gain = float(np.median(yaw[calibration] / (speed[calibration] * steer[calibration])))
        if np.isfinite(gain) and gain != 0:
            idx[usable] = 1.0 - yaw[usable] / (gain * speed[usable] * steer[usable])
    out["understeer_idx"] = idx
    return out


@dataclass(frozen=True)
class Envelope:
    """Empirical grip limit: g-g radius per angular sector, from the driver's own laps."""

    radii_g: np.ndarray
    sessions: int

    @property
    def provisional(self) -> bool:
        return self.sessions < 2

    def _sector(self, a_long_g: np.ndarray, a_lat_g: np.ndarray) -> np.ndarray:
        n = len(self.radii_g)
        theta = np.arctan2(a_lat_g, a_long_g)
        sector: np.ndarray = np.floor((theta + np.pi) / (2 * np.pi / n)).astype(int) % n
        return sector

    def limit_fraction(self, a_long_g: np.ndarray, a_lat_g: np.ndarray) -> np.ndarray:
        """Fraction of the envelope used at each point (1.0 = on the limit)."""
        a_long_g = np.asarray(a_long_g, dtype=float)
        a_lat_g = np.asarray(a_lat_g, dtype=float)
        finite = np.isfinite(a_long_g) & np.isfinite(a_lat_g)
        out = np.full(a_long_g.shape, np.nan)
        sector = self._sector(a_long_g[finite], a_lat_g[finite])
        radius = self.radii_g[sector]
        known = np.isfinite(radius) & (radius > 0)
        ratio = np.full(radius.shape, np.nan)
        ratio[known] = np.hypot(a_long_g[finite], a_lat_g[finite])[known] / radius[known]
        out[finite] = ratio
        return out


def build_envelope(
    a_long_g: np.ndarray,
    a_lat_g: np.ndarray,
    sessions: int,
    n_sectors: int = ENVELOPE_SECTORS,
    q: float = ENVELOPE_QUANTILE,
) -> Envelope:
    """Radius of each sector = q-quantile of |a|; sparse sectors interpolated from neighbours."""
    a_long_g = np.asarray(a_long_g, dtype=float)
    a_lat_g = np.asarray(a_lat_g, dtype=float)
    keep = np.isfinite(a_long_g) & np.isfinite(a_lat_g)
    probe = Envelope(np.zeros(n_sectors), sessions)
    sector = probe._sector(a_long_g[keep], a_lat_g[keep])
    mag = np.hypot(a_long_g[keep], a_lat_g[keep])
    radii = np.full(n_sectors, np.nan)
    for s in range(n_sectors):
        values = mag[sector == s]
        if len(values) >= MIN_SECTOR_POINTS:
            radius = float(np.quantile(values, q))
            if radius >= MIN_SECTOR_RADIUS_G:
                radii[s] = radius
    known = np.flatnonzero(np.isfinite(radii))
    if 0 < len(known) < n_sectors:
        idx = np.arange(n_sectors)
        xp = np.concatenate([known - n_sectors, known, known + n_sectors])
        fp = np.tile(radii[known], 3)
        radii = np.interp(idx, xp, fp)
    return Envelope(radii, sessions)


def envelope_points(frames: pd.DataFrame, laps: pd.DataFrame) -> pd.DataFrame:
    """Accelerations from valid, non-suspect laps, on track and moving."""
    good = laps.loc[laps["valid"] & ~laps["suspect"], "lap_id"]
    mask = frames["lap_id"].isin(good) & frames["on_track"] & (frames["speed_ms"] > MIN_SPEED_MS)
    return frames.loc[mask, ["a_long_g", "a_lat_g"]]


_ENVELOPE_COLUMNS = [
    "packet_id", "t_recv", "lap", "last_lap_ms", "speed_ms", "brake",
    "pos_x", "pos_y", "pos_z", *_VEL, *_QUAT,
    "fuel", "fuel_capacity", *[f"tyre_temp_{w}" for w in WHEELS],
    "on_track", "paused", "loading",
]  # fmt: skip


def _points_from_frames(frames: pd.DataFrame) -> pd.DataFrame:
    frames = add_distance(add_lap_ids(frames))
    stops = detect_pit_stops(frames)
    laps = lap_table(frames, pit_lap_ids(stops, frames["lap_id"].unique().tolist()))
    return envelope_points(add_body_accel(frames), laps)


def load_envelope(
    roots: Sequence[Path],
    car_id: int,
    track: str,
    current: tuple[pd.DataFrame, pd.DataFrame] | None,
    current_dir: Path | None = None,
) -> Envelope:
    """Envelope for this car and track from the current session (if any) plus every matching
    session found under `roots` (read in one DuckDB query)."""
    others = [
        p
        for p in list_sessions(*roots)
        if (current_dir is None or p.resolve() != current_dir.resolve())
        and (p / FRAMES_FILE).exists()
        and (m := read_meta(p)).car_id == car_id
        and m.track == track
    ]
    points = [] if current is None else [envelope_points(*current)]
    if others:
        files = [(p / FRAMES_FILE).as_posix() for p in others]
        cols = ", ".join(_ENVELOPE_COLUMNS)
        df = duckdb.execute(
            f"SELECT {cols}, filename FROM read_parquet(?, filename = true) "
            "ORDER BY filename, packet_id",
            [files],
        ).df()
        for _, frames in df.groupby("filename", sort=False):
            points.append(
                _points_from_frames(frames.drop(columns="filename").reset_index(drop=True))
            )
    allpts = pd.concat(points, ignore_index=True)
    return build_envelope(
        allpts["a_long_g"].to_numpy(),
        allpts["a_lat_g"].to_numpy(),
        sessions=(current is not None) + len(others),
    )
