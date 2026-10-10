"""A fake PS5 on localhost: waits for a heartbeat, then streams the given packets back."""

import socket
import threading
import time


class FakePS5:
    def __init__(self, port: int, packets: list[bytes]) -> None:
        self.heartbeats: list[bytes] = []
        self._packets = packets
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._sock.bind(("127.0.0.1", port))
        self._sock.settimeout(0.05)
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self) -> None:
        sent = False
        while not self._stop.is_set():
            try:
                data, addr = self._sock.recvfrom(64)
            except (TimeoutError, ConnectionResetError):
                continue
            self.heartbeats.append(data)
            if not sent:
                sent = True
                for i, pkt in enumerate(self._packets):
                    self._sock.sendto(pkt, addr)
                    if i % 50 == 49:
                        time.sleep(0.005)

    def close(self) -> None:
        self._stop.set()
        self._thread.join(timeout=1)
        self._sock.close()

    def __enter__(self) -> "FakePS5":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.bind(("127.0.0.1", 0))
        port: int = s.getsockname()[1]
        return port
