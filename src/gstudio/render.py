"""Render an animation: every frame through the project's render command, then the movie."""

import re
import signal
import subprocess
import time
from collections.abc import Callable, Iterable, Mapping
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import dataclass
from pathlib import Path
from typing import IO, TYPE_CHECKING, TextIO

from gstudio.animation import Animation, Blend, load_animation
from gstudio.dialect import ShotTemplate, format_number
from gstudio.errors import GstudioError, Interrupted
from gstudio.movie import check_loop_encoder, check_size, encode, encode_loop, png_size
from gstudio.output import shown_on_failure
from gstudio.progress import Progress
from gstudio.project import (
    STEP_FIELDS,
    Project,
    channel_reference,
    load_project,
    placeholders,
)
from gstudio.steps import Hashes, StepCall, Steps, hash_of, plan_calls, prune

if TYPE_CHECKING:
    from gstudio.farm import Farm

ANIMATION_NAME = re.compile(r"[A-Za-z0-9_-]+")
MIN_DIGITS = 4
DEFAULT_JOBS = 2
MAX_JOBS = 4
INTERRUPTED = (-signal.SIGINT, 128 + signal.SIGINT)


def check_name(name: str) -> None:
    if not ANIMATION_NAME.fullmatch(name):
        raise GstudioError(f'"{name}" is not an animation name: use letters, digits, _ and -')


def run_command(root: Path, command: str, frame: int, output: IO[bytes] | None) -> None:
    try:
        done = subprocess.run(["/bin/sh", "-c", command], cwd=root, stdout=output, stderr=output)
    except OSError as error:
        raise GstudioError(f"frame {frame}: cannot run the render command: {error}") from error
    if done.returncode != 0:
        failure = Interrupted if done.returncode in INTERRUPTED else GstudioError
        raise failure(f"frame {frame}: the render command exited {done.returncode}")


def holds(path: Path, content: bytes) -> bool:
    return path.is_file() and path.read_bytes() == content


def pending_path(stem: Path) -> Path:
    return stem.with_suffix(".pending.rib")


@dataclass(frozen=True)
class Frame:
    number: int
    png: Path
    stem: Path
    text: bytes
    command: str
    steps: tuple[StepCall, ...] = ()
    reads: str | None = None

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
    def reads_record(self) -> Path:
        return self.stem.with_suffix(".reads")

    @property
    def time_record(self) -> Path:
        return self.stem.with_suffix(".time")

    def is_current(self, root: Path) -> bool:
        return (
            (root / self.png).exists()
            and holds(root / self.record, self.text)
            and holds(root / self.command_record, self.command.encode())
            and (self.reads is None or holds(root / self.reads_record, self.reads.encode()))
        )


@dataclass(frozen=True)
class Shot:
    name: str
    project: Project
    animation: Animation
    template: ShotTemplate
    hashes: Hashes

    @property
    def digits(self) -> int:
        return max(MIN_DIGITS, len(str(self.animation.frames)))

    @property
    def renders(self) -> Path:
        return Path("renders") / self.name

    def values(self, number: int) -> dict[str, str]:
        values = {"frame": str(number), "name": self.name}
        for channel in self.animation.channels:
            value = self.animation.value(channel, number)
            if isinstance(value, Blend):
                values[f"{channel}.from"] = value.start
                values[f"{channel}.to"] = value.end
                values[f"{channel}.mix"] = format_number(value.mix)
            else:
                values[channel] = format_number(value)
        return {**values, **self.project.parameters}

    def plan(self, numbers: Iterable[int]) -> list[Frame]:
        steps, reads = self.project.steps, self.project.reads
        shared = hash_of(self.hashes.of(reads, 'gstudio.json: "reads"')) if reads else None
        frames = []
        for number in numbers:
            stem = f"{self.name}_f{number:0{self.digits}d}"
            png = self.renders / "frames" / f"{stem}.png"
            path = Path("build") / "frames" / stem
            try:
                calls = ()
                if steps:
                    calls = plan_calls(steps, self.values(number), self.name, self.hashes)
                outputs = {call.name: call.output for call in calls}
                context = {**self.animation.context(number), **outputs, "output": png.as_posix()}
                body = self.template.render(context)
            except GstudioError as error:
                raise GstudioError(f"frame {number}: {error}") from error
            command = self.project.command_line(pending_path(path), png, number, self.name, outputs)
            frames.append(Frame(number, png, path, body.encode(), command, calls, shared))
        return frames

    def plan_all(self) -> list[Frame]:
        return self.plan(range(1, self.animation.frames + 1))


def step_channels(shot: Shot, path: Path) -> set[str]:
    project, animation = shot.project, shot.animation
    outputs = {step.name for step in project.steps}
    channels = set()
    for step in project.steps:
        where = f'{path}: step "{step.name}"'
        for placeholder in sorted(step.placeholders() - outputs - set(STEP_FIELDS)):
            base, field = channel_reference(placeholder)
            if base in project.parameters:
                if base in animation.channels:
                    raise GstudioError(
                        f"{where}: {{{placeholder}}} names both a channel and a parameter"
                    )
                if field is None:
                    continue
            if base not in animation.channels:
                raise GstudioError(f'{where} reads channel "{base}", which {shot.name} lacks')
            if animation.named(base) and field is None:
                raise GstudioError(
                    f'{where} reads {{{base}}}, but channel "{base}" holds names: '
                    f"write {{{base}.from}}, {{{base}.to}} or {{{base}.mix}}"
                )
            if field is not None and not animation.named(base):
                raise GstudioError(
                    f'{where} reads {{{placeholder}}}, but channel "{base}" is a number: '
                    f"write {{{base}}}"
                )
            channels.add(base)
    return channels


def check_shot(shot: Shot, source: Path) -> None:
    project, animation, template = shot.project, shot.animation, shot.template
    names = template.names()
    taken = {"output", *(step.name for step in project.steps)}
    if project.steps:
        taken.add("name")
    for channel in sorted(animation.channels):
        if channel in taken:
            raise GstudioError(
                f'{source / "anim.json"}: channel "{channel}" is a name gstudio already uses'
            )
    for channel in sorted(names & set(animation.channels)):
        if animation.named(channel):
            raise GstudioError(
                f'{template.label}: reads "{channel}", a channel of names, which only a step reads'
            )
    read = names | step_channels(shot, source / "anim.json")
    if unread := sorted(set(animation.channels) - read):
        raise GstudioError(f'{template.label}: never reads channel "{unread[0]}"')
    used = names | placeholders(project.command)
    for step in reversed(project.steps):
        if step.name not in used:
            raise GstudioError(
                f'{template.label}: nothing reads the output of step "{step.name}": '
                'not the template, "render" or a later step'
            )
        used |= placeholders(step.run)


def load_shot(
    root: Path, name: str, environ: Mapping[str, str], hashes: Hashes | None = None
) -> Shot:
    check_name(name)
    project = load_project(root, environ)
    source = Path("anims") / name
    if not (root / source).is_dir():
        raise GstudioError(f"no animation: {source}")
    animation = load_animation(root / source / "anim.json")
    template_path = source / project.template
    template = ShotTemplate(root / template_path, str(template_path))
    shot = Shot(name, project, animation, template, hashes or Hashes(root))
    check_shot(shot, source)
    return shot


def make_directories(root: Path, frame: Frame) -> None:
    (root / frame.png.parent).mkdir(parents=True, exist_ok=True)
    (root / frame.stem.parent).mkdir(parents=True, exist_ok=True)


def prepare_frame(root: Path, frame: Frame) -> None:
    (root / frame.record).unlink(missing_ok=True)
    (root / frame.command_record).unlink(missing_ok=True)
    (root / frame.reads_record).unlink(missing_ok=True)
    (root / frame.png).unlink(missing_ok=True)
    (root / frame.time_record).unlink(missing_ok=True)
    (root / frame.pending).write_bytes(frame.text)


def render_frame(root: Path, frame: Frame, steps: Steps) -> float:
    started = time.monotonic()
    for call in frame.steps:
        steps.make(call, frame.number)
    prepare_frame(root, frame)
    with shown_on_failure(steps.verbose) as output:
        run_command(root, frame.command, frame.number, output)
        if not (root / frame.png).exists():
            raise GstudioError(f"frame {frame.number}: the render command wrote no {frame.png}")
    return time.monotonic() - started


def record_frame(root: Path, frame: Frame, seconds: float) -> None:
    (root / frame.pending).replace(root / frame.record)
    (root / frame.command_record).write_bytes(frame.command.encode())
    if frame.reads is not None:
        (root / frame.reads_record).write_text(frame.reads)
    (root / frame.time_record).write_text(f"{seconds:.3f}")


def render_in_parallel(
    root: Path,
    frames: list[Frame],
    jobs: int,
    finished: Callable[[Frame, float], None],
    steps: Steps,
) -> None:
    queue = iter(frames)
    running = {}
    failure = None
    with ThreadPoolExecutor(jobs) as pool:
        with steps.halted_by_an_interrupt():
            while True:
                while failure is None and len(running) < jobs and (frame := next(queue, None)):
                    running[pool.submit(render_frame, root, frame, steps)] = frame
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
    verbose: bool,
) -> None:
    steps = Steps(root, verbose)
    first = frames[0]
    rest = [frame for frame in stale if frame.number != first.number]
    if len(rest) < len(stale):
        seconds = render_frame(root, first, steps)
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
        farm.render(rest, jobs, finished, steps)
    else:
        render_in_parallel(root, rest, jobs, finished, steps)


def render_one(
    root: Path,
    name: str,
    environ: Mapping[str, str],
    number: int,
    out: TextIO,
    verbose: bool = False,
) -> Path:
    shot = load_shot(root, name, environ)
    if not 1 <= number <= shot.animation.frames:
        raise GstudioError(f"{name} has frames 1 to {shot.animation.frames}, not {number}")
    [frame] = shot.plan([number])
    make_directories(root, frame)
    out.flush()
    seconds = render_frame(root, frame, Steps(root, verbose))
    record_frame(root, frame, seconds)
    check_size(root / frame.png)
    print(f"{frame.png} ({seconds:.1f} s)", file=out)
    return root / frame.png


def make_movie(root: Path, shot: Shot, out: TextIO, loop: bool) -> Path:
    fps, frames = shot.animation.fps, shot.animation.frames
    print(f"encoding {frames} frames", file=out, flush=True)
    movie = encode(root, shot.renders, shot.name, fps, frames, shot.digits)
    print(movie.relative_to(root), file=out, flush=True)
    if loop:
        looped = encode_loop(root, shot.renders, shot.name, fps, frames, shot.digits, movie)
        print(looped.relative_to(root), file=out)
    return movie


def render(
    root: Path,
    name: str,
    environ: Mapping[str, str],
    out: TextIO,
    jobs: int = DEFAULT_JOBS,
    farm: "Farm | None" = None,
    verbose: bool = False,
    loop: bool = False,
) -> Path:
    shot = load_shot(root, name, environ)
    if loop:
        check_loop_encoder(root)
    frames = shot.plan_all()
    make_directories(root, frames[0])
    prune(root, name, {call.output for frame in frames for call in frame.steps})

    stale = [frame for frame in frames if not frame.is_current(root)]
    current = len(frames) - len(stale)
    print(
        f"{name}: {len(frames)} frames, {len(stale)} to render, {current} up to date",
        file=out,
        flush=True,
    )
    if farm and any(frame.number != frames[0].number for frame in stale):
        farm.open(root, bool(shot.project.steps))
    progress = Progress(len(frames), len(stale), jobs, out)
    render_frames(root, frames, stale, jobs, progress, farm, verbose)

    print(f"{name}: {len(frames)} frames, {len(stale)} rendered, {current} skipped", file=out)
    return make_movie(root, shot, out, loop)
