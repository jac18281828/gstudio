"""Name each step's output by what made it, make it once on this machine and prune what is old.

usage: calls = plan_calls(project.steps, values, animation, Hashes(root))
Steps(root).make(call, frame); prune(root, animation, {every call's output}); drop_all(root)

An output is build/steps/NAME/<step>/<16 hex digits>. The digits hash the expanded command and the
path and content of each file the step reads. make runs the command with {output} at a temporary
path beside the final one and renames it there only when the command succeeds. An output that goes
is renamed away before it is deleted. Whatever has a final name is therefore whole.
"""

import hashlib
import json
import os
import secrets
import shlex
import shutil
import subprocess
import threading
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import IO

from gstudio.bundle import digest, files_at, inside
from gstudio.errors import GstudioError, Interrupted
from gstudio.output import shown_on_failure
from gstudio.project import Parts, Placeholder, Step, expand, quoted

OUTPUTS = Path("build") / "steps"
OUTPUT = Placeholder("output")
PARTIAL = ".partial"
POLL = 0.25

Run = Callable[[str, IO[bytes] | None], int]


@dataclass(frozen=True)
class StepCall:
    name: str
    run: tuple[str, ...]
    output: str

    def message(self) -> dict:
        return {"name": self.name, "run": list(self.run), "output": self.output}

    @classmethod
    def received(cls, message: dict) -> "StepCall":
        output = inside(message["output"]).as_posix()
        return cls(message["name"], tuple(message["run"]), output)


class CommandFailed(GstudioError):
    def __init__(self, frame: int, why: str):
        super().__init__(f"frame {frame}: {why}")
        self.frame, self.why = frame, why


class Hashes:
    def __init__(self, root: Path):
        self.root = root
        self.found: dict[str, list[str]] = {}
        self.digests: dict[str, str] = {}

    def of(self, entries: Iterable[str], reader: str) -> list[tuple[str, str]]:
        names = sorted({name for entry in entries for name in self.files(entry, reader)})
        for name in names:
            if name not in self.digests:
                try:
                    self.digests[name] = digest(self.root / name)
                except OSError as error:
                    raise GstudioError(
                        f'{reader}: cannot read "{name}": {error.strerror}'
                    ) from error
        return [(name, self.digests[name]) for name in names]

    def files(self, entry: str, reader: str) -> list[str]:
        if entry not in self.found:
            path = PurePosixPath(entry)
            if path.is_absolute() or ".." in path.parts or "\0" in entry:
                raise GstudioError(f'{reader}: "{entry}" is outside the project')
            self.found[entry] = files_at(self.root, path) if entry else []
        if not self.found[entry]:
            raise GstudioError(f'{reader}: "{entry}" matches no file in the project')
        return self.found[entry]


def split_at_output(run: Parts, values: Mapping[str, str]) -> tuple[str, ...]:
    marks = [index for index, part in enumerate(run) if part == OUTPUT]
    spans = zip([-1, *marks], [*marks, len(run)], strict=True)
    return tuple(quoted(run[start + 1 : end], values) for start, end in spans)


def hash_of(value) -> str:
    return hashlib.sha256(json.dumps(value).encode()).hexdigest()


def plan_calls(
    steps: tuple[Step, ...], values: Mapping[str, str], name: str, hashes: Hashes
) -> tuple[StepCall, ...]:
    values = dict(values)
    calls = []
    for step in steps:
        run = split_at_output(step.run, values)
        read = hashes.of((expand(entry, values) for entry in step.reads), f'step "{step.name}"')
        output = (OUTPUTS / name / step.name / hash_of([run, read])[:16]).as_posix()
        values[step.name] = output
        calls.append(StepCall(step.name, run, output))
    return tuple(calls)


def partial_of(path: str) -> str:
    return f"{path}.{secrets.token_hex(4)}{PARTIAL}"


def retire(path: Path) -> Path:
    return path if path.name.endswith(PARTIAL) else path.rename(partial_of(str(path)))


def discard(path: Path) -> None:
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(retire(path))
    elif os.path.lexists(path):
        path.unlink()


class Steps:
    def __init__(self, root: Path, verbose: bool = False):
        self.root = root
        self.verbose = verbose
        self.changed = threading.Condition()
        self.running: set[str] = set()
        self.failed: dict[str, CommandFailed] = {}
        self.halted = threading.Event()

    @contextmanager
    def halted_by_an_interrupt(self) -> Iterator[None]:
        try:
            yield
        except BaseException:
            self.halted.set()
            raise

    def shell(self, command: str, output: IO[bytes] | None) -> int:
        shell = ["/bin/sh", "-c", command]
        return subprocess.run(shell, cwd=self.root, stdout=output, stderr=output).returncode

    def make(
        self,
        call: StepCall,
        frame: int,
        run: Run | None = None,
        waiting: Callable[[], None] = lambda: None,
    ) -> None:
        while True:
            waiting()
            with self.changed:
                if self.halted.is_set():
                    raise Interrupted("interrupted")
                if call.output not in self.running:
                    if (self.root / call.output).exists():
                        return
                    if failure := self.failed.get(call.output):
                        raise CommandFailed(failure.frame, failure.why)
                    self.running.add(call.output)
                    break
                self.changed.wait(POLL)
        try:
            self.build(call, frame, run or self.shell)
        except CommandFailed as error:
            with self.changed:
                self.failed[call.output] = error
            raise
        finally:
            with self.changed:
                self.running.discard(call.output)
                self.changed.notify_all()

    def build(self, call: StepCall, frame: int, run: Run) -> None:
        final = self.root / call.output
        partial = partial_of(call.output)
        try:
            final.parent.mkdir(parents=True, exist_ok=True)
            with shown_on_failure(self.verbose) as output:
                code = run(shlex.quote(partial).join(call.run), output)
                if self.halted.is_set():
                    raise Interrupted("interrupted")
                if code != 0:
                    raise CommandFailed(frame, f"the {call.name} step exited {code}")
                if not (self.root / partial).exists():
                    raise CommandFailed(frame, f"the {call.name} step wrote no {call.output}")
            try:
                os.replace(self.root / partial, final)
            except OSError:
                if not final.exists():
                    raise
        except OSError as error:
            raise CommandFailed(frame, f"the {call.name} step failed: {error}") from error
        finally:
            with suppress(OSError):
                discard(self.root / partial)


def outputs_of(root: Path, name: str) -> Path | None:
    home = OUTPUTS / name
    if (root / OUTPUTS).is_symlink() or not ((root / home).is_symlink() or (root / home).exists()):
        return None
    return home


def count_files(path: Path) -> int:
    if path.is_symlink() or not path.is_dir():
        return 1
    return sum(
        len(files) + sum((Path(directory) / name).is_symlink() for name in names)
        for directory, names, files in os.walk(path)
    )


def prune(root: Path, name: str, keep: set[str]) -> None:
    home = outputs_of(root, name)
    if home is None or (root / home).is_symlink() or not (root / home).is_dir():
        return
    kept_directories = {PurePosixPath(output).parent.as_posix() for output in keep}
    try:
        for entry in list((root / home).iterdir()):
            directory = (home / entry.name).as_posix()
            if directory not in kept_directories or not (entry.is_symlink() or entry.is_dir()):
                discard(entry)
            elif not entry.is_symlink():
                for output in list(entry.iterdir()):
                    if f"{directory}/{output.name}" not in keep:
                        discard(output)
    except OSError as error:
        raise GstudioError(f"cannot prune {home}: {error.strerror or error}") from error


def drop_all(root: Path) -> None:
    home = root / OUTPUTS
    if home.is_symlink():
        home.unlink()
    elif home.is_dir():
        for entry in list(home.iterdir()):
            if entry.is_symlink() or not entry.is_dir():
                entry.unlink()
            else:
                shutil.rmtree(retire(entry), ignore_errors=True)
