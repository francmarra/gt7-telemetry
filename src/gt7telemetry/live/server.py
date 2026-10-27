"""Live dashboard server: serves the page and pushes the latest snapshot over a WebSocket."""

import asyncio
import json
import socket
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import FileResponse
from starlette.routing import Mount, Route, WebSocketRoute
from starlette.staticfiles import StaticFiles
from starlette.websockets import WebSocket, WebSocketDisconnect

STATIC_DIR = Path(__file__).resolve().parent / "static"
SEND_INTERVAL_S = 1 / 60
MAX_INPUT_BYTES = 1024
START_TIMEOUT_S = 5.0
KEYS = frozenset("wasd")


class PortInUseError(Exception):
    def __init__(self, port: int) -> None:
        super().__init__(f"port {port} is in use — is another gt7 running?")
        self.port = port


def parse_keys(text: str) -> dict[str, bool] | None:
    """{"w","a","s","d"} booleans from a browser message, or None for anything else."""
    if len(text) > MAX_INPUT_BYTES:
        return None
    try:
        data = json.loads(text)
    except ValueError:
        return None
    if not isinstance(data, dict) or set(data) != KEYS:
        return None
    if not all(isinstance(v, bool) for v in data.values()):
        return None
    return data


class LiveServer:
    def __init__(
        self,
        port: int = 8765,
        host: str = "127.0.0.1",
        on_input: Callable[[dict[str, bool]], None] | None = None,
    ) -> None:
        self._port = port
        self._host = host
        self._on_input = on_input
        # (version, snapshot); replaced as a whole, so readers on the event loop never see a mix
        self._latest: tuple[int, dict[str, Any] | None] = (0, None)
        app = Starlette(
            routes=[
                Route("/", self._index),
                WebSocketRoute("/ws", self._ws),
                Mount("/static", StaticFiles(directory=STATIC_DIR)),
            ]
        )
        config = uvicorn.Config(
            app,
            host=host,
            port=port,
            log_level="warning",
            ws="websockets-sansio",
            timeout_graceful_shutdown=1,
        )
        self._server = uvicorn.Server(config)
        self._thread: threading.Thread | None = None

    @property
    def url(self) -> str:
        return f"http://{self._host}:{self._port}/"

    async def _index(self, request: Request) -> FileResponse:
        page = (
            "dashboard-296.html"
            if request.query_params.get("layout") == "296"
            else "dashboard.html"
        )
        return FileResponse(STATIC_DIR / page)

    async def _receive(self, ws: WebSocket) -> None:
        while True:
            msg = await ws.receive()
            if msg["type"] == "websocket.disconnect":
                return
            keys = parse_keys(msg.get("text") or "")
            if keys is not None and self._on_input is not None:
                self._on_input(keys)

    async def _ws(self, ws: WebSocket) -> None:
        await ws.accept()
        receiver = asyncio.create_task(self._receive(ws))
        seen = -1
        try:
            while not receiver.done():
                version, snap = self._latest
                if version != seen and snap is not None:
                    await ws.send_text(json.dumps(snap))
                    seen = version
                await asyncio.sleep(SEND_INTERVAL_S)
        except (WebSocketDisconnect, RuntimeError):
            pass  # client went away mid-send
        finally:
            receiver.cancel()

    def publish(self, snapshot: dict[str, Any]) -> None:
        self._latest = (self._latest[0] + 1, snapshot)

    def start(self) -> None:
        with socket.socket() as probe:
            try:
                probe.bind((self._host, self._port))
            except OSError:
                raise PortInUseError(self._port) from None
        self._thread = threading.Thread(target=self._server.run, daemon=True)
        self._thread.start()
        deadline = time.monotonic() + START_TIMEOUT_S
        while not self._server.started:
            if not self._thread.is_alive() or time.monotonic() > deadline:
                raise PortInUseError(self._port)
            time.sleep(0.01)

    def stop(self) -> None:
        self._server.should_exit = True
        if self._thread is not None:
            self._thread.join(timeout=5)
