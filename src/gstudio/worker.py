"""Render frames for another Mac's gstudio render --farm.

usage: work(host, jobs, environ, out)

The worker dials out and opens no port. It keeps a copy of each project it renders for in its cache
directory and stops when a render command fails.
"""

import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Mapping
from multiprocessing import AuthenticationError
from multiprocessing.connection import Client, Connection
from pathlib import Path
from typing import TextIO

from gstudio.bundle import inside, update
from gstudio.errors import GstudioError
from gstudio.wire import (
    BEAT,
    PROTOCOL,
    SILENCE,
    Lost,
    farm_port,
    host_name,
    read_key,
    receive,
    receive_bytes,
    save_key,
    send,
    send_bytes,
)

RETRY = 2.0
CACHE_NAME = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9_.-]*")


def cache_directory(environ: Mapping[str, str]) -> Path:
    home = Path(environ.get("HOME") or Path.home())
    return home / ("Library/Caches" if sys.platform == "darwin" else ".cache") / "gstudio"


def full_name(host: str) -> str:
    return host if "." in host or host == "localhost" else f"{host}.local"


def stop_command(process: subprocess.Popen) -> None:
    try:
        os.killpg(process.pid, signal.SIGTERM)
        process.wait(5)
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGKILL)
        process.wait()
    except ProcessLookupError:
        process.wait()


class Worker:
    def __init__(self, host: str, jobs: int, environ: Mapping[str, str], out: TextIO):
        self.host = full_name(host)
        self.address = (self.host, farm_port(environ))
        self.jobs = jobs
        self.cache = cache_directory(environ)
        self.out = out
        self.leaving = threading.Event()
        self.failure: Exception | None = None
        self.key = read_key(environ) or save_key(
            environ, input(f"key that gstudio render --farm printed on {host}: ").strip()
        )

    def say(self, text: str) -> None:
        print(f"worker: {text}", file=self.out, flush=True)

    def dial(self) -> tuple[Connection, dict]:
        connection = Client(self.address, authkey=self.key)
        try:
            send(connection, {"protocol": PROTOCOL, "host": host_name()})
            welcome = receive(connection)
            if "refused" in welcome:
                raise GstudioError(f"{self.host} refused: {welcome['refused']}")
            return connection, welcome
        except BaseException:
            connection.close()
            raise

    def session(self) -> None:
        connection, welcome = self.dial()
        with connection:
            name = f"{welcome['name']}-{welcome['id']}"
            if not CACHE_NAME.fullmatch(name):
                raise GstudioError(f'"{name}" is not a project name')
            root = self.cache / name

            def fetch(path: str) -> bytes:
                send(connection, {"get": path})
                return receive_bytes(connection)

            count, size = update(root, welcome["files"], fetch)
            for left in ("build/frames", "renders"):
                shutil.rmtree(root / left, ignore_errors=True)
            self.say(f"{welcome['name']}: fetched {count} files, {size / 1e6:.0f} MB; ready")
            others = [
                threading.Thread(target=self.guard, args=(self.join, root))
                for _ in range(self.jobs - 1)
            ]
            for thread in others:
                thread.start()
            try:
                self.serve(connection, root)
            except BaseException:
                self.leaving.set()
                raise
            finally:
                for thread in others:
                    thread.join()

    def guard(self, target, *args) -> None:
        try:
            target(*args)
        except (Lost, OSError, EOFError, AuthenticationError):
            pass
        except Exception as error:
            self.failure = self.failure or error
            self.leaving.set()

    def join(self, root: Path) -> None:
        connection, _ = self.dial()
        with connection:
            self.serve(connection, root)

    def serve(self, connection: Connection, root: Path) -> None:
        send(connection, {"ready": True})
        while not self.leaving.is_set():
            message = receive(connection, SILENCE)
            if "over" in message:
                return
            if "frame" in message:
                self.render(connection, root, message)

    def render(self, connection: Connection, root: Path, job: dict) -> None:
        source, output = root / inside(job["input"]), root / inside(job["output"])
        for path in (source, output):
            path.parent.mkdir(parents=True, exist_ok=True)
        output.unlink(missing_ok=True)
        source.write_text(job["text"])
        started = time.monotonic()
        code = self.run(connection, root, job["command"])
        seconds = time.monotonic() - started
        if code != 0 or not output.is_file():
            why = f"the render command exited {code}" if code else "the render command wrote no PNG"
            send(connection, {"failed": why})
            raise GstudioError(f"frame {job['frame']}: {why}")
        data = output.read_bytes()
        send(connection, {"seconds": seconds})
        send_bytes(connection, data)
        output.unlink()
        for path in source.parent.glob(f"{source.name.removesuffix('.pending.rib')}.*"):
            path.unlink()
        self.say(f"frame {job['frame']}  {seconds:.1f} s")

    def run(self, connection: Connection, root: Path, command: str) -> int:
        process = subprocess.Popen(["/bin/sh", "-c", command], cwd=root, start_new_session=True)
        beat = time.monotonic()
        try:
            while True:
                try:
                    return process.wait(0.25)
                except subprocess.TimeoutExpired:
                    pass
                if self.leaving.is_set():
                    raise Lost("the worker is stopping")
                if time.monotonic() - beat >= BEAT:
                    send(connection, {"beat": True})
                    beat = time.monotonic()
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
            except AuthenticationError as error:
                raise GstudioError(f"{self.host} has another key") from error
            except Lost as error:
                self.say(f"lost {self.host}: {error}")
                waiting = False
            except (OSError, EOFError):
                pass
            if self.failure:
                raise self.failure
            time.sleep(RETRY)


def work(host: str, jobs: int, environ: Mapping[str, str], out: TextIO) -> None:
    worker = Worker(host, jobs, environ, out)
    try:
        worker.work()
    except KeyboardInterrupt:
        worker.leaving.set()
        worker.say("stopped")
