"""Share a render's frames with the workers that dial in.

usage: with Farm(environ, out) as farm: render(root, name, environ, out, jobs, farm)

Local threads and one thread per worker slot take frames from the same queue. Only the main thread
records a frame. A frame whose worker is lost or fails goes back to the front of the queue.
"""

import hashlib
import socket
import threading
from collections import Counter, deque
from collections.abc import Callable, Mapping
from multiprocessing import AuthenticationError
from multiprocessing.connection import Connection, Listener
from pathlib import Path
from queue import SimpleQueue
from typing import TextIO

from gstudio.bundle import manifest
from gstudio.errors import GstudioError
from gstudio.render import Frame, prepare_frame, render_frame
from gstudio.wire import (
    BEAT,
    PROTOCOL,
    Lost,
    farm_port,
    host_name,
    key_path,
    new_key,
    read_key,
    receive,
    receive_bytes,
    save_key,
    send,
    send_bytes,
)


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
        self.files: dict[str, dict] = {}
        self.listener: Listener | None = None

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

    def open(self, root: Path) -> None:
        self.root = root.resolve()
        self.port = farm_port(self.environ)
        key = read_key(self.environ)
        if key is None:
            text = new_key()
            key = save_key(self.environ, text)
            self.say(f"new key {text}; each worker asks for it once")
        self.files = manifest(root)
        try:
            self.listener = Listener(("0.0.0.0", self.port), backlog=8, authkey=key)
        except OSError as error:
            raise GstudioError(f"cannot listen on port {self.port}: {error.strerror}") from error
        size = sum(entry["size"] for entry in self.files.values()) / 1e6
        self.say(f"{len(self.files)} project files, {size:.0f} MB; key in {key_path(self.environ)}")
        self.say(f"waiting for workers: gstudio worker {host_name()}")
        threading.Thread(target=self.accept, daemon=True).start()

    def accept(self) -> None:
        while not self.work.stopped:
            try:
                connection = self.listener.accept()
            except AuthenticationError:
                self.say("refused a worker with the wrong key")
            except (OSError, EOFError):
                continue
            else:
                threading.Thread(target=self.serve, args=(connection,), daemon=True).start()

    def serve(self, connection: Connection) -> None:
        host = "a worker"
        with connection:
            try:
                hello = receive(connection)
                host = str(hello.get("host"))
                if hello.get("protocol") != PROTOCOL:
                    send(connection, {"refused": "another version of gstudio"})
                    self.say(f"refused {host}: another version of gstudio")
                    return
                self.welcome(connection)
                self.slots += 1
                self.say(f"{host} joined")
                try:
                    self.feed(connection, host)
                finally:
                    self.slots -= 1
            except Lost as error:
                if not self.work.over():
                    self.say(f"{host} left: {error}")

    def welcome(self, connection: Connection) -> None:
        place = f"{socket.gethostname()}:{self.root}"
        send(
            connection,
            {
                "name": self.root.name,
                "id": hashlib.sha256(place.encode()).hexdigest()[:8],
                "files": self.files,
            },
        )
        while (message := receive(connection, 600)).get("get") is not None:
            name = message["get"]
            if name not in self.files:
                raise Lost(f"asked for {name}")
            try:
                data = (self.root / name).read_bytes()
            except OSError as error:
                raise Lost(f"{name}: {error.strerror}") from error
            send_bytes(connection, data)

    def feed(self, connection: Connection, host: str) -> None:
        while not self.work.over():
            frame = self.work.take(BEAT)
            if frame is None:
                if self.work.stopped:
                    break
                send(connection, {"wait": True})
                continue
            try:
                seconds = self.render_remotely(connection, frame)
            except BaseException:
                self.work.give_back(frame)
                raise
            self.rendered[host] += 1
            self.work.results.put((frame, seconds))
        send(connection, {"over": True})

    def render_remotely(self, connection: Connection, frame: Frame) -> float:
        prepare_frame(self.root, frame)
        send(
            connection,
            {
                "frame": frame.number,
                "command": frame.command,
                "input": frame.pending.as_posix(),
                "output": frame.png.as_posix(),
                "text": frame.text.decode(),
            },
        )
        while "beat" in (message := receive(connection)):
            pass
        if "failed" in message:
            raise Lost(f"frame {frame.number}: {message['failed']}")
        seconds = message.get("seconds")
        if not isinstance(seconds, int | float):
            raise Lost("sent no time for its frame")
        data = receive_bytes(connection)
        partial = self.root / frame.stem.with_suffix(".partial.png")
        partial.write_bytes(data)
        partial.replace(self.root / frame.png)
        return float(seconds)

    def render_here(self) -> None:
        while frame := self.work.take():
            try:
                outcome = render_frame(self.root, frame)
            except Exception as error:
                outcome = error
            self.work.results.put((frame, outcome))

    def render(
        self, frames: list[Frame], jobs: int, finished: Callable[[Frame, float], None]
    ) -> None:
        work = self.work
        work.load(frames)
        threads = [threading.Thread(target=self.render_here) for _ in range(jobs)]
        for thread in threads:
            thread.start()
        failure = None
        try:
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
