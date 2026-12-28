"""The gstudio command line.

usage: main(argv) returns the exit status, or raises SystemExit for --help, --version and a wrong
command line

Each command is one block in build_parser: its help, its arguments and the function that runs it.
argparse supplies --help, the usage and the errors.
"""

import argparse
import os
import re
import sys
from importlib.metadata import version
from pathlib import Path

from gstudio.clean import clean
from gstudio.errors import one_line
from gstudio.farm import Farm
from gstudio.farm_clean import farm_clean
from gstudio.listing import listing
from gstudio.render import DEFAULT_JOBS, MAX_JOBS, render, render_one
from gstudio.summary import summary
from gstudio.worker import clean_cache, work

FRAME_NUMBER = re.compile(r"[1-9][0-9]{0,8}")


def frame_number(text: str) -> int:
    if not FRAME_NUMBER.fullmatch(text):
        raise argparse.ArgumentTypeError(f'"{text}" is not a frame number, 1 or more')
    return int(text)


def run_render(args: argparse.Namespace) -> None:
    root, jobs = Path(), args.jobs or DEFAULT_JOBS
    if args.frame is not None:
        if args.farm or args.jobs or args.loop:
            args.parser.error("--frame renders one frame here: leave out -j, --farm and --loop")
        render_one(root, args.name, os.environ, args.frame, sys.stdout, args.verbose)
    elif args.farm:
        with Farm(os.environ, sys.stdout) as farm:
            render(
                root,
                args.name,
                os.environ,
                sys.stdout,
                jobs,
                farm,
                verbose=args.verbose,
                loop=args.loop,
            )
    else:
        render(root, args.name, os.environ, sys.stdout, jobs, verbose=args.verbose, loop=args.loop)


def run_summary(args: argparse.Namespace) -> None:
    summary(Path(), args.name, os.environ, sys.stdout)


def run_clean(args: argparse.Namespace) -> None:
    clean(Path(), args.name, sys.stdout)


def run_worker(args: argparse.Namespace) -> None:
    if args.host != "clean":
        work(args.host, args.jobs or DEFAULT_JOBS, os.environ, sys.stdout, args.verbose)
    elif args.jobs:
        args.parser.error("clean takes no -j")
    elif args.verbose:
        args.parser.error("clean takes no -v")
    else:
        clean_cache(os.environ, sys.stdout)


def run_farm(args: argparse.Namespace) -> None:
    farm_clean(Path(), os.environ, sys.stdout)


def run_bare(args: argparse.Namespace) -> None:
    args.parser.print_help()
    print()
    listing(Path(), os.environ, sys.stdout)


def add_name(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("name", metavar="NAME", help="the animation, a directory in anims/")


def add_jobs(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "-j",
        dest="jobs",
        type=int,
        choices=range(1, MAX_JOBS + 1),
        metavar=f"1-{MAX_JOBS}",
        help=f"frames to render at once on this machine (default {DEFAULT_JOBS})",
    )


def add_verbose(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="show what the render command and the steps print, not only when one fails",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="gstudio",
        description="Animate a render project. Run it from the project's root.",
        allow_abbrev=False,
    )
    parser.add_argument("--version", action="version", version=f"gstudio {version('gstudio')}")
    parser.set_defaults(run=run_bare, parser=parser)
    commands = parser.add_subparsers(title="commands", metavar="COMMAND")

    def command(name: str, run, about: str) -> argparse.ArgumentParser:
        added = commands.add_parser(name, help=about, description=about, allow_abbrev=False)
        added.set_defaults(run=run, parser=added)
        return added

    added = command("render", run_render, "render an animation's frames and join them in a movie")
    add_name(added)
    add_jobs(added)
    added.add_argument("--farm", action="store_true", help="share the frames with gstudio workers")
    added.add_argument(
        "--loop", action="store_true", help="also make an AVIF that repeats, for a web page"
    )
    added.add_argument(
        "--frame", type=frame_number, metavar="N", help="render only frame N, and no movie"
    )
    add_verbose(added)

    added = command("summary", run_summary, "show what is left to render, with a time and a size")
    add_name(added)

    added = command("clean", run_clean, "remove an animation's frames and step outputs only")
    add_name(added)

    added = command("worker", run_worker, "render frames for another machine's render --farm")
    added.add_argument(
        "host",
        metavar="HOST",
        help='the machine that renders, or "clean" to empty the cache of project copies here',
    )
    add_jobs(added)
    add_verbose(added)

    added = command("farm", run_farm, "have the waiting workers remove their copy of this project")
    added.add_argument(
        "action", choices=["clean"], metavar="clean", help="the one thing to ask of the farm"
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        args.run(args)
    except Exception as error:
        print(f"gstudio: {one_line(error)}", file=sys.stderr)
        return 1
    return 0
