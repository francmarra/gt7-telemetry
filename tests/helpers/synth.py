"""Synthetic sessions: constant-speed laps around a stadium-shaped track.

Track (top view, x/z plane, y up): straight along +z from (0, 0) to (0, S), 180° arc around
(R, S), straight along -z from (2R, S) to (2R, 0), 180° arc around (R, 0) back to the start.
The car's body axes are GT7's (forward = -z, up = +y), so the quaternion is a rotation about +y
by psi + pi, which points the body's -z along the heading (sin psi, 0, cos psi).
"""

import math
from collections.abc import Callable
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


def session_with(speeds_ms: list[float], fuel_pct_per_lap: float) -> pd.DataFrame:
    """One stadium lap per speed (lap times follow), with fuel falling linearly with distance
    by `fuel_pct_per_lap` of the tank per lap, starting full."""
    out, t, pid, last = [], 0.0, 0, -1
    for n, speed in enumerate(speeds_ms):
        lap = stadium_lap(speed_ms=speed, lap=1 + n, t0=t, packet_id0=pid, last_lap_ms=last)
        frac = np.arange(len(lap)) / len(lap)
        lap["fuel"] = 100.0 - fuel_pct_per_lap * (n + frac)
        out.append(lap)
        last = round(len(lap) / 60 * 1000)
        t += len(lap) / 60
        pid += len(lap)
    return pd.concat(out, ignore_index=True)


def write_session(
    root: Path,
    df: pd.DataFrame,
    name: str = "2026-10-10_1200_car3345",
    track: str = "spa",
    compound: str | None = "RM",
    started_at: str = "2026-10-10T12:00:00",
    fuel_mult: float | None = None,
    wear_mult: float | None = None,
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
            frames=len(df), incomplete=False, fuel_mult=fuel_mult, wear_mult=wear_mult,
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


def accel_run(
    force: Callable[[np.ndarray], np.ndarray],
    ratios: dict[int, float],
    shift_rpm: float,
    rev_limit: float = 8000.0,
    c2: float = 0.0004,
    c0: float = 0.1,
    climb: float = 0.0,
    climb_gear: int | None = None,
    repeats: int = 8,
    hz: int = 60,
    car_id: int = 3345,
) -> pd.DataFrame:
    """Straight full-throttle runs from 5 m/s through every gear (one lap per run).

    Engine model: a = k_g * force(rpm) - c2 * v² - c0 - G * climb, rpm = k_g * v, shifting at
    shift_rpm with 0.2 s off throttle; the road climbs (sin = climb) only in climb_gear if
    given. The car points along world +z (GT7 body -z forward).
    """
    g_ms2 = 9.80665
    gears = sorted(ratios)
    rows: list[tuple[int, float, int, float, float, float]] = []  # lap, v, gear, rpm, thr, sin
    for lap in range(1, repeats + 1):
        v, gi, off = 5.0, 0, 0.0
        gear_frames = 0
        while True:
            k = ratios[gears[gi]]
            rpm = k * v
            stalled = gear_frames > 20 * hz  # the engine cannot reach shift_rpm in this gear
            if off <= 0 and (rpm >= shift_rpm or stalled):
                gear_frames = 0
                if gi == len(gears) - 1:
                    break
                gi, off = gi + 1, 0.2
                continue
            throttle = 0.0 if off > 0 else 1.0
            drive = k * float(force(np.array([rpm]))[0]) if throttle else 0.0
            sin = climb if climb_gear in (None, gears[gi]) else 0.0
            rows.append((lap, v, gears[gi], rpm, throttle, sin))
            v += (drive - c2 * v**2 - c0 - g_ms2 * sin) / hz
            off -= 1 / hz
            gear_frames += 1
    lap_, v_, gear_, rpm_, thr_, sin_ = (np.array(c) for c in zip(*rows, strict=True))
    n = len(rows)
    base = stadium_lap().iloc[[0] * n].reset_index(drop=True)
    i = np.arange(n)
    flat = np.sqrt(1 - sin_**2)
    base["packet_id"] = i
    base["t_recv"] = i / hz
    base["lap"] = lap_.astype(int)
    base["last_lap_ms"] = -1
    base["best_lap_ms"] = -1
    base["speed_ms"] = v_
    base["gear"] = gear_.astype(int)
    base["rpm"] = rpm_
    base["throttle"] = thr_
    base["vel_x"], base["vel_y"], base["vel_z"] = 0.0, v_ * sin_, v_ * flat
    base["pos_x"], base["pos_y"] = 0.0, 0.0
    base["pos_z"] = np.cumsum(v_ * flat) / hz
    base["rot_qx"], base["rot_qy"], base["rot_qz"], base["rot_qw"] = 0.0, 1.0, 0.0, 0.0
    base["ang_vel_y"] = 0.0
    base["steering"] = 0.0
    base["car_id"] = car_id
    base["rpm_alert_min"] = 0
    base["rpm_alert_max"] = int(rev_limit)
    for w in ("fl", "fr", "rl", "rr"):
        base[f"wheel_rps_{w}"] = v_ / TYRE_RADIUS
    return base[list(FRAME_COLUMNS)]
