import math

import numpy as np
import pandas as pd
import pytest

from gt7telemetry.analysis.laps import add_lap_ids
from gt7telemetry.analysis.tyres import (
    WHEELS,
    build_stints,
    detect_pit_stops,
    pit_lap_ids,
    stint_trends,
)
from gt7telemetry.recorder.session import Stint
from tests.helpers.synth import session


def hot_session(laps: int = 6) -> pd.DataFrame:
    df = add_lap_ids(session(laps))
    for w in WHEELS:
        df[f"tyre_temp_{w}"] = 85.0
    return df


def test_no_stops_in_a_clean_session() -> None:
    assert detect_pit_stops(hot_session()) == []


def test_fuel_jump_is_a_pit_stop() -> None:
    df = hot_session()
    lap3 = df.index[df.lap == 3]
    df.loc[lap3[len(lap3) // 2] :, "fuel"] = 70.0
    assert detect_pit_stops(df) == [2]


def test_temperature_drop_is_a_pit_stop() -> None:
    df = hot_session()
    lap4 = df.index[df.lap == 4]
    start = lap4[100]
    for w in WHEELS:
        df.loc[start : start + 59, f"tyre_temp_{w}"] = np.linspace(85, 40, 60)
        df.loc[start + 60 :, f"tyre_temp_{w}"] = 40.0
    assert detect_pit_stops(df) == [3]


def test_single_wheel_cooling_is_not_a_stop() -> None:
    df = hot_session()
    df.loc[df.lap == 4, "tyre_temp_fl"] = 40.0
    assert detect_pit_stops(df) == []


def test_close_events_collapse_into_one() -> None:
    df = hot_session()
    lap3 = df.index[df.lap == 3]
    df.loc[lap3[100] :, "fuel"] = 60.0
    df.loc[lap3[400] :, "fuel"] = 70.0  # 5 s later: same stop
    assert detect_pit_stops(df) == [2]


def test_pit_and_out_laps() -> None:
    assert pit_lap_ids([2], [0, 1, 2, 3, 4]) == {2, 3}
    assert pit_lap_ids([4], [0, 1, 2, 3, 4]) == {4}


def test_build_stints() -> None:
    assert build_stints([2], [0, 1, 2, 3, 4, 5], "RM") == [
        Stint(0, 2, "RM", "detected"),
        Stint(3, 5, None, "detected"),
    ]
    assert build_stints([], [0, 1, 2], None) == [Stint(0, 2, None, "detected")]


def test_degradation_slope() -> None:
    times = [90.0, 90.0, 90.2, 90.4, 90.6, 90.8, 95.0, 91.0, 91.0]
    laps = pd.DataFrame(
        {"lap_id": range(9), "time_s": times, "valid": [True] * 9, "suspect": [False] * 9}
    )
    frames = pd.DataFrame({"lap_id": np.repeat(range(9), 10)})
    for w in WHEELS:
        frames[f"tyre_temp_{w}"] = 80.0 + frames.lap_id * 1.5
    stints = [Stint(0, 5, "RM", "detected"), Stint(6, 8, "RS", "manual")]
    t = stint_trends(laps, frames, stints)
    assert list(t.stint) == [1, 2] and list(t.compound) == ["RM", "RS"]
    assert list(t.laps) == [6, 3]
    assert t.time_slope_s_per_lap.iloc[0] == pytest.approx(0.2)
    assert t.temp_slope_c_per_lap_fl.iloc[0] == pytest.approx(1.5)
    assert math.isnan(t.time_slope_s_per_lap.iloc[1])
