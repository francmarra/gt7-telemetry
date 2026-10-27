from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from gt7telemetry import PARSER_VERSION
from gt7telemetry.analysis.grip import (
    G,
    add_body_accel,
    build_envelope,
    envelope_points,
    load_envelope,
)
from gt7telemetry.analysis.laps import add_distance, add_lap_ids, lap_table
from gt7telemetry.recorder.session import SessionMeta, write_meta
from tests.helpers.synth import session


def analysed(speed: float, car_id: int = 3345) -> tuple[pd.DataFrame, pd.DataFrame]:
    df = session(3, speed_ms=speed)
    df["car_id"] = car_id
    frames = add_body_accel(add_distance(add_lap_ids(df)))
    return frames, lap_table(frames)


def write_synth(root: Path, name: str, speed: float, car_id: int, track: str) -> Path:
    path = root / name
    path.mkdir(parents=True)
    df = session(3, speed_ms=speed)
    df["car_id"] = car_id
    df.to_parquet(path / "frames.parquet")
    write_meta(
        path,
        SessionMeta(
            car_id=car_id, track=track, compound="RM", started_at=f"2026-10-0{len(name)}T10:00:00",
            parser_version=PARSER_VERSION, incomplete=False,
        ),
    )  # fmt: skip
    return path


def test_points_on_circle_give_that_radius() -> None:
    th = np.linspace(-np.pi, np.pi, 3600, endpoint=False)
    env = build_envelope(1.2 * np.cos(th), 1.2 * np.sin(th), sessions=2)
    assert len(env.radii_g) == 36
    assert np.allclose(env.radii_g, 1.2, atol=1e-6)
    assert env.limit_fraction(np.array([1.2]), np.array([0.0]))[0] == pytest.approx(1.0)
    assert env.limit_fraction(np.array([0.0]), np.array([-0.6]))[0] == pytest.approx(0.5)
    assert np.isnan(env.limit_fraction(np.array([np.nan]), np.array([0.0]))[0])
    assert not env.provisional


def test_sparse_sector_is_interpolated() -> None:
    th = np.linspace(-np.pi, np.pi, 3600, endpoint=False)
    keep = ~((th > 0.1) & (th < 0.3))
    env = build_envelope(1.0 * np.cos(th[keep]), 1.0 * np.sin(th[keep]), sessions=1)
    assert np.isfinite(env.radii_g).all()
    assert np.allclose(env.radii_g, 1.0, atol=1e-6)


def test_single_session_is_provisional() -> None:
    frames, laps = analysed(30.0)
    pts = envelope_points(frames, laps)
    env = build_envelope(pts.a_long_g.to_numpy(), pts.a_lat_g.to_numpy(), sessions=1)
    assert env.provisional
    assert np.nanmax(env.radii_g) == pytest.approx(30**2 / 50 / G, rel=0.05)


def test_envelope_points_use_only_valid_laps() -> None:
    frames, laps = analysed(30.0)
    pts = envelope_points(frames, laps)
    valid_ids = set(laps.lap_id[laps.valid & ~laps.suspect])
    assert len(pts) == frames.lap_id.isin(valid_ids).sum()


def test_load_envelope_uses_matching_sessions_only(tmp_path: Path) -> None:
    write_synth(tmp_path, "a", 40.0, 3345, "spa")  # same car, same track
    write_synth(tmp_path, "bb", 50.0, 3345, "monza")  # same car, other track
    write_synth(tmp_path, "ccc", 50.0, 9999, "spa")  # other car, same track
    env = load_envelope([tmp_path], 3345, "spa", current=analysed(30.0))
    assert env.sessions == 2 and not env.provisional
    assert np.nanmax(env.radii_g) == pytest.approx(40**2 / 50 / G, rel=0.05)


def test_load_envelope_excludes_current_session_dir(tmp_path: Path) -> None:
    current = write_synth(tmp_path, "a", 40.0, 3345, "spa")
    env = load_envelope([tmp_path], 3345, "spa", current=analysed(40.0), current_dir=current)
    assert env.sessions == 1 and env.provisional


def test_tiny_or_missing_sectors_never_divide_by_zero() -> None:
    import warnings

    th = np.linspace(-np.pi, np.pi, 3600, endpoint=False)
    r = np.where(np.abs(th) < 0.5, 0.0, 1.0)  # forward sector has only zero-g points
    env = build_envelope(r * np.cos(th), r * np.sin(th), sessions=1)
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        f = env.limit_fraction(np.array([0.5, 0.0]), np.array([0.0, 1.0]))
        empty = build_envelope(np.array([]), np.array([]), sessions=1)
        g = empty.limit_fraction(np.array([0.5]), np.array([0.0]))
    assert np.isfinite(f).all() and np.isnan(g).all()


def test_load_envelope_without_current_session(tmp_path: Path) -> None:
    write_synth(tmp_path, "a", 40.0, 3345, "spa")
    env = load_envelope([tmp_path], 3345, "spa", current=None)
    assert env.sessions == 1
    assert np.nanmax(env.radii_g) == pytest.approx(40**2 / 50 / G, rel=0.05)
