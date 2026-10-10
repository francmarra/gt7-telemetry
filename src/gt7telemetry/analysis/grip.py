"""Grip analysis: body-frame acceleration, sideslip, understeer and the g-g envelope."""

import numpy as np
import pandas as pd

G = 9.80665
# Car body axes in GT7's frame (y up). Pinned against real data in tests/test_real_data.py.
FORWARD = np.array([0.0, 0.0, 1.0])
UP = np.array([0.0, 1.0, 0.0])
RIGHT = np.cross(FORWARD, UP)

MIN_SPEED_MS = 3.0
MIN_STEERING_RAD = 0.02
CALIBRATION_MAX_LAT_G = 0.3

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
    """Add a_long_g / a_lat_g: smoothed acceleration in the car frame, in g, per lap."""
    out = frames.copy()
    accel = np.zeros((len(out), 3))
    positions = np.arange(len(out))
    for _, idx in out.groupby("lap_id").indices.items():
        if len(idx) < 2:
            continue
        t = out["t_recv"].to_numpy()[idx]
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
