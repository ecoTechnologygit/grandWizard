from __future__ import annotations

import argparse
import json

from .serialization import to_primitive
from .server import run_local_smoke, serve


def main() -> None:
    parser = argparse.ArgumentParser(description="Grand Wizard backend service")
    parser.add_argument("--host", default="127.0.0.1", help="interface for the local backend service")
    parser.add_argument("--port", default=8080, type=int, help="port for the local backend service")
    parser.add_argument("--smoke", action="store_true", help="run the deterministic local pipeline once and print the job")
    args = parser.parse_args()

    if args.smoke:
        job = run_local_smoke()
        print(json.dumps(to_primitive(job), indent=2, sort_keys=True))
        return

    serve(args.host, args.port)


if __name__ == "__main__":
    main()
