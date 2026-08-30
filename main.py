from __future__ import annotations

from firebase_admin import firestore, initialize_app, storage
from firebase_functions import https_fn, options

from grand_wizard_backend.http_api import route
from grand_wizard_backend.pipeline import runtime_pipeline_factory, upload_session_creator_factory
from grand_wizard_backend.settings import RuntimeSettings
initialize_app()


@https_fn.on_request(
    region="us-central1",
    timeout_sec=1800,
    memory=options.MemoryOption.GB_2,
    max_instances=1,
    concurrency=4,
    invoker="public",
)
def api(req: https_fn.Request) -> https_fn.Response:
    settings = RuntimeSettings.from_env()
    response = route(
        req.method,
        _request_path(req),
        pipeline_factory=runtime_pipeline_factory(
            settings,
            firestore_client_factory=firestore.client,
            storage_bucket_factory=lambda bucket_name: storage.bucket(bucket_name),
        ),
        headers=req.headers,
        settings=settings,
        body=_request_body(req),
        upload_session_factory=upload_session_creator_factory(
            settings,
            storage_bucket_factory=lambda bucket_name: storage.bucket(bucket_name),
        ),
    )
    return https_fn.Response(
        response.body,
        status=response.status.value,
        headers=response.headers,
    )


def _request_path(req: https_fn.Request) -> str:
    path = getattr(req, "path", "/") or "/"
    if "?" in path:
        return path
    query_string = getattr(req, "query_string", b"")
    if not query_string:
        return path
    if isinstance(query_string, bytes):
        query_string = query_string.decode("utf-8")
    return f"{path}?{query_string}"

def _request_body(req: https_fn.Request) -> bytes:
    get_data = getattr(req, "get_data", None)
    if callable(get_data):
        return get_data()
    data = getattr(req, "data", b"")
    return data if isinstance(data, bytes) else str(data).encode("utf-8")
