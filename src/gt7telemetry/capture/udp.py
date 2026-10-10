"""Talk to the PS5: send heartbeats, receive packets, decrypt, parse and sequence them."""

import contextlib
import socket
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from types import TracebackType

from gt7telemetry.capture.crypto import decrypt
from gt7telemetry.capture.frame import TelemetryFrame
from gt7telemetry.capture.packet import parse_packet

SEND_PORT = 33739
BIND_PORT = 33740
WARN_MIN_PACKETS = 300
WARN_BAD_RATIO = 0.5
COUNTER_RESET_JUMP = 600  # a backward jump this large means GT7 restarted its counter


@dataclass(frozen=True, slots=True)
class CapturedPacket:
    t_recv: float
    raw: bytes
    frame: TelemetryFrame


@dataclass(slots=True)
class CaptureStats:
    received: int = 0
    decoded: int = 0
    bad_magic: int = 0
    out_of_order: int = 0
    lost: int = 0

    @property
    def bad_magic_ratio(self) -> float:
        return self.bad_magic / self.received if self.received else 0.0

    @property
    def loss_pct(self) -> float:
        total = self.decoded + self.lost
        return 100.0 * self.lost / total if total else 0.0


class PacketSequencer:
    """Drops out-of-order packets, counts the ones lost in gaps and follows counter resets."""

    def __init__(self, stats: CaptureStats) -> None:
        self._stats = stats
        self._last: int | None = None

    def accept(self, packet_id: int) -> bool:
        if self._last is not None:
            if packet_id <= self._last - COUNTER_RESET_JUMP:
                self._last = packet_id  # GT7 relaunched: start counting again
                return True
            if packet_id <= self._last:
                self._stats.out_of_order += 1
                return False
            self._stats.lost += packet_id - self._last - 1
        self._last = packet_id
        return True


class Capture:
    def __init__(
        self,
        ps5_ip: str,
        *,
        heartbeat: bytes = b"~",
        send_port: int = SEND_PORT,
        bind_port: int = BIND_PORT,
        bind_host: str = "0.0.0.0",
        heartbeat_interval: float = 10.0,
        no_data_timeout: float = 5.0,
        on_message: Callable[[str], None] = print,
    ) -> None:
        self.ps5_ip = ps5_ip
        self.stats = CaptureStats()
        self._heartbeat = heartbeat
        self._dest = (ps5_ip, send_port)
        self._hb_interval = heartbeat_interval
        self._no_data_timeout = no_data_timeout
        self._on_message = on_message
        self._sequencer = PacketSequencer(self.stats)
        self._closed = False
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1 << 20)
        self._sock.bind((bind_host, bind_port))
        self._sock.settimeout(min(heartbeat_interval, no_data_timeout, 0.5))

    def _send_heartbeat(self) -> float:
        # The network may not be ready yet; the heartbeat is retried on the next interval.
        with contextlib.suppress(OSError):
            self._sock.sendto(self._heartbeat, self._dest)
        return time.monotonic()

    def packets(self) -> Iterator[CapturedPacket]:
        """Yield decoded packets in order until close() is called."""
        last_hb = self._send_heartbeat()
        last_data = last_hb
        warned = False
        while not self._closed:
            if time.monotonic() - last_hb >= self._hb_interval:
                last_hb = self._send_heartbeat()
            try:
                raw, _ = self._sock.recvfrom(4096)
            except (TimeoutError, ConnectionResetError):
                # Windows reports ICMP "port unreachable" as ConnectionResetError on UDP.
                if time.monotonic() - last_data >= self._no_data_timeout:
                    self._on_message(
                        f"no data from {self.ps5_ip}, check the IP and that GT7 is running"
                    )
                    last_hb = self._send_heartbeat()
                    last_data = last_hb
                continue
            except OSError:
                if self._closed:
                    return
                raise
            t_recv = time.time()
            last_data = time.monotonic()
            self.stats.received += 1
            plain = decrypt(raw, self._heartbeat)
            frame = parse_packet(plain, t_recv) if plain is not None else None
            if frame is None:
                self.stats.bad_magic += 1
                if (
                    not warned
                    and self.stats.received >= WARN_MIN_PACKETS
                    and self.stats.bad_magic_ratio > WARN_BAD_RATIO
                ):
                    warned = True
                    self._on_message(
                        "more than 50% of packets failed to decrypt: "
                        "the GT7 protocol may have changed"
                    )
                continue
            if not self._sequencer.accept(frame.packet_id):
                continue
            self.stats.decoded += 1
            yield CapturedPacket(t_recv=t_recv, raw=raw, frame=frame)

    def close(self) -> None:
        self._closed = True
        self._sock.close()

    def __enter__(self) -> "Capture":
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()
