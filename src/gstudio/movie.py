"""Join a run of PNG frames into the next free H.264 movie."""

import glob
import os
import subprocess
from pathlib import Path

from gstudio.errors import GstudioError

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
OVER_BLACK = "format=gbrap,premultiply=inplace=1,format=yuv420p"


def png_size(path: Path) -> tuple[int, int]:
    with open(path, "rb") as f:
        header = f.read(24)
    if len(header) < 24 or header[:8] != PNG_SIGNATURE:
        raise GstudioError(f"{path}: not a PNG")
    return int.from_bytes(header[16:20], "big"), int.from_bytes(header[20:24], "big")


def check_size(path: Path) -> tuple[int, int]:
    width, height = png_size(path)
    if width % 2 or height % 2:
        raise GstudioError(
            f"{path}: {width}x{height} is odd; yuv420p needs an even width and height"
        )
    return width, height


def next_movie(directory: Path, name: str) -> Path:
    version = 1
    while glob.glob(glob.escape(str(directory / f"{name}_v{version:03d}")) + ".*"):
        version += 1
    return directory / f"{name}_v{version:03d}.mp4"


def encode(root: Path, directory: Path, name: str, fps: int, frames: int, digits: int) -> Path:
    movie = next_movie(root / directory, name)
    partial = movie.with_name(f".{movie.stem}.partial.mp4")
    command = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-nostdin",
        "-y",
        "-framerate",
        str(fps),
        "-start_number",
        "1",
        "-i",
        str(directory / "frames" / f"{name}_f%0{digits}d.png"),
        "-frames:v",
        str(frames),
        "-vf",
        OVER_BLACK,
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-an",
        str(partial),
    ]
    try:
        done = subprocess.run(command, cwd=root, capture_output=True, text=True)
    except OSError as error:
        raise GstudioError(f"cannot run ffmpeg: {error}") from error
    if done.returncode != 0:
        partial.unlink(missing_ok=True)
        reason = done.stderr.strip().splitlines()[-1:] or ["no message"]
        raise GstudioError(f"ffmpeg exited {done.returncode}: {reason[0]}")
    os.replace(partial, movie)
    return movie
