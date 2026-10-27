"""A toy car driven with W/A/S/D, to try the live dashboard without a PS5.

Free 2D plane, kinematic bicycle model, automatic 6-speed gearbox, friction circle; a lap closes
every LAP_LENGTH_M driven. Frames use GT7's conventions (y up, the car faces -z in its own frame).
"""

import math
import time
from collections.abc import Callable, Iterator

from gt7telemetry.analysis.grip import G
from gt7telemetry.capture.frame import TelemetryFrame

HZ = 60
DT = 1 / HZ
LAP_LENGTH_M = 2000.0
GRIP_G = 1.3
REV_LIMIT = 8000.0
RPM_ALERT_MIN = 6500
RPM_ALERT_MAX = 7900
UP_SHIFT = 0.95
DOWN_SHIFT = 0.55
PEDAL_RISE_S = 0.15
PEDAL_FALL_S = 0.10
START_TEMP_C = 40.0
AMBIENT_C = 25.0

IDLE_RPM = 1000.0
GEAR_TOP_MS = (15.0, 25.0, 35.0, 47.0, 60.0, 75.0)  # speed at the rev limit per gear
GEAR_ACCEL_MS2 = (9.0, 7.0, 5.5, 4.5, 3.5, 2.8)
BRAKE_MS2 = 1.2 * G
DRAG_PER_MS2 = 0.0004  # drag deceleration = DRAG_PER_MS2 * v²
WHEELBASE_M = 2.6
MAX_STEER_RAD = 0.3
MAX_SLIP = 0.3
TYRE_RADIUS_M = 0.33
HEAT_C_PER_S = 1.25  # per g of lateral load (+ slip ratio)
COOL_PER_S = 1 / 60


def _approach(value: float, target: float) -> float:
    step = DT / (PEDAL_RISE_S if target != 0 else PEDAL_FALL_S)
    if abs(target - value) <= step + 1e-9:  # absorb float residue so pedals hit 0 and 1
        return target
    return value + math.copysign(step, target - value)


class KeyboardSim:
    loss_pct = 0.0

    def __init__(
        self,
        start_time: float = 0.0,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._start_time = start_time
        self._sleep = sleep
        self._clock = clock
        self._closed = False
        self._keys = dict.fromkeys("wasd", False)
        self._throttle = self._brake = self._steer = 0.0
        self._v = self._psi = self._x = self._z = 0.0
        self._gear = 1
        self._tick = 0
        self._lap = 1
        self._lap_start = 0
        self._lap_dist = 0.0
        self._last_ms = self._best_ms = -1
        self._temps = [START_TEMP_C] * 4

    def set_keys(self, keys: dict[str, bool]) -> None:
        self._keys = {k: bool(keys.get(k, False)) for k in "wasd"}

    def _rpm(self) -> float:
        return max(IDLE_RPM, REV_LIMIT * self._v / GEAR_TOP_MS[self._gear - 1])

    def step(self) -> TelemetryFrame:
        keys = self._keys
        self._throttle = _approach(self._throttle, float(keys["w"]))
        self._brake = _approach(self._brake, float(keys["s"]))
        self._steer = _approach(self._steer, float(keys["d"]) - float(keys["a"]))

        drive = 0.0 if self._rpm() >= REV_LIMIT else self._throttle * GEAR_ACCEL_MS2[self._gear - 1]
        a_long = drive - self._brake * BRAKE_MS2 - DRAG_PER_MS2 * self._v**2
        # D = steer > 0 = right turn; with GT7's axes that makes the heading angle decrease
        yaw_rate = -self._v * math.tan(self._steer * MAX_STEER_RAD) / WHEELBASE_M
        demand = math.hypot(a_long, self._v * yaw_rate)
        slip = 0.0
        if demand > GRIP_G * G:
            scale = GRIP_G * G / demand
            a_long, yaw_rate = a_long * scale, yaw_rate * scale
            slip = min(demand / (GRIP_G * G) - 1, MAX_SLIP)
        a_lat_g = abs(self._v * yaw_rate) / G

        self._v = max(0.0, self._v + a_long * DT)
        self._psi += yaw_rate * DT
        self._x += self._v * math.sin(self._psi) * DT
        self._z += self._v * math.cos(self._psi) * DT
        rpm = self._rpm()
        if rpm > UP_SHIFT * REV_LIMIT and self._gear < len(GEAR_TOP_MS):
            self._gear += 1
        elif rpm < DOWN_SHIFT * REV_LIMIT and self._gear > 1:
            self._gear -= 1

        self._lap_dist += self._v * DT
        if self._lap_dist >= LAP_LENGTH_M:
            self._lap_dist -= LAP_LENGTH_M
            self._lap += 1
            self._last_ms = round((self._tick - self._lap_start) * 1000 / HZ)
            self._best_ms = (
                self._last_ms if self._best_ms < 0 else min(self._best_ms, self._last_ms)
            )
            self._lap_start = self._tick

        loads = (a_lat_g, a_lat_g, a_lat_g + slip, a_lat_g + slip)  # slip only on the driven rear
        self._temps = [
            t + (HEAT_C_PER_S * load - COOL_PER_S * (t - AMBIENT_C)) * DT
            for t, load in zip(self._temps, loads, strict=True)
        ]
        front_rps = self._v / TYRE_RADIUS_M
        rear_rps = front_rps * (1 + slip)
        frame = TelemetryFrame(
            packet_id=self._tick, t_recv=self._start_time + self._tick * DT,
            lap=self._lap, laps_total=0, best_lap_ms=self._best_ms, last_lap_ms=self._last_ms,
            speed_ms=self._v, rpm=self._rpm(), gear=self._gear,
            throttle=self._throttle, brake=self._brake,
            pos_x=self._x, pos_y=0.0, pos_z=self._z,
            vel_x=self._v * math.sin(self._psi), vel_y=0.0, vel_z=self._v * math.cos(self._psi),
            rot_qx=0.0, rot_qy=math.sin((self._psi + math.pi) / 2),
            rot_qz=0.0, rot_qw=math.cos((self._psi + math.pi) / 2),
            ang_vel_x=0.0, ang_vel_y=yaw_rate, ang_vel_z=0.0,
            tyre_temp_fl=self._temps[0], tyre_temp_fr=self._temps[1],
            tyre_temp_rl=self._temps[2], tyre_temp_rr=self._temps[3],
            wheel_rps_fl=front_rps, wheel_rps_fr=front_rps,
            wheel_rps_rl=rear_rps, wheel_rps_rr=rear_rps,
            tyre_radius_fl=TYRE_RADIUS_M, tyre_radius_fr=TYRE_RADIUS_M,
            tyre_radius_rl=TYRE_RADIUS_M, tyre_radius_rr=TYRE_RADIUS_M,
            susp_height_fl=0.1, susp_height_fr=0.1, susp_height_rl=0.1, susp_height_rr=0.1,
            steering=self._steer * MAX_STEER_RAD, tcs_active=False, asm_active=False,
            car_id=0, fuel=50.0, fuel_capacity=100.0,
            on_track=True, paused=False, loading=False,
            rpm_alert_min=RPM_ALERT_MIN, rpm_alert_max=RPM_ALERT_MAX,
        )  # fmt: skip
        self._tick += 1
        return frame

    def __iter__(self) -> Iterator[TelemetryFrame]:
        next_t = self._clock()
        while not self._closed:
            yield self.step()
            next_t += DT
            delay = next_t - self._clock()
            if delay > 0:
                self._sleep(delay)
            else:
                next_t = self._clock()  # fell behind: do not burst to catch up

    def close(self) -> None:
        self._closed = True
