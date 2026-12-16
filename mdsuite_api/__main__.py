"""``mdsuite [serve] [--prayer ~/Prayer ...]`` · ``mdsuite config`` — run the MdSuite HTTP API."""
import argparse
import json
import os
import sys
from pathlib import Path

from . import config
from .server import APPS, Suite, serve


def _build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="mdsuite", description=__doc__)
    sub = ap.add_subparsers(dest="cmd")  # no subcommand == serve
    sv = sub.add_parser("serve", help="run the HTTP API (default)")
    sv.add_argument("--config", help="JSON file: {\"bible\": \"path\", \"calendar\": \"path\", ...}")
    for app in APPS:
        sv.add_argument(f"--{app}", metavar="FOLDER", help=f"{app} vault folder (env MD{app.upper()}_VAULT)")
    sv.add_argument("--host", default="127.0.0.1")
    sv.add_argument("--port", type=int, default=8765)
    sv.add_argument("--token", default=os.environ.get("MDSUITE_TOKEN"),
                    help="require 'Authorization: Bearer <token>' (env MDSUITE_TOKEN)")
    sv.add_argument("--cors", help="value for Access-Control-Allow-Origin (off by default)")
    cf = sub.add_parser("config", help="(re)configure the app folders interactively")
    cf.add_argument("--show", action="store_true", help="print the saved settings and exit")
    return ap


def _interactive() -> bool:
    return sys.stdin is not None and sys.stdin.isatty()


def _configure(show: bool) -> int:
    saved = config.load()
    if show:
        print(f"{config.config_path()}")
        print(json.dumps(saved or {}, indent=2, ensure_ascii=False))
        return 0
    if not _interactive():
        print("error: 'mdsuite config' needs an interactive terminal", file=sys.stderr)
        return 2
    paths = config.prompt_paths(saved)
    print(f"Salvo em {config.save(paths)}")
    return 0


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    ap = _build_parser()
    # `mdsuite --port 9000` and bare `mdsuite` mean `serve`; -h/--help still shows the full usage.
    if not argv or (argv[0].startswith("-") and argv[0] not in ("-h", "--help")):
        argv.insert(0, "serve")
    a = ap.parse_args(argv)
    if a.cmd == "config":
        return _configure(a.show)

    saved = config.load()
    paths = dict(saved or {})
    if a.config:
        paths.update(json.loads(Path(a.config).read_text(encoding="utf-8")))
    explicit = False
    for app in APPS:
        v = getattr(a, app) or os.environ.get(f"MD{app.upper()}_VAULT")
        if v:
            paths[app] = v
            explicit = True

    # First run: nothing saved and nothing given on the command line -> ask once and remember.
    if saved is None and not explicit and not a.config:
        if not _interactive():
            print("error: no app folders configured; run 'mdsuite config' in a terminal first "
                  "(or pass --bible/--calendar/... )", file=sys.stderr)
            return 2
        print("Primeira execução: vamos configurar as pastas dos apps.")
        paths = config.prompt_paths()
        if paths:
            print(f"Configuração salva em {config.save(paths)}\n")

    for app, p in paths.items():
        if not Path(p).is_dir():
            print(f"error: {app} folder does not exist: {p} (fix it with 'mdsuite config')", file=sys.stderr)
            return 2
    if not paths:
        print("error: configure at least one app folder (run 'mdsuite config' or see --help)", file=sys.stderr)
        return 2
    if a.host not in ("127.0.0.1", "localhost", "::1") and not a.token:
        print("error: refusing to listen on a non-local address without --token", file=sys.stderr)
        return 2
    serve(Suite(paths), a.host, a.port, a.token, a.cors)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
