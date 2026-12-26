"""Share a render's frames with the workers that dial in.

usage: with Farm(environ, out) as farm: render(root, name, environ, out, jobs, farm)

Local threads and one thread per worker slot take frames from the same queue. Only the main thread
records a frame. A frame whose worker is lost or fails goes back to the front of the queue. A render
with steps refuses a worker that cannot run them.
"""

import hashlib
import math
import socket
import threading
import time
from collections import Counter, deque
from collections.abc import Callable, Mapping
from pathlib import Path
from queue import SimpleQueue
from typing import NoReturn, TextIO

from gstudio.bundle import CACHE_NAME, manifest
from gstudio.errors import GstudioError
from gstudio.render import Frame, prepare_frame, render_frame
from gstudio.steps import Steps
from gstudio.wire import (
    BEAT,
    PATIENCE,
    RENDER,
    Channel,
    Lost,
    WrongKey,
    farm_port,
    host_name,
    key_path,
    new_key,
    open_channel,
    read_key,
    save_key,
)

STRANGERS = 32


class Work:
    def __init__(self):
        self.changed = threading.Condition()
        self.frames: deque[Frame] = deque()
        self.running = 0
        self.loaded = False
        self.stopped = False
        self.results: SimpleQueue = SimpleQueue()

    def load(self, frames: list[Frame]) -> None:
        with self.changed:
            self.frames.extend(frames)
            self.loaded = True
            self.changed.notify_all()

    def over(self) -> bool:
        with self.changed:
            return self.stopped and not self.running or self.finished()

    def finished(self) -> bool:
        return self.loaded and not self.frames and not self.running

    def take(self, seconds: float | None = None) -> Frame | None:
        with self.changed:
            self.changed.wait_for(
                lambda: self.stopped or (self.loaded and self.frames) or self.finished(), seconds
            )
            if self.stopped or not self.loaded or not self.frames:
                return None
            self.running += 1
            return self.frames.popleft()

    def give_back(self, frame: Frame) -> None:
        with self.changed:
            self.frames.appendleft(frame)
            self.running -= 1
            self.changed.notify_all()
        self.results.put(None)

    def settle(self) -> None:
        with self.changed:
            self.running -= 1
            self.changed.notify_all()

    def stop(self) -> None:
        with self.changed:
            self.stopped = True
            self.changed.notify_all()


class Farm:
    def __init__(self, environ: Mapping[str, str], out: TextIO):
        self.environ = environ
        self.out = out
        self.work = Work()
        self.slots = 0
        self.rendered: Counter[str] = Counter()
        self.root = Path()
        self.key = b""
        self.port = 0
        self.strangers = threading.BoundedSemaphore(STRANGERS)
        self.listener: socket.socket | None = None
        self.needs_steps = False

    def __enter__(self) -> "Farm":
        return self

    def __exit__(self, *_) -> None:
        self.work.stop()
        if self.listener:
            self.wake()
            self.listener.close()

    def say(self, text: str) -> None:
        print(f"farm: {text}", file=self.out, flush=True)

    def wake(self) -> None:
        try:
            socket.create_connection(("127.0.0.1", self.port), timeout=1).close()
        except OSError:
            pass

    def open(self, root: Path, needs_steps: bool = False) -> None:
        self.root = root.resolve()
        self.needs_steps = needs_steps
        if not CACHE_NAME.fullmatch("{name}-{id}".format(**self.identity())):
            raise GstudioError(
                f'the farm needs a project directory named with a-z, A-Z, 0-9, "_", "-" and ".", '
                f'and no "." first, not "{self.root.name}"'
            )
        self.port = farm_port(self.environ)
        self.key = self.find_key()
        try:
            self.listener = socket.create_server(("0.0.0.0", self.port), backlog=16)
        except OSError as error:
            raise GstudioError(f"cannot listen on port {self.port}: {error.strerror}") from error
        self.announce()
        threading.Thread(target=self.accept, daemon=True).start()

    def find_key(self) -> bytes:
        key = read_key(self.environ)
        if key is None:
            key = new_key()
            save_key(self.environ, key)
            self.say(f"new key {key.decode()}; each worker asks for it once")
        return key

    def announce(self) -> None:
        self.say(f"waiting for workers: gstudio worker {host_name()}")
        self.say(f"their key is in {key_path(self.environ)}")

    def accept(self) -> None:
        while not self.work.stopped:
            try:
                connection, _ = self.listener.accept()
            except OSError:
                time.sleep(0.1)
                continue
            if self.strangers.acquire(blocking=False):
                threading.Thread(target=self.serve, args=(connection,), daemon=True).start()
            else:
                connection.close()

    def serve(self, connection: socket.socket) -> None:
        host = "a worker"
        with connection:
            try:
                try:
                    hello = {"host": host_name()}
                    channel = open_channel(connection, self.key, RENDER, hello)
                finally:
                    self.strangers.release()
                host = str(channel.peer.get("host"))
                self.attend(channel, host)
            except WrongKey:
                self.say("refused a worker with the wrong key")
            except (Lost, GstudioError, OSError) as error:
                if not self.work.over():
                    self.say(f"{host} left: {error}")

    def attend(self, channel: Channel, host: str) -> None:
        if self.needs_steps and not channel.peer.get("steps"):
            channel.send({"refused": "renders with steps: install a newer gstudio here"})
            self.say(f"refused {host}: it runs an older gstudio, which runs no steps")
            return
        if channel.peer.get("sync"):
            self.welcome(channel)
        channel.receive(PATIENCE)
        self.count(1)
        self.say(f"{host} joined")
        try:
            self.feed(channel, host)
        finally:
            self.count(-1)

    def count(self, change: int) -> None:
        with self.work.changed:
            self.slots += change

    def identity(self) -> dict:
        place = f"{socket.gethostname()}:{self.root}"
        return {"name": self.root.name, "id": hashlib.sha256(place.encode()).hexdigest()[:8]}

    def welcome(self, channel: Channel) -> None:
        try:
            files = manifest(self.root)
        except OSError as error:
            self.refuse(channel, error)
        channel.send({**self.identity(), "files": files})
        while (name := channel.receive(PATIENCE).get("get")) is not None:
            if name not in files:
                raise Lost(f"asked for {name}")
            try:
                data = (self.root / name).read_bytes()
            except FileNotFoundError:
                channel.send({"gone": True})
            except OSError as error:
                self.refuse(channel, error)
            else:
                channel.send({"gone": False})
                channel.send_bytes(data)
        channel.send({"synced": True})

    def refuse(self, channel: Channel, error: OSError) -> NoReturn:
        why = f"cannot read {error.filename}: {error.strerror}"
        channel.send({"refused": why})
        raise Lost(why) from error

    def feed(self, channel: Channel, host: str) -> None:
        while not self.work.over():
            frame = self.work.take(BEAT)
            if frame is None:
                if self.work.stopped:
                    break
                channel.send({"wait": True})
                continue
            try:
                seconds = self.render_remotely(channel, frame)
            except BaseException:
                self.work.give_back(frame)
                raise
            self.rendered[host] += 1
            self.work.results.put((frame, seconds))
        channel.send({"over": True})

    def render_remotely(self, channel: Channel, frame: Frame) -> float:
        prepare_frame(self.root, frame)
        channel.send(
            {
                "frame": frame.number,
                "command": frame.command,
                "input": frame.pending.as_posix(),
                "output": frame.png.as_posix(),
                "text": frame.text.decode(),
                "steps": [call.message() for call in frame.steps],
            },
        )
        while "beat" in (message := channel.receive()):
            pass
        if "failed" in message:
            raise Lost(f"frame {frame.number}: {message['failed']}")
        seconds = message.get("seconds")
        if not isinstance(seconds, int | float) or not 0 <= seconds < math.inf:
            raise Lost("sent no time for its frame")
        data = channel.receive_bytes()
        partial = self.root / frame.stem.with_suffix(".partial.png")
        partial.write_bytes(data)
        partial.replace(self.root / frame.png)
        return float(seconds)

    def render_here(self, steps: Steps) -> None:
        while frame := self.work.take():
            try:
                outcome = render_frame(self.root, frame, steps)
            except Exception as error:
                outcome = error
            self.work.results.put((frame, outcome))

    def render(
        self,
        frames: list[Frame],
        jobs: int,
        finished: Callable[[Frame, float], None],
        steps: Steps,
    ) -> None:
        work = self.work
        work.load(frames)
        threads = [threading.Thread(target=self.render_here, args=(steps,)) for _ in range(jobs)]
        for thread in threads:
            thread.start()
        failure = None
        try:
            with steps.halted_by_an_interrupt():
                while not work.over():
                    result = work.results.get()
                    if result is None:
                        continue
                    frame, outcome = result
                    try:
                        if isinstance(outcome, Exception):
                            raise outcome
                        finished(frame, outcome)
                    except Exception as error:
                        failure = failure or error
                        work.stop()
                    work.settle()
        finally:
            work.stop()
            for thread in threads:
                thread.join()
        if failure:
            raise failure
        shares = ", ".join(f"{host} {count}" for host, count in sorted(self.rendered.items()))
        self.say(f"frames rendered by workers: {shares or 'none'}")
