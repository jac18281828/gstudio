"""Report each rendered frame with the time it took and when the last frame should finish.

usage: Progress(frames, stale, jobs, out).report(frame, seconds)
"""

import time
from typing import TextIO


def duration(seconds: float) -> str:
    minutes, secs = divmod(round(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"


class Progress:
    def __init__(self, frames: int, stale: int, jobs: int, out: TextIO):
        self.frames = frames
        self.stale = stale
        self.jobs = jobs
        self.out = out
        self.started = time.monotonic()
        self.durations: list[float] = []

    def report(self, frame: int, seconds: float) -> None:
        self.durations.append(seconds)
        remaining = max(self.stale - len(self.durations), 0)
        mean = sum(self.durations) / len(self.durations)
        left = mean * remaining / max(1, min(self.jobs, remaining))
        done = self.frames - remaining
        eta = time.strftime("%a %H:%M", time.localtime(time.time() + left))
        print(
            f"frame {frame}  {done}/{self.frames} done  {seconds:.1f} s"
            f"  elapsed {duration(time.monotonic() - self.started)}"
            f"  left {duration(left)}  ETA {eta}",
            file=self.out,
            flush=True,
        )
