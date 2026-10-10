"""Wi-Fi delivers packets in bursts: receive times are jittery, quantised and repeated."""

import warnings

import numpy as np
import pandas as pd
import pytest

from gt7telemetry.analysis.grip import G, add_body_accel, build_envelope, envelope_points
from gt7telemetry.analysis.laps import add_distance, add_lap_ids, lap_table
from tests.helpers.synth import session


def jittered(df: pd.DataFrame, max_delay_s: float = 0.04, seed: int = 0) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    arrival = df["t_recv"].to_numpy() + rng.uniform(0, max_delay_s, len(df))
    arrival = np.maximum.accumulate(arrival)  # bursts: packets never arrive out of order
    out = df.copy()
    out["t_recv"] = np.round(arrival / 0.0005) * 0.0005  # ~0.5 ms clock resolution
    return out


def test_jitter_does_not_break_accelerations_or_envelope() -> None:
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        frames = add_body_accel(add_distance(add_lap_ids(jittered(session(3, speed_ms=40.0)))))
        laps = lap_table(frames)
        pts = envelope_points(frames, laps)
        env = build_envelope(pts.a_long_g.to_numpy(), pts.a_lat_g.to_numpy(), sessions=2)
    assert np.nanmax(env.radii_g) == pytest.approx(40**2 / 50 / G, rel=0.1)


def test_jitter_does_not_invalidate_laps() -> None:
    frames = add_distance(add_lap_ids(jittered(session(3))))
    assert list(lap_table(frames).valid) == [True, True, False]
