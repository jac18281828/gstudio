"""The gstudio command line."""

import os
import sys
from pathlib import Path

from gstudio.clean import clean
from gstudio.render import DEFAULT_JOBS, MAX_JOBS, render

USAGE = f"usage: gstudio render [-j 1-{MAX_JOBS}] NAME | gstudio clean NAME"
JOB_COUNTS = tuple(str(jobs) for jobs in range(1, MAX_JOBS + 1))


def parse(args: list[str]) -> tuple[str, str, int] | None:
    """Return the command, the animation's name and the frames to render at once."""
    if not args or args[0] not in ("render", "clean"):
        return None
    command, *rest = args
    jobs = DEFAULT_JOBS
    if command == "render" and "-j" in rest:
        at = rest.index("-j")
        value = rest[at + 1 : at + 2]
        if not value or value[0] not in JOB_COUNTS:
            return None
        jobs = int(value[0])
        del rest[at : at + 2]
    return (command, rest[0], jobs) if len(rest) == 1 else None


def main(argv: list[str] | None = None) -> int:
    parsed = parse(sys.argv[1:] if argv is None else argv)
    if parsed is None:
        print(USAGE, file=sys.stderr)
        return 2
    command, name, jobs = parsed
    try:
        if command == "clean":
            clean(Path(), name, sys.stdout)
        else:
            render(Path(), name, os.environ, sys.stdout, jobs)
    except Exception as error:
        message = " ".join(str(error).split()) or type(error).__name__
        print(f"gstudio: {message}", file=sys.stderr)
        return 1
    return 0
