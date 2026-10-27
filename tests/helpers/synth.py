"""Synthetic sessions: constant-speed laps around a stadium-shaped track.

Track (top view, x/z plane, y up): straight along +z from (0, 0) to (0, S), 180° arc around
(R, S), straight along -z from (2R, S) to (2R, 0), 180° arc around (R, 0) back to the start.
The car's body axes are GT7's (forward = -z, up = +y), so the quaternion is a rotation about +y
by psi + pi, which points the body's -z along the heading (sin psi, 0, cos psi).
"""

import math
from pathlib import Path

import numpy as np
import pandas as pd

from gt7telemetry.capture.frame import FRAME_COLUMNS, TelemetryFrame

TYRE_RADIUS = 0.33
STEER_GAIN = 3.0  # steering (rad) = STEER_GAIN * curvature (1/m); neutral car


def track_length(straight_m: float = 300.0, radius_m: float = 50.0) -> float:
    return 2 * straight_m + 2 * math.pi * radius_m


def _geometry(s: np.ndarray, straight_m: float, radius_m: float) -> tuple[np.ndarray, ...]:
    """Position (x, z), heading psi and curvature at path distance s (wrapped to one lap)."""
    S, R = straight_m, radius_m
    arc = math.pi * R
    s = np.mod(s, 2 * S + 2 * arc)
    x, z, psi, k = (np.zeros_like(s) for _ in range(4))
    a = s < S
    x[a], z[a], psi[a] = 0.0, s[a], 0.0
    b = (s >= S) & (s < S + arc)
    phi = (s[b] - S) / R
    x[b], z[b], psi[b], k[b] = R - R * np.cos(phi), S + R * np.sin(phi), phi, 1 / R
    c = (s >= S + arc) & (s < 2 * S + arc)
    x[c], z[c], psi[c] = 2 * R, S - (s[c] - S - arc), math.pi
    d = s >= 2 * S + arc
    phi = (s[d] - 2 * S - arc) / R
    x[d], z[d], psi[d], k[d] = R + R * np.cos(phi), -R * np.sin(phi), math.pi + phi, 1 / R
    return x, z, psi, k


def stadium_lap(
    speed_ms: float = 40.0,
    straight_m: float = 300.0,
    radius_m: float = 50.0,
    hz: int = 60,
    lap: int = 1,
    t0: float = 0.0,
    packet_id0: int = 0,
    last_lap_ms: int = -1,
) -> pd.DataFrame:
    length = track_length(straight_m, radius_m)
    n = round(length / speed_ms * hz)
    i = np.arange(n)
    s = i * speed_ms / hz
    x, z, psi, k = _geometry(s, straight_m, radius_m)
    ones = np.ones(n)
    df = pd.DataFrame(
        {
            "packet_id": packet_id0 + i,
            "t_recv": t0 + i / hz,
            "lap": lap,
            "laps_total": 0,
            "best_lap_ms": last_lap_ms,
            "last_lap_ms": last_lap_ms,
            "speed_ms": speed_ms * ones,
            "rpm": 6000.0 * ones,
            "gear": 4,
            "throttle": 1.0 * ones,
            "brake": 0.0 * ones,
            "pos_x": x,
            "pos_y": 0.0 * ones,
            "pos_z": z,
            "vel_x": speed_ms * np.sin(psi),
            "vel_y": 0.0 * ones,
            "vel_z": speed_ms * np.cos(psi),
            "rot_qx": 0.0 * ones,
            "rot_qy": np.sin((psi + np.pi) / 2),
            "rot_qz": 0.0 * ones,
            "rot_qw": np.cos((psi + np.pi) / 2),
            "ang_vel_x": 0.0 * ones,
            "ang_vel_y": speed_ms * k,
            "ang_vel_z": 0.0 * ones,
            "steering": STEER_GAIN * k,
            "tcs_active": False,
            "asm_active": False,
            "car_id": 3345,
            "fuel": 50.0 * ones,
            "fuel_capacity": 100.0 * ones,
            "on_track": True,
            "paused": False,
            "loading": False,
            "rpm_alert_min": 6500,
            "rpm_alert_max": 7500,
        }
    )
    for w in ("fl", "fr", "rl", "rr"):
        df[f"tyre_temp_{w}"] = 80.0
        df[f"wheel_rps_{w}"] = speed_ms / TYRE_RADIUS
        df[f"tyre_radius_{w}"] = TYRE_RADIUS
        df[f"susp_height_{w}"] = 0.1
    return df[list(FRAME_COLUMNS)]


def session(laps: int, t0: float = 0.0, first_lap: int = 1, **kw: float) -> pd.DataFrame:
    """Consecutive laps with consistent lap numbers, last_lap_ms, packet ids and times."""
    out, t, pid, last = [], t0, 0, -1
    for n in range(laps):
        lap = stadium_lap(lap=first_lap + n, t0=t, packet_id0=pid, last_lap_ms=last, **kw)  # type: ignore[arg-type]
        out.append(lap)
        frames = len(lap)
        hz = kw.get("hz", 60)
        last = round(frames / hz * 1000)
        t += frames / hz
        pid += frames
    return pd.concat(out, ignore_index=True)


def write_session(
    root: Path,
    df: pd.DataFrame,
    name: str = "2026-10-10_1200_car3345",
    track: str = "spa",
    compound: str | None = "RM",
    started_at: str = "2026-10-10T12:00:00",
) -> Path:
    """Write a synthetic frame DataFrame as a recorded session directory."""
    from gt7telemetry import PARSER_VERSION
    from gt7telemetry.recorder.session import SessionMeta, write_meta

    path = root / name
    path.mkdir(parents=True)
    df.to_parquet(path / "frames.parquet")
    write_meta(
        path,
        SessionMeta(
            car_id=int(df["car_id"].iloc[0]) if len(df) else None, track=track,
            compound=compound, started_at=started_at, parser_version=PARSER_VERSION,
            frames=len(df), incomplete=False,
        ),
    )  # fmt: skip
    return path


def to_frames(df: pd.DataFrame) -> list[TelemetryFrame]:
    """Rows of a synthetic frame DataFrame as TelemetryFrame objects (plain Python types)."""
    cast = {name: f.type for name, f in TelemetryFrame.__dataclass_fields__.items()}
    out = []
    for row in df[list(FRAME_COLUMNS)].to_dict("records"):
        values = {}
        for name, value in row.items():
            if cast[name] is bool:
                values[name] = bool(value)
            elif cast[name] is int:
                values[name] = int(value)
            elif value is None or math.isnan(value):
                values[name] = None
            else:
                values[name] = float(value)
        out.append(TelemetryFrame(**values))
    return out
