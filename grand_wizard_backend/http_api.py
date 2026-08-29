from __future__ import annotations

import json
from dataclasses import dataclass
from http import HTTPStatus
from typing import Callable

from .pipeline import ClipPipeline, build_local_pipeline, sample_video_request
from .serialization import to_primitive

CORS_HEADERS = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Methods": "GET,POST,OPTIONS",
    "Access-Control-Allow-Headers": "Content-Type,Authorization",
}


@dataclass(frozen=True, slots=True)
class HttpJsonResponse:
    status: HTTPStatus
    payload: object

    @property
    def headers(self) -> dict[str, str]:
        body = self.body
        return {
            "Content-Type": "application/json",
            "Content-Length": str(len(body)),
            **CORS_HEADERS,
        }

    @property
    def body(self) -> bytes:
        return json.dumps(self.payload, sort_keys=True).encode()


def route(
    method: str,
    path: str,
    pipeline_factory: Callable[[], ClipPipeline] = build_local_pipeline,
) -> HttpJsonResponse:
    normalized_method = method.upper()
    normalized_path = _normalize_path(path)

    if normalized_method == "OPTIONS":
        return HttpJsonResponse(HTTPStatus.NO_CONTENT, {})
    if normalized_method == "GET" and normalized_path == "/health":
        return HttpJsonResponse(HTTPStatus.OK, {"ok": True, "service": "grand-wizard-backend"})
    if normalized_method == "POST" and normalized_path == "/jobs/sample":
        job = pipeline_factory().run(sample_video_request())
        return HttpJsonResponse(HTTPStatus.CREATED, to_primitive(job))
    return HttpJsonResponse(HTTPStatus.NOT_FOUND, {"error": "not found"})


def _normalize_path(path: str) -> str:
    clean = (path or "/").split("?", 1)[0]
    if not clean.startswith("/"):
        clean = f"/{clean}"
    if clean.startswith("/api/"):
        clean = clean[4:]
    if clean == "/api":
        return "/"
    return clean.rstrip("/") or "/"
