from __future__ import annotations

from dataclasses import dataclass
import json
from http import HTTPStatus
from typing import Any, Callable, Mapping
from urllib.parse import parse_qs, unquote, urlsplit

from .domain import (
    DEFAULT_ACCOUNT_ID,
    MAX_ACCOUNT_PACKAGE_NAME_CHARS,
    MAX_ACCOUNT_PACKAGE_NICHE_CHARS,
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
    AccountPackageCreateResponse,
    AccountPackageListResponse,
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
from .presets import DEFAULT_PUBLISHING_PRESET_IDS, get_video_style, subtitle_styles, video_styles
from .settings import RuntimeSettings
from .serialization import to_primitive
from .youtube import YouTubeImportError, YouTubeSourceImporter, normalize_youtube_url, youtube_importer_factory

CORS_HEADERS = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Methods": "DELETE,GET,POST,PUT,OPTIONS",
    "Access-Control-Allow-Headers": "Content-Type,Authorization,X-Grand-Wizard-Owner-Token",
}

_LOCAL_PIPELINE: ClipPipeline | None = None
FirebaseTokenVerifier = Callable[[str], Mapping[str, Any]]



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
    firebase_token_verifier: FirebaseTokenVerifier | None = None,
    youtube_import_factory: Callable[[], YouTubeSourceImporter] | None = None,
) -> HttpJsonResponse:
    runtime_settings = settings or RuntimeSettings.from_env()
    normalized_method = method.upper()
    normalized_path = _normalize_path(path)
    query_params = _query_params(path)

    if normalized_method == "OPTIONS":
        return HttpJsonResponse(HTTPStatus.NO_CONTENT, {})
    if normalized_method == "GET" and normalized_path == "/health":
        return HttpJsonResponse(HTTPStatus.OK, runtime_settings.health_payload())
    if not is_owner_request(headers, runtime_settings, firebase_token_verifier):
        return HttpJsonResponse(HTTPStatus.UNAUTHORIZED, {"error": "admin login required"})

    if normalized_method == "GET" and normalized_path == "/session":
        return HttpJsonResponse(HTTPStatus.OK, {"owner_id": runtime_settings.owner_id, "account_id": DEFAULT_ACCOUNT_ID})

    if normalized_method == "POST" and normalized_path == "/uploads":
        make_upload_session = upload_session_factory or _default_upload_session_factory(runtime_settings)
        return _create_upload_session(make_upload_session, headers, body)

    make_pipeline = pipeline_factory or _default_pipeline_factory(runtime_settings)
    if normalized_method == "POST" and normalized_path == "/imports/youtube":
        make_importer = youtube_import_factory or youtube_importer_factory(runtime_settings)
        return _import_youtube_source(make_pipeline, make_importer, runtime_settings.owner_id, body)
    if normalized_method == "POST" and normalized_path == "/jobs":
        return _create_job(make_pipeline, runtime_settings.owner_id, body)
    if normalized_method == "GET" and normalized_path == "/jobs":
        return _list_delivered_jobs(make_pipeline, runtime_settings.owner_id, query_params)
    if normalized_method == "POST" and normalized_path == "/jobs/sample":
        return _run_sample_job(make_pipeline)
    if normalized_path == "/accounts" and normalized_method == "GET":
        return _list_account_packages(make_pipeline, runtime_settings.owner_id, query_params)
    if normalized_path == "/accounts" and normalized_method == "POST":
        return _create_account_package(make_pipeline, runtime_settings.owner_id, body)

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

    preset_id = _match_publishing_preset_route(normalized_path)
    if normalized_path == "/publishing-presets" and normalized_method == "GET":
        return _list_publishing_presets(make_pipeline, runtime_settings.owner_id, query_params)
    if normalized_path == "/publishing-presets" and normalized_method == "POST":
        return _create_publishing_preset(make_pipeline, runtime_settings.owner_id, body)
    if preset_id is not None and normalized_method == "GET":
        return _get_publishing_preset(make_pipeline, preset_id, runtime_settings.owner_id, query_params)
    if preset_id is not None and normalized_method == "PUT":
        return _update_publishing_preset(make_pipeline, preset_id, runtime_settings.owner_id, body)
    if preset_id is not None and normalized_method == "DELETE":
        return _delete_publishing_preset(make_pipeline, preset_id, runtime_settings.owner_id, query_params)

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


def is_owner_request(
    headers: Mapping[str, str] | None,
    settings: RuntimeSettings,
    firebase_token_verifier: FirebaseTokenVerifier | None = None,
) -> bool:
    if not settings.owner_auth_configured:
        return settings.grand_wizard_env == "local"

    authorization = _header_value(headers, "authorization")
    scheme, _, token = authorization.partition(" ")
    bearer_token = token.strip() if scheme.lower() == "bearer" else ""

    if settings.firebase_admin_auth_configured and _is_admin_firebase_token(bearer_token, settings, firebase_token_verifier):
        return True

    return bool(settings.owner_token and bearer_token and bearer_token == settings.owner_token) or (
        bool(settings.owner_token) and _header_value(headers, "x-grand-wizard-owner-token") == settings.owner_token
    )

def _is_admin_firebase_token(
    bearer_token: str,
    settings: RuntimeSettings,
    firebase_token_verifier: FirebaseTokenVerifier | None,
) -> bool:
    if not bearer_token:
        return False
    verifier = firebase_token_verifier or _verify_firebase_id_token
    try:
        claims = verifier(bearer_token)
    except Exception:
        return False
    uid = str(claims.get("uid") or claims.get("user_id") or "").strip()
    email = str(claims.get("email") or "").strip().lower()
    allowed_uid = settings.admin_firebase_uid.strip()
    allowed_email = settings.admin_email.strip().lower()
    if allowed_uid and uid == allowed_uid:
        return True
    return bool(allowed_email and email == allowed_email)


def _verify_firebase_id_token(token: str) -> Mapping[str, Any]:
    from firebase_admin import auth

    return auth.verify_id_token(token)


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


def _import_youtube_source(
    pipeline_factory: Callable[[], ClipPipeline],
    importer_factory: Callable[[], YouTubeSourceImporter],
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
        unknown_fields = sorted(str(key) for key in payload if key not in {"owner_id", "account_id", "source_url"})
        if unknown_fields:
            raise ValueError(f"unsupported YouTube import field {unknown_fields[0]}")
        _required_text(payload, "owner_id")
        account_id = _required_text(payload, "account_id")
        source_url = normalize_youtube_url(_required_text(payload, "source_url"))
        try:
            pipeline_factory().get_account_package(owner_id, account_id)
        except KeyError:
            return HttpJsonResponse(HTTPStatus.NOT_FOUND, {"error": "not found"})
        source = importer_factory().import_video(owner_id=owner_id, account_id=account_id, source_url=source_url)
    except RuntimeConfigurationError as exc:
        return HttpJsonResponse(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "runtime configuration error", "message": str(exc)})
    except YouTubeImportError as exc:
        return HttpJsonResponse(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "YouTube import failed", "message": str(exc)})
    except (TypeError, ValueError) as exc:
        return HttpJsonResponse(HTTPStatus.BAD_REQUEST, {"error": "invalid request", "message": _safe_message(exc)})
    except Exception:
        return HttpJsonResponse(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "YouTube import failed"})
    return HttpJsonResponse(HTTPStatus.CREATED, to_primitive(source))



def _list_account_packages(
    pipeline_factory: Callable[[], ClipPipeline],
    authenticated_owner_id: str,
    query_params: Mapping[str, tuple[str, ...]],
) -> HttpJsonResponse:
    owner_id = _authenticated_owner_scope_from_query(query_params, authenticated_owner_id)
    if isinstance(owner_id, HttpJsonResponse):
        return owner_id
    try:
        accounts = pipeline_factory().list_account_packages(owner_id)
    except RuntimeConfigurationError as exc:
        return HttpJsonResponse(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "runtime configuration error", "message": str(exc)})
    return HttpJsonResponse(HTTPStatus.OK, to_primitive(AccountPackageListResponse(accounts)))


def _create_account_package(
    pipeline_factory: Callable[[], ClipPipeline],
    authenticated_owner_id: str,
    body: bytes | str | None,
) -> HttpJsonResponse:
    request_payload = _json_payload(body)
    if isinstance(request_payload, HttpJsonResponse):
        return request_payload
    owner_id = _authenticated_owner_scope_from_payload(request_payload, authenticated_owner_id)
    if isinstance(owner_id, HttpJsonResponse):
        return owner_id
    try:
        fields = _account_package_fields(request_payload)
        account = pipeline_factory().create_account_package(owner_id=owner_id, **fields)
    except RuntimeConfigurationError as exc:
        return HttpJsonResponse(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "runtime configuration error", "message": str(exc)})
    except (KeyError, TypeError, ValueError) as exc:
        return HttpJsonResponse(HTTPStatus.BAD_REQUEST, {"error": "invalid request", "message": _safe_message(exc)})
    except Exception:
        return HttpJsonResponse(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "account package creation failed"})
    return HttpJsonResponse(HTTPStatus.CREATED, to_primitive(AccountPackageCreateResponse(account)))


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


def _list_publishing_presets(
    pipeline_factory: Callable[[], ClipPipeline],
    authenticated_owner_id: str,
    query_params: Mapping[str, tuple[str, ...]],
) -> HttpJsonResponse:
    owner_id = _authenticated_owner_scope_from_query(query_params, authenticated_owner_id)
    if isinstance(owner_id, HttpJsonResponse):
        return owner_id
    try:
        presets = pipeline_factory().list_publishing_presets(owner_id)
    except RuntimeConfigurationError as exc:
        return HttpJsonResponse(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "runtime configuration error", "message": str(exc)})
    except Exception:
        return HttpJsonResponse(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "publishing preset lookup failed"})
    return HttpJsonResponse(
        HTTPStatus.OK,
        {
            "presets": to_primitive(presets),
            "video_styles": to_primitive(video_styles()),
            "subtitle_styles": to_primitive(subtitle_styles()),
            "default_preset_ids": to_primitive(DEFAULT_PUBLISHING_PRESET_IDS),
        },
    )


def _get_publishing_preset(
    pipeline_factory: Callable[[], ClipPipeline],
    preset_id: str,
    authenticated_owner_id: str,
    query_params: Mapping[str, tuple[str, ...]],
) -> HttpJsonResponse:
    owner_id = _authenticated_owner_scope_from_optional_query(query_params, authenticated_owner_id)
    if isinstance(owner_id, HttpJsonResponse):
        return owner_id
    try:
        preset = pipeline_factory().get_publishing_preset(owner_id, _publishing_preset_id(preset_id))
    except RuntimeConfigurationError as exc:
        return HttpJsonResponse(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "runtime configuration error", "message": str(exc)})
    except KeyError:
        return HttpJsonResponse(HTTPStatus.NOT_FOUND, {"error": "not found"})
    except (TypeError, ValueError) as exc:
        return HttpJsonResponse(HTTPStatus.BAD_REQUEST, {"error": "invalid request", "message": _safe_message(exc)})
    except Exception:
        return HttpJsonResponse(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "publishing preset lookup failed"})
    return HttpJsonResponse(HTTPStatus.OK, {"preset": to_primitive(preset)})


def _create_publishing_preset(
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
        preset = pipeline_factory().create_publishing_preset(owner_id=owner_id, **_publishing_preset_fields(payload))
    except RuntimeConfigurationError as exc:
        return HttpJsonResponse(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "runtime configuration error", "message": str(exc)})
    except (KeyError, TypeError, ValueError) as exc:
        return HttpJsonResponse(HTTPStatus.BAD_REQUEST, {"error": "invalid request", "message": _safe_message(exc)})
    except Exception:
        return HttpJsonResponse(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "publishing preset creation failed"})
    return HttpJsonResponse(HTTPStatus.CREATED, {"preset": to_primitive(preset)})


def _update_publishing_preset(
    pipeline_factory: Callable[[], ClipPipeline],
    preset_id: str,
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
        preset = pipeline_factory().update_publishing_preset(
            owner_id=owner_id,
            preset_id=_publishing_preset_id(preset_id),
            **_publishing_preset_fields(payload),
        )
    except RuntimeConfigurationError as exc:
        return HttpJsonResponse(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "runtime configuration error", "message": str(exc)})
    except KeyError:
        return HttpJsonResponse(HTTPStatus.NOT_FOUND, {"error": "not found"})
    except (TypeError, ValueError) as exc:
        return HttpJsonResponse(HTTPStatus.BAD_REQUEST, {"error": "invalid request", "message": _safe_message(exc)})
    except Exception:
        return HttpJsonResponse(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "publishing preset update failed"})
    return HttpJsonResponse(HTTPStatus.OK, {"preset": to_primitive(preset)})


def _delete_publishing_preset(
    pipeline_factory: Callable[[], ClipPipeline],
    preset_id: str,
    authenticated_owner_id: str,
    query_params: Mapping[str, tuple[str, ...]],
) -> HttpJsonResponse:
    owner_id = _authenticated_owner_scope_from_optional_query(query_params, authenticated_owner_id)
    if isinstance(owner_id, HttpJsonResponse):
        return owner_id
    try:
        pipeline_factory().delete_publishing_preset(owner_id, _publishing_preset_id(preset_id))
    except RuntimeConfigurationError as exc:
        return HttpJsonResponse(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "runtime configuration error", "message": str(exc)})
    except KeyError:
        return HttpJsonResponse(HTTPStatus.NOT_FOUND, {"error": "not found"})
    except (TypeError, ValueError) as exc:
        return HttpJsonResponse(HTTPStatus.BAD_REQUEST, {"error": "invalid request", "message": _safe_message(exc)})
    except Exception:
        return HttpJsonResponse(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "publishing preset deletion failed"})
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
        requested_account_id = _optional_account_id_from_query(query_params)
        if isinstance(requested_account_id, HttpJsonResponse):
            return requested_account_id
        asserted_account_id = _optional_account_id_from_payload(request_payload)
        if isinstance(asserted_account_id, HttpJsonResponse):
            return asserted_account_id
        if requested_account_id is not None and asserted_account_id is not None and requested_account_id != asserted_account_id:
            return HttpJsonResponse(HTTPStatus.NOT_FOUND, {"error": "not found"})
        scoped_account_id = asserted_account_id or requested_account_id
        if scoped_account_id is None:
            return HttpJsonResponse(HTTPStatus.BAD_REQUEST, {"error": "invalid request", "message": "account_id is required"})
        if job.account_id != scoped_account_id:
            return HttpJsonResponse(HTTPStatus.NOT_FOUND, {"error": "not found"})
        unknown_fields = sorted(str(key) for key in request_payload if key not in {"owner_id", "account_id", "platform_ids", "platform_config_selection", "caption_template_ids", "auto_advance"})
        if unknown_fields:
            return HttpJsonResponse(HTTPStatus.BAD_REQUEST, {"error": "invalid request", "message": f"unsupported advance request field {unknown_fields[0]}"})
        if job.selected_publishing_presets and any(
            key in request_payload for key in ("platform_ids", "platform_config_selection", "caption_template_ids")
        ):
            raise ValueError("publishing presets and caption selections are fixed at job creation")
        if request_payload.get("platform_config_selection") not in (None, "default"):
            return HttpJsonResponse(HTTPStatus.BAD_REQUEST, {"error": "invalid request", "message": "platform_config_selection must be default when provided"})
        platform_ids = _platform_ids(request_payload.get("platform_ids", ()))
        caption_template_ids = _caption_template_ids(request_payload.get("caption_template_ids", ()))
        platform_config_selection = _optional_text(request_payload, "platform_config_selection")
        if _optional_bool(request_payload, "auto_advance"):
            job = pipeline.advance_until_terminal(
                ClipJobId(job_id),
                platform_ids=platform_ids,
                caption_template_ids=caption_template_ids,
                platform_config_selection=platform_config_selection,
            )
        else:
            job = pipeline.advance(
                ClipJobId(job_id),
                platform_ids=platform_ids,
                caption_template_ids=caption_template_ids,
                platform_config_selection=platform_config_selection,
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
    account_id = _optional_account_id_from_query(query_params)
    if isinstance(account_id, HttpJsonResponse):
        return account_id
    if account_id is None:
        return HttpJsonResponse(HTTPStatus.BAD_REQUEST, {"error": "invalid request", "message": "account_id is required"})
    try:
        jobs = pipeline_factory().job_store.list_delivered(owner_id, account_id)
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
    account_id = _optional_account_id_from_query(query_params)
    if isinstance(account_id, HttpJsonResponse):
        return account_id
    if account_id is None:
        return HttpJsonResponse(HTTPStatus.BAD_REQUEST, {"error": "invalid request", "message": "account_id is required"})
    if job.account_id != account_id:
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
    account_id = _optional_account_id_from_query(query_params)
    if isinstance(account_id, HttpJsonResponse):
        return account_id
    if account_id is None:
        return HttpJsonResponse(HTTPStatus.BAD_REQUEST, {"error": "invalid request", "message": "account_id is required"})
    if job.account_id != account_id:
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
    account_id = _optional_account_id_from_query(query_params)
    if isinstance(account_id, HttpJsonResponse):
        return account_id
    if account_id is None:
        return HttpJsonResponse(HTTPStatus.BAD_REQUEST, {"error": "invalid request", "message": "account_id is required"})
    if job.account_id != account_id:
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
        account_id=job.account_id,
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
        "publishing_preset_ids",
        "upload_session_id",
        "account_id",
    }
    unknown_fields = sorted(str(key) for key in payload if key not in allowed_fields)
    if unknown_fields:
        raise ValueError(f"unsupported job request field {unknown_fields[0]}")
    publishing_preset_ids = _publishing_preset_ids(payload.get("publishing_preset_ids", ()))
    if publishing_preset_ids and any(
        key in payload for key in ("platform_ids", "platform_config_selection", "caption_template_ids")
    ):
        raise ValueError("publishing_preset_ids cannot be combined with legacy platform or caption selections")
    return ClipJobCreateRequest(
        owner_id=_required_text(payload, "owner_id"),
        source_uri=_required_text(payload, "source_uri"),
        filename=_required_text(payload, "filename"),
        duration_ms=_required_int(payload, "duration_ms"),
        content_type=_required_text(payload, "content_type"),
        platform_ids=_platform_ids(payload.get("platform_ids", ())),
        platform_config_selection=_optional_text(payload, "platform_config_selection"),
        caption_template_ids=_caption_template_ids(payload.get("caption_template_ids", ())),
        publishing_preset_ids=publishing_preset_ids,
        upload_session_id=_optional_text(payload, "upload_session_id"),
        account_id=_required_text(payload, "account_id"),
    )


def _account_package_fields(payload: Mapping[str, object]) -> dict[str, str]:
    allowed = {"owner_id", "display_name", "niche"}
    unknown_fields = sorted(str(key) for key in payload if key not in allowed)
    if unknown_fields:
        raise ValueError(f"unsupported account package field {unknown_fields[0]}")
    niche = _optional_text(payload, "niche") or ""
    if len(niche) > MAX_ACCOUNT_PACKAGE_NICHE_CHARS:
        raise ValueError("niche is too long")
    return {
        "display_name": _bounded_text(payload, "display_name", MAX_ACCOUNT_PACKAGE_NAME_CHARS),
        "niche": niche,
    }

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


def _publishing_preset_fields(payload: Mapping[str, object]) -> dict[str, object]:
    allowed = {
        "owner_id", "display_name", "platform_id", "video_style_id", "subtitle_style",
        "caption_style_prompt", "max_caption_chars", "caption_template_id",
    }
    unknown_fields = sorted(str(key) for key in payload if key not in allowed)
    if unknown_fields:
        raise ValueError(f"unsupported publishing preset field {unknown_fields[0]}")
    platform_id = _required_text(payload, "platform_id")
    if platform_id not in {"instagram_reels", "tiktok", "x"}:
        raise ValueError("unsupported publishing preset platform_id")
    style_id = _required_text(payload, "video_style_id")
    get_video_style(style_id)
    subtitle_style = _required_text(payload, "subtitle_style")
    if subtitle_style not in {style["style_id"] for style in subtitle_styles()}:
        raise ValueError("unknown subtitle_style")
    max_caption_chars = _required_int(payload, "max_caption_chars") if "max_caption_chars" in payload else 400
    if not 1 <= max_caption_chars <= 2200:
        raise ValueError("max_caption_chars must be between 1 and 2200")
    template_id = _optional_text(payload, "caption_template_id")
    if template_id is None:
        prompt = _bounded_text(payload, "caption_style_prompt", MAX_CAPTION_TEMPLATE_PROMPT_CHARS)
    else:
        prompt_value = payload.get("caption_style_prompt", "")
        if not isinstance(prompt_value, str):
            raise ValueError("caption_style_prompt must be a string")
        prompt = prompt_value.strip()
        if len(prompt) > MAX_CAPTION_TEMPLATE_PROMPT_CHARS:
            raise ValueError("caption_style_prompt is too long")
    return {
        "display_name": _bounded_text(payload, "display_name", MAX_CAPTION_TEMPLATE_NAME_CHARS),
        "platform_id": platform_id,
        "video_style_id": style_id,
        "subtitle_style": subtitle_style,
        "caption_style_prompt": prompt,
        "max_caption_chars": max_caption_chars,
        "caption_template_id": _caption_template_id_from_path(template_id) if template_id is not None else None,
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
    allowed_fields = {"owner_id", "account_id", "filename", "content_type", "byte_size", "duration_ms"}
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
        account_id=_required_text(payload, "account_id"),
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

def _optional_bool(payload: Mapping[str, object], key: str) -> bool:
    value = payload.get(key)
    if value is None:
        return False
    if not isinstance(value, bool):
        raise ValueError(f"{key} must be a boolean when provided")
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


def _publishing_preset_ids(value: object) -> tuple[str, ...]:
    if value == ():
        return ()
    if not isinstance(value, list):
        raise ValueError("publishing_preset_ids must be a list")
    preset_ids: list[str] = []
    seen: set[str] = set()
    for item in value:
        preset_id = _publishing_preset_id(item)
        if preset_id in seen:
            raise ValueError("publishing_preset_ids must not contain duplicates")
        seen.add(preset_id)
        preset_ids.append(preset_id)
    return tuple(preset_ids)


def _publishing_preset_id(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("publishing_preset_id must be a non-empty string")
    preset_id = value.strip()
    if len(preset_id) > 120:
        raise ValueError("publishing_preset_id is too long")
    if any(not (char.isascii() and (char.isalnum() or char in {"-", "_"})) for char in preset_id):
        raise ValueError("publishing_preset_id is malformed")
    return preset_id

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




def _optional_account_id_from_query(params: Mapping[str, tuple[str, ...]]) -> str | HttpJsonResponse | None:
    values = params.get("account_id", ())
    if not values:
        return None
    account_id = values[0].strip()
    if not account_id:
        return HttpJsonResponse(HTTPStatus.BAD_REQUEST, {"error": "invalid request", "message": "account_id is required"})
    return account_id


def _optional_account_id_from_payload(payload: Mapping[str, object]) -> str | HttpJsonResponse | None:
    if "account_id" not in payload:
        return None
    value = payload.get("account_id")
    if not isinstance(value, str) or not value.strip():
        return HttpJsonResponse(HTTPStatus.BAD_REQUEST, {"error": "invalid request", "message": "account_id is required"})
    return value.strip()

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


def _match_publishing_preset_route(path: str) -> str | None:
    parts = tuple(part for part in path.split("/") if part)
    if len(parts) == 2 and parts[0] == "publishing-presets":
        return unquote(parts[1])
    return None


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
