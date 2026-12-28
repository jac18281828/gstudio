"""Join a run of PNG frames into the next free H.264 movie, and into an AVIF that loops."""

import glob
import os
import subprocess
from pathlib import Path

from gstudio.errors import GstudioError

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
OVER_BLACK = "format=gbrap,premultiply=inplace=1"
AS_BT709 = (
    "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p,"
    "setparams=range=tv:colorspace=bt709:color_primaries=bt709:color_trc=iec61966-2-1"
)
LOOP_ENCODER = "libsvtav1"
MOVIE = ["-vf", f"{OVER_BLACK},format=yuv420p", "-c:v", "libx264", "-pix_fmt", "yuv420p"]
LOOP = ["-vf", f"{OVER_BLACK},{AS_BT709}", "-c:v", LOOP_ENCODER, "-crf", "30", "-loop", "0"]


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


def run_ffmpeg(root: Path, arguments: list[str]) -> str:
    command = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", *arguments]
    try:
        done = subprocess.run(command, cwd=root, capture_output=True, text=True)
    except OSError as error:
        raise GstudioError(f"cannot run ffmpeg: {error}") from error
    if done.returncode != 0:
        reason = done.stderr.strip().splitlines()[-1:] or ["no message"]
        raise GstudioError(f"ffmpeg exited {done.returncode}: {reason[0]}")
    return done.stdout


def check_loop_encoder(root: Path) -> None:
    if LOOP_ENCODER not in run_ffmpeg(root, ["-encoders"]).split():
        raise GstudioError(f"--loop needs an ffmpeg with the {LOOP_ENCODER} encoder")


def frame_pattern(directory: Path, name: str, digits: int) -> Path:
    return directory / "frames" / f"{name}_f%0{digits}d.png"


def join(root: Path, pattern: Path, fps: int, frames: int, options: list[str], made: Path) -> Path:
    partial = made.with_name(f".{made.stem}.partial{made.suffix}")
    source = ["-framerate", str(fps), "-start_number", "1", "-i", str(pattern)]
    try:
        run_ffmpeg(root, ["-y", *source, "-frames:v", str(frames), *options, "-an", str(partial)])
    except GstudioError:
        partial.unlink(missing_ok=True)
        raise
    os.replace(partial, made)
    return made


def encode(root: Path, directory: Path, name: str, fps: int, frames: int, digits: int) -> Path:
    return join(
        root,
        frame_pattern(directory, name, digits),
        fps,
        frames,
        MOVIE,
        next_movie(root / directory, name),
    )


def encode_loop(
    root: Path, directory: Path, name: str, fps: int, frames: int, digits: int, movie: Path
) -> Path:
    return join(
        root, frame_pattern(directory, name, digits), fps, frames, LOOP, movie.with_suffix(".avif")
    )
