"""One decoded telemetry sample, in SI units."""

from dataclasses import dataclass, fields


@dataclass(frozen=True, slots=True)
class TelemetryFrame:
    packet_id: int
    t_recv: float
    lap: int
    laps_total: int
    best_lap_ms: int
    last_lap_ms: int
    speed_ms: float
    rpm: float
    gear: int
    throttle: float
    brake: float
    pos_x: float
    pos_y: float
    pos_z: float
    vel_x: float
    vel_y: float
    vel_z: float
    rot_qx: float
    rot_qy: float
    rot_qz: float
    rot_qw: float
    ang_vel_x: float
    ang_vel_y: float
    ang_vel_z: float
    tyre_temp_fl: float
    tyre_temp_fr: float
    tyre_temp_rl: float
    tyre_temp_rr: float
    wheel_rps_fl: float
    wheel_rps_fr: float
    wheel_rps_rl: float
    wheel_rps_rr: float
    tyre_radius_fl: float
    tyre_radius_fr: float
    tyre_radius_rl: float
    tyre_radius_rr: float
    susp_height_fl: float
    susp_height_fr: float
    susp_height_rl: float
    susp_height_rr: float
    steering: float | None
    tcs_active: bool
    asm_active: bool
    car_id: int
    fuel: float
    fuel_capacity: float
    on_track: bool
    paused: bool
    loading: bool
    rpm_alert_min: int
    rpm_alert_max: int


FRAME_COLUMNS: tuple[str, ...] = tuple(f.name for f in fields(TelemetryFrame))
