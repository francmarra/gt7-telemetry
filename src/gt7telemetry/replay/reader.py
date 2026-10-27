"""Read recorded sessions: frames, raw packets, re-parsing and discovery."""

import math
import time
from collections.abc import Iterator
from dataclasses import asdict
from pathlib import Path

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from gt7telemetry import PARSER_VERSION
from gt7telemetry.capture.crypto import decrypt
from gt7telemetry.capture.frame import FRAME_COLUMNS, TelemetryFrame
from gt7telemetry.capture.packet import parse_packet
from gt7telemetry.recorder.raw import iter_raw
from gt7telemetry.recorder.session import META_FILE, read_meta, write_meta
from gt7telemetry.recorder.writer import (
    FRAME_SCHEMA,
    FRAMES_FILE,
    PARTS_DIR,
    RAW_FILE,
    dedupe,
    read_parts,
    write_table_atomic,
)

_ADDED_IN_V2 = ("rpm_alert_min", "rpm_alert_max")
LIVE_STALE_S = 30.0  # `gt7 live` rewrites meta.json every 2 s chunk


def load_frames(session_dir: Path) -> pd.DataFrame:
    """All frames of a session; after a crash, the chunks written so far."""
    path = session_dir / FRAMES_FILE
    if path.exists():
        table = dedupe(pq.read_table(path, schema=FRAME_SCHEMA))
    else:
        table = read_parts(session_dir / PARTS_DIR)
    df: pd.DataFrame = table.to_pandas()
    for col in _ADDED_IN_V2:  # sessions recorded before PARSER_VERSION 2 lack these
        df[col] = df[col].fillna(0).astype("int64")
    return df[list(FRAME_COLUMNS)]


def iter_frames(session_dir: Path) -> Iterator[TelemetryFrame]:
    for row in load_frames(session_dir).itertuples(index=False):
        values = {name: getattr(row, name) for name in FRAME_COLUMNS}
        for name, field in TelemetryFrame.__dataclass_fields__.items():
            value = values[name]
            if field.type is bool:
                values[name] = bool(value)
            elif field.type is int:
                values[name] = int(value)
            elif value is None or math.isnan(value):
                values[name] = None
            else:
                values[name] = float(value)
        yield TelemetryFrame(**values)


def iter_raw_frames(session_dir: Path) -> Iterator[TelemetryFrame]:
    """Decrypt and parse raw.bin with the current parser, skipping undecodable packets."""
    heartbeat = read_meta(session_dir).heartbeat.encode("ascii")
    for t_recv, raw in iter_raw(session_dir / RAW_FILE):
        plain = decrypt(raw, heartbeat)
        frame = parse_packet(plain, t_recv) if plain is not None else None
        if frame is not None:
            yield frame


def reparse_session(session_dir: Path) -> int:
    """Rebuild frames.parquet from raw.bin with the current parser; returns the frame count."""
    if not (session_dir / RAW_FILE).exists():
        raise FileNotFoundError(session_dir / RAW_FILE)
    rows = [asdict(f) for f in iter_raw_frames(session_dir)]
    write_table_atomic(pa.Table.from_pylist(rows, schema=FRAME_SCHEMA), session_dir / FRAMES_FILE)
    meta = read_meta(session_dir)
    meta.parser_version = PARSER_VERSION
    meta.frames = len(rows)
    write_meta(session_dir, meta)
    return len(rows)


def list_sessions(*roots: Path) -> list[Path]:
    """Session directories under the given roots, newest first; missing roots are ignored."""
    found = [
        p.parent for root in roots if root.is_dir() for p in sorted(root.glob(f"*/{META_FILE}"))
    ]
    return sorted(found, key=lambda p: read_meta(p).started_at, reverse=True)


def is_live(session_dir: Path, now: float | None = None) -> bool:
    """A recording in progress: chunks but no merged file, and meta.json touched recently
    (an old session in that state is a crashed recording)."""
    if (session_dir / FRAMES_FILE).exists() or not (session_dir / PARTS_DIR).is_dir():
        return False
    now = time.time() if now is None else now
    return now - (session_dir / META_FILE).stat().st_mtime <= LIVE_STALE_S
