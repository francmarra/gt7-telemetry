"""Live dashboard state: per-frame calculations turned into a JSON snapshot. No I/O, no clock."""

import math
from collections import deque
from collections.abc import Callable
from typing import Any

import numpy as np

from gt7telemetry.analysis.grip import FORWARD, RIGHT, Envelope, G, rotate_to_body
from gt7telemetry.analysis.laps import (
    LAP_TIME_TOLERANCE_MS,
    LAST_LAP_SAMPLE_FRAMES,
    NOMINAL_PERIOD_S,
)
from gt7telemetry.analysis.shift import ShiftPoints
from gt7telemetry.analysis.tyres import MIN_SLIP_SPEED_MS, REFUEL_FRACTION, WHEELS
from gt7telemetry.capture.frame import TelemetryFrame
from gt7telemetry.config import TyreConfig

LED_COUNT = 10
LED_START_FRACTION = 0.7
MIN_REV_LIMIT = 6000.0
ACCEL_SMOOTH_FRAMES = 9
FUEL_PRED_LAPS = 3  # fuel prediction = mean use of the last laps
MIN_CLOCK_SPAN = 600  # packets (~10 s) before the measured packet rate is trusted


def _finite(x: float) -> float | None:
    return x if math.isfinite(x) else None


class LiveState:
    def __init__(
        self,
        tyres: TyreConfig,
        compound: str | None,
        source: str,
        envelope_for: Callable[[int], Envelope | None] = lambda car_id: None,
        shift_points_for: Callable[[int], ShiftPoints] | None = None,
    ) -> None:
        self._window = tyres.windows.get(compound.upper()) if compound else None
        self._lockup_slip = tyres.lockup_slip
        self._stint_fuel = 0.0  # fuel when the stint started (first frame or last refuel)
        self._lap_fuel: float | None = None  # fuel when the lap started; None after a refuel
        self._last_lap_fuel: float | None = None
        self._lap_fuels: deque[float] = deque(maxlen=FUEL_PRED_LAPS)
        self._source = source
        self._envelope_for = envelope_for
        self._shift_points_for = shift_points_for
        self._shift: ShiftPoints | None = None
        self._envelope: Envelope | None = None
        self._frame: TelemetryFrame | None = None
        self._max_rpm = 0.0
        self._lap_start_pid = 0
        # least-squares fit of t_recv against packet_id: GT7 sends at ~59.94 Hz, not 60
        self._fit = [0.0] * 5  # n, Σx, Σy, Σxy, Σx² with x = packet_id - pid0, y = t_recv - t0
        self._fit_origin = (0, 0.0)
        self._period = NOMINAL_PERIOD_S
        self._interrupted = False
        self._dist = 0.0
        self._trace_d: list[float] = []
        self._trace_t: list[float] = []
        # finished lap waiting for the game to report its time: (measured s, interrupted, d, t)
        self._pending: tuple[float, bool, np.ndarray, np.ndarray] | None = None
        self._reports: list[int] = []
        self._last_s: float | None = None
        self._best_s: float | None = None
        self._best_trace: tuple[np.ndarray, np.ndarray] | None = None
        self._delta: float | None = None
        self._accels: deque[np.ndarray] = deque(maxlen=ACCEL_SMOOTH_FRAMES)
        self._g = (0.0, 0.0)

    def _reset_clock(self, f: TelemetryFrame) -> None:
        """Fit the packet rate afresh: menus and car swaps arrive slower than on-track running,
        so one fit over a long session drifts. The previous rate holds until the new fit has
        MIN_CLOCK_SPAN packets."""
        self._fit, self._fit_origin = [0.0] * 5, (f.packet_id, f.t_recv)

    def _start_lap(self, f: TelemetryFrame) -> None:
        self._reset_clock(f)
        self._lap_start_pid = f.packet_id
        self._lap_fuel = f.fuel
        self._interrupted = False
        self._dist = 0.0
        self._trace_d, self._trace_t = [], []
        self._delta = None

    def _finish_pending(self) -> None:
        assert self._pending is not None
        measured, interrupted, d, t = self._pending
        self._pending = None
        reported = float(np.median(self._reports))
        if reported < 0:
            return
        self._last_s = reported / 1000
        valid = not interrupted and abs(reported - measured * 1000) <= LAP_TIME_TOLERANCE_MS
        if valid and (self._best_s is None or self._last_s < self._best_s):
            self._best_s = self._last_s
            self._best_trace = (d, t)

    def update(self, f: TelemetryFrame) -> None:
        prev = self._frame
        if prev is None or f.car_id != prev.car_id:  # GT7's autopilot can swap cars
            self._envelope = self._envelope_for(f.car_id)
            self._max_rpm = 0.0
            self._reset_clock(f)
            if self._shift_points_for is not None:
                self._shift = self._shift_points_for(f.car_id)
        self._max_rpm = max(self._max_rpm, f.rpm)
        if prev is None:
            self._stint_fuel = f.fuel
        elif f.fuel - prev.fuel > REFUEL_FRACTION * max(f.fuel_capacity, 1.0):  # refuelled
            self._stint_fuel, self._lap_fuel = f.fuel, None
        if prev is None or f.packet_id < prev.packet_id or f.lap != prev.lap:
            if prev is not None and prev.lap >= 1 and f.lap == prev.lap + 1:
                measured = (f.packet_id - self._lap_start_pid) * self._period
                d, t = np.array(self._trace_d), np.array(self._trace_t)
                self._pending, self._reports = (measured, self._interrupted, d, t), []
                if self._lap_fuel is not None and self._lap_fuel >= f.fuel:
                    self._last_lap_fuel = self._lap_fuel - f.fuel
                    self._lap_fuels.append(self._last_lap_fuel)
            else:  # first frame, restart or counter reset: the open lap is gone
                self._pending = None
            self._start_lap(f)
        elif self._active(f):  # count dropped packets too, or Wi-Fi loss shortens the lap
            self._dist += f.speed_ms * (f.packet_id - prev.packet_id) * self._period
        self._fit_clock(f)
        if f.paused or f.loading:
            self._interrupted = True

        lap_time = (f.packet_id - self._lap_start_pid) * self._period
        if self._active(f):
            self._trace_d.append(self._dist)
            self._trace_t.append(lap_time)
        if self._pending is not None:
            self._reports.append(f.last_lap_ms)
            if len(self._reports) >= LAST_LAP_SAMPLE_FRAMES:
                self._finish_pending()
        if self._active(f) and self._best_trace is not None:
            d, t = self._best_trace
            self._delta = lap_time - float(np.interp(self._dist, d, t))

        if prev is not None and f.packet_id > prev.packet_id:
            dt = (f.packet_id - prev.packet_id) * self._period
            dv = np.array([f.vel_x - prev.vel_x, f.vel_y - prev.vel_y, f.vel_z - prev.vel_z])
            self._accels.append(dv / dt)
            quat = np.array([[f.rot_qx, f.rot_qy, f.rot_qz, f.rot_qw]])
            body = rotate_to_body(np.mean(self._accels, axis=0)[None, :], quat)[0]
            self._g = (float(body @ FORWARD / G), float(body @ RIGHT / G))
        self._frame = f

    def _fit_clock(self, f: TelemetryFrame) -> None:
        pid0, t0 = self._fit_origin
        x, y = float(f.packet_id - pid0), f.t_recv - t0
        fit = self._fit
        for i, v in enumerate((1.0, x, y, x * y, x * x)):
            fit[i] += v
        n, sx, sy, sxy, sxx = fit
        den = n * sxx - sx * sx
        if x < MIN_CLOCK_SPAN or den <= 0:
            return
        period = (n * sxy - sx * sy) / den
        if 0.5 * NOMINAL_PERIOD_S < period < 2 * NOMINAL_PERIOD_S:
            self._period = period

    @staticmethod
    def _active(f: TelemetryFrame) -> bool:
        return f.on_track and not f.paused and not f.loading

    def _shift_rpm(self, f: TelemetryFrame) -> float | None:
        """Learned shift point of the current gear, else the game's alert; None in neutral,
        reverse and top gear."""
        top = self._shift.top_gear if self._shift is not None else None
        if f.gear <= 0 or (top is not None and f.gear >= top):
            return None
        learned = self._shift.points.get(f.gear) if self._shift is not None else None
        if learned is not None:
            return learned
        return float(f.rpm_alert_min) if f.rpm_alert_min > 0 else None

    def _rev_limit(self, f: TelemetryFrame) -> float:
        return float(f.rpm_alert_max) if f.rpm_alert_max > 0 else max(self._max_rpm, MIN_REV_LIMIT)

    def _leds(self, f: TelemetryFrame, shift_rpm: float | None) -> tuple[int, bool]:
        """LEDs fill from 70 % of the limit up to the shift point (all lit = shift now; the
        rev limit when there is none); the limiter flag (all blinking) is at the rev limit."""
        limit = self._rev_limit(f)
        full = shift_rpm if shift_rpm is not None and shift_rpm < limit else limit
        start = LED_START_FRACTION * limit
        if full <= start:
            return (LED_COUNT if f.rpm >= full else 0), f.rpm >= limit
        leds = math.ceil((f.rpm - start) / (full - start) * LED_COUNT)
        return min(max(leds, 0), LED_COUNT), f.rpm >= limit

    def _tyre(self, f: TelemetryFrame, w: str) -> dict[str, Any]:
        temp = float(getattr(f, f"tyre_temp_{w}"))
        state = None
        if self._window is not None:
            low, high = self._window.low_c, self._window.high_c
            state = "cold" if temp < low else "hot" if temp > high else "ok"
        slip = None
        if f.speed_ms >= MIN_SLIP_SPEED_MS:
            wheel = abs(getattr(f, f"wheel_rps_{w}")) * getattr(f, f"tyre_radius_{w}")
            slip = _finite((wheel - f.speed_ms) / f.speed_ms)
        lockup = slip is not None and slip < self._lockup_slip
        return {"temp_c": temp, "state": state, "slip": slip, "lockup": lockup}

    def snapshot(self, loss_pct: float = 0.0) -> dict[str, Any]:
        env = self._envelope
        envelope = (
            None
            if env is None
            else {
                "radii_g": [_finite(float(r)) for r in env.radii_g],
                "provisional": env.provisional,
            }
        )
        f = self._frame
        if f is None:
            return {
                "source": self._source, "active": False, "loss_pct": loss_pct,
                "speed_kmh": 0.0, "rpm": 0.0, "gear": 0, "leds": 0, "limiter": False,
                "rpm_limit": None, "shift_rpm": None, "shift_now": False,
                "throttle": 0.0, "brake": 0.0, "lap": 0, "tcs": False, "asm": False,
                "fuel": {"pct": None, "stint": None, "last_lap": None, "pred": None},
                "current_s": None, "last_s": None, "best_s": None, "delta_s": None,
                "tyres": {}, "g": {"long": 0.0, "lat": 0.0, "pct": None},
                "envelope": envelope, "t": 0.0,
            }  # fmt: skip
        shift_rpm = self._shift_rpm(f)
        leds, limiter = self._leds(f, shift_rpm)
        a_long, a_lat = self._g
        pct = None
        if env is not None:
            pct = _finite(100 * float(env.limit_fraction(np.array([a_long]), np.array([a_lat]))[0]))
        return {
            "source": self._source,
            "active": self._active(f),
            "loss_pct": loss_pct,
            "speed_kmh": f.speed_ms * 3.6,
            "rpm": f.rpm,
            "gear": f.gear,
            "leds": leds,
            "limiter": limiter,
            "rpm_limit": self._rev_limit(f),
            "shift_rpm": shift_rpm,
            "shift_now": shift_rpm is not None and f.rpm >= shift_rpm,
            "tcs": f.tcs_active,
            "asm": f.asm_active,
            "fuel": {
                "pct": 100 * f.fuel / f.fuel_capacity if f.fuel_capacity > 0 else None,
                "stint": self._stint_fuel - f.fuel,
                "last_lap": self._last_lap_fuel,
                "pred": float(np.mean(self._lap_fuels)) if self._lap_fuels else None,
            },
            "throttle": f.throttle,
            "brake": f.brake,
            "lap": f.lap,
            "current_s": (f.packet_id - self._lap_start_pid) * self._period if f.lap >= 1 else None,
            "last_s": self._last_s,
            "best_s": self._best_s,
            "delta_s": self._delta,
            "tyres": {w: self._tyre(f, w) for w in WHEELS},
            "g": {"long": a_long, "lat": a_lat, "pct": pct},
            "envelope": envelope,
            "t": f.packet_id * NOMINAL_PERIOD_S,  # only orders the browser history
        }
