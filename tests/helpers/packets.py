"""Build synthetic GT7 packets for tests (plain or encrypted)."""

import struct
from typing import TYPE_CHECKING

from gt7telemetry.capture.crypto import MAGIC, encrypt

if TYPE_CHECKING:
    from gt7telemetry.capture.udp import CapturedPacket

_FLOATS: dict[str, int] = {
    "pos_x": 0x04, "pos_y": 0x08, "pos_z": 0x0C,
    "vel_x": 0x10, "vel_y": 0x14, "vel_z": 0x18,
    "rot_qx": 0x1C, "rot_qy": 0x20, "rot_qz": 0x24, "rot_qw": 0x28,
    "ang_vel_x": 0x2C, "ang_vel_y": 0x30, "ang_vel_z": 0x34,
    "rpm": 0x3C, "fuel": 0x44, "fuel_capacity": 0x48, "speed_ms": 0x4C,
    "tyre_temp_fl": 0x60, "tyre_temp_fr": 0x64, "tyre_temp_rl": 0x68, "tyre_temp_rr": 0x6C,
    "wheel_rps_fl": 0xA4, "wheel_rps_fr": 0xA8, "wheel_rps_rl": 0xAC, "wheel_rps_rr": 0xB0,
    "tyre_radius_fl": 0xB4, "tyre_radius_fr": 0xB8,
    "tyre_radius_rl": 0xBC, "tyre_radius_rr": 0xC0,
    "susp_height_fl": 0xC4, "susp_height_fr": 0xC8,
    "susp_height_rl": 0xCC, "susp_height_rr": 0xD0,
    "steering": 0x128,
}  # fmt: skip
_INTS: dict[str, tuple[int, str]] = {
    "packet_id": (0x70, "<i"),
    "lap": (0x74, "<h"),
    "laps_total": (0x76, "<h"),
    "best_lap_ms": (0x78, "<i"),
    "last_lap_ms": (0x7C, "<i"),
    "gear": (0x90, "<B"),
    "throttle": (0x91, "<B"),
    "brake": (0x92, "<B"),
    "car_id": (0x124, "<i"),
    "rpm_alert_min": (0x88, "<H"),
    "rpm_alert_max": (0x8A, "<H"),
}
_FLAG_BITS: dict[str, int] = {
    "on_track": 0,
    "paused": 1,
    "loading": 2,
    "asm_active": 10,
    "tcs_active": 11,
}


def build_plain_packet(size: int = 344, **fields: float | int | bool) -> bytes:
    """Decrypted packet with the given fields set; throttle/brake/gear are raw bytes."""
    buf = bytearray(size)
    buf[0:4] = MAGIC.to_bytes(4, "little")
    flags = 0
    for name, value in fields.items():
        if name in _FLAG_BITS:
            flags |= int(bool(value)) << _FLAG_BITS[name]
        elif name in _INTS:
            off, fmt = _INTS[name]
            struct.pack_into(fmt, buf, off, int(value))
        elif name in _FLOATS:
            if _FLOATS[name] + 4 <= size:
                struct.pack_into("<f", buf, _FLOATS[name], float(value))
        else:
            raise KeyError(name)
    struct.pack_into("<h", buf, 0x8E, flags)
    return bytes(buf)


def build_encrypted_packet(
    size: int = 344, iv1: int = 1, heartbeat: bytes = b"~", **fields: float | int | bool
) -> bytes:
    return encrypt(build_plain_packet(size, **fields), iv1=iv1, heartbeat=heartbeat)


def captured(packet_id: int, t_recv: float, **fields: float | int | bool) -> "CapturedPacket":
    """A CapturedPacket as Capture would yield it (encrypted raw + parsed frame)."""
    from gt7telemetry.capture.packet import parse_packet
    from gt7telemetry.capture.udp import CapturedPacket

    fields.setdefault("car_id", 3345)
    raw = build_encrypted_packet(packet_id=packet_id, iv1=packet_id + 1, **fields)
    frame = parse_packet(build_plain_packet(packet_id=packet_id, **fields), t_recv)
    assert frame is not None
    return CapturedPacket(t_recv=t_recv, raw=raw, frame=frame)
