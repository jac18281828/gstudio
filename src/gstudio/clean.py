"""Clean an animation: remove its frames, records, step outputs and partial movies."""

import re
from collections.abc import Callable
from pathlib import Path
from typing import TextIO

from gstudio.errors import GstudioError
from gstudio.render import check_name
from gstudio.steps import count_files, discard, outputs_of, prune


def stale_files(directory: Path, pattern: re.Pattern[str]) -> list[Path]:
    if not directory.is_dir():
        return []
    return sorted(
        entry
        for entry in directory.iterdir()
        if pattern.fullmatch(entry.name) and (entry.is_symlink() or entry.is_file())
    )


def remove(root: Path, path: Path, removal: Callable[[Path], None]) -> None:
    try:
        removal(root / path)
    except OSError as error:
        raise GstudioError(f"cannot remove {path}: {error.strerror or error}") from error


def remove_if_empty(root: Path, directory: Path) -> None:
    target = root / directory
    if target.is_symlink() or not target.is_dir() or any(target.iterdir()):
        return
    remove(root, directory, Path.rmdir)


def clean(root: Path, name: str, out: TextIO) -> None:
    check_name(name)
    stem = re.escape(name)
    renders = Path("renders") / name
    targets = [
        (
            Path("build") / "frames",
            re.compile(rf"{stem}_f[0-9]+(\.pending\.rib|\.rib|\.cmd|\.reads|\.time)"),
        ),
        (renders / "frames", re.compile(rf"{stem}_f[0-9]+\.png")),
        (renders, re.compile(rf"\.{stem}_v[0-9]+\.partial\.(mp4|avif)")),
    ]
    removed = 0
    for directory, pattern in targets:
        for entry in stale_files(root / directory, pattern):
            remove(root, directory / entry.name, Path.unlink)
            removed += 1
    remove_if_empty(root, renders / "frames")
    if outputs := outputs_of(root, name):
        removed += count_files(root / outputs)
        prune(root, name, set())
        remove(root, outputs, discard)
    print(f"{name}: removed {removed} files", file=out)
