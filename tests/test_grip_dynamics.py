import math
import warnings

import numpy as np
import pandas as pd
import pytest

from gt7telemetry.analysis.grip import (
    FORWARD,
    G,
    add_body_accel,
    add_sideslip,
    add_understeer,
    rotate_to_body,
)
from gt7telemetry.analysis.laps import add_distance, add_lap_ids
from tests.helpers.synth import session

ARC = math.pi * 50


def prepared(**kw: float) -> pd.DataFrame:
    return add_distance(add_lap_ids(session(1, **kw)))


def arc_mask(df: pd.DataFrame, margin: float = 15.0) -> pd.Series:
    d = df.distance_m
    return ((d > 300 + margin) & (d < 300 + ARC - margin)) | (
        (d > 600 + ARC + margin) & (d < 600 + 2 * ARC - margin)
    )


def straight_mask(df: pd.DataFrame, margin: float = 15.0) -> pd.Series:
    d = df.distance_m
    return ((d > margin) & (d < 300 - margin)) | (
        (d > 300 + ARC + margin) & (d < 600 + ARC - margin)
    )


def test_identity_and_yaw_rotation() -> None:
    v = np.array([[1.0, 2.0, 3.0]])
    assert np.allclose(rotate_to_body(v, np.array([[0.0, 0.0, 0.0, 1.0]])), v)
    q90 = np.array([[0.0, math.sin(math.pi / 4), 0.0, math.cos(math.pi / 4)]])
    assert np.allclose(rotate_to_body(np.array([[1.0, 0.0, 0.0]]), q90), [[0.0, 0.0, 1.0]])


def test_circle_lateral_acceleration_is_v2_over_r() -> None:
    df = add_body_accel(prepared(speed_ms=30.0))
    arc = df[arc_mask(df)]
    assert arc.a_lat_g.abs().median() == pytest.approx(30**2 / 50 / G, rel=0.02)
    assert arc.a_long_g.abs().median() < 0.02
    assert df[straight_mask(df)].a_lat_g.abs().median() < 0.02


def test_braking_gives_negative_longitudinal_acceleration() -> None:
    df = prepared(speed_ms=30.0)
    t = df.t_recv - df.t_recv.iloc[0]
    speed = 30.0 - 5.0 * t  # 5 m/s² ≈ 0.51 g
    df["vel_z"] = df.vel_z / 30.0 * speed
    df["vel_x"] = df.vel_x / 30.0 * speed
    out = add_body_accel(df)
    first = out[straight_mask(out) & (out.distance_m < 200)]
    assert first.a_long_g.median() == pytest.approx(-5.0 / G, rel=0.02)


def test_sideslip_zero_when_aligned_and_ten_when_rotated() -> None:
    df = prepared()
    assert add_sideslip(df).sideslip_deg.abs().max() < 0.5
    psi = 2 * np.arctan2(df.rot_qy, df.rot_qw) + math.radians(10)
    df["rot_qy"], df["rot_qw"] = np.sin(psi / 2), np.cos(psi / 2)
    assert add_sideslip(df).sideslip_deg.abs().median() == pytest.approx(10.0, abs=0.1)


def test_understeer_index() -> None:
    df = add_body_accel(prepared(speed_ms=10.0))  # 0.2 g in the arcs: calibration frames
    neutral = add_understeer(df)
    assert neutral.understeer_idx[arc_mask(df)].abs().max() < 0.02
    second_arc = df.distance_m > 600 + ARC
    df.loc[second_arc, "a_lat_g"] = 1.0
    df.loc[second_arc, "ang_vel_y"] *= 0.7
    out = add_understeer(df)
    assert out.understeer_idx[second_arc & arc_mask(df)].median() == pytest.approx(0.3, abs=0.01)
    assert out.understeer_idx[straight_mask(df)].isna().all()


def test_understeer_nan_without_steering_or_speed() -> None:  # Review Focus 3 and 4
    df = add_body_accel(prepared(speed_ms=10.0))
    no_steer = df.copy()
    no_steer["steering"] = None
    assert add_understeer(no_steer).understeer_idx.isna().all()
    stopped = df.copy()
    stopped.loc[stopped.index[:100], "speed_ms"] = 0.0
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        out = add_understeer(add_sideslip(stopped))
    assert out.understeer_idx.iloc[:100].isna().all()
    assert out.sideslip_deg.iloc[:100].isna().all()


def test_forward_axis_matches_a_real_gt7_frame() -> None:
    """Pinned on a real frame (Spa, Gr.3, 2026-10-27): the car's velocity seen in the body frame
    must point along FORWARD."""
    vel = np.array([[15.43507, 4.14041, 49.42761]])
    quat = np.array([[-0.00623, -0.98634, 0.04317, 0.15886]])
    body = rotate_to_body(vel, quat)[0]
    assert body @ FORWARD == pytest.approx(51.93861, rel=0.02)
