from __future__ import annotations
from threading import Lock

from firebase_admin import firestore, initialize_app, storage
from firebase_functions import https_fn, options

from grand_wizard_backend.http_api import route
from grand_wizard_backend.pipeline import runtime_pipeline_factory, upload_session_creator_factory
from grand_wizard_backend.settings import RuntimeSettings
from grand_wizard_backend.youtube import youtube_importer_factory
initialize_app()
RUNTIME_SETTINGS = None
PIPELINE_FACTORY = None
UPLOAD_SESSION_FACTORY = None
_RUNTIME_CONTEXT_LOCK = Lock()



@https_fn.on_request(
    region="us-central1",
    timeout_sec=1800,
    memory=options.MemoryOption.GB_8,
    cpu=4,
    max_instances=6,
    concurrency=1,
    vpc_connector="gw-youtube",
    vpc_connector_egress_settings=options.VpcEgressSetting.PRIVATE_RANGES_ONLY,
    invoker="public",
)
def api(req: https_fn.Request) -> https_fn.Response:
    settings, pipeline_factory, upload_session_factory = _runtime_context()
    response = route(
        req.method,
        _request_path(req),
        pipeline_factory=pipeline_factory,
        headers=req.headers,
        settings=settings,
        body=_request_body(req),
        upload_session_factory=upload_session_factory,
        youtube_import_factory=youtube_importer_factory(
            settings,
            storage_bucket_factory=lambda bucket_name: storage.bucket(bucket_name),
        ),
    )
    return https_fn.Response(
        response.body,
        status=response.status.value,
        headers=response.headers,
    )

def _runtime_context():
    global RUNTIME_SETTINGS, PIPELINE_FACTORY, UPLOAD_SESSION_FACTORY
    with _RUNTIME_CONTEXT_LOCK:
        if RUNTIME_SETTINGS is None:
            RUNTIME_SETTINGS = RuntimeSettings.from_env()
        if PIPELINE_FACTORY is None:
            PIPELINE_FACTORY = runtime_pipeline_factory(
                RUNTIME_SETTINGS,
                firestore_client_factory=firestore.client,
                storage_bucket_factory=lambda bucket_name: storage.bucket(bucket_name),
            )
        if UPLOAD_SESSION_FACTORY is None:
            UPLOAD_SESSION_FACTORY = upload_session_creator_factory(
                RUNTIME_SETTINGS,
                storage_bucket_factory=lambda bucket_name: storage.bucket(bucket_name),
            )
        return RUNTIME_SETTINGS, PIPELINE_FACTORY, UPLOAD_SESSION_FACTORY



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
