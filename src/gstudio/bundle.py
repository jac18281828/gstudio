"""List the project files a worker needs and bring a worker's copy up to date.

usage: manifest(root), update(root, wanted, fetch)

The list is every file under the root except hidden ones, renders/, build/frames/ and __pycache__.
A symbolic link to a file travels as the file; a link to a directory is left out. fetch returns
a file as it is now, or None once it is gone.
"""

import hashlib
import os
import re
import shutil
from collections.abc import Callable
from pathlib import Path, PurePosixPath

from gstudio.errors import GstudioError

LEFT_OUT = ("renders", "build/frames")
CACHE_NAME = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9_.-]*-[0-9a-f]{8}")


def digest(path: Path) -> str:
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def project_files(root: Path) -> list[str]:
    found = []
    for directory, names, files in os.walk(root):
        here = Path(directory).relative_to(root)
        names[:] = [
            name
            for name in names
            if not name.startswith(".")
            and name != "__pycache__"
            and (here / name).as_posix() not in LEFT_OUT
        ]
        found += [
            (here / name).as_posix()
            for name in files
            if not name.startswith(".") and (root / here / name).is_file()
        ]
    return sorted(found)


def manifest(root: Path) -> dict[str, dict]:
    entries = {}
    for name in project_files(root):
        path = root / name
        try:
            status = path.stat()
            content = digest(path)
        except FileNotFoundError:
            continue
        entries[name] = {
            "sha256": content,
            "mtime": status.st_mtime_ns,
            "executable": bool(status.st_mode & 0o100),
        }
    return entries


def inside(name: str) -> PurePosixPath:
    path = PurePosixPath(name)
    if path.is_absolute() or not path.parts or ".." in path.parts or "\0" in name:
        raise GstudioError(f'"{name}" is outside the project')
    return path


def update(
    root: Path, wanted: dict[str, dict], fetch: Callable[[str], bytes | None]
) -> tuple[int, int]:
    for name in wanted:
        inside(name)
    root.mkdir(parents=True, exist_ok=True)
    for name in set(project_files(root)) - set(wanted):
        (root / name).unlink()
    count = size = 0
    for name, entry in wanted.items():
        path = root / name
        if not path.is_file() or digest(path) != entry["sha256"]:
            data = fetch(name)
            if data is None:
                path.unlink(missing_ok=True)
                continue
            if path.is_dir():
                shutil.rmtree(path)
            path.parent.mkdir(parents=True, exist_ok=True)
            partial = path.with_name(f".{path.name}.partial")
            partial.write_bytes(data)
            partial.replace(path)
            count += 1
            size += len(data)
        path.chmod(0o755 if entry["executable"] else 0o644)
        os.utime(path, ns=(entry["mtime"], entry["mtime"]))
    return count, size
