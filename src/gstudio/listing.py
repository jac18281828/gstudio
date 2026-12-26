"""List the animations a project can render, each as the command that renders it.

usage: listing(root, environ, out)
"""

from collections.abc import Mapping
from pathlib import Path
from typing import TextIO

from gstudio.errors import GstudioError
from gstudio.project import CONFIG_FILE
from gstudio.render import ANIMATION_NAME, load_shot


def animation_names(root: Path) -> list[str]:
    anims = root / "anims"
    if not anims.is_dir():
        return []
    return sorted(
        path.name
        for path in anims.iterdir()
        if path.is_dir() and ANIMATION_NAME.fullmatch(path.name)
    )


def describe(root: Path, name: str, environ: Mapping[str, str]) -> str:
    try:
        animation = load_shot(root, name, environ).animation
    except (GstudioError, OSError) as error:
        return f"cannot render: {' '.join(str(error).split())}"
    return f"{animation.frames} frames, {animation.fps} fps, {animation.seconds} s"


def listing(root: Path, environ: Mapping[str, str], out: TextIO) -> None:
    names = animation_names(root)
    if not names:
        print(
            f"no animations here: run gstudio from a project's root, which holds {CONFIG_FILE} "
            "and anims/NAME/",
            file=out,
        )
        return
    width = max(map(len, names))
    print("this project's animations:", file=out)
    for name in names:
        print(f"  gstudio render {name:<{width}}  {describe(root, name, environ)}", file=out)
