"""Frame sources for `gt7 live` besides the PS5 capture: anything iterable over TelemetryFrame
with `close()` and `loss_pct`."""

import time
from collections.abc import Callable, Iterator
from pathlib import Path

from gt7telemetry.analysis.laps import NOMINAL_PERIOD_S
from gt7telemetry.capture.frame import TelemetryFrame
from gt7telemetry.replay.reader import iter_frames

MAX_GAP_S = 0.1  # counter resets and capture gaps must not stall the replay


class ReplaySource:
    """A recorded session played back at its original pace, optionally in a loop."""

    loss_pct = 0.0

    def __init__(
        self,
        session_dir: Path,
        loop: bool = True,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._frames = list(iter_frames(session_dir))
        self._loop = loop
        self._sleep = sleep
        self._closed = False

    def __iter__(self) -> Iterator[TelemetryFrame]:
        while not self._closed:
            prev: TelemetryFrame | None = None
            for f in self._frames:
                if self._closed:
                    return
                if prev is not None:
                    gap = (f.packet_id - prev.packet_id) * NOMINAL_PERIOD_S
                    self._sleep(min(max(gap, 0.0), MAX_GAP_S))
                yield f
                prev = f
            if not self._loop:
                return

    def close(self) -> None:
        self._closed = True
