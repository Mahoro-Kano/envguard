"""Minimal ANSI colour helper that respects TTY, NO_COLOR and --no-color."""

from __future__ import annotations

import os
import sys
from typing import IO, Optional

_CODES = {
    "reset": "\033[0m",
    "bold": "\033[1m",
    "dim": "\033[2m",
    "red": "\033[31m",
    "green": "\033[32m",
    "yellow": "\033[33m",
    "blue": "\033[34m",
    "magenta": "\033[35m",
    "cyan": "\033[36m",
}


def supports_color(stream: Optional[IO[str]] = None, force_disable: bool = False) -> bool:
    if force_disable:
        return False
    if os.environ.get("NO_COLOR"):
        return False
    if os.environ.get("TERM") == "dumb":
        return False
    force = os.environ.get("FORCE_COLOR")
    if force is not None and force != "0":
        return True
    stream = stream or sys.stdout
    try:
        return bool(stream.isatty())
    except (AttributeError, ValueError):
        return False


class Palette:
    def __init__(self, enabled: bool) -> None:
        self.enabled = enabled

    def paint(self, text: str, *styles: str) -> str:
        if not self.enabled or not styles:
            return text
        prefix = "".join(_CODES[s] for s in styles if s in _CODES)
        return "%s%s%s" % (prefix, text, _CODES["reset"])

    def __getattr__(self, name: str):
        def _apply(text: str) -> str:
            return self.paint(text, name)

        return _apply
