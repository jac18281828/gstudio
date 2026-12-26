"""List the project files a worker needs and bring a worker's copy up to date.

usage: manifest(root), update(root, wanted, fetch)

The list is every file under the root except hidden ones, renders/, build/frames/ and __pycache__.
A symbolic link to a file travels as the file; a link to a directory is left out.
"""

import hashlib
import os
from collections.abc import Callable
from pathlib import Path, PurePosixPath

from gstudio.errors import GstudioError

LEFT_OUT = ("renders", "build/frames")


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
        status = path.stat()
        entries[name] = {
            "size": status.st_size,
            "sha256": digest(path),
            "mtime": status.st_mtime_ns,
            "executable": bool(status.st_mode & 0o100),
        }
    return entries


def inside(name: str) -> PurePosixPath:
    path = PurePosixPath(name)
    if path.is_absolute() or not path.parts or ".." in path.parts or "\0" in name:
        raise GstudioError(f'"{name}" is outside the project')
    return path


def update(root: Path, wanted: dict[str, dict], fetch: Callable[[str], bytes]) -> tuple[int, int]:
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
            if hashlib.sha256(data).hexdigest() != entry["sha256"]:
                raise GstudioError(f"{name}: changed while it was being sent")
            path.parent.mkdir(parents=True, exist_ok=True)
            partial = path.with_name(f".{path.name}.partial")
            partial.write_bytes(data)
            partial.replace(path)
            count += 1
            size += len(data)
        path.chmod(0o755 if entry["executable"] else 0o644)
        os.utime(path, ns=(entry["mtime"], entry["mtime"]))
    return count, size
