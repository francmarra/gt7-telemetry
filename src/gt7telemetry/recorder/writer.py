"""Write a session in ~10 s chunks so a crash never loses more than the last chunk."""

import os
import shutil
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import BinaryIO

import pyarrow as pa
import pyarrow.parquet as pq

from gt7telemetry import PARSER_VERSION
from gt7telemetry.capture.frame import FRAME_COLUMNS, TelemetryFrame
from gt7telemetry.capture.udp import CapturedPacket, CaptureStats
from gt7telemetry.recorder.raw import append_raw
from gt7telemetry.recorder.session import SessionMeta, session_dir_name, write_meta

FRAMES_FILE = "frames.parquet"
PARTS_DIR = "frames.parts"
RAW_FILE = "raw.bin"


def _arrow_type(name: str, annotation: object) -> pa.DataType:
    if name == "t_recv":
        return pa.float64()
    if annotation is bool:
        return pa.bool_()
    if annotation is int:
        return pa.int64()
    return pa.float32()


FRAME_SCHEMA = pa.schema(
    [
        pa.field(name, _arrow_type(name, f.type))
        for name, f in TelemetryFrame.__dataclass_fields__.items()
    ]
)


def write_table_atomic(table: pa.Table, path: Path) -> None:
    """Write to a temporary file and rename it, so an interrupt never leaves a truncated file."""
    tmp = path.with_name(path.name + ".tmp")
    pq.write_table(table, tmp)
    os.replace(tmp, path)


def read_parts(parts_dir: Path) -> pa.Table:
    """All readable chunks, sorted by packet_id with duplicates dropped; unreadable ones skipped."""
    tables = []
    for part in sorted(parts_dir.glob("*.parquet")):
        try:
            tables.append(pq.read_table(part, schema=FRAME_SCHEMA))
        except (OSError, pa.ArrowException):
            continue  # half-written by a crash: the frames it held are lost, the rest is kept
    return dedupe(pa.concat_tables(tables) if tables else FRAME_SCHEMA.empty_table())


def dedupe(table: pa.Table) -> pa.Table:
    df = table.to_pandas()
    df = df.drop_duplicates("packet_id").sort_values("packet_id", ignore_index=True)
    return pa.Table.from_pandas(df[list(FRAME_COLUMNS)], schema=FRAME_SCHEMA, preserve_index=False)


class SessionWriter:
    def __init__(
        self,
        root: Path,
        *,
        track: str,
        compound: str | None,
        bop: str | None = None,
        fuel_mult: float | None = None,
        wear_mult: float | None = None,
        heartbeat: bytes = b"~",
        keep_raw: bool = True,
        chunk_seconds: float = 10.0,
    ) -> None:
        self.path: Path | None = None
        self._root = root
        self._keep_raw = keep_raw
        self._chunk_seconds = chunk_seconds
        self._meta: SessionMeta | None = None
        self._track = track
        self._compound = compound
        self._bop = bop
        self._fuel_mult = fuel_mult
        self._wear_mult = wear_mult
        self._heartbeat = heartbeat.decode("ascii")
        self._buffer: list[TelemetryFrame] = []
        self._chunk_start = 0.0
        self._parts = 0
        self._frames = 0
        self._laps: set[int] = set()
        self._raw: BinaryIO | None = None

    def _open(self, first: CapturedPacket) -> None:
        started = datetime.fromtimestamp(first.t_recv)
        name = session_dir_name(started, first.frame.car_id)
        path = self._root / name
        n = 2
        while path.exists():
            path = self._root / f"{name}-{n}"
            n += 1
        (path / PARTS_DIR).mkdir(parents=True)
        self.path = path
        self._meta = SessionMeta(
            car_id=first.frame.car_id,
            track=self._track,
            compound=self._compound,
            started_at=started.isoformat(timespec="seconds"),
            parser_version=PARSER_VERSION,
            heartbeat=self._heartbeat,
            bop=self._bop,
            fuel_mult=self._fuel_mult,
            wear_mult=self._wear_mult,
        )
        if self._keep_raw:
            self._raw = (path / RAW_FILE).open("ab")
        self._chunk_start = first.t_recv

    def add(self, pkt: CapturedPacket) -> None:
        if self.path is None:
            self._open(pkt)
        elif pkt.t_recv - self._chunk_start >= self._chunk_seconds:
            self._flush()
            self._chunk_start = pkt.t_recv
        self._buffer.append(pkt.frame)
        if pkt.frame.lap >= 1:
            self._laps.add(pkt.frame.lap)
        if self._raw is not None:
            append_raw(self._raw, pkt.t_recv, pkt.raw)

    def _flush(self) -> None:
        assert self.path is not None and self._meta is not None
        if self._buffer:
            frames, self._buffer = self._buffer, []
            self._parts += 1
            table = pa.Table.from_pylist([asdict(f) for f in frames], schema=FRAME_SCHEMA)
            write_table_atomic(table, self.path / PARTS_DIR / f"part-{self._parts:05d}.parquet")
            self._frames += len(frames)
        if self._raw is not None:
            self._raw.flush()
        self._meta.frames = self._frames
        self._meta.laps = len(self._laps)
        write_meta(self.path, self._meta)

    def close(self, stats: CaptureStats) -> Path | None:
        """Flush, merge the chunks into frames.parquet and mark the session complete."""
        if self.path is None or self._meta is None:
            return None
        self._flush()
        if self._raw is not None:
            self._raw.close()
            self._raw = None
        merged = read_parts(self.path / PARTS_DIR)
        write_table_atomic(merged, self.path / FRAMES_FILE)
        shutil.rmtree(self.path / PARTS_DIR)
        self._meta.frames = merged.num_rows
        self._meta.loss_pct = stats.loss_pct
        self._meta.incomplete = False
        write_meta(self.path, self._meta)
        return self.path
