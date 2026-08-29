from __future__ import annotations

from firebase_admin import initialize_app
from firebase_functions import https_fn, options

from grand_wizard_backend.http_api import route

initialize_app()


@https_fn.on_request(
    region="us-central1",
    timeout_sec=300,
    memory=options.MemoryOption.MB_512,
    invoker="public",
)
def api(req: https_fn.Request) -> https_fn.Response:
    response = route(req.method, req.path, headers=req.headers)
    return https_fn.Response(
        response.body,
        status=response.status.value,
        headers=response.headers,
    )
