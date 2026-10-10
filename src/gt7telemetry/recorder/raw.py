"""raw.bin: the encrypted packets as received, each prefixed by its receive time and length."""

import struct
from collections.abc import Iterator
from pathlib import Path
from typing import BinaryIO

_HEADER = struct.Struct("<dH")


def append_raw(fh: BinaryIO, t_recv: float, raw: bytes) -> None:
    fh.write(_HEADER.pack(t_recv, len(raw)))
    fh.write(raw)


def iter_raw(path: Path) -> Iterator[tuple[float, bytes]]:
    """Yield (t_recv, packet); a truncated last record (crash) is silently dropped."""
    with path.open("rb") as fh:
        while True:
            header = fh.read(_HEADER.size)
            if len(header) < _HEADER.size:
                return
            t_recv, size = _HEADER.unpack(header)
            raw = fh.read(size)
            if len(raw) < size:
                return
            yield t_recv, raw
