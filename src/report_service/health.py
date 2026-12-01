"""Servidor HTTP mínimo (en un hilo) para salud y métricas del worker."""

import json
import threading
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from prometheus_client import CONTENT_TYPE_LATEST, generate_latest


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        path = self.path.split("?")[0]
        if path == "/health/live":
            self._send(200, json.dumps({"status": "UP"}).encode(), "application/json")
        elif path == "/health/ready":
            up = self.server.is_ready()  # type: ignore[attr-defined]
            body = json.dumps({"status": "UP" if up else "DOWN"}).encode()
            self._send(200 if up else 503, body, "application/json")
        elif path == "/metrics":
            self._send(200, generate_latest(), CONTENT_TYPE_LATEST)
        else:
            self._send(404, b"", "text/plain")

    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args) -> None:  # noqa: A002 - firma de la clase base
        pass  # las sondas llegan cada pocos segundos: no ensucian el log


def serve(port: int, is_ready: Callable[[], bool]) -> ThreadingHTTPServer:
    """Levanta /health/live, /health/ready y /metrics en un hilo daemon."""
    server = ThreadingHTTPServer(("0.0.0.0", port), _Handler)
    server.is_ready = is_ready  # type: ignore[attr-defined]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server
