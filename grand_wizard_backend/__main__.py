from __future__ import annotations

import argparse
import json

from .serialization import to_primitive
from .server import run_local_smoke, serve
from .settings import RuntimeSettings


def main() -> None:
    parser = argparse.ArgumentParser(description="Grand Wizard backend service")
    parser.add_argument("--host", help="interface for the local backend service; defaults to GRAND_WIZARD_HOST")
    parser.add_argument("--port", type=int, help="port for the local backend service; defaults to GRAND_WIZARD_PORT")
    parser.add_argument("--smoke", action="store_true", help="run the deterministic local pipeline once and print the job")
    args = parser.parse_args()

    settings = RuntimeSettings.from_env().with_server_overrides(host=args.host, port=args.port)

    if args.smoke:
        job = run_local_smoke()
        print(json.dumps(to_primitive(job), indent=2, sort_keys=True))
        return

    serve(settings)


if __name__ == "__main__":
    main()
