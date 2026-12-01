"""Render an animation: every frame's RIB through gman, then the movie."""

import re
import subprocess
import time
from pathlib import Path
from typing import TextIO

from gstudio.animation import Animation, load_animation
from gstudio.dialect import ShotTemplate
from gstudio.errors import GstudioError
from gstudio.movie import check_size, encode, png_size

ANIMATION_NAME = re.compile(r"[A-Za-z0-9_-]+")
MIN_DIGITS = 4


def check_name(name: str) -> None:
    if not ANIMATION_NAME.fullmatch(name):
        raise GstudioError(f'"{name}" is not an animation name: use letters, digits, _ and -')


def frame_rib(renderer: str, png: Path, body: str) -> bytes:
    return f'Display "{png}" "file" "rgba"\n# renderer {renderer}\n{body}'.encode()


def run_gman(root: Path, gman: str, renderer: str, rib: Path, frame: int) -> None:
    try:
        done = subprocess.run([gman, "-r", renderer, str(rib)], cwd=root)
    except OSError as error:
        raise GstudioError(f"cannot run {gman}: {error}") from error
    if done.returncode != 0:
        raise GstudioError(f"frame {frame}: {gman} exited {done.returncode}")


def render_bodies(template: ShotTemplate, animation: Animation) -> list[str]:
    bodies = []
    for frame in range(1, animation.frames + 1):
        try:
            bodies.append(template.render(animation.context(frame)))
        except GstudioError as error:
            raise GstudioError(f"frame {frame}: {error}") from error
    return bodies


def render_frame(
    root: Path, gman: str, renderer: str, frame: int, png: Path, stem: Path, body: str, out: TextIO
) -> bool:
    record = stem.with_suffix(".rib")
    pending = stem.with_suffix(".pending.rib")
    text = frame_rib(renderer, png, body)
    if (root / png).exists() and (root / record).exists() and (root / record).read_bytes() == text:
        return False
    (root / record).unlink(missing_ok=True)
    (root / png).unlink(missing_ok=True)
    (root / pending).write_bytes(text)
    started = time.monotonic()
    run_gman(root, gman, renderer, pending, frame)
    if not (root / png).exists():
        raise GstudioError(f"frame {frame}: {gman} wrote no {png}")
    (root / pending).replace(root / record)
    print(f"{png} ({renderer}, {time.monotonic() - started:.1f} s)", file=out)
    return True


def render(root: Path, name: str, gman: str, renderer: str, out: TextIO) -> Path:
    check_name(name)
    source = Path("anims") / name
    if not (root / source).is_dir():
        raise GstudioError(f"no animation: {source}")
    animation = load_animation(root / source / "anim.json")
    template = ShotTemplate(root / source / "shot.ribt", str(source / "shot.ribt"))
    unread = sorted(set(animation.channels) - template.names())
    if unread:
        raise GstudioError(f'{source / "shot.ribt"}: never reads channel "{unread[0]}"')
    bodies = render_bodies(template, animation)

    digits = max(MIN_DIGITS, len(str(animation.frames)))
    renders = Path("renders") / name
    png_dir = renders / "frames"
    rib_dir = Path("build") / "frames"
    (root / png_dir).mkdir(parents=True, exist_ok=True)
    (root / rib_dir).mkdir(parents=True, exist_ok=True)

    rendered = skipped = 0
    for frame, body in enumerate(bodies, start=1):
        stem = f"{name}_f{frame:0{digits}d}"
        png = png_dir / f"{stem}.png"
        if render_frame(root, gman, renderer, frame, png, rib_dir / stem, body, out):
            rendered += 1
        else:
            skipped += 1
        if frame == 1:
            first_size = check_size(root / png)
        elif png_size(root / png) != first_size:
            raise GstudioError(f"{png}: size differs from frame 1")

    print(f"{name}: {animation.frames} frames, {rendered} rendered, {skipped} skipped", file=out)
    movie = encode(root, renders, name, animation.fps, animation.frames, digits)
    print(movie.relative_to(root), file=out)
    return movie
