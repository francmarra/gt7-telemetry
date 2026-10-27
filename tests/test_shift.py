from dataclasses import replace
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from gt7telemetry.analysis.shift import (
    NODE_RPM,
    EngineFit,
    fit_engine,
    fit_samples,
    learn_shift_points,
    shift_points,
    useful_samples,
)
from gt7telemetry.recorder.session import read_meta, write_meta
from tests.helpers.synth import accel_run, write_session

RATIOS = {1: 400.0, 2: 290.0, 3: 220.0, 4: 175.0}
WIDE = {1: 400.0, 2: 260.0, 3: 200.0, 4: 160.0}
LIMIT = 8000.0
SPIN = 0.15


def rising(r: np.ndarray) -> np.ndarray:
    return 0.02 * (0.6 + 0.4 * np.clip((r - 2000) / 6000, 0, 1))


def peaky(r: np.ndarray) -> np.ndarray:
    return 0.02 * np.exp(-(((r - 5000) / 2000) ** 2))


def truth(force: object, ratios: dict[int, float]) -> dict[int, float | None]:
    nodes = np.arange(2000.0, LIMIT + NODE_RPM, NODE_RPM)
    return shift_points(EngineFit(nodes, force(nodes), ratios, 0.0, 0.0), LIMIT)  # type: ignore[operator]


def fitted(df: pd.DataFrame) -> dict[int, float | None]:
    fit = fit_engine([df], SPIN)
    assert fit is not None
    return shift_points(fit, LIMIT)


def test_rising_power_shifts_at_the_limit() -> None:
    points = fitted(accel_run(rising, RATIOS, LIMIT))
    assert set(points) == {1, 2, 3}
    for p in points.values():
        assert p == pytest.approx(LIMIT, abs=25)


def test_peaky_engine_shifts_before_the_limit() -> None:
    expected = truth(peaky, RATIOS)
    points = fitted(accel_run(peaky, RATIOS, LIMIT))
    for gear in (1, 2):
        assert expected[gear] is not None and expected[gear] < LIMIT - 200  # type: ignore[operator]
        assert points[gear] == pytest.approx(expected[gear], abs=50)


def test_wider_ratio_gap_shifts_later() -> None:
    close = fitted(accel_run(peaky, RATIOS, LIMIT))
    wide = fitted(accel_run(peaky, WIDE, LIMIT))
    assert wide[1] is not None and close[1] is not None and wide[1] > close[1]


def test_missing_rpm_range_gives_none() -> None:
    points = fitted(accel_run(rising, RATIOS, 6000.0))  # never above 6000, needs data to 8000
    assert all(p is None for p in points.values())


def test_braking_cornering_and_fresh_shifts_are_ignored() -> None:
    df = accel_run(peaky, RATIOS, LIMIT, repeats=1)
    kept = useful_samples(df, SPIN)
    noisy = df.copy()
    noisy.loc[100:120, "brake"] = 1.0
    noisy.loc[200:220, "vel_x"] = 30.0  # sudden sideways velocity = big lateral g
    out = useful_samples(noisy, SPIN)
    assert len(out) < len(kept)
    first_gear2 = int(df.index[df["gear"] == 2][0])
    assert not set(range(first_gear2, first_gear2 + 18)) & set(out.index)  # 0.3 s settle


def test_slope_is_corrected() -> None:
    """Uphill, the engine's share of the acceleration is what it would be on the flat."""
    flat = useful_samples(accel_run(peaky, RATIOS, LIMIT, repeats=1), SPIN)
    hill = useful_samples(accel_run(peaky, RATIOS, LIMIT, climb=0.1, climb_gear=2, repeats=1), SPIN)
    f2, h2 = flat[flat["gear"] == 2].sort_values("rpm"), hill[hill["gear"] == 2]
    expected = np.interp(h2["rpm"], f2["rpm"], f2["a_ms2"])
    assert np.abs(h2["a_ms2"].to_numpy() - expected).mean() < 0.05  # uncorrected: ~0.98 off


def test_wheelspin_samples_are_ignored() -> None:
    clean = fitted(accel_run(peaky, RATIOS, LIMIT))
    df = accel_run(peaky, RATIOS, LIMIT)
    spin = (df["gear"] == 1) & (df.index % 2 == 0)
    # spinning rear wheels drag the engine up with them while the car does not go faster
    df.loc[spin, ["wheel_rps_rl", "wheel_rps_rr", "rpm"]] *= 1.3
    assert fitted(df)[1] == pytest.approx(clean[1], abs=50)


def _store(root: Path, name: str, df: pd.DataFrame, bop: str | None, started: str) -> Path:
    path = write_session(root, df, name=name, started_at=started)
    write_meta(path, replace(read_meta(path), bop=bop))
    return path


def test_learn_prefers_same_bop_then_any_bop(tmp_path: Path) -> None:
    _store(tmp_path, "a-m", accel_run(peaky, RATIOS, LIMIT, car_id=1), "M", "2026-10-01T10:00:00")
    _store(tmp_path, "a-h", accel_run(rising, RATIOS, LIMIT, car_id=1), "H", "2026-10-02T10:00:00")
    _store(tmp_path, "a-0", accel_run(rising, RATIOS, LIMIT, car_id=1), None, "2026-10-03T10:00:00")
    _store(tmp_path, "b-m", accel_run(rising, RATIOS, LIMIT, car_id=2), "M", "2026-10-04T10:00:00")
    same = learn_shift_points([tmp_path], 1, "M")
    assert same.source == "car 1, BoP M, 1 sessions"
    assert same.points[1] == pytest.approx(truth(peaky, RATIOS)[1], abs=50)
    assert same.top_gear == 4
    assert learn_shift_points([tmp_path], 1, "L").source == "car 1, any BoP, 3 sessions"
    none = learn_shift_points([tmp_path], 9, None)
    assert none.points == {} and none.top_gear is None
    assert none.source == "no shift data for car 9"


def test_learn_uses_the_20_most_recent(tmp_path: Path) -> None:
    df = accel_run(peaky, RATIOS, LIMIT, repeats=1, car_id=1)
    for i in range(22):
        _store(tmp_path, f"s{i:02d}", df, None, f"2026-10-{i + 1:02d}T10:00:00")
    assert learn_shift_points([tmp_path], 1, None).source == "car 1, any BoP, 20 sessions"


def test_learn_skips_unreadable_session(tmp_path: Path) -> None:
    _store(tmp_path, "ok", accel_run(peaky, RATIOS, LIMIT, car_id=1), None, "2026-10-01T10:00:00")
    bad = _store(
        tmp_path, "bad", accel_run(peaky, RATIOS, LIMIT, car_id=1), None, "2026-10-02T10:00:00"
    )
    (bad / "frames.parquet").write_bytes(b"not parquet")
    learned = learn_shift_points([tmp_path], 1, None)
    assert learned.source == "car 1, any BoP, 1 sessions"
    assert learned.points[1] is not None


def test_learn_ignores_frames_of_another_car(tmp_path: Path) -> None:
    """GT7's autopilot swaps cars inside one recording; only this car's frames may count."""
    own = accel_run(peaky, RATIOS, LIMIT, car_id=1)
    other = accel_run(rising, WIDE, 12000.0, rev_limit=12000.0, car_id=2, repeats=2)
    other["packet_id"] += len(own)
    other["t_recv"] += len(own) / 60
    other["lap"] += 100
    mixed = pd.concat([own, other], ignore_index=True)
    _store(tmp_path, "mixed", mixed, None, "2026-10-01T10:00:00")
    learned = learn_shift_points([tmp_path], 1, None)
    assert learned.top_gear == 4
    assert learned.points[1] == pytest.approx(truth(peaky, RATIOS)[1], abs=50)


def test_isolated_dense_node_does_not_disable_the_fit() -> None:
    """A well-sampled rpm node whose neighbours are sparse must not void the whole car."""
    main = useful_samples(accel_run(peaky, RATIOS, LIMIT), SPIN)
    island = pd.DataFrame({"gear": 1, "rpm": [1100.0] * 15 + [1400.0] * 15, "a_ms2": 5.0}).assign(
        speed_ms=lambda d: d["rpm"] / RATIOS[1]
    )
    fit = fit_samples(pd.concat([main, island], ignore_index=True))
    assert fit is not None
    assert shift_points(fit, LIMIT)[1] == pytest.approx(truth(peaky, RATIOS)[1], abs=50)


def test_front_wheelspin_samples_are_ignored() -> None:
    """FF and 4WD cars spin the front wheels too."""
    clean = fitted(accel_run(peaky, RATIOS, LIMIT))
    df = accel_run(peaky, RATIOS, LIMIT)
    spin = (df["gear"] == 1) & (df.index % 2 == 0)
    df.loc[spin, ["wheel_rps_fl", "wheel_rps_fr", "rpm"]] *= 1.3
    assert fitted(df)[1] == pytest.approx(clean[1], abs=50)


def test_lift_before_a_shift_and_the_limiter_are_ignored() -> None:
    df = accel_run(peaky, RATIOS, LIMIT, repeats=1)
    kept = set(useful_samples(df, SPIN).index)
    first_lift = int(df.index[df["throttle"] < 1][0])
    assert not kept & set(range(first_lift - 5, first_lift))  # smoothing reaches 4 frames back
    near_limit = set(df.index[df["rpm"] >= LIMIT - 100])
    assert near_limit and not kept & near_limit


def test_top_gear_is_the_highest_gear_driven(tmp_path: Path) -> None:
    df = accel_run(peaky, RATIOS, LIMIT, car_id=1)
    df.loc[df["gear"] == 4, "throttle"] = 0.5  # never full throttle in 4th: no samples there
    _store(tmp_path, "s", df, None, "2026-10-01T10:00:00")
    assert learn_shift_points([tmp_path], 1, None).top_gear == 4


def test_detached_low_rpm_block_is_left_out() -> None:
    """Slow-corner exits in 1st give a block of rpm nodes cut off from the shift range; with
    real data it made the least squares rank-deficient and voided the whole car."""
    main = useful_samples(accel_run(peaky, RATIOS, LIMIT), SPIN)
    rpm = np.linspace(1010.0, 1740.0, 120)
    block = pd.DataFrame({"gear": 1, "rpm": rpm, "speed_ms": rpm / RATIOS[1], "a_ms2": 6.0})
    fit = fit_samples(pd.concat([main, block], ignore_index=True))
    assert fit is not None
    low = fit.rpm_nodes < 1800
    assert np.isnan(fit.force[low]).all()
    assert shift_points(fit, LIMIT)[1] == pytest.approx(truth(peaky, RATIOS)[1], abs=50)
