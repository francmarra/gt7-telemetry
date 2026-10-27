import math
from dataclasses import astuple

import pytest

from gt7telemetry.capture.frame import TelemetryFrame
from gt7telemetry.config import load_tyre_config
from gt7telemetry.live.keyboard_sim import KeyboardSim
from gt7telemetry.live.state import LiveState

CFG = load_tyre_config()


def drive(sim: KeyboardSim, keys: str, seconds: float) -> list[TelemetryFrame]:
    sim.set_keys({k: k in keys for k in "wasd"})
    return [sim.step() for _ in range(round(seconds * 60))]


def rear_slip(f: TelemetryFrame) -> float:
    return (f.wheel_rps_rl * f.tyre_radius_rl - f.speed_ms) / f.speed_ms


def lat_g(frames: list[TelemetryFrame]) -> float:
    s = LiveState(CFG, "RM", "KEYBOARD")
    for f in frames:
        s.update(f)
    return float(s.snapshot()["g"]["lat"])


def test_pedal_ramp() -> None:
    sim = KeyboardSim()
    frames = drive(sim, "w", 9 / 60)
    assert 0 < frames[3].throttle < 1
    assert frames[-1].throttle == pytest.approx(1.0)
    assert drive(sim, "", 6 / 60)[-1].throttle == 0.0


def test_throttle_raises_speed_and_rpm() -> None:
    frames = drive(KeyboardSim(), "w", 3)
    assert frames[-1].speed_ms > 10
    assert frames[-1].rpm > frames[0].rpm


def test_brake_stops_the_car() -> None:
    sim = KeyboardSim()
    frames = drive(sim, "w", 5) + drive(sim, "s", 10)
    assert frames[-1].speed_ms == 0.0
    assert all(f.speed_ms >= 0 for f in frames)


def test_gearbox_shifts_up_and_down() -> None:
    sim = KeyboardSim()
    assert max(f.gear for f in drive(sim, "w", 20)) >= 4
    frames = drive(sim, "s", 10)
    slow = [f for f in frames if f.speed_ms < 5]
    assert slow and slow[-1].gear <= 2


def test_steer_right_gives_positive_lateral_g() -> None:
    sim = KeyboardSim()
    assert lat_g(drive(sim, "w", 5) + drive(sim, "wd", 1)) > 0.3
    sim = KeyboardSim()
    assert lat_g(drive(sim, "w", 5) + drive(sim, "wa", 1)) < -0.3


def test_slip_rises_above_grip_limit() -> None:
    sim = KeyboardSim()
    straight = drive(sim, "w", 3)
    assert max(abs(rear_slip(f)) for f in straight if f.speed_ms > 3) < 0.02
    drive(sim, "w", 12)
    sliding = drive(sim, "wd", 2)
    assert max(rear_slip(f) for f in sliding) > CFG.wheelspin_slip


def test_tyres_heat_with_slip_and_cool_on_straight() -> None:
    sim = KeyboardSim()
    start = drive(sim, "w", 15)[-1].tyre_temp_rl
    hot = drive(sim, "wd", 20)[-1].tyre_temp_rl
    cooled = drive(sim, "w", 30)[-1].tyre_temp_rl
    assert hot > start + 5
    assert cooled < hot


def test_lap_closes_every_2_km() -> None:
    sim = KeyboardSim()
    sim.set_keys({"w": True, "a": False, "s": False, "d": False})
    frames = [sim.step()]
    while frames[-1].lap == 1 and len(frames) < 60 * 120:
        frames.append(sim.step())
    first = frames[-1]
    assert first.lap == 2
    assert first.last_lap_ms > 0 and first.best_lap_ms == first.last_lap_ms
    frames += [sim.step() for _ in range(40)]
    s = LiveState(CFG, "RM", "KEYBOARD")
    for f in frames:
        s.update(f)
    assert s.snapshot()["best_s"] == pytest.approx(first.last_lap_ms / 1000)


def test_frames_are_complete() -> None:
    sim = KeyboardSim(start_time=100.0)
    frames = drive(sim, "w", 2) + drive(sim, "wa", 2) + drive(sim, "s", 2)
    for f in frames:
        assert f.car_id == 0 and f.on_track
        assert all(
            v is not None and (not isinstance(v, float) or math.isfinite(v)) for v in astuple(f)
        )
    assert frames[0].t_recv == 100.0 and frames[1].packet_id == frames[0].packet_id + 1
