"""measured.json (schema 1): measured fuel use and grip loss per car, track and compound."""

import statistics
from collections.abc import Sequence
from datetime import date
from pathlib import Path
from typing import Any

from gt7telemetry.analysis.measured import SessionMeasures, measure_session
from gt7telemetry.replay.reader import list_sessions

SCHEMA = 1


def _entry(key: tuple[int, str, str], ms: list[SessionMeasures]) -> dict[str, Any]:
    grips = [m.grip_loss_pct_per_lap for m in ms if m.grip_loss_pct_per_lap is not None]
    return {
        "gt7_id": key[0], "track": key[1], "compound": key[2],
        "fuel_pct_per_lap": round(statistics.median(m.fuel_pct_per_lap for m in ms), 2),
        "fuel_pct_per_km": round(statistics.median(m.fuel_pct_per_km for m in ms), 2),
        "grip_loss_pct_per_lap": round(statistics.median(grips), 2) if grips else None,
        "laps": sum(m.laps for m in ms), "sessions": len(ms),
        "last_date": max(m.date for m in ms),
        "parser_version": max(m.parser_version for m in ms),
    }  # fmt: skip


def build_measurements(
    roots: Sequence[Path], today: date
) -> tuple[dict[str, Any], list[tuple[Path, str]]]:
    """The measured.json content, and the sessions skipped with the reason."""
    groups: dict[tuple[int, str, str], list[SessionMeasures]] = {}
    skipped: list[tuple[Path, str]] = []
    for path in list_sessions(*roots):
        got = measure_session(path)
        if isinstance(got, str):
            skipped.append((path, got))
            continue
        groups.setdefault((got.car_id, got.track, got.compound), []).append(got)
    entries = [_entry(key, groups[key]) for key in sorted(groups)]
    data = {"schema": SCHEMA, "generated": today.isoformat(), "source": "gt7-telemetry",
            "entries": entries}  # fmt: skip
    return data, skipped
