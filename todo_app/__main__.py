"""Entry point for running `python -m todo_app`."""

from __future__ import annotations

import sys

from todo_app.cli import main


def run() -> None:
    """Execute the CLI and exit with its status code."""
    raise SystemExit(main())


if __name__ == "__main__":  # pragma: no cover
    run()
