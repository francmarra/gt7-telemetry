from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from gt7telemetry.analysis.laps import add_distance, add_lap_ids
from gt7telemetry.analysis.measured import grip_loss_pct_per_lap, lap_measures, measure_session
from tests.helpers.synth import session_with, track_length, write_session

SLOWING = [40.0, 40.0, 39.6, 39.2, 38.8, 38.4, 38.0, 37.6]


def _measures(df: pd.DataFrame) -> pd.DataFrame:
    return lap_measures(add_distance(add_lap_ids(df)))


def test_fuel_per_lap_and_per_km() -> None:
    m = _measures(session_with([40.0] * 8, 2.5))
    assert len(m) >= 5
    assert np.allclose(m["fuel_pct"], 2.5, atol=0.05)
    per_km = 2.5 / (track_length() / 1000)
    assert np.allclose(m["fuel_pct_per_km"], per_km, rtol=0.02)


def test_grip_loss_matches_falling_cornering_speed() -> None:
    m = _measures(session_with(SLOWING, 2.0))
    used = m[m["lap"] >= 2]
    v = np.array([SLOWING[int(lap) - 1] for lap in used["lap"]])
    rel = (v / v[0]) ** 2 * 100.0  # lateral g grows with v^2
    expected = -np.polyfit(used["lap"].to_numpy(dtype=float), rel, 1)[0]
    loss = grip_loss_pct_per_lap(m)
    assert loss is not None and loss > 0
    assert loss == pytest.approx(expected, rel=0.10)


def test_constant_speed_has_no_grip_loss() -> None:
    loss = grip_loss_pct_per_lap(_measures(session_with([40.0] * 8, 2.0)))
    assert loss is not None and abs(loss) < 0.05


def test_too_few_laps_gives_no_grip_value() -> None:
    assert grip_loss_pct_per_lap(_measures(session_with([40.0] * 5, 2.0))) is None


def test_pit_stop_ends_the_grip_stint() -> None:
    df = session_with([40.0] * 8, 2.0)
    lap5 = df.index[df["lap"] == 5]
    start = lap5[len(lap5) // 2]
    df.loc[start:, "fuel"] += 20.0  # refuel in the middle of lap 5
    m = _measures(df)
    assert 5 not in set(m["lap"])
    assert set(m.loc[m["stint"] == 1, "lap"]) <= {1, 2, 3, 4}
    assert (m["stint"] == 2).any()
    assert grip_loss_pct_per_lap(m) is None  # only laps 2-4 in stint 1


def _write(root: Path, df: pd.DataFrame, **kw: object) -> Path:
    return write_session(root, df, compound="RS", **kw)  # type: ignore[arg-type]


def test_measure_session_reports_values(tmp_path: Path) -> None:
    got = measure_session(_write(tmp_path, session_with(SLOWING, 2.5), fuel_mult=1, wear_mult=1))
    assert not isinstance(got, str)
    assert (got.car_id, got.track, got.compound, got.date) == (3345, "spa", "RS", "2026-10-10")
    assert got.fuel_pct_per_lap == pytest.approx(2.5, abs=0.05)
    assert got.laps >= 5 and got.grip_loss_pct_per_lap is not None


def test_zero_fuel_use_is_not_a_measure(tmp_path: Path) -> None:
    got = measure_session(_write(tmp_path, session_with([40.0] * 8, 0.0), fuel_mult=1, wear_mult=1))
    assert isinstance(got, str) and "no fuel use" in got


@pytest.mark.parametrize(("fuel", "wear"), [(None, 1), (1, None), (1, 2)])
def test_measure_session_skips_wrong_multipliers(
    tmp_path: Path, fuel: float | None, wear: float | None
) -> None:
    got = measure_session(
        _write(tmp_path, session_with([40.0] * 8, 2.0), fuel_mult=fuel, wear_mult=wear)
    )
    assert isinstance(got, str) and "multiplier" in got


def test_measure_session_needs_five_clean_laps(tmp_path: Path) -> None:
    got = measure_session(_write(tmp_path, session_with([40.0] * 4, 2.0), fuel_mult=1, wear_mult=1))
    assert isinstance(got, str) and "clean laps" in got


def test_manual_stints_override_detection() -> None:
    from gt7telemetry.recorder.session import Stint

    frames = add_distance(add_lap_ids(session_with([40.0] * 8, 2.0)))  # lap n has lap_id n - 1
    manual = [Stint(0, 3, "RS", "manual"), Stint(4, 7, None, "manual")]
    m = lap_measures(frames, manual)
    assert set(m.loc[m["stint"] == 1, "lap"]) == {1, 2, 3, 4}
    assert 5 not in set(m["lap"])  # out-lap of the second manual stint
    assert set(m.loc[m["stint"] == 2, "lap"]) == {6, 7}


def test_zero_fuel_capacity_is_not_a_measure(tmp_path: Path) -> None:
    df = session_with([40.0] * 8, 2.0)
    df["fuel_capacity"] = 0.0
    got = measure_session(_write(tmp_path, df, fuel_mult=1, wear_mult=1))
    assert isinstance(got, str) and "no fuel use" in got
