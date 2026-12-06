"""Engine entry point.

Launch contract with the app (see docs/design.md §5.2):
- The token comes from the `COMIC_ENGINE_TOKEN` environment variable, so it never
  shows up in `ps` output. `--token` exists only for manual debugging.
- With `--port 0` (default) the OS picks a free port; this avoids the race of the
  app choosing a port that something else grabs before we bind it.
- Once the socket is bound, exactly one handshake line is written to stdout:
      COMIC_ENGINE_HANDSHAKE {"event":"listening","port":53817,"pid":4242,"apiVersion":1}
  All logging goes to stderr, so stdout stays machine-readable.
- `--parent-pid` makes the engine exit when that process disappears.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import socket
import sys

import uvicorn

from kutoon_engine import API_VERSION, __version__
from kutoon_engine.api.app import create_app
from kutoon_engine.runtime.watchdog import ParentWatchdog

HANDSHAKE_PREFIX = "COMIC_ENGINE_HANDSHAKE "
TOKEN_ENV = "COMIC_ENGINE_TOKEN"
HOST = "127.0.0.1"

log = logging.getLogger("kutoon_engine")


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="kutoon-engine", description=__doc__.splitlines()[0])
    parser.add_argument("--port", type=int, default=0, help="TCP port on 127.0.0.1 (0 = pick a free one)")
    parser.add_argument("--token", help=f"bearer token (prefer the {TOKEN_ENV} env var)")
    parser.add_argument("--parent-pid", type=int, help="exit when this process exits")
    parser.add_argument("--log-level", default="info", choices=["debug", "info", "warning", "error"])
    parser.add_argument("--version", action="version", version=__version__)
    return parser.parse_args(argv)


def _configure_logging(level: str) -> None:
    logging.basicConfig(
        stream=sys.stderr,
        level=level.upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )


def _bind(port: int) -> socket.socket:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind((HOST, port))
    sock.listen(128)
    sock.set_inheritable(True)
    return sock


def main(argv: list[str] | None = None) -> None:
    args = _parse_args(argv)
    _configure_logging(args.log_level)

    token = os.environ.pop(TOKEN_ENV, None) or args.token
    if not token:
        log.error("no token: set %s", TOKEN_ENV)
        sys.exit(2)

    sock = _bind(args.port)
    port = sock.getsockname()[1]

    config = uvicorn.Config(
        create_app(token),
        log_config=None,  # keep our stderr logging; no access log (paths may carry page names)
        access_log=False,
        log_level=args.log_level,
        timeout_graceful_shutdown=2,
    )
    server = uvicorn.Server(config)

    watchdog: ParentWatchdog | None = None
    if args.parent_pid:
        watchdog = ParentWatchdog(args.parent_pid, on_parent_exit=lambda: setattr(server, "should_exit", True))
        if watchdog.parent_gone():
            log.error("parent process %d is not running", args.parent_pid)
            sys.exit(3)
        watchdog.start()

    handshake = {"event": "listening", "port": port, "pid": os.getpid(), "apiVersion": API_VERSION}
    sys.stdout.write(HANDSHAKE_PREFIX + json.dumps(handshake, separators=(",", ":")) + "\n")
    sys.stdout.flush()
    log.info("engine %s listening on %s:%d", __version__, HOST, port)

    try:
        server.run(sockets=[sock])
    finally:
        if watchdog:
            watchdog.stop()
        log.info("engine stopped")
