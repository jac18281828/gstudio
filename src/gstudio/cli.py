"""The gstudio command line."""

import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path

from gstudio.clean import clean
from gstudio.errors import one_line
from gstudio.listing import listing
from gstudio.render import DEFAULT_JOBS, MAX_JOBS, render, render_one
from gstudio.summary import summary

USAGE = f"usage: gstudio render [-j 1-{MAX_JOBS} | --frame N] NAME | gstudio summary|clean NAME"
JOB_COUNTS = tuple(str(jobs) for jobs in range(1, MAX_JOBS + 1))
FRAME_NUMBER = re.compile(r"[1-9][0-9]{0,8}")


@dataclass(frozen=True)
class Request:
    command: str
    name: str
    jobs: int = DEFAULT_JOBS
    frame: int | None = None


def parse(args: list[str]) -> Request | None:
    if args[0] not in ("render", "summary", "clean"):
        return None
    command, *rest = args
    options = {}
    if command == "render":
        for flag in ("-j", "--frame"):
            if flag in rest:
                at = rest.index(flag)
                value = rest[at + 1 : at + 2]
                if not value:
                    return None
                options[flag] = value[0]
                del rest[at : at + 2]
    if len(rest) != 1 or len(options) > 1:
        return None
    if "-j" in options:
        jobs = options["-j"]
        return Request(command, rest[0], jobs=int(jobs)) if jobs in JOB_COUNTS else None
    if "--frame" in options:
        frame = options["--frame"]
        if not FRAME_NUMBER.fullmatch(frame):
            return None
        return Request(command, rest[0], frame=int(frame))
    return Request(command, rest[0])


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    request = parse(args) if args else None
    if args and request is None:
        print(USAGE, file=sys.stderr)
        return 2
    try:
        if request is None:
            print(USAGE, end="\n\n")
            listing(Path(), os.environ, sys.stdout)
        elif request.command == "clean":
            clean(Path(), request.name, sys.stdout)
        elif request.command == "summary":
            summary(Path(), request.name, os.environ, sys.stdout)
        elif request.frame is not None:
            render_one(Path(), request.name, os.environ, request.frame, sys.stdout)
        else:
            render(Path(), request.name, os.environ, sys.stdout, request.jobs)
    except Exception as error:
        print(f"gstudio: {one_line(error)}", file=sys.stderr)
        return 1
    return 0
