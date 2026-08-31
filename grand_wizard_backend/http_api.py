from __future__ import annotations

from dataclasses import dataclass
import json
from http import HTTPStatus
from typing import Callable, Mapping
from urllib.parse import parse_qs, unquote, urlsplit

from .domain import (
    CaptionTemplateId,
    ClipJob,
    ClipJobId,
    ClipJobState,
    MAX_CAPTION_TEMPLATE_LABEL_CHARS,
    MAX_CAPTION_TEMPLATE_NAME_CHARS,
    MAX_CAPTION_TEMPLATE_PROMPT_CHARS,
    PlatformId,
)
from .pipeline import (
    ClipPipeline,
    RuntimeConfigurationError,
    runtime_pipeline_factory,
    sample_video_request,
    upload_session_creator_factory,
)
from .ports import (
    ClipJobCreateRequest,
    ClipJobCreateResponse,
    ClipJobDeliveryResponse,
    ClipJobLibraryItem,
    ClipJobLibraryResponse,
    ClipJobResultResponse,
    ClipJobStateResponse,
    RawVideoUploadSessionCreator,
    RawVideoUploadSessionRequest,
    SourceVideoAccess,
    UploadSessionConfigurationError,
)
from .settings import RuntimeSettings
from .serialization import to_primitive

CORS_HEADERS = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Methods": "DELETE,GET,POST,PUT,OPTIONS",
    "Access-Control-Allow-Headers": "Content-Type,Authorization,X-Grand-Wizard-Owner-Token",
}

_LOCAL_PIPELINE: ClipPipeline | None = None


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
    pipeline_factory: Callable[[], ClipPipeline] | None = None,
    headers: Mapping[str, str] | None = None,
    settings: RuntimeSettings | None = None,
    body: bytes | str | None = None,
    upload_session_factory: Callable[[], RawVideoUploadSessionCreator] | None = None,
) -> HttpJsonResponse:
    runtime_settings = settings or RuntimeSettings.from_env()
    normalized_method = method.upper()
    normalized_path = _normalize_path(path)
    query_params = _query_params(path)

    if normalized_method == "OPTIONS":
        return HttpJsonResponse(HTTPStatus.NO_CONTENT, {})
    if normalized_method == "GET" and normalized_path == "/health":
        return HttpJsonResponse(HTTPStatus.OK, runtime_settings.health_payload())
    if not is_owner_request(headers, runtime_settings):
        return HttpJsonResponse(HTTPStatus.UNAUTHORIZED, {"error": "owner authentication required"})

    if normalized_method == "POST" and normalized_path == "/uploads":
        make_upload_session = upload_session_factory or _default_upload_session_factory(runtime_settings)
        return _create_upload_session(make_upload_session, headers, body)

    make_pipeline = pipeline_factory or _default_pipeline_factory(runtime_settings)
    if normalized_method == "POST" and normalized_path == "/jobs":
        return _create_job(make_pipeline, runtime_settings.owner_id, body)
    if normalized_method == "GET" and normalized_path == "/jobs":
        return _list_delivered_jobs(make_pipeline, runtime_settings.owner_id, query_params)
    if normalized_method == "POST" and normalized_path == "/jobs/sample":
        return _run_sample_job(make_pipeline)

    template_id, template_collection = _match_caption_template_route(normalized_path)
    if normalized_path == "/caption-templates" and normalized_method == "GET":
        return _list_caption_templates(make_pipeline, runtime_settings.owner_id, query_params)
    if normalized_path == "/caption-templates" and normalized_method == "POST":
        return _create_caption_template(make_pipeline, runtime_settings.owner_id, body)
    if template_id and template_collection == "caption-templates" and normalized_method == "GET":
        return _get_caption_template(make_pipeline, template_id, runtime_settings.owner_id, query_params)
    if template_id and template_collection == "caption-templates" and normalized_method == "PUT":
        return _update_caption_template(make_pipeline, template_id, runtime_settings.owner_id, body)
    if template_id and template_collection == "caption-templates" and normalized_method == "DELETE":
        return _delete_caption_template(make_pipeline, template_id, runtime_settings.owner_id, query_params)

    job_id, job_action = _match_job_route(normalized_path)
    if normalized_method == "POST" and job_id and job_action == "advance":
        return _advance_job(make_pipeline, job_id, runtime_settings.owner_id, query_params, body)
    if normalized_method == "GET" and job_id and job_action == "delivery":
        return _get_job_delivery(make_pipeline, job_id, runtime_settings.owner_id, query_params)
    if normalized_method == "GET" and job_id and job_action == "result":
        return _get_job_result(make_pipeline, job_id, runtime_settings.owner_id, query_params)
    if normalized_method == "GET" and job_id and job_action is None:
        return _get_job(make_pipeline, job_id, runtime_settings.owner_id, query_params)

    return HttpJsonResponse(HTTPStatus.NOT_FOUND, {"error": "not found"})


def is_owner_request(headers: Mapping[str, str] | None, settings: RuntimeSettings) -> bool:
    if not settings.owner_auth_configured:
        return settings.grand_wizard_env == "local"

    authorization = _header_value(headers, "authorization")
    if authorization:
        scheme, _, token = authorization.partition(" ")
        if scheme.lower() == "bearer" and token == settings.owner_token:
            return True

    return _header_value(headers, "x-grand-wizard-owner-token") == settings.owner_token


def _create_upload_session(
    upload_session_factory: Callable[[], RawVideoUploadSessionCreator],
    headers: Mapping[str, str] | None,
    body: bytes | str | None,
) -> HttpJsonResponse:
    request_payload = _json_payload(body)
    if isinstance(request_payload, HttpJsonResponse):
        return request_payload
    try:
        request = _upload_request_from_payload(request_payload, _safe_browser_origin(_header_value(headers, "origin")))
        session = upload_session_factory().create_upload_session(request)
    except (RuntimeConfigurationError, UploadSessionConfigurationError) as exc:
        return HttpJsonResponse(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "runtime configuration error", "message": str(exc)})
    except (KeyError, TypeError, ValueError) as exc:
        return HttpJsonResponse(HTTPStatus.BAD_REQUEST, {"error": "invalid request", "message": _safe_message(exc)})
    except Exception:
        return HttpJsonResponse(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "upload session creation failed"})
    return HttpJsonResponse(HTTPStatus.CREATED, to_primitive(session))


def _list_caption_templates(
    pipeline_factory: Callable[[], ClipPipeline],
    authenticated_owner_id: str,
    query_params: Mapping[str, tuple[str, ...]],
) -> HttpJsonResponse:
    owner_id = _authenticated_owner_scope_from_query(query_params, authenticated_owner_id)
    if isinstance(owner_id, HttpJsonResponse):
        return owner_id
    try:
        templates = pipeline_factory().list_caption_templates(owner_id)
    except RuntimeConfigurationError as exc:
        return HttpJsonResponse(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "runtime configuration error", "message": str(exc)})
    return HttpJsonResponse(HTTPStatus.OK, {"templates": to_primitive(templates)})


def _get_caption_template(
    pipeline_factory: Callable[[], ClipPipeline],
    template_id: str,
    authenticated_owner_id: str,
    query_params: Mapping[str, tuple[str, ...]],
) -> HttpJsonResponse:
    owner_id = _authenticated_owner_scope_from_optional_query(query_params, authenticated_owner_id)
    if isinstance(owner_id, HttpJsonResponse):
        return owner_id
    try:
        template = pipeline_factory().get_caption_template(owner_id, _caption_template_id_from_path(template_id))
    except RuntimeConfigurationError as exc:
        return HttpJsonResponse(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "runtime configuration error", "message": str(exc)})
    except KeyError:
        return HttpJsonResponse(HTTPStatus.NOT_FOUND, {"error": "not found"})
    except (TypeError, ValueError) as exc:
        return HttpJsonResponse(HTTPStatus.BAD_REQUEST, {"error": "invalid request", "message": _safe_message(exc)})
    return HttpJsonResponse(HTTPStatus.OK, to_primitive(template))


def _create_caption_template(
    pipeline_factory: Callable[[], ClipPipeline],
    authenticated_owner_id: str,
    body: bytes | str | None,
) -> HttpJsonResponse:
    payload = _json_payload(body)
    if isinstance(payload, HttpJsonResponse):
        return payload
    owner_id = _authenticated_owner_scope_from_payload(payload, authenticated_owner_id)
    if isinstance(owner_id, HttpJsonResponse):
        return owner_id
    try:
        _reject_caption_template_payload_fields(payload, allow_identity=False)
        template = pipeline_factory().create_caption_template(owner_id=owner_id, **_caption_template_fields(payload))
    except RuntimeConfigurationError as exc:
        return HttpJsonResponse(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "runtime configuration error", "message": str(exc)})
    except (KeyError, TypeError, ValueError) as exc:
        return HttpJsonResponse(HTTPStatus.BAD_REQUEST, {"error": "invalid request", "message": _safe_message(exc)})
    return HttpJsonResponse(HTTPStatus.CREATED, to_primitive(template))


def _update_caption_template(
    pipeline_factory: Callable[[], ClipPipeline],
    template_id: str,
    authenticated_owner_id: str,
    body: bytes | str | None,
) -> HttpJsonResponse:
    payload = _json_payload(body)
    if isinstance(payload, HttpJsonResponse):
        return payload
    owner_id = _authenticated_owner_scope_from_payload(payload, authenticated_owner_id)
    if isinstance(owner_id, HttpJsonResponse):
        return owner_id
    try:
        _reject_caption_template_payload_fields(payload, allow_identity=False)
        template = pipeline_factory().update_caption_template(
            owner_id=owner_id,
            template_id=_caption_template_id_from_path(template_id),
            **_caption_template_fields(payload),
        )
    except RuntimeConfigurationError as exc:
        return HttpJsonResponse(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "runtime configuration error", "message": str(exc)})
    except KeyError:
        return HttpJsonResponse(HTTPStatus.NOT_FOUND, {"error": "not found"})
    except (TypeError, ValueError) as exc:
        return HttpJsonResponse(HTTPStatus.BAD_REQUEST, {"error": "invalid request", "message": _safe_message(exc)})
    return HttpJsonResponse(HTTPStatus.OK, to_primitive(template))


def _delete_caption_template(
    pipeline_factory: Callable[[], ClipPipeline],
    template_id: str,
    authenticated_owner_id: str,
    query_params: Mapping[str, tuple[str, ...]],
) -> HttpJsonResponse:
    owner_id = _authenticated_owner_scope_from_optional_query(query_params, authenticated_owner_id)
    if isinstance(owner_id, HttpJsonResponse):
        return owner_id
    try:
        pipeline_factory().delete_caption_template(owner_id, _caption_template_id_from_path(template_id))
    except RuntimeConfigurationError as exc:
        return HttpJsonResponse(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "runtime configuration error", "message": str(exc)})
    except KeyError:
        return HttpJsonResponse(HTTPStatus.NOT_FOUND, {"error": "not found"})
    except (TypeError, ValueError) as exc:
        return HttpJsonResponse(HTTPStatus.BAD_REQUEST, {"error": "invalid request", "message": _safe_message(exc)})
    return HttpJsonResponse(HTTPStatus.OK, {"deleted": True})


def _create_job(pipeline_factory: Callable[[], ClipPipeline], authenticated_owner_id: str, body: bytes | str | None) -> HttpJsonResponse:
    request_payload = _json_payload(body)
    if isinstance(request_payload, HttpJsonResponse):
        return request_payload
    owner_id = _authenticated_owner_scope_from_payload(request_payload, authenticated_owner_id)
    if isinstance(owner_id, HttpJsonResponse):
        return owner_id
    try:
        request = _create_request_from_payload(request_payload)
        if request.owner_id != owner_id:
            return HttpJsonResponse(HTTPStatus.NOT_FOUND, {"error": "not found"})
        job = pipeline_factory().create(request)
    except RuntimeConfigurationError as exc:
        return HttpJsonResponse(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "runtime configuration error", "message": str(exc)})
    except (KeyError, TypeError, ValueError) as exc:
        return HttpJsonResponse(HTTPStatus.BAD_REQUEST, {"error": "invalid request", "message": _safe_message(exc)})
    except Exception:
        return HttpJsonResponse(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "job processing failed"})
    return HttpJsonResponse(HTTPStatus.CREATED, to_primitive(ClipJobCreateResponse(job).job))

def _advance_job(
    pipeline_factory: Callable[[], ClipPipeline],
    job_id: str,
    authenticated_owner_id: str,
    query_params: Mapping[str, tuple[str, ...]],
    body: bytes | str | None,
) -> HttpJsonResponse:
    owner_id = _authenticated_owner_scope_from_optional_query(query_params, authenticated_owner_id)
    if isinstance(owner_id, HttpJsonResponse):
        return owner_id
    request_payload: Mapping[str, object] = {}
    if body not in (None, b"", ""):
        parsed_payload = _json_payload(body)
        if isinstance(parsed_payload, HttpJsonResponse):
            return parsed_payload
        request_payload = parsed_payload
    asserted_owner_id = _optional_owner_id_from_payload(request_payload)
    if isinstance(asserted_owner_id, HttpJsonResponse):
        return asserted_owner_id
    if asserted_owner_id is not None and asserted_owner_id != owner_id:
        return HttpJsonResponse(HTTPStatus.NOT_FOUND, {"error": "not found"})
    try:
        pipeline = pipeline_factory()
        job = pipeline.job_store.get(ClipJobId(job_id))
        if job.owner_id != owner_id:
            return HttpJsonResponse(HTTPStatus.NOT_FOUND, {"error": "not found"})
        unknown_fields = sorted(str(key) for key in request_payload if key not in {"owner_id", "platform_ids", "platform_config_selection", "caption_template_ids"})
        if unknown_fields:
            return HttpJsonResponse(HTTPStatus.BAD_REQUEST, {"error": "invalid request", "message": f"unsupported advance request field {unknown_fields[0]}"})
        if request_payload.get("platform_config_selection") not in (None, "default"):
            return HttpJsonResponse(HTTPStatus.BAD_REQUEST, {"error": "invalid request", "message": "platform_config_selection must be default when provided"})
        job = pipeline.advance(
            ClipJobId(job_id),
            platform_ids=_platform_ids(request_payload.get("platform_ids", ())),
            caption_template_ids=_caption_template_ids(request_payload.get("caption_template_ids", ())),
        )
    except RuntimeConfigurationError as exc:
        return HttpJsonResponse(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "runtime configuration error", "message": str(exc)})
    except KeyError:
        return HttpJsonResponse(HTTPStatus.NOT_FOUND, {"error": "not found"})
    except (TypeError, ValueError) as exc:
        return HttpJsonResponse(HTTPStatus.BAD_REQUEST, {"error": "invalid request", "message": _safe_message(exc)})
    except Exception:
        return HttpJsonResponse(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "job processing failed"})
    return HttpJsonResponse(HTTPStatus.OK, to_primitive(ClipJobStateResponse(job).job))


def _run_sample_job(pipeline_factory: Callable[[], ClipPipeline]) -> HttpJsonResponse:
    try:
        job = pipeline_factory().run(sample_video_request())
    except RuntimeConfigurationError as exc:
        return HttpJsonResponse(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "runtime configuration error", "message": str(exc)})
    except Exception:
        return HttpJsonResponse(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "job processing failed"})
    return HttpJsonResponse(HTTPStatus.CREATED, to_primitive(ClipJobCreateResponse(job).job))


def _list_delivered_jobs(
    pipeline_factory: Callable[[], ClipPipeline],
    authenticated_owner_id: str,
    query_params: Mapping[str, tuple[str, ...]],
) -> HttpJsonResponse:
    owner_id = _authenticated_owner_scope_from_query(query_params, authenticated_owner_id)
    if isinstance(owner_id, HttpJsonResponse):
        return owner_id
    try:
        jobs = pipeline_factory().job_store.list_delivered(owner_id)
    except RuntimeConfigurationError as exc:
        return HttpJsonResponse(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "runtime configuration error", "message": str(exc)})
    items = tuple(_library_item(job) for job in jobs)
    return HttpJsonResponse(HTTPStatus.OK, to_primitive(ClipJobLibraryResponse(items)))


def _get_job(
    pipeline_factory: Callable[[], ClipPipeline],
    job_id: str,
    authenticated_owner_id: str,
    query_params: Mapping[str, tuple[str, ...]],
) -> HttpJsonResponse:
    owner_id = _authenticated_owner_scope_from_optional_query(query_params, authenticated_owner_id)
    if isinstance(owner_id, HttpJsonResponse):
        return owner_id
    try:
        job = pipeline_factory().job_store.get(ClipJobId(job_id))
    except RuntimeConfigurationError as exc:
        return HttpJsonResponse(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "runtime configuration error", "message": str(exc)})
    except KeyError:
        return HttpJsonResponse(HTTPStatus.NOT_FOUND, {"error": "not found"})
    if job.owner_id != owner_id:
        return HttpJsonResponse(HTTPStatus.NOT_FOUND, {"error": "not found"})
    return HttpJsonResponse(HTTPStatus.OK, to_primitive(ClipJobStateResponse(job).job))


def _get_job_delivery(
    pipeline_factory: Callable[[], ClipPipeline],
    job_id: str,
    authenticated_owner_id: str,
    query_params: Mapping[str, tuple[str, ...]],
) -> HttpJsonResponse:
    owner_id = _authenticated_owner_scope_from_optional_query(query_params, authenticated_owner_id)
    if isinstance(owner_id, HttpJsonResponse):
        return owner_id
    try:
        job = pipeline_factory().job_store.get(ClipJobId(job_id))
    except RuntimeConfigurationError as exc:
        return HttpJsonResponse(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "runtime configuration error", "message": str(exc)})
    except KeyError:
        return HttpJsonResponse(HTTPStatus.NOT_FOUND, {"error": "not found"})
    if job.owner_id != owner_id or job.state is not ClipJobState.DELIVERED or job.delivery is None:
        return HttpJsonResponse(HTTPStatus.NOT_FOUND, {"error": "not found"})
    return HttpJsonResponse(HTTPStatus.OK, to_primitive(ClipJobDeliveryResponse(job.delivery).delivery))


def _get_job_result(
    pipeline_factory: Callable[[], ClipPipeline],
    job_id: str,
    authenticated_owner_id: str,
    query_params: Mapping[str, tuple[str, ...]],
) -> HttpJsonResponse:
    owner_id = _authenticated_owner_scope_from_query(query_params, authenticated_owner_id)
    if isinstance(owner_id, HttpJsonResponse):
        return owner_id
    try:
        pipeline = pipeline_factory()
        job = pipeline.job_store.get(ClipJobId(job_id))
    except RuntimeConfigurationError as exc:
        return HttpJsonResponse(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "runtime configuration error", "message": str(exc)})
    except KeyError:
        return HttpJsonResponse(HTTPStatus.NOT_FOUND, {"error": "not found"})
    if job.owner_id != owner_id or job.state is not ClipJobState.DELIVERED or job.delivery is None:
        return HttpJsonResponse(HTTPStatus.NOT_FOUND, {"error": "not found"})
    response = ClipJobResultResponse(
        job=job,
        delivery=job.delivery,
        source_video=_source_video_access(job, pipeline.asset_store),
    )
    return HttpJsonResponse(HTTPStatus.OK, to_primitive(response))


def _library_item(job: ClipJob) -> ClipJobLibraryItem:
    return ClipJobLibraryItem(
        job_id=job.job_id,
        owner_id=job.owner_id,
        filename=job.source.filename,
        duration_ms=job.source.duration_ms,
        content_type=job.source.content_type,
        clip_count=len(job.delivery.clip_assets if job.delivery else job.rendered_clips),
        completed_at=None,
    )


def _source_video_access(job: ClipJob, asset_store: object) -> SourceVideoAccess:
    download_url: str | None = None
    unavailable_reason: str | None = "Original source video access is unavailable."
    try:
        raw_url = asset_store.download_url(job.source.original_uri)  # type: ignore[attr-defined]
    except Exception:
        raw_url = None
    if _browser_openable_url(raw_url):
        download_url = raw_url
        unavailable_reason = None
    return SourceVideoAccess(
        filename=job.source.filename,
        content_type=job.source.content_type,
        download_url=download_url,
        unavailable_reason=unavailable_reason,
    )


def _browser_openable_url(value: object) -> bool:
    if not isinstance(value, str) or not value.strip():
        return False
    return value.startswith(("https://", "http://", "file://", "local://"))



def _json_payload(body: bytes | str | None) -> Mapping[str, object] | HttpJsonResponse:
    if body in (None, b"", ""):
        return HttpJsonResponse(HTTPStatus.BAD_REQUEST, {"error": "invalid json", "message": "request body is required"})
    try:
        raw = body.decode("utf-8") if isinstance(body, bytes) else body
        payload = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError):
        return HttpJsonResponse(HTTPStatus.BAD_REQUEST, {"error": "invalid json"})
    if not isinstance(payload, Mapping):
        return HttpJsonResponse(HTTPStatus.BAD_REQUEST, {"error": "invalid request", "message": "JSON body must be an object"})
    return payload


def _create_request_from_payload(payload: Mapping[str, object]) -> ClipJobCreateRequest:
    allowed_fields = {
        "owner_id",
        "source_uri",
        "filename",
        "duration_ms",
        "content_type",
        "platform_ids",
        "platform_config_selection",
        "caption_template_ids",
        "upload_session_id",
    }
    unknown_fields = sorted(str(key) for key in payload if key not in allowed_fields)
    if unknown_fields:
        raise ValueError(f"unsupported job request field {unknown_fields[0]}")
    return ClipJobCreateRequest(
        owner_id=_required_text(payload, "owner_id"),
        source_uri=_required_text(payload, "source_uri"),
        filename=_required_text(payload, "filename"),
        duration_ms=_required_int(payload, "duration_ms"),
        content_type=_required_text(payload, "content_type"),
        platform_ids=_platform_ids(payload.get("platform_ids", ())),
        platform_config_selection=_optional_text(payload, "platform_config_selection"),
        caption_template_ids=_caption_template_ids(payload.get("caption_template_ids", ())),
        upload_session_id=_optional_text(payload, "upload_session_id"),
    )

def _caption_template_fields(payload: Mapping[str, object]) -> dict[str, str]:
    display_name = _bounded_text(payload, "display_name", MAX_CAPTION_TEMPLATE_NAME_CHARS)
    platform_label = _bounded_text(payload, "platform_label", MAX_CAPTION_TEMPLATE_LABEL_CHARS)
    caption_style_prompt = _bounded_text(payload, "caption_style_prompt", MAX_CAPTION_TEMPLATE_PROMPT_CHARS)
    display_label = _bounded_text(payload, "display_label", MAX_CAPTION_TEMPLATE_LABEL_CHARS)
    return {
        "display_name": display_name,
        "platform_label": platform_label,
        "caption_style_prompt": caption_style_prompt,
        "display_label": display_label,
    }


def _reject_caption_template_payload_fields(payload: Mapping[str, object], *, allow_identity: bool) -> None:
    allowed = {"owner_id", "display_name", "platform_label", "caption_style_prompt", "display_label"}
    if allow_identity:
        allowed.update({"template_id", "created_at", "updated_at"})
    unsupported_text_fields = {
        "description",
        "description_prompt",
        "comment",
        "first_comment",
        "first_comment_prompt",
        "hashtags",
        "hashtags_prompt",
    }
    for key in payload:
        if key in unsupported_text_fields:
            raise ValueError(f"{key} is not supported for caption templates")
        if key not in allowed:
            raise ValueError(f"unsupported caption template field {key}")
    if not allow_identity and "template_id" in payload:
        raise ValueError("template_id is generated by the backend")


def _bounded_text(payload: Mapping[str, object], key: str, max_chars: int) -> str:
    value = _required_text(payload, key)
    if len(value) > max_chars:
        raise ValueError(f"{key} is too long")
    return value


def _upload_request_from_payload(
    payload: Mapping[str, object],
    browser_origin: str | None = None,
) -> RawVideoUploadSessionRequest:
    allowed_fields = {"owner_id", "filename", "content_type", "byte_size", "duration_ms"}
    unknown_fields = sorted(str(key) for key in payload if key not in allowed_fields)
    if unknown_fields:
        raise ValueError(f"unsupported upload request field {unknown_fields[0]}")
    return RawVideoUploadSessionRequest(
        owner_id=_required_text(payload, "owner_id"),
        filename=_required_text(payload, "filename"),
        content_type=_required_text(payload, "content_type"),
        byte_size=_optional_int(payload, "byte_size"),
        duration_ms=_optional_int(payload, "duration_ms"),
        browser_origin=browser_origin,
    )



def _required_text(payload: Mapping[str, object], key: str) -> str:
    value = payload.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{key} is required")
    return value.strip()


def _optional_text(payload: Mapping[str, object], key: str) -> str | None:
    value = payload.get(key)
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{key} must be a non-empty string")
    return value.strip()


def _required_int(payload: Mapping[str, object], key: str) -> int:
    value = payload.get(key)
    if not isinstance(value, int) or isinstance(value, bool):
        raise ValueError(f"{key} is required")
    return value

def _optional_int(payload: Mapping[str, object], key: str) -> int | None:
    value = payload.get(key)
    if value is None:
        return None
    if not isinstance(value, int) or isinstance(value, bool):
        raise ValueError(f"{key} must be an integer when provided")
    return value



def _platform_ids(value: object) -> tuple[PlatformId, ...]:
    if value in (None, ()):
        return ()
    if not isinstance(value, list):
        raise ValueError("platform_ids must be a list")
    platform_ids: list[PlatformId] = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise ValueError("platform_ids must contain non-empty strings")
        platform_ids.append(PlatformId(item.strip()))
    return tuple(platform_ids)

def _caption_template_ids(value: object) -> tuple[CaptionTemplateId, ...]:
    if value in (None, ()):
        return ()
    if not isinstance(value, list):
        raise ValueError("caption_template_ids must be a list")
    template_ids: list[CaptionTemplateId] = []
    seen: set[str] = set()
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise ValueError("caption_template_ids must contain non-empty strings")
        template_id = _caption_template_id_from_path(item.strip())
        if template_id.value in seen:
            raise ValueError("caption_template_ids must not contain duplicates")
        seen.add(template_id.value)
        template_ids.append(template_id)
    return tuple(template_ids)

def _query_params(path: str) -> Mapping[str, tuple[str, ...]]:
    query = (path or "").split("?", 1)[1] if "?" in (path or "") else ""
    parsed = parse_qs(query, keep_blank_values=True)
    return {key: tuple(values) for key, values in parsed.items()}


def _required_owner_id_from_query(params: Mapping[str, tuple[str, ...]]) -> str | HttpJsonResponse:
    owner_id = _optional_owner_id_from_query(params)
    if owner_id is None:
        return HttpJsonResponse(HTTPStatus.BAD_REQUEST, {"error": "invalid request", "message": "owner_id is required"})
    return owner_id


def _authenticated_owner_scope_from_query(
    params: Mapping[str, tuple[str, ...]],
    authenticated_owner_id: str,
) -> str | HttpJsonResponse:
    requested_owner_id = _required_owner_id_from_query(params)
    if isinstance(requested_owner_id, HttpJsonResponse):
        return requested_owner_id
    owner_id = authenticated_owner_id.strip()
    if not owner_id:
        return HttpJsonResponse(
            HTTPStatus.SERVICE_UNAVAILABLE,
            {"error": "runtime configuration error", "message": "authenticated owner id is not configured"},
        )
    if requested_owner_id != owner_id:
        return HttpJsonResponse(HTTPStatus.NOT_FOUND, {"error": "not found"})
    return owner_id


def _authenticated_owner_scope_from_optional_query(
    params: Mapping[str, tuple[str, ...]],
    authenticated_owner_id: str,
) -> str | HttpJsonResponse:
    owner_id = authenticated_owner_id.strip()
    if not owner_id:
        return HttpJsonResponse(
            HTTPStatus.SERVICE_UNAVAILABLE,
            {"error": "runtime configuration error", "message": "authenticated owner id is not configured"},
        )
    requested_owner_id = _optional_owner_id_from_query(params)
    if "owner_id" in params and requested_owner_id is None:
        return HttpJsonResponse(HTTPStatus.BAD_REQUEST, {"error": "invalid request", "message": "owner_id is required"})
    if requested_owner_id is not None and requested_owner_id != owner_id:
        return HttpJsonResponse(HTTPStatus.NOT_FOUND, {"error": "not found"})
    return owner_id


def _optional_owner_id_from_query(params: Mapping[str, tuple[str, ...]]) -> str | None:
    values = params.get("owner_id", ())
    if not values:
        return None
    owner_id = values[0].strip()
    return owner_id or None

def _optional_owner_id_from_payload(payload: Mapping[str, object]) -> str | HttpJsonResponse | None:
    if "owner_id" not in payload:
        return None
    value = payload.get("owner_id")
    if not isinstance(value, str) or not value.strip():
        return HttpJsonResponse(HTTPStatus.BAD_REQUEST, {"error": "invalid request", "message": "owner_id is required"})
    return value.strip()


def _authenticated_owner_scope_from_payload(
    payload: Mapping[str, object],
    authenticated_owner_id: str,
) -> str | HttpJsonResponse:
    owner_id = authenticated_owner_id.strip()
    if not owner_id:
        return HttpJsonResponse(
            HTTPStatus.SERVICE_UNAVAILABLE,
            {"error": "runtime configuration error", "message": "authenticated owner id is not configured"},
        )
    requested_owner_id = _optional_owner_id_from_payload(payload)
    if isinstance(requested_owner_id, HttpJsonResponse):
        return requested_owner_id
    if requested_owner_id is not None and requested_owner_id != owner_id:
        return HttpJsonResponse(HTTPStatus.NOT_FOUND, {"error": "not found"})
    return owner_id



def _default_pipeline_factory(settings: RuntimeSettings) -> Callable[[], ClipPipeline]:
    global _LOCAL_PIPELINE
    if settings.grand_wizard_env == "local":
        if _LOCAL_PIPELINE is None:
            _LOCAL_PIPELINE = runtime_pipeline_factory(settings)()
        return lambda: _LOCAL_PIPELINE  # type: ignore[return-value]
    return runtime_pipeline_factory(settings)

def _default_upload_session_factory(settings: RuntimeSettings) -> Callable[[], RawVideoUploadSessionCreator]:
    return upload_session_creator_factory(settings)


def _match_job_route(path: str) -> tuple[str | None, str | None]:
    parts = tuple(part for part in path.split("/") if part)
    if len(parts) == 2 and parts[0] == "jobs":
        return parts[1], None
    if len(parts) == 3 and parts[0] == "jobs" and parts[2] == "delivery":
        return parts[1], "delivery"
    if len(parts) == 3 and parts[0] == "jobs" and parts[2] == "result":
        return parts[1], "result"
    if len(parts) == 3 and parts[0] == "jobs" and parts[2] == "advance":
        return parts[1], "advance"
    return None, None


def _match_caption_template_route(path: str) -> tuple[str | None, str | None]:
    parts = tuple(part for part in path.split("/") if part)
    if len(parts) == 2 and parts[0] == "caption-templates":
        return unquote(parts[1]), "caption-templates"
    return None, None


def _caption_template_id_from_path(value: str) -> CaptionTemplateId:
    template_id = unquote(value).strip()
    if not template_id:
        raise ValueError("caption_template_id is required")
    if len(template_id) > 120:
        raise ValueError("caption_template_id is too long")
    if any(char.isspace() or char in {"/", "\\", "\x00"} for char in template_id):
        raise ValueError("caption_template_id is malformed")
    return CaptionTemplateId(template_id)


def _safe_browser_origin(value: str) -> str | None:
    if not value or any(char in value for char in ("\r", "\n", "\t", " ")):
        return None
    try:
        origin = urlsplit(value)
        if origin.scheme not in {"http", "https"}:
            return None
        if not origin.netloc or not origin.hostname:
            return None
        if origin.username or origin.password:
            return None
        if origin.path or origin.query or origin.fragment:
            return None
        if "," in origin.netloc:
            return None
        origin.port
    except ValueError:
        return None
    return value


def _safe_message(exc: Exception) -> str:
    return str(exc) or "invalid request"


def _header_value(headers: Mapping[str, str] | None, name: str) -> str:
    if headers is None:
        return ""
    for header, value in headers.items():
        if header.lower() == name:
            return value.strip()
    return ""


def _normalize_path(path: str) -> str:
    clean = (path or "/").split("?", 1)[0]
    if not clean.startswith("/"):
        clean = f"/{clean}"
    if clean.startswith("/api/"):
        clean = clean[4:]
    if clean == "/api":
        return "/"
    return clean.rstrip("/") or "/"
