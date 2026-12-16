"""``python -m mdsuite_api serve --prayer ~/Prayer --calendar ~/Calendar ...``"""
import argparse
import json
import os
import sys
from pathlib import Path

from .server import APPS, Suite, serve


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="mdsuite_api", description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sv = sub.add_parser("serve", help="run the HTTP API")
    sv.add_argument("--config", help="JSON file: {\"bible\": \"path\", \"calendar\": \"path\", ...}")
    for app in APPS:
        sv.add_argument(f"--{app}", metavar="FOLDER", help=f"{app} vault folder (env MD{app.upper()}_VAULT)")
    sv.add_argument("--host", default="127.0.0.1")
    sv.add_argument("--port", type=int, default=8765)
    sv.add_argument("--token", default=os.environ.get("MDSUITE_TOKEN"),
                    help="require 'Authorization: Bearer <token>' (env MDSUITE_TOKEN)")
    sv.add_argument("--cors", help="value for Access-Control-Allow-Origin (off by default)")
    a = ap.parse_args(argv)

    paths = {}
    if a.config:
        paths.update(json.loads(Path(a.config).read_text(encoding="utf-8")))
    for app in APPS:
        v = getattr(a, app) or os.environ.get(f"MD{app.upper()}_VAULT")
        if v:
            paths[app] = v
    for app, p in paths.items():
        if not Path(p).is_dir():
            print(f"error: {app} folder does not exist: {p}", file=sys.stderr)
            return 2
    if not paths:
        print("error: configure at least one app folder (see --help)", file=sys.stderr)
        return 2
    if a.host not in ("127.0.0.1", "localhost", "::1") and not a.token:
        print("error: refusing to listen on a non-local address without --token", file=sys.stderr)
        return 2
    serve(Suite(paths), a.host, a.port, a.token, a.cors)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
