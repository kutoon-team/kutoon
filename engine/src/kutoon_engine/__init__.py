"""Comic Translate engine: local ML pipeline served over a token-protected localhost API."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("kutoon-engine")
except PackageNotFoundError:  # running from a source tree without installation
    __version__ = "0.0.0"

#: Bumped whenever the HTTP contract changes in a way the app must know about.
API_VERSION = 1


def main() -> None:
    from kutoon_engine.cli import main as cli_main

    cli_main()
