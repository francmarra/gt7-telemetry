"""Track outline for bop-radar's track pages: the fastest valid lap seen from above, with its speed.

GT7 sends the car position in world metres; x and z are the ground plane (y is height).
The outline is the driven line, not the track edges, and its speeds belong to the car and
driver of that lap.
"""

from collections.abc import Sequence
from typing import Any

import pandas as pd

from gt7telemetry.analysis.laps import add_distance, add_lap_ids, lap_table, resample_lap

STEP_M = 10.0  # ~700 points for a 7 km lap: smooth at page size, small file
SAME_TRACK = 0.03  # laps within 3 % of the common lap length count as the same track


def fastest_lap_outline(
    sessions: Sequence[tuple[int | None, pd.DataFrame]],
) -> dict[str, Any] | None:
    """(car_id, frames) per session -> fastest valid lap of the most common lap length.

    The track name is typed by hand when recording, so a session can be mislabeled: laps of another
    length are left out and counted in `other_laps`. None if no valid lap.
    """
    laps: list[tuple[float, float, int | None, pd.DataFrame]] = []  # time, length, car, frames
    for car_id, frames in sessions:
        f = add_distance(add_lap_ids(frames))
        t = lap_table(f)
        for _, row in t[t["valid"] & ~t["suspect"]].iterrows():
            lap = f[f["lap_id"] == row["lap_id"]]
            laps.append((float(row["time_s"]), float(row["length_m"]), car_id, lap))
    if not laps:
        return None

    def near(a: float, b: float) -> bool:
        return abs(a - b) <= SAME_TRACK * b

    def support(n: float) -> int:
        return sum(near(lp[1], n) for lp in laps)

    ref = max((lp[1] for lp in laps), key=support)
    same = [lp for lp in laps if near(lp[1], ref)]
    time_s, _, car_id, lap = min(same, key=lambda lp: lp[0])
    r = resample_lap(lap, STEP_M)
    points = [
        [round(float(x), 1), round(float(z), 1), round(float(v) * 3.6)]
        for x, z, v in zip(r["pos_x"], r["pos_z"], r["speed_ms"], strict=True)
    ]
    return {
        "car_id": car_id,
        "lap_s": round(time_s, 3),
        "length_m": round(float(r.index.max())),
        "laps": len(same),
        "other_laps": len(laps) - len(same),
        "points": points,
    }
