"""Parse a decrypted GT7 packet into a TelemetryFrame.

Offsets from Nenkai's PDTools SimulatorPacket.cs, cross-checked with Bornhall and snipem.
"""

import struct

from gt7telemetry.capture.crypto import MAGIC
from gt7telemetry.capture.frame import TelemetryFrame

MIN_SIZE = 296  # heartbeat "A"
STEERING_MIN_SIZE = 316  # heartbeat "B" and "~"

_VEC_OFFSETS = {"pos": 0x04, "vel": 0x10, "ang_vel": 0x2C}
_ROT = 0x1C
_RPM = 0x3C
_FUEL, _FUEL_CAP = 0x44, 0x48
_SPEED = 0x4C
_TYRE_TEMP = 0x60
_PACKET_ID = 0x70
_LAP, _LAPS_TOTAL = 0x74, 0x76
_BEST_LAP, _LAST_LAP = 0x78, 0x7C
_RPM_ALERT_MIN, _RPM_ALERT_MAX = 0x88, 0x8A
_FLAGS = 0x8E
_GEAR, _THROTTLE, _BRAKE = 0x90, 0x91, 0x92
_WHEEL_RPS = 0xA4
_TYRE_RADIUS = 0xB4
_SUSP_HEIGHT = 0xC4
_CAR_ID = 0x124
_STEERING = 0x128

_FLAG_ON_TRACK = 1 << 0
_FLAG_PAUSED = 1 << 1
_FLAG_LOADING = 1 << 2
_FLAG_ASM = 1 << 10
_FLAG_TCS = 1 << 11


def _f(buf: bytes, off: int) -> float:
    value: float = struct.unpack_from("<f", buf, off)[0]
    return value


def _f4(buf: bytes, off: int) -> tuple[float, float, float, float]:
    a, b, c, d = struct.unpack_from("<4f", buf, off)
    return a, b, c, d


def parse_packet(plain: bytes, t_recv: float) -> TelemetryFrame | None:
    """Return the frame, or None for short packets or a wrong magic. Never raises."""
    if len(plain) < MIN_SIZE or int.from_bytes(plain[0:4], "little") != MAGIC:
        return None
    pos = struct.unpack_from("<3f", plain, _VEC_OFFSETS["pos"])
    vel = struct.unpack_from("<3f", plain, _VEC_OFFSETS["vel"])
    ang = struct.unpack_from("<3f", plain, _VEC_OFFSETS["ang_vel"])
    rot = _f4(plain, _ROT)
    temps = _f4(plain, _TYRE_TEMP)
    rps = _f4(plain, _WHEEL_RPS)
    radius = _f4(plain, _TYRE_RADIUS)
    susp = _f4(plain, _SUSP_HEIGHT)
    flags = struct.unpack_from("<H", plain, _FLAGS)[0]
    steering = _f(plain, _STEERING) if len(plain) >= STEERING_MIN_SIZE else None
    return TelemetryFrame(
        packet_id=struct.unpack_from("<i", plain, _PACKET_ID)[0],
        t_recv=t_recv,
        lap=struct.unpack_from("<h", plain, _LAP)[0],
        laps_total=struct.unpack_from("<h", plain, _LAPS_TOTAL)[0],
        best_lap_ms=struct.unpack_from("<i", plain, _BEST_LAP)[0],
        last_lap_ms=struct.unpack_from("<i", plain, _LAST_LAP)[0],
        speed_ms=_f(plain, _SPEED),
        rpm=_f(plain, _RPM),
        gear=plain[_GEAR] & 0x0F,
        throttle=plain[_THROTTLE] / 255,
        brake=plain[_BRAKE] / 255,
        pos_x=pos[0], pos_y=pos[1], pos_z=pos[2],
        vel_x=vel[0], vel_y=vel[1], vel_z=vel[2],
        rot_qx=rot[0], rot_qy=rot[1], rot_qz=rot[2], rot_qw=rot[3],
        ang_vel_x=ang[0], ang_vel_y=ang[1], ang_vel_z=ang[2],
        tyre_temp_fl=temps[0], tyre_temp_fr=temps[1],
        tyre_temp_rl=temps[2], tyre_temp_rr=temps[3],
        wheel_rps_fl=rps[0], wheel_rps_fr=rps[1], wheel_rps_rl=rps[2], wheel_rps_rr=rps[3],
        tyre_radius_fl=radius[0], tyre_radius_fr=radius[1],
        tyre_radius_rl=radius[2], tyre_radius_rr=radius[3],
        susp_height_fl=susp[0], susp_height_fr=susp[1],
        susp_height_rl=susp[2], susp_height_rr=susp[3],
        steering=steering,
        tcs_active=bool(flags & _FLAG_TCS),
        asm_active=bool(flags & _FLAG_ASM),
        car_id=struct.unpack_from("<i", plain, _CAR_ID)[0],
        fuel=_f(plain, _FUEL),
        fuel_capacity=_f(plain, _FUEL_CAP),
        on_track=bool(flags & _FLAG_ON_TRACK),
        paused=bool(flags & _FLAG_PAUSED),
        loading=bool(flags & _FLAG_LOADING),
        rpm_alert_min=struct.unpack_from("<H", plain, _RPM_ALERT_MIN)[0],
        rpm_alert_max=struct.unpack_from("<H", plain, _RPM_ALERT_MAX)[0],
    )  # fmt: skip
