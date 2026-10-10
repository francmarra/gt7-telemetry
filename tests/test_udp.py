import os
import threading
import time

from gt7telemetry.capture.udp import Capture, CapturedPacket, CaptureStats, PacketSequencer
from tests.helpers.fake_ps5 import FakePS5, free_port
from tests.helpers.packets import build_encrypted_packet


def _consume(cap: Capture, out: list[CapturedPacket], seconds: float) -> None:
    t = threading.Thread(target=lambda: out.extend(cap.packets()), daemon=True)
    t.start()
    time.sleep(seconds)
    cap.close()
    t.join(timeout=2)


def test_sequencer_counts_loss_and_drops_out_of_order() -> None:
    s = CaptureStats()
    seq = PacketSequencer(s)
    assert [seq.accept(i) for i in (10, 11, 14, 13, 15)] == [True, True, True, False, True]
    assert (s.lost, s.out_of_order) == (2, 1)


def test_loss_pct() -> None:
    assert CaptureStats().loss_pct == 0.0
    assert CaptureStats(decoded=98, lost=2).loss_pct == 2.0


def test_capture_receives_from_fake_ps5() -> None:
    ps5_port, my_port = free_port(), free_port()
    pkts = [build_encrypted_packet(packet_id=i, speed_ms=float(i), iv1=i) for i in range(1, 6)]
    with FakePS5(ps5_port, pkts) as fake:
        cap = Capture("127.0.0.1", send_port=ps5_port, bind_port=my_port, bind_host="127.0.0.1")
        got: list[CapturedPacket] = []
        for p in cap.packets():
            got.append(p)
            if len(got) == 5:
                break
        cap.close()
    assert [p.frame.packet_id for p in got] == [1, 2, 3, 4, 5]
    assert got[2].frame.speed_ms == 3.0 and got[2].raw == pkts[2]
    assert fake.heartbeats[0] == b"~"
    assert cap.stats.decoded == 5


def test_no_data_message_after_timeout() -> None:
    messages: list[str] = []
    cap = Capture(
        "127.0.0.1", send_port=free_port(), bind_port=free_port(), bind_host="127.0.0.1",
        no_data_timeout=0.2, on_message=messages.append,
    )  # fmt: skip
    _consume(cap, [], 0.7)
    assert any("no data from 127.0.0.1" in m for m in messages)


def test_protocol_warning_when_most_packets_bad() -> None:
    ps5_port, my_port = free_port(), free_port()
    good = [build_encrypted_packet(packet_id=i, iv1=i) for i in range(100)]
    bad = [os.urandom(344) for _ in range(300)]
    messages: list[str] = []
    with FakePS5(ps5_port, good + bad):
        cap = Capture(
            "127.0.0.1", send_port=ps5_port, bind_port=my_port, bind_host="127.0.0.1",
            on_message=messages.append,
        )  # fmt: skip
        _consume(cap, [], 1.0)
    warnings = [m for m in messages if "protocol may have changed" in m]
    assert len(warnings) == 1


def test_sequencer_recovers_from_counter_reset() -> None:
    s = CaptureStats()
    seq = PacketSequencer(s)
    assert [seq.accept(i) for i in (50_000, 50_001, 3, 4, 2)] == [True, True, True, True, False]
    assert (s.lost, s.out_of_order) == (0, 1)
