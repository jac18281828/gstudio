"""Render frames for another Mac's gstudio render --farm.

usage: work(host, jobs, environ, out, verbose), clean_cache(environ, out)

The worker dials out and opens no port. It keeps a copy of each project it renders for in its cache
directory and removes one when the machine that renders runs gstudio farm clean. It runs a frame's
steps before its render command, once for all its slots, and stops when a step or a render command
fails. SIGHUP and SIGTERM stop it as Ctrl-C does, and its commands with it.
"""

import fcntl
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from stat import S_ISDIR
from typing import IO, TextIO

from gstudio.bundle import CACHE_NAME, inside, update
from gstudio.errors import GstudioError
from gstudio.output import shown_on_failure
from gstudio.steps import CommandFailed, StepCall, Steps, drop_all
from gstudio.wire import (
    BEAT,
    PATIENCE,
    SILENCE,
    WORKER,
    Channel,
    Lost,
    WrongKey,
    check_key,
    farm_port,
    host_name,
    key_path,
    open_channel,
    read_key,
    save_key,
)

RETRY = 2.0
LOCK_NAME = re.compile(rf"\.{CACHE_NAME.pattern}\.lock")


def cache_directory(environ: Mapping[str, str]) -> Path:
    home = Path(environ.get("HOME") or Path.home())
    return home / ("Library/Caches" if sys.platform == "darwin" else ".cache") / "gstudio"


def full_name(host: str) -> str:
    return host if "." in host or host == "localhost" else f"{host}.local"


@contextmanager
def alone(cache: Path, name: str) -> Iterator[None]:
    cache.mkdir(parents=True, exist_ok=True)
    with open(cache / f".{name}.lock", "a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise GstudioError(f"{name} is in use by another gstudio here") from error
        yield


def remove(path: Path) -> int:
    if path.is_symlink() or not path.is_dir():
        size = path.lstat().st_size
        path.unlink()
        return size
    states = [file.lstat() for file in path.rglob("*")]
    size = sum(state.st_size for state in states if not S_ISDIR(state.st_mode))
    shutil.rmtree(path)
    return size


def remove_copy(cache: Path, name: str) -> int:
    with alone(cache, name):
        return remove(cache / name)


def clean_cache(environ: Mapping[str, str], out: TextIO) -> None:
    cache = cache_directory(environ)
    found = [
        path
        for path in (sorted(cache.iterdir()) if cache.is_dir() else [])
        if not LOCK_NAME.fullmatch(path.name)
    ]
    kept = []
    for path in found:
        try:
            if CACHE_NAME.fullmatch(path.name):
                size = remove_copy(cache, path.name)
            else:
                size = remove(path)
        except GstudioError as error:
            kept.append(str(error))
        except OSError as error:
            kept.append(f"{path.name}: {error}")
        else:
            print(f"removed {path} ({size / 1e6:.0f} MB)", file=out)
    if kept:
        raise GstudioError("; ".join(kept))
    if not found:
        print(f"nothing to remove in {cache}", file=out)


class Absent(Lost):
    """No render is listening."""


def connect(host: str, port: int) -> socket.socket:
    failure: Exception = OSError("no address")
    try:
        found = socket.getaddrinfo(host, port, socket.AF_INET, socket.SOCK_STREAM)
        for *_, address in found:
            try:
                return socket.create_connection(address, timeout=SILENCE)
            except OSError as error:
                failure = error
    except OSError as error:
        failure = error
    raise Absent(str(failure))


def stop_command(process: subprocess.Popen) -> None:
    try:
        os.killpg(process.pid, signal.SIGTERM)
        process.wait(5)
    except ProcessLookupError:
        process.wait()
    except BaseException as error:
        os.killpg(process.pid, signal.SIGKILL)
        process.wait()
        if not isinstance(error, subprocess.TimeoutExpired):
            raise


class Heartbeat:
    def __init__(self, channel: Channel):
        self.channel = channel
        self.sent = time.monotonic()

    def __call__(self) -> None:
        if time.monotonic() - self.sent >= BEAT:
            self.channel.send({"beat": True})
            self.sent = time.monotonic()


class Worker:
    def __init__(
        self,
        host: str,
        jobs: int,
        environ: Mapping[str, str],
        out: TextIO,
        verbose: bool = False,
    ):
        self.host = full_name(host)
        self.port = farm_port(environ)
        self.jobs = jobs
        self.environ = environ
        self.cache = cache_directory(environ)
        self.out = out
        self.verbose = verbose
        self.leaving = threading.Event()
        self.failure: Exception | None = None
        self.key = read_key(environ)
        self.saved = self.key is not None
        if self.key is None:
            self.key = self.ask()

    def ask(self) -> bytes:
        try:
            text = input(f"key that gstudio render --farm printed on {self.host}: ")
        except EOFError as error:
            raise GstudioError(f"no key: put it in {key_path(self.environ)}") from error
        return check_key(text.strip(), "that")

    def say(self, text: str) -> None:
        print(f"worker: {text}", file=self.out, flush=True)

    def dial(self, sync: bool) -> Channel:
        connection = connect(self.host, self.port)
        try:
            hello = {"host": host_name(), "sync": sync, "cleans": True, "steps": True}
            channel = open_channel(connection, self.key, WORKER, hello)
        except BaseException:
            connection.close()
            raise
        if not self.saved:
            save_key(self.environ, self.key)
            self.saved = True
        return channel

    def session(self) -> None:
        with self.dial(sync=True) as channel:
            welcome = self.answer(channel, PATIENCE)
            name = f"{welcome['name']}-{welcome['id']}"
            if not CACHE_NAME.fullmatch(name):
                raise GstudioError(f'"{name}" is not a project name')
            if "clean" in welcome:
                self.clean(channel, name)
                return
            with alone(self.cache, name):
                root = self.cache / name
                self.sync(channel, root, welcome)
                self.serve_all(channel, root)

    def clean(self, channel: Channel, name: str) -> None:
        try:
            (self.cache / name).lstat()
            size = remove_copy(self.cache, name)
        except FileNotFoundError:
            channel.send({"removed": None})
        except (GstudioError, OSError) as error:
            self.say(f"kept {name}: {error}")
            channel.send({"failed": str(error)})
        else:
            self.say(f"removed {name} ({size / 1e6:.0f} MB)")
            channel.send({"removed": size})
        while "over" not in channel.receive():
            pass

    def answer(self, channel: Channel, patience: float | None = None) -> dict:
        message = channel.receive(patience)
        if "refused" in message:
            raise GstudioError(f"{self.host} {message['refused']}")
        return message

    def sync(self, channel: Channel, root: Path, welcome: dict) -> None:
        def fetch(path: str) -> bytes | None:
            channel.send({"get": path})
            return None if self.answer(channel).get("gone") else channel.receive_bytes()

        count, size = update(root, welcome["files"], fetch)
        channel.send({"get": None})
        channel.receive()
        for left in ("build/frames", "renders"):
            shutil.rmtree(root / left, ignore_errors=True)
        drop_all(root)
        self.say(f"{welcome['name']}: fetched {count} files, {size / 1e6:.0f} MB; ready")

    def serve_all(self, channel: Channel, root: Path) -> None:
        self.steps = Steps(root, self.verbose)
        others = [
            threading.Thread(target=self.guard, args=(self.join, root))
            for _ in range(self.jobs - 1)
        ]
        for thread in others:
            thread.start()
        try:
            self.serve(channel, root)
        except BaseException:
            self.leaving.set()
            raise
        finally:
            for thread in others:
                thread.join()

    def guard(self, target, *args) -> None:
        try:
            target(*args)
        except Lost:
            pass
        except Exception as error:
            self.failure = self.failure or error
            self.leaving.set()

    def join(self, root: Path) -> None:
        with self.dial(sync=False) as channel:
            self.serve(channel, root)

    def serve(self, channel: Channel, root: Path) -> None:
        channel.send({"ready": True})
        while not self.leaving.is_set():
            message = channel.receive()
            if "over" in message:
                return
            if "frame" in message:
                self.render(channel, root, message)

    def make_steps(self, root: Path, frame: int, calls: list[StepCall], beat: Heartbeat) -> None:
        def waiting() -> None:
            if self.leaving.is_set():
                raise Lost("the worker is stopping")
            beat()

        def run(command: str, output: IO[bytes] | None) -> int:
            return self.run(root, command, beat, output)

        for call in calls:
            self.steps.make(call, frame, run, waiting)

    def render(self, channel: Channel, root: Path, job: dict) -> None:
        source, output = root / inside(job["input"]), root / inside(job["output"])
        calls = [StepCall.received(step) for step in job.get("steps", [])]
        for path in (source, output):
            path.parent.mkdir(parents=True, exist_ok=True)
        output.unlink(missing_ok=True)
        source.write_text(job["text"])
        started = time.monotonic()
        beat = Heartbeat(channel)
        try:
            self.make_steps(root, job["frame"], calls, beat)
            with shown_on_failure(self.verbose) as printed:
                code = self.run(root, job["command"], beat, printed)
                seconds = time.monotonic() - started
                if code != 0:
                    raise CommandFailed(job["frame"], f"the render command exited {code}")
                if not output.is_file():
                    raise CommandFailed(job["frame"], "the render command wrote no PNG")
        except CommandFailed as error:
            channel.send({"failed": error.why})
            raise
        data = output.read_bytes()
        channel.send({"seconds": seconds})
        channel.send_bytes(data)
        output.unlink()
        for path in source.parent.glob(f"{source.name.removesuffix('.pending.rib')}.*"):
            path.unlink()
        self.say(f"frame {job['frame']}  {seconds:.1f} s")

    def run(self, root: Path, command: str, beat: Heartbeat, output: IO[bytes] | None) -> int:
        beat()
        shell = ["/bin/sh", "-c", command]
        process = subprocess.Popen(
            shell, cwd=root, start_new_session=True, stdout=output, stderr=output
        )
        try:
            while True:
                try:
                    return process.wait(0.25)
                except subprocess.TimeoutExpired:
                    pass
                if self.leaving.is_set():
                    raise Lost("the worker is stopping")
                beat()
        finally:
            if process.returncode is None:
                stop_command(process)

    def work(self) -> None:
        waiting = False
        while True:
            if not waiting:
                self.say(f"waiting for a render on {self.host}")
                waiting = True
            self.leaving.clear()
            try:
                self.session()
                waiting = False
            except Absent:
                pass
            except WrongKey as error:
                hint = f"; replace {key_path(self.environ)}" if self.saved else ""
                raise GstudioError(f"{self.host} has another key{hint}") from error
            except Lost as error:
                self.say(f"lost {self.host}: {error}")
                waiting = False
            if self.failure:
                raise self.failure
            time.sleep(RETRY)


def work(
    host: str, jobs: int, environ: Mapping[str, str], out: TextIO, verbose: bool = False
) -> None:
    for number in (signal.SIGHUP, signal.SIGTERM):
        if signal.getsignal(number) != signal.SIG_IGN:
            signal.signal(number, signal.default_int_handler)
    try:
        Worker(host, jobs, environ, out, verbose).work()
    except KeyboardInterrupt:
        print("worker: stopped", file=out, flush=True)
