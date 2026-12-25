"""Summarize an animation: its length, what is left to render, and its time and size on disk.

usage: summary(root, name, environ, out)
"""

import math
import re
from collections.abc import Mapping
from pathlib import Path
from typing import TextIO

from gstudio.progress import duration
from gstudio.render import DEFAULT_JOBS, Frame, load_shot


def size(count: float) -> str:
    for unit in ("B", "kB", "MB"):
        if count < 999.5:
            return f"{count:.0f} {unit}"
        count /= 1000
    return f"{count:.1f} GB"


def recorded_seconds(root: Path, frame: Frame) -> float | None:
    path = root / frame.time_record
    if not path.is_file():
        return None
    try:
        seconds = float(path.read_text())
    except ValueError:
        return None
    return seconds if 0 <= seconds < math.inf else None


def estimate(times: list[float], stale: int, frames: int) -> str:
    if not times:
        return "no frame has been timed yet; render --frame 1 times one"
    mean = sum(times) / len(times)
    count, what = (stale, f"the {stale} left") if stale else (frames, f"all {frames} again")
    left = duration(mean * count / min(DEFAULT_JOBS, count))
    return f"{mean:.1f} s a frame, about {left} for {what}, {DEFAULT_JOBS} at once"


def summary(root: Path, name: str, environ: Mapping[str, str], out: TextIO) -> None:
    shot = load_shot(root, name, environ)
    animation = shot.animation
    frames = shot.plan_all()
    current = [frame for frame in frames if frame.is_current(root)]
    stale = len(frames) - len(current)
    times = [seconds for frame in current if (seconds := recorded_seconds(root, frame)) is not None]
    pngs = [(root / frame.png).stat().st_size for frame in frames if (root / frame.png).is_file()]
    movie = re.compile(rf"{re.escape(name)}_v[0-9]+\.mp4")
    renders = root / shot.renders
    movies = [
        path.stat().st_size
        for path in (renders.iterdir() if renders.is_dir() else ())
        if movie.fullmatch(path.name) and path.is_file()
    ]
    disk = f"{len(pngs)} frames {size(sum(pngs))}"
    if pngs and len(pngs) < len(frames):
        disk += f", about {size(sum(pngs) / len(pngs) * len(frames))} for all {len(frames)}"

    print(
        f"{name}: {len(frames)} frames, {animation.fps} fps, {animation.seconds} s",
        file=out,
    )
    print(f"render: {len(frames) - stale} up to date, {stale} to render", file=out)
    print(f"time: {estimate(times, stale, len(frames))}", file=out)
    print(f"disk: {disk}; {len(movies)} movies {size(sum(movies))}", file=out)
