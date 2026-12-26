"""Have the workers waiting for this machine remove their copies of a project.

usage: farm_clean(root, environ, out)

It listens where render --farm does, for WINDOW seconds, since a waiting worker dials every few
seconds. A worker's copy of any other project stays. It is an error if no worker answers or a worker
keeps its copy.
"""

import threading
import time
from collections.abc import Mapping
from pathlib import Path
from typing import TextIO

from gstudio.errors import GstudioError
from gstudio.farm import Farm
from gstudio.wire import BEAT, PATIENCE, Channel, Lost, host_name, key_path, read_key

WINDOW = 10.0
GRACE = 5.0


class FarmClean(Farm):
    def __init__(self, environ: Mapping[str, str], out: TextIO):
        super().__init__(environ, out)
        self.changed = threading.Condition()
        self.cleaning: set[Channel] = set()
        self.attached: set[Channel] = set()
        self.closing = threading.Event()
        self.answers: dict[tuple[str, str], bool] = {}
        self.lost: set[str] = set()

    def find_key(self) -> bytes:
        key = read_key(self.environ)
        if key is None:
            raise GstudioError(f"no farm key in {key_path(self.environ)}: no worker has joined")
        return key

    def announce(self) -> None:
        self.say(f"asking workers to remove {self.root.name}, for {WINDOW:.0f} s")

    def attend(self, channel: Channel, host: str) -> None:
        if not channel.peer.get("sync"):
            return
        if not channel.peer.get("cleans"):
            self.record(host, False, "runs an older gstudio: run gstudio worker clean there")
            return
        with self.changed:
            if self.closing.is_set():
                return
            self.attached.add(channel)
            self.cleaning.add(channel)
        try:
            self.clean(channel, host)
            self.leave(self.cleaning, channel)
            while not self.closing.wait(BEAT):
                channel.send({"wait": True})
            channel.send({"over": True})
        finally:
            self.leave(self.cleaning, channel)
            self.leave(self.attached, channel)

    def leave(self, group: set[Channel], channel: Channel) -> None:
        with self.changed:
            group.discard(channel)
            self.changed.notify_all()

    def clean(self, channel: Channel, host: str) -> None:
        project = self.root.name
        try:
            channel.send({"clean": True, **self.identity()})
            answer = channel.receive(PATIENCE)
        except Lost:
            with self.changed:
                self.lost.add(host)
            raise
        if "failed" in answer:
            self.record(host, False, f"kept {project}: {answer['failed']}")
        elif isinstance(size := answer.get("removed"), int):
            self.record(host, True, f"removed {project} ({size / 1e6:.0f} MB)")
        else:
            self.record(host, True, f"had no copy of {project}")

    def record(self, host: str, done: bool, text: str) -> None:
        with self.changed:
            self.lost.discard(host)
            if (host, text) in self.answers:
                return
            self.answers[host, text] = done
        self.say(f"{host} {text}")

    def run(self) -> None:
        time.sleep(WINDOW)
        with self.changed:
            self.changed.wait_for(lambda: not self.cleaning)
            self.closing.set()
            self.changed.wait_for(lambda: not self.attached, GRACE)
            kept = self.lost | {host for (host, _), done in self.answers.items() if not done}
            heard = bool(self.answers or self.lost)
        if not heard:
            raise GstudioError(f"no worker answered: is gstudio worker {host_name()} running?")
        if kept:
            raise GstudioError(f"not cleaned: {', '.join(sorted(kept))}")


def farm_clean(root: Path, environ: Mapping[str, str], out: TextIO) -> None:
    if not (root / "gstudio.json").is_file():
        raise GstudioError("gstudio.json: no such file: run gstudio from the project's root")
    with FarmClean(environ, out) as farm:
        farm.open(root)
        farm.run()
