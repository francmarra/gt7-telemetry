import json
import math
from dataclasses import replace

import numpy as np
import pandas as pd
import pytest

from gt7telemetry.analysis.grip import Envelope, G
from gt7telemetry.analysis.shift import ShiftPoints
from gt7telemetry.capture.frame import TelemetryFrame
from gt7telemetry.config import load_tyre_config
from gt7telemetry.live.state import LiveState
from tests.helpers.synth import TYRE_RADIUS, session, stadium_lap, to_frames, track_length

CFG = load_tyre_config()
LAP_S = round(track_length() / 40.0 * 60) / 60  # synthetic lap at the default 40 m/s


def make(compound: str | None = "RM", envelope: Envelope | None = None) -> LiveState:
    return LiveState(CFG, compound, "PS5", envelope_for=lambda car_id: envelope)


def feed(state: LiveState, frames: list[TelemetryFrame]) -> None:
    for f in frames:
        state.update(f)


def one(**kw: float | int | bool) -> TelemetryFrame:
    return replace(to_frames(stadium_lap())[0], **kw)  # type: ignore[arg-type]


def test_leds_fill_up_to_the_shift_alert_and_blink_at_the_limit() -> None:
    # real GT7 values (Gr.3, Spa): shift alert from 7300, limiter at 8000
    s = make()
    for rpm, leds, limiter in [(5500, 0, False), (6450, 5, False), (7300, 10, False),
                               (8000, 10, True)]:  # fmt: skip
        s.update(one(rpm=float(rpm), rpm_alert_min=7300, rpm_alert_max=8000))
        snap = s.snapshot()
        assert (snap["leds"], snap["limiter"]) == (leds, limiter), rpm


def test_leds_fall_back_to_max_rpm_seen() -> None:
    s = make()
    s.update(one(rpm=5000.0, rpm_alert_min=0, rpm_alert_max=0))  # limit 6000, start 4200
    assert s.snapshot()["leds"] == 5
    s.update(one(rpm=8000.0, rpm_alert_min=0, rpm_alert_max=0))
    assert s.snapshot()["leds"] == 10 and s.snapshot()["limiter"]
    s.update(one(rpm=7000.0, rpm_alert_min=0, rpm_alert_max=0))  # limit 8000, start 5600
    assert s.snapshot()["leds"] == 6 and not s.snapshot()["limiter"]


def test_lap_times_after_lap_change() -> None:
    s = make()
    feed(s, to_frames(session(3)))
    snap = s.snapshot()
    assert snap["lap"] == 3
    assert snap["last_s"] == pytest.approx(LAP_S, abs=0.02)
    assert snap["best_s"] == pytest.approx(LAP_S, abs=0.02)
    assert snap["current_s"] == pytest.approx(LAP_S - 1 / 60, abs=0.02)


def test_delta_one_second_slower_lap() -> None:
    lap1 = stadium_lap(speed_ms=40.0, lap=1)
    n1 = len(lap1)
    v2 = track_length() / (track_length() / 40.0 + 1.0)
    lap2 = stadium_lap(
        speed_ms=v2, lap=2, t0=n1 / 60, packet_id0=n1, last_lap_ms=round(n1 / 60 * 1000)
    )
    s = make()
    feed(s, to_frames(lap1))
    frames2 = to_frames(lap2)
    half = len(frames2) // 2
    feed(s, frames2[:half])
    assert s.snapshot()["delta_s"] == pytest.approx(0.5, abs=0.05)
    feed(s, frames2[half:])
    assert s.snapshot()["delta_s"] == pytest.approx(1.0, abs=0.05)


def test_no_best_lap_gives_no_delta() -> None:
    s = make()
    feed(s, to_frames(stadium_lap())[:500])
    assert s.snapshot()["delta_s"] is None


def test_invalid_lap_with_pause_never_becomes_best() -> None:
    frames = to_frames(session(3))
    frames[100] = replace(frames[100], paused=True)
    s = make()
    feed(s, frames[: len(frames) * 2 // 3 - 10])  # lap 1 (paused) done, lap 2 not yet
    assert s.snapshot()["best_s"] is None


def test_lap_with_wrong_reported_time_never_becomes_best() -> None:
    df = session(2)
    df.loc[df["lap"] == 2, "last_lap_ms"] += 500
    s = make()
    feed(s, to_frames(df))
    snap = s.snapshot()
    assert snap["best_s"] is None
    assert snap["last_s"] == pytest.approx(LAP_S + 0.5, abs=0.02)


def test_tyre_states() -> None:
    f = one(tyre_temp_fl=40.0, tyre_temp_fr=80.0, tyre_temp_rl=100.0, tyre_temp_rr=80.0)
    s = make("RM")
    s.update(f)
    tyres = s.snapshot()["tyres"]
    assert [tyres[w]["state"] for w in ("fl", "fr", "rl", "rr")] == ["cold", "ok", "hot", "ok"]
    assert tyres["fl"]["temp_c"] == 40.0
    s = make(None)
    s.update(f)
    assert s.snapshot()["tyres"]["fl"]["state"] is None


def test_slip_none_below_3_ms() -> None:
    s = make()
    s.update(one(speed_ms=2.0, wheel_rps_fl=2.0 / TYRE_RADIUS))
    assert s.snapshot()["tyres"]["fl"]["slip"] is None
    s.update(one(speed_ms=40.0, wheel_rps_fl=44.0 / TYRE_RADIUS))
    assert s.snapshot()["tyres"]["fl"]["slip"] == pytest.approx(0.1, abs=1e-6)


def test_point_on_envelope_boundary_is_100_pct() -> None:
    v = math.sqrt(G * 50.0)  # 1 g in the 50 m arcs
    frames = to_frames(stadium_lap(speed_ms=v))
    mid_arc = round((300.0 + math.pi * 50.0 / 2) / v * 60)
    s = make(envelope=Envelope(radii_g=np.full(36, 1.0), sessions=2))
    feed(s, frames[:mid_arc])
    g = s.snapshot()["g"]
    assert math.hypot(g["long"], g["lat"]) == pytest.approx(1.0, abs=0.05)
    assert g["pct"] == pytest.approx(100.0, abs=5.0)
    assert s.snapshot()["envelope"] == {"radii_g": [1.0] * 36, "provisional": False}


def test_menu_frames_are_inactive_and_freeze_delta() -> None:
    frames = to_frames(session(2))
    n1 = len(frames) // 2
    s = make()
    feed(s, frames[: n1 + 60])
    before = s.snapshot()["delta_s"]
    assert before is not None and s.snapshot()["active"]
    feed(s, [replace(f, on_track=False) for f in frames[n1 + 60 : n1 + 90]])
    assert not s.snapshot()["active"]
    assert s.snapshot()["delta_s"] == before


def test_restart_keeps_best_and_restarts_lap() -> None:
    frames = to_frames(session(3))
    s = make()
    feed(s, frames)
    best = s.snapshot()["best_s"]
    restart = to_frames(stadium_lap(lap=1, packet_id0=len(frames), t0=len(frames) / 60))[:120]
    feed(s, restart)
    snap = s.snapshot()
    assert snap["lap"] == 1 and snap["best_s"] == best
    assert snap["current_s"] == pytest.approx(119 / 60, abs=1e-6)


def test_counter_reset_restarts_current_lap() -> None:
    frames = to_frames(session(2))
    n1 = len(frames) // 2
    s = make()
    feed(s, frames[: n1 + 300])
    best = s.snapshot()["best_s"]
    feed(s, [replace(f, packet_id=k) for k, f in enumerate(frames[n1 + 300 : n1 + 360])])
    snap = s.snapshot()
    assert 0 <= snap["current_s"] == pytest.approx(59 / 60, abs=1e-6)
    assert snap["best_s"] == best


def test_snapshot_is_json_serialisable() -> None:
    s = make(envelope=Envelope(radii_g=np.array([np.nan, 1.0]), sessions=1))
    json.dumps(s.snapshot(), allow_nan=False)
    feed(s, to_frames(session(2)))
    snap = s.snapshot(loss_pct=1.5)
    json.dumps(snap, allow_nan=False)
    assert snap["source"] == "PS5" and snap["loss_pct"] == 1.5
    assert snap["envelope"]["radii_g"][0] is None and snap["envelope"]["provisional"]


def test_packet_loss_does_not_bias_delta() -> None:
    """Dropped packets must not shorten the integrated distance (Wi-Fi loses ~1 %)."""
    frames = to_frames(session(2))
    n1 = len(frames) // 2
    lossy = frames[:n1] + [f for i, f in enumerate(frames[n1:]) if i % 50 != 25]
    s = make()
    feed(s, lossy)
    assert s.snapshot()["delta_s"] == pytest.approx(0.0, abs=0.05)


def test_lap_times_use_the_real_packet_rate() -> None:
    """GT7 sends at ~59.94 Hz, not 60: on a 2+ minute lap assuming 60 Hz is off by > 0.1 s."""
    period = 1 / 59.936
    df = session(3, speed_ms=6.4)  # ~143 s laps, like Spa
    df["t_recv"] = df["packet_id"] * period
    for lap in (2, 3):
        n = int((df["lap"] == lap - 1).sum())
        df.loc[df["lap"] == lap, "last_lap_ms"] = round(n * period * 1000)
    s = make()
    feed(s, to_frames(df))
    n1 = int((df["lap"] == 1).sum())
    assert s.snapshot()["best_s"] == pytest.approx(n1 * period, abs=0.01)


def shifting(points: dict[int, float | None], top: int | None = 6) -> LiveState:
    return LiveState(
        CFG, "RM", "PS5", shift_points_for=lambda car_id: ShiftPoints(points, top, "test")
    )


def test_shift_rpm_uses_learned_point() -> None:
    s = shifting({2: 7350.0})
    s.update(one(gear=2, rpm=7400.0, rpm_alert_min=7300, rpm_alert_max=8000))
    snap = s.snapshot()
    assert snap["shift_rpm"] == 7350.0 and snap["shift_now"] and snap["leds"] == 10
    s.update(one(gear=2, rpm=7000.0, rpm_alert_min=7300, rpm_alert_max=8000))
    assert not s.snapshot()["shift_now"] and s.snapshot()["leds"] < 10


def test_shift_rpm_falls_back_to_game_alert() -> None:
    s = shifting({2: 7350.0, 3: None})
    s.update(one(gear=3, rpm=7310.0, rpm_alert_min=7300, rpm_alert_max=8000))
    assert s.snapshot()["shift_rpm"] == 7300.0 and s.snapshot()["shift_now"]


def test_top_gear_and_neutral_never_shift() -> None:
    s = shifting({5: 7000.0}, top=6)
    for gear in (6, 0):
        s.update(one(gear=gear, rpm=7900.0, rpm_alert_min=7300, rpm_alert_max=8000))
        snap = s.snapshot()
        assert snap["shift_rpm"] is None and not snap["shift_now"]


def test_shift_points_follow_a_car_change() -> None:
    asked: list[int] = []

    def points_for(car_id: int) -> ShiftPoints:
        asked.append(car_id)
        return ShiftPoints({2: 7000.0 if car_id == 1 else 9000.0}, 6, "test")

    s = LiveState(CFG, "RM", "PS5", shift_points_for=points_for)
    s.update(one(car_id=1, gear=2, rpm=7100.0))
    s.update(one(car_id=1, gear=2, rpm=7100.0))
    s.update(one(car_id=2, gear=2, rpm=7100.0))
    assert asked == [1, 2] and s.snapshot()["shift_rpm"] == 9000.0


def test_lap_validity_survives_a_slow_menu_stretch() -> None:
    """Menus and car swaps arrive slower than 59.94 Hz; they must not skew later lap times."""
    period = 1 / 59.936
    menu = session(1, speed_ms=6.4, first_lap=0)  # ~10 min of lap 0 at 57.9 Hz, off track
    menu = pd.concat([menu] * 4, ignore_index=True)
    menu["packet_id"] = range(len(menu))
    menu["t_recv"] = menu["packet_id"] / 57.9
    menu["on_track"] = False
    laps = session(3, speed_ms=6.4)
    laps["packet_id"] += len(menu)
    laps["t_recv"] = menu["t_recv"].iloc[-1] + (laps["packet_id"] - len(menu) + 1) * period
    for lap in (2, 3):
        n = int((laps["lap"] == lap - 1).sum())
        laps.loc[laps["lap"] == lap, "last_lap_ms"] = round(n * period * 1000)
    s = make()
    feed(s, to_frames(pd.concat([menu, laps], ignore_index=True)))
    n1 = int((laps["lap"] == 1).sum())
    assert s.snapshot()["best_s"] == pytest.approx(n1 * period, abs=0.02)


def test_fuel_level_lap_use_and_prediction() -> None:
    df = session(4)
    n = len(df) // 4
    df["fuel"] = 80.0 - np.arange(len(df)) * (2.0 / n)  # 2 L per lap
    df["fuel_capacity"] = 100.0
    s = make()
    feed(s, to_frames(df))
    fuel = s.snapshot()["fuel"]
    assert fuel["pct"] == pytest.approx(80.0 - 2.0 * (len(df) - 1) / n, abs=0.01)
    assert fuel["last_lap"] == pytest.approx(2.0, abs=0.01)
    assert fuel["pred"] == pytest.approx(2.0, abs=0.01)
    assert fuel["stint"] == pytest.approx(2.0 * (len(df) - 1) / n, abs=0.01)


def test_refuel_starts_a_new_stint() -> None:
    df = session(2)
    df["fuel"] = 30.0
    df.loc[len(df) // 2 :, "fuel"] = 90.0  # pit stop refuel
    df.loc[len(df) - 1, "fuel"] = 89.5
    s = make()
    feed(s, to_frames(df))
    fuel = s.snapshot()["fuel"]
    assert fuel["stint"] == pytest.approx(0.5) and fuel["last_lap"] is None


def test_no_fuel_capacity_gives_no_percentage() -> None:
    s = make()
    s.update(one(fuel=0.0, fuel_capacity=0.0))
    assert s.snapshot()["fuel"]["pct"] is None


def test_aids_and_lockups_are_reported() -> None:
    s = make()
    s.update(one(tcs_active=True, asm_active=False, speed_ms=40.0, wheel_rps_fl=20.0 / TYRE_RADIUS))
    snap = s.snapshot()
    assert snap["tcs"] and not snap["asm"]
    assert snap["tyres"]["fl"]["lockup"] and not snap["tyres"]["rr"]["lockup"]


def test_snapshot_reports_the_rev_limit() -> None:
    s = make()
    s.update(one(rpm=5000.0, rpm_alert_min=7300, rpm_alert_max=8000))
    assert s.snapshot()["rpm_limit"] == 8000.0
    s.update(one(rpm=6500.0, rpm_alert_min=0, rpm_alert_max=0))
    assert s.snapshot()["rpm_limit"] == 6500.0  # max rpm seen, at least 6000
