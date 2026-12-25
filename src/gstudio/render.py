"""Render an animation: every frame through the project's render command, then the movie."""

import re
import subprocess
import time
from collections.abc import Callable, Mapping
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import dataclass
from pathlib import Path
from typing import TextIO

from gstudio.animation import Animation, load_animation
from gstudio.dialect import ShotTemplate
from gstudio.errors import GstudioError
from gstudio.movie import check_size, encode, png_size
from gstudio.progress import Progress
from gstudio.project import Project, load_project

ANIMATION_NAME = re.compile(r"[A-Za-z0-9_-]+")
MIN_DIGITS = 4
DEFAULT_JOBS = 2
MAX_JOBS = 4


def check_name(name: str) -> None:
    if not ANIMATION_NAME.fullmatch(name):
        raise GstudioError(f'"{name}" is not an animation name: use letters, digits, _ and -')


def run_command(root: Path, command: str, frame: int) -> None:
    try:
        done = subprocess.run(["/bin/sh", "-c", command], cwd=root)
    except OSError as error:
        raise GstudioError(f"frame {frame}: cannot run the render command: {error}") from error
    if done.returncode != 0:
        raise GstudioError(f"frame {frame}: the render command exited {done.returncode}")


def holds(path: Path, content: bytes) -> bool:
    return path.is_file() and path.read_bytes() == content


def render_bodies(template: ShotTemplate, animation: Animation) -> list[str]:
    bodies = []
    for frame in range(1, animation.frames + 1):
        try:
            bodies.append(template.render(animation.context(frame)))
        except GstudioError as error:
            raise GstudioError(f"frame {frame}: {error}") from error
    return bodies


def pending_path(stem: Path) -> Path:
    return stem.with_suffix(".pending.rib")


@dataclass(frozen=True)
class Frame:
    number: int
    png: Path
    stem: Path
    text: bytes
    command: str

    @property
    def record(self) -> Path:
        return self.stem.with_suffix(".rib")

    @property
    def pending(self) -> Path:
        return pending_path(self.stem)

    @property
    def command_record(self) -> Path:
        return self.stem.with_suffix(".cmd")

    def is_current(self, root: Path) -> bool:
        return (
            (root / self.png).exists()
            and holds(root / self.record, self.text)
            and holds(root / self.command_record, self.command.encode())
        )


def plan_frames(
    project: Project, name: str, bodies: list[str], png_dir: Path, rib_dir: Path, digits: int
) -> list[Frame]:
    frames = []
    for number, body in enumerate(bodies, start=1):
        stem = f"{name}_f{number:0{digits}d}"
        png = png_dir / f"{stem}.png"
        command = project.command_line(pending_path(rib_dir / stem), png, number, name)
        frames.append(Frame(number, png, rib_dir / stem, body.encode(), command))
    return frames


def render_frame(root: Path, frame: Frame) -> float:
    """Render one frame, record it and return the seconds it took."""
    started = time.monotonic()
    (root / frame.record).unlink(missing_ok=True)
    (root / frame.command_record).unlink(missing_ok=True)
    (root / frame.png).unlink(missing_ok=True)
    (root / frame.pending).write_bytes(frame.text)
    run_command(root, frame.command, frame.number)
    if not (root / frame.png).exists():
        raise GstudioError(f"frame {frame.number}: the render command wrote no {frame.png}")
    (root / frame.pending).replace(root / frame.record)
    (root / frame.command_record).write_bytes(frame.command.encode())
    return time.monotonic() - started


def render_in_parallel(
    root: Path, frames: list[Frame], jobs: int, finished: Callable[[Frame, float], None]
) -> None:
    """Keep up to jobs frames rendering; after a failure start no more, then raise it."""
    queue = iter(frames)
    running = {}
    failure = None
    with ThreadPoolExecutor(jobs) as pool:
        while True:
            while failure is None and len(running) < jobs and (frame := next(queue, None)):
                running[pool.submit(render_frame, root, frame)] = frame
            if not running:
                break
            done, _ = wait(running, return_when=FIRST_COMPLETED)
            for future in sorted(done, key=lambda future: running[future].number):
                frame = running.pop(future)
                try:
                    finished(frame, future.result())
                except Exception as error:
                    failure = failure or error
    if failure:
        raise failure


def render_frames(
    root: Path, frames: list[Frame], stale: list[Frame], jobs: int, progress: Progress
) -> None:
    """Render the stale frames, frame 1 alone first since every other frame must match its size."""
    first = frames[0]
    rest = [frame for frame in stale if frame.number != first.number]
    if len(rest) < len(stale):
        progress.report(first.number, render_frame(root, first))
    size = check_size(root / first.png)

    def check(frame: Frame) -> None:
        if png_size(root / frame.png) != size:
            raise GstudioError(f"{frame.png}: size differs from frame 1")

    def finished(frame: Frame, seconds: float) -> None:
        progress.report(frame.number, seconds)
        check(frame)

    waiting = {frame.number for frame in rest}
    for frame in frames[1:]:
        if frame.number not in waiting:
            check(frame)
    render_in_parallel(root, rest, jobs, finished)


def render(
    root: Path, name: str, environ: Mapping[str, str], out: TextIO, jobs: int = DEFAULT_JOBS
) -> Path:
    check_name(name)
    project = load_project(root, environ)
    source = Path("anims") / name
    if not (root / source).is_dir():
        raise GstudioError(f"no animation: {source}")
    animation = load_animation(root / source / "anim.json")
    template_path = source / project.template
    template = ShotTemplate(root / template_path, str(template_path))
    unread = sorted(set(animation.channels) - template.names())
    if unread:
        raise GstudioError(f'{template_path}: never reads channel "{unread[0]}"')
    bodies = render_bodies(template, animation)

    digits = max(MIN_DIGITS, len(str(animation.frames)))
    renders = Path("renders") / name
    png_dir = renders / "frames"
    rib_dir = Path("build") / "frames"
    (root / png_dir).mkdir(parents=True, exist_ok=True)
    (root / rib_dir).mkdir(parents=True, exist_ok=True)

    frames = plan_frames(project, name, bodies, png_dir, rib_dir, digits)
    stale = [frame for frame in frames if not frame.is_current(root)]
    current = len(frames) - len(stale)
    print(
        f"{name}: {len(frames)} frames, {len(stale)} to render, {current} up to date",
        file=out,
        flush=True,
    )
    render_frames(root, frames, stale, jobs, Progress(len(frames), len(stale), jobs, out))

    print(f"{name}: {len(frames)} frames, {len(stale)} rendered, {current} skipped", file=out)
    print(f"encoding {animation.frames} frames", file=out, flush=True)
    movie = encode(root, renders, name, animation.fps, animation.frames, digits)
    print(movie.relative_to(root), file=out)
    return movie
