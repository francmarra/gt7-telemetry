import json
import socket
import time
import urllib.request
from collections.abc import Iterator

import pytest
from websockets.sync.client import ClientConnection, connect

from gt7telemetry.live.server import LiveServer, PortInUseError


def tcp_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port: int = s.getsockname()[1]
        return port


@pytest.fixture
def inputs() -> list[dict[str, bool]]:
    return []


@pytest.fixture
def server(inputs: list[dict[str, bool]]) -> Iterator[LiveServer]:
    srv = LiveServer(port=tcp_port(), on_input=inputs.append)
    srv.start()
    yield srv
    srv.stop()


def ws(srv: LiveServer) -> ClientConnection:
    return connect(srv.url.replace("http", "ws") + "ws", open_timeout=5)


def drain(c: ClientConnection, seconds: float = 0.3) -> list[dict[str, object]]:
    out = []
    end = time.monotonic() + seconds
    while (left := end - time.monotonic()) > 0:
        try:
            out.append(json.loads(c.recv(timeout=left)))
        except TimeoutError:
            break
    return out


def wait_for(cond: object, seconds: float = 2.0) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end and not cond():  # type: ignore[operator]
        time.sleep(0.01)


def test_index_serves_dashboard(server: LiveServer) -> None:
    with urllib.request.urlopen(server.url) as r:
        assert r.status == 200
        html = r.read().decode()
    for element in ('id="leds"', 'id="tyres"', 'id="trace"', 'id="gg"'):
        assert element in html
    for asset in ("dashboard.js", "dashboard.css"):
        with urllib.request.urlopen(server.url + "static/" + asset) as r:
            assert r.status == 200


def test_ws_receives_published_snapshot(server: LiveServer) -> None:
    with ws(server) as c:
        server.publish({"t": 1.0, "gear": 3})
        assert drain(c)[-1] == {"t": 1.0, "gear": 3}


def test_slow_client_gets_only_latest(server: LiveServer) -> None:
    with ws(server) as c:
        for i in range(100):
            server.publish({"t": float(i)})
        got = drain(c)
        assert got[-1] == {"t": 99.0}
        assert len(got) < 10


def test_disconnecting_client_does_not_affect_others(server: LiveServer) -> None:
    with ws(server) as a, ws(server) as b:
        a.close()
        server.publish({"t": 2.0})
        assert drain(b)[-1] == {"t": 2.0}


def test_wasd_input_reaches_callback(server: LiveServer, inputs: list[dict[str, bool]]) -> None:
    keys = {"w": True, "a": False, "s": False, "d": True}
    with ws(server) as c:
        c.send(json.dumps(keys))
        wait_for(lambda: inputs)
    assert inputs == [keys]


def test_malformed_input_is_ignored(server: LiveServer, inputs: list[dict[str, bool]]) -> None:
    good = {"w": False, "a": True, "s": False, "d": False}
    with ws(server) as c:
        for bad in ["not json", '{"w": 1, "a": 0, "s": 0, "d": 0}', '{"x": true}', "[1]"]:
            c.send(bad)
        c.send(json.dumps({**good, "pad": "x" * 10_000}))
        c.send(b"\x00binary")
        c.send(json.dumps(good))
        wait_for(lambda: inputs)
        server.publish({"t": 5.0})
        assert drain(c)[-1] == {"t": 5.0}
    assert inputs == [good]


def test_port_in_use_raises() -> None:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen()
        port = s.getsockname()[1]
        with pytest.raises(PortInUseError) as exc:
            LiveServer(port=port).start()
    assert exc.value.port == port
    assert f"port {port} is in use" in str(exc.value)


def test_296_layout_is_served(server: LiveServer) -> None:
    with urllib.request.urlopen(server.url + "?layout=296") as r:
        html = r.read().decode()
    for element in ('id="race1"', 'id="leds"', 'id="gear"', 'id="diff"', 'id="lock-fl"'):
        assert element in html
    for asset in ("dashboard-296.js", "dashboard-296.css", "live.js"):
        with urllib.request.urlopen(server.url + "static/" + asset) as r:
            assert r.status == 200
