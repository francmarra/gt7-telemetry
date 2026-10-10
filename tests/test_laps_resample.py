import math

import numpy as np
import pandas as pd
import pytest

from gt7telemetry.analysis.laps import (
    add_distance,
    add_lap_ids,
    detect_corners,
    resample_lap,
    time_delta,
)
from tests.helpers.synth import session


def lap_of(df: pd.DataFrame, lap: int) -> pd.DataFrame:
    d = add_distance(add_lap_ids(df))
    return d[d.lap == lap]


def test_resample_on_one_metre_grid() -> None:
    lap = lap_of(session(2), 1)
    r = resample_lap(lap)
    assert r.index.name == "distance_m"
    assert r.index[0] == 0 and np.allclose(np.diff(r.index), 1.0)
    assert r.index[-1] == math.floor(lap.distance_m.max())
    assert np.allclose(r.speed_ms, 40.0)
    assert r.lap_time_s.iloc[400] == pytest.approx(400 / 40, abs=1e-3)
    assert r.on_track.dtype == bool and bool(r.on_track.all())


def test_identical_laps_shifted_half_second_give_half_second_delta() -> None:
    ref = resample_lap(lap_of(session(2), 1))
    cmp = ref.copy()
    cmp["lap_time_s"] += 0.5
    assert time_delta(ref, cmp).between(0.499, 0.501).all()


def test_delta_uses_common_range_only() -> None:  # Review Focus 5
    ref = resample_lap(lap_of(session(2), 1))
    cmp = ref.iloc[: int(len(ref) * 0.8)].copy()
    d = time_delta(ref, cmp)
    assert d.index.max() == cmp.index.max()
    assert not d.isna().any()


def test_stadium_has_two_corners() -> None:
    c = detect_corners(resample_lap(lap_of(session(2), 1)))
    assert list(c.corner) == [1, 2]
    arc = math.pi * 50
    arcs = [(300, 300 + arc), (600 + arc, 600 + 2 * arc)]
    for (start, end), row in zip(arcs, c.itertuples(), strict=True):
        assert abs(row.start_m - start) <= 15 and abs(row.end_m - end) <= 15
        assert row.start_m <= row.apex_m <= row.end_m
