import math

import pandas as pd
import pytest

from gt7telemetry.analysis.laps import add_distance, add_lap_ids, lap_table
from tests.helpers.synth import session, track_length

L = track_length()


def table(df: pd.DataFrame, **kw: object) -> pd.DataFrame:
    return lap_table(add_distance(add_lap_ids(df)), **kw)  # type: ignore[arg-type]


def row(t: pd.DataFrame, lap_id: int) -> pd.Series:
    return t.set_index("lap_id").loc[lap_id]


def test_constant_speed_lap_time_and_length() -> None:
    t = table(session(3))
    r = row(t, 1)
    assert r.lap == 2
    assert r.length_m == pytest.approx(L, rel=0.005)
    assert r.time_s == pytest.approx(L / 40, abs=0.02)
    assert r.max_speed_ms == pytest.approx(40.0)
    assert bool(r.valid) and not bool(r.suspect)


def test_distance_and_lap_time_restart_each_lap() -> None:
    df = add_distance(add_lap_ids(session(2)))
    first = df.groupby("lap_id").head(1)
    assert (first.distance_m == 0).all() and (first.lap_time_s == 0).all()
    assert df.distance_m.max() == pytest.approx(L, rel=0.005)


def test_first_lap_valid_last_lap_invalid() -> None:
    t = table(session(3))
    assert list(t.valid) == [True, True, False]
    assert math.isnan(row(t, 2).time_s)


def test_paused_frame_invalidates_lap() -> None:
    df = session(3)
    df.loc[df.lap == 2, "paused"] = df.loc[df.lap == 2].index == df.index[df.lap == 2][10]
    assert list(table(df).valid) == [True, False, False]


def test_last_lap_time_mismatch_invalidates_lap() -> None:
    df = session(3)
    df.loc[df.lap == 2, "last_lap_ms"] += 300
    assert list(table(df).valid) == [False, True, False]


def test_session_starting_mid_lap_has_invalid_partial_lap() -> None:  # Review Focus 2
    t = table(session(3).iloc[500:].reset_index(drop=True))
    assert list(t.valid) == [False, True, False]


def test_lap_zero_is_invalid() -> None:
    t = table(session(3, first_lap=0))
    assert list(t.lap) == [0, 1, 2] and list(t.valid) == [False, True, False]


def test_restart_gets_new_lap_ids() -> None:  # Review Focus 2
    a = session(3)
    b = session(2, t0=float(a.t_recv.iloc[-1]) + 30)
    b["packet_id"] += int(a.packet_id.iloc[-1]) + 1000
    t = table(pd.concat([a, b], ignore_index=True))
    assert list(t.lap_id) == [0, 1, 2, 3, 4]
    assert list(t.lap) == [1, 2, 3, 1, 2]
    assert list(t.valid) == [True, True, False, True, False]


def test_suspect_lap_and_pit_laps() -> None:
    df = session(5)
    m = df.lap == 3
    df.loc[m, ["pos_x", "pos_z"]] *= 1.03
    t = table(df)
    assert list(t.suspect) == [False, False, True, False, False]
    assert list(t.valid) == [True, True, True, True, False]
    t2 = table(df, pit_lap_ids={1})
    assert list(t2.valid) == [True, False, True, True, False]
