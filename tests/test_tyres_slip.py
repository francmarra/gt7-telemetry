import warnings

import numpy as np
import pandas as pd
import pytest

from gt7telemetry.analysis.laps import add_distance, add_lap_ids
from gt7telemetry.analysis.tyres import (
    WHEELS,
    add_slip,
    add_temp_state,
    classify_slip,
    pct_in_window,
)
from gt7telemetry.config import TempWindow, load_tyre_config
from tests.helpers.synth import TYRE_RADIUS, session


def test_rolling_wheel_has_zero_slip() -> None:
    df = add_slip(session(1))
    for w in WHEELS:
        assert df[f"slip_{w}"].abs().max() < 1e-3


def test_negative_wheel_speed_is_treated_as_magnitude() -> None:
    df = session(1)
    df["wheel_rps_fl"] *= -1
    assert add_slip(df)["slip_fl"].abs().max() < 1e-3


def test_locked_wheel_is_lockup() -> None:
    df = session(1).iloc[:10].copy()
    df["speed_ms"] = 30.0
    df["wheel_rps_fl"] = 0.0
    out = classify_slip(add_slip(df), load_tyre_config())
    assert np.allclose(out.slip_fl, -1.0)
    assert out.lockup_fl.all() and not out.wheelspin_fl.any() and not out.lockup_fr.any()


def test_spinning_wheel_is_wheelspin() -> None:
    df = session(1).iloc[:10].copy()
    df["speed_ms"] = 30.0
    df["wheel_rps_rr"] = 1.3 * 30.0 / TYRE_RADIUS
    out = classify_slip(add_slip(df), load_tyre_config())
    assert np.allclose(out.slip_rr, 0.3)
    assert out.wheelspin_rr.all() and not out.lockup_rr.any()


def test_slow_or_stopped_car_gives_nan_without_warnings() -> None:  # Review Focus 4
    df = session(1).iloc[:3].copy()
    df["speed_ms"] = [0.0, 2.9, 3.0]
    df["wheel_rps_fl"] = 0.0
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        out = classify_slip(add_slip(df), load_tyre_config())
    assert out.slip_fl.isna().tolist() == [True, True, False]
    assert not out.lockup_fl.iloc[0] and out.lockup_fl.iloc[2]


def test_temp_state_and_pct_in_window() -> None:
    df = add_distance(add_lap_ids(session(1)))
    half = len(df) // 2
    df["tyre_temp_fl"] = [60.0] * 5 + [100.0] * (len(df) - 5)
    df["tyre_temp_fr"] = [80.0] * half + [100.0] * (len(df) - half)
    out = add_temp_state(df, TempWindow(65, 95))
    assert out.temp_state_fl.iloc[0] == "below" and out.temp_state_fl.iloc[-1] == "above"
    assert out.temp_state_rl.eq("in").all()
    pct = pct_in_window(out, TempWindow(65, 95))
    assert pct["rl"] == pytest.approx(100.0)
    assert pct["fr"] == pytest.approx(50.0, abs=0.5)
    assert pct["fl"] == pytest.approx(0.0)


def test_unknown_compound_has_no_window() -> None:
    df = add_distance(add_lap_ids(session(1)))
    out = add_temp_state(df, None)
    assert out.temp_state_fl.isna().all()
    assert pct_in_window(out, None) == {}


def test_input_not_mutated() -> None:
    df = session(1)
    before = df.copy()
    add_slip(df)
    pd.testing.assert_frame_equal(df, before)
