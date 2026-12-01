"""The gstudio command line."""

import os
import sys
from pathlib import Path

from gstudio.render import render

USAGE = "usage: gstudio render NAME"


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 2 or args[0] != "render":
        print(USAGE, file=sys.stderr)
        return 2
    try:
        render(
            Path(),
            args[1],
            os.environ.get("GMAN", "gman"),
            os.environ.get("RENDERER", "gmanpathtracer"),
            sys.stdout,
        )
    except Exception as error:
        message = " ".join(str(error).split()) or type(error).__name__
        print(f"gstudio: {message}", file=sys.stderr)
        return 1
    return 0
