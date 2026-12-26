"""Render an animation: every frame through the project's render command, then the movie."""

import re
import subprocess
import time
from collections.abc import Callable, Iterable, Mapping
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, TextIO

from gstudio.animation import Animation, load_animation
from gstudio.dialect import ShotTemplate
from gstudio.errors import GstudioError
from gstudio.movie import check_size, encode, png_size
from gstudio.progress import Progress
from gstudio.project import Project, load_project

if TYPE_CHECKING:
    from gstudio.farm import Farm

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


def render_bodies(
    template: ShotTemplate, animation: Animation, numbers: Iterable[int]
) -> list[str]:
    bodies = []
    for frame in numbers:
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

    @property
    def time_record(self) -> Path:
        return self.stem.with_suffix(".time")

    def is_current(self, root: Path) -> bool:
        return (
            (root / self.png).exists()
            and holds(root / self.record, self.text)
            and holds(root / self.command_record, self.command.encode())
        )


@dataclass(frozen=True)
class Shot:
    name: str
    project: Project
    animation: Animation
    template: ShotTemplate

    @property
    def digits(self) -> int:
        return max(MIN_DIGITS, len(str(self.animation.frames)))

    @property
    def renders(self) -> Path:
        return Path("renders") / self.name

    def plan(self, numbers: Iterable[int]) -> list[Frame]:
        numbers = list(numbers)
        bodies = render_bodies(self.template, self.animation, numbers)
        frames = []
        for number, body in zip(numbers, bodies, strict=True):
            stem = f"{self.name}_f{number:0{self.digits}d}"
            png = self.renders / "frames" / f"{stem}.png"
            path = Path("build") / "frames" / stem
            command = self.project.command_line(pending_path(path), png, number, self.name)
            frames.append(Frame(number, png, path, body.encode(), command))
        return frames

    def plan_all(self) -> list[Frame]:
        return self.plan(range(1, self.animation.frames + 1))


def load_shot(root: Path, name: str, environ: Mapping[str, str]) -> Shot:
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
    return Shot(name, project, animation, template)


def make_directories(root: Path, frame: Frame) -> None:
    (root / frame.png.parent).mkdir(parents=True, exist_ok=True)
    (root / frame.stem.parent).mkdir(parents=True, exist_ok=True)


def prepare_frame(root: Path, frame: Frame) -> None:
    (root / frame.record).unlink(missing_ok=True)
    (root / frame.command_record).unlink(missing_ok=True)
    (root / frame.png).unlink(missing_ok=True)
    (root / frame.time_record).unlink(missing_ok=True)
    (root / frame.pending).write_bytes(frame.text)


def render_frame(root: Path, frame: Frame) -> float:
    started = time.monotonic()
    prepare_frame(root, frame)
    run_command(root, frame.command, frame.number)
    if not (root / frame.png).exists():
        raise GstudioError(f"frame {frame.number}: the render command wrote no {frame.png}")
    return time.monotonic() - started


def record_frame(root: Path, frame: Frame, seconds: float) -> None:
    (root / frame.pending).replace(root / frame.record)
    (root / frame.command_record).write_bytes(frame.command.encode())
    (root / frame.time_record).write_text(f"{seconds:.3f}")


def render_in_parallel(
    root: Path, frames: list[Frame], jobs: int, finished: Callable[[Frame, float], None]
) -> None:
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
    root: Path,
    frames: list[Frame],
    stale: list[Frame],
    jobs: int,
    progress: Progress,
    farm: "Farm | None",
) -> None:
    first = frames[0]
    rest = [frame for frame in stale if frame.number != first.number]
    if len(rest) < len(stale):
        seconds = render_frame(root, first)
        record_frame(root, first, seconds)
        progress.report(first.number, seconds)
    size = check_size(root / first.png)

    def check(frame: Frame) -> None:
        if png_size(root / frame.png) != size:
            raise GstudioError(f"{frame.png}: size differs from frame 1")

    def finished(frame: Frame, seconds: float) -> None:
        record_frame(root, frame, seconds)
        progress.jobs = jobs + (farm.slots if farm else 0)
        progress.report(frame.number, seconds)
        check(frame)

    waiting = {frame.number for frame in rest}
    for frame in frames[1:]:
        if frame.number not in waiting:
            check(frame)
    if farm and rest:
        farm.render(rest, jobs, finished)
    else:
        render_in_parallel(root, rest, jobs, finished)


def render_one(root: Path, name: str, environ: Mapping[str, str], number: int, out: TextIO) -> Path:
    shot = load_shot(root, name, environ)
    if not 1 <= number <= shot.animation.frames:
        raise GstudioError(f"{name} has frames 1 to {shot.animation.frames}, not {number}")
    [frame] = shot.plan([number])
    make_directories(root, frame)
    out.flush()
    seconds = render_frame(root, frame)
    record_frame(root, frame, seconds)
    check_size(root / frame.png)
    print(f"{frame.png} ({seconds:.1f} s)", file=out)
    return root / frame.png


def render(
    root: Path,
    name: str,
    environ: Mapping[str, str],
    out: TextIO,
    jobs: int = DEFAULT_JOBS,
    farm: "Farm | None" = None,
) -> Path:
    shot = load_shot(root, name, environ)
    animation, renders, digits = shot.animation, shot.renders, shot.digits
    frames = shot.plan_all()
    make_directories(root, frames[0])

    stale = [frame for frame in frames if not frame.is_current(root)]
    current = len(frames) - len(stale)
    print(
        f"{name}: {len(frames)} frames, {len(stale)} to render, {current} up to date",
        file=out,
        flush=True,
    )
    if farm and any(frame.number != frames[0].number for frame in stale):
        farm.open(root)
    render_frames(root, frames, stale, jobs, Progress(len(frames), len(stale), jobs, out), farm)

    print(f"{name}: {len(frames)} frames, {len(stale)} rendered, {current} skipped", file=out)
    print(f"encoding {animation.frames} frames", file=out, flush=True)
    movie = encode(root, renders, name, animation.fps, animation.frames, digits)
    print(movie.relative_to(root), file=out)
    return movie
