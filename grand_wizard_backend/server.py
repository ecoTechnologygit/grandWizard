from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Callable

from .domain import ClipJob
from .http_api import route
from .pipeline import (
    ClipPipeline,
    build_local_pipeline,
    runtime_pipeline_factory,
    sample_video_request,
    upload_session_creator_factory,
)
from .ports import RawVideoUploadSessionCreator
from .settings import RuntimeSettings


def run_local_smoke(pipeline: ClipPipeline | None = None) -> ClipJob:
    service = pipeline or build_local_pipeline()
    return service.run(sample_video_request())


def make_handler(
    pipeline_factory: Callable[[], ClipPipeline] | None = None,
    settings: RuntimeSettings | None = None,
    upload_session_factory: Callable[[], RawVideoUploadSessionCreator] | None = None,
) -> type[BaseHTTPRequestHandler]:
    runtime_settings = settings or RuntimeSettings.from_env()
    make_pipeline = pipeline_factory or runtime_pipeline_factory(runtime_settings)
    make_upload_session = upload_session_factory or upload_session_creator_factory(runtime_settings)
    class GrandWizardHandler(BaseHTTPRequestHandler):
        server_version = "GrandWizardBackend/0.1"

        def do_GET(self) -> None:
            self._write_response(route("GET", self.path, make_pipeline, self.headers, runtime_settings))

        def do_POST(self) -> None:
            body = self.rfile.read(_content_length(self.headers))
            self._write_response(
                route(
                    "POST",
                    self.path,
                    make_pipeline,
                    self.headers,
                    runtime_settings,
                    body=body,
                    upload_session_factory=make_upload_session,
                )
            )

        def do_PUT(self) -> None:
            body = self.rfile.read(_content_length(self.headers))
            self._write_response(
                route(
                    "PUT",
                    self.path,
                    make_pipeline,
                    self.headers,
                    runtime_settings,
                    body=body,
                    upload_session_factory=make_upload_session,
                )
            )

        def do_DELETE(self) -> None:
            self._write_response(route("DELETE", self.path, make_pipeline, self.headers, runtime_settings))

        def do_OPTIONS(self) -> None:
            self._write_response(route("OPTIONS", self.path, make_pipeline, self.headers, runtime_settings))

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

def _content_length(headers) -> int:
    value = headers.get("Content-Length", "0")
    try:
        return max(0, int(value))
    except ValueError:
        return 0
