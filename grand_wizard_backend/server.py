from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Callable

from .domain import ClipJob
from .http_api import route
from .pipeline import ClipPipeline, build_local_pipeline, sample_video_request
from .settings import RuntimeSettings


def run_local_smoke(pipeline: ClipPipeline | None = None) -> ClipJob:
    service = pipeline or build_local_pipeline()
    return service.run(sample_video_request())


def make_handler(
    pipeline_factory: Callable[[], ClipPipeline] = build_local_pipeline,
    settings: RuntimeSettings | None = None,
) -> type[BaseHTTPRequestHandler]:
    runtime_settings = settings or RuntimeSettings.from_env()

    class GrandWizardHandler(BaseHTTPRequestHandler):
        server_version = "GrandWizardBackend/0.1"

        def do_GET(self) -> None:
            self._write_response(route("GET", self.path, pipeline_factory, self.headers, runtime_settings))

        def do_POST(self) -> None:
            self._write_response(route("POST", self.path, pipeline_factory, self.headers, runtime_settings))

        def do_OPTIONS(self) -> None:
            self._write_response(route("OPTIONS", self.path, pipeline_factory, self.headers, runtime_settings))

        def log_message(self, format: str, *args: object) -> None:
            return

        def _write_response(self, response) -> None:
            self.send_response(response.status.value)
            for header, value in response.headers.items():
                self.send_header(header, value)
            self.end_headers()
            self.wfile.write(response.body)

    return GrandWizardHandler


def serve(settings: RuntimeSettings | None = None) -> None:
    runtime_settings = settings or RuntimeSettings.from_env()
    server = ThreadingHTTPServer((runtime_settings.host, runtime_settings.port), make_handler(settings=runtime_settings))
    print(
        f"Grand Wizard backend listening on http://{runtime_settings.host}:{runtime_settings.port}",
        flush=True,
    )
    server.serve_forever()
