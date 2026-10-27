import pytest

from gt7telemetry.capture.frame import FRAME_COLUMNS, TelemetryFrame
from gt7telemetry.capture.packet import parse_packet
from tests.helpers.packets import build_plain_packet


def test_parses_known_values() -> None:
    plain = build_plain_packet(
        speed_ms=50.0, lap=3, last_lap_ms=91234, throttle=255, brake=0, gear=0x54,
        tyre_temp_fl=82.5, wheel_rps_rl=-150.0, tyre_radius_rl=0.33, car_id=3345,
        steering=0.12, on_track=True, tcs_active=True, pos_z=-12.5, rot_qw=1.0,
    )  # fmt: skip
    f = parse_packet(plain, t_recv=10.0)
    assert f is not None
    assert (f.speed_ms, f.lap, f.last_lap_ms, f.car_id, f.t_recv) == (50.0, 3, 91234, 3345, 10.0)
    assert f.throttle == 1.0 and f.brake == 0.0 and f.gear == 4
    assert f.tyre_temp_fl == pytest.approx(82.5) and f.wheel_rps_rl == pytest.approx(-150.0)
    assert f.tyre_radius_rl == pytest.approx(0.33) and f.pos_z == pytest.approx(-12.5)
    assert f.rot_qw == 1.0
    assert f.steering == pytest.approx(0.12)
    assert f.on_track and f.tcs_active and not f.paused and not f.asm_active and not f.loading


def test_type_a_packet_has_no_steering() -> None:
    f = parse_packet(build_plain_packet(size=296, steering=0.5), t_recv=0.0)
    assert f is not None and f.steering is None


def test_extra_bytes_ignored_and_short_or_bad_magic_rejected() -> None:
    assert parse_packet(build_plain_packet() + b"\xff" * 40, 0.0) is not None
    assert parse_packet(build_plain_packet()[:295], 0.0) is None
    assert parse_packet(b"\x00" * 344, 0.0) is None


def test_frame_columns_match_dataclass() -> None:
    assert tuple(TelemetryFrame.__dataclass_fields__) == FRAME_COLUMNS
    assert FRAME_COLUMNS[:2] == ("packet_id", "t_recv")


def test_parses_rev_alert_rpm() -> None:
    f = parse_packet(build_plain_packet(rpm_alert_min=6500, rpm_alert_max=7800), 0.0)
    assert f is not None and (f.rpm_alert_min, f.rpm_alert_max) == (6500, 7800)
