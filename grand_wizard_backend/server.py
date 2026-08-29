from __future__ import annotations

import json
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Callable

from .domain import ClipJob
from .pipeline import ClipPipeline, build_local_pipeline, sample_video_request
from .serialization import to_primitive


def run_local_smoke(pipeline: ClipPipeline | None = None) -> ClipJob:
    service = pipeline or build_local_pipeline()
    return service.run(sample_video_request())


def make_handler(pipeline_factory: Callable[[], ClipPipeline] = build_local_pipeline) -> type[BaseHTTPRequestHandler]:
    class GrandWizardHandler(BaseHTTPRequestHandler):
        server_version = "GrandWizardBackend/0.1"

        def do_GET(self) -> None:
            if self.path == "/health":
                self._write_json(HTTPStatus.OK, {"ok": True, "service": "grand-wizard-backend"})
                return
            self._write_json(HTTPStatus.NOT_FOUND, {"error": "not found"})

        def do_POST(self) -> None:
            if self.path == "/jobs/sample":
                job = pipeline_factory().run(sample_video_request())
                self._write_json(HTTPStatus.CREATED, to_primitive(job))
                return
            self._write_json(HTTPStatus.NOT_FOUND, {"error": "not found"})

        def log_message(self, format: str, *args: object) -> None:
            return

        def _write_json(self, status: HTTPStatus, payload: object) -> None:
            body = json.dumps(payload, sort_keys=True).encode()
            self.send_response(status.value)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    return GrandWizardHandler


def serve(host: str, port: int) -> None:
    server = ThreadingHTTPServer((host, port), make_handler())
    print(f"Grand Wizard backend listening on http://{host}:{port}", flush=True)
    server.serve_forever()
