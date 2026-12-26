"""Read and check an animation's channel file, and compute each frame's context."""

import json
import math
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

from gstudio.errors import GstudioError

TOP_KEYS = ("description", "fps", "seconds", "channels")
CHANNEL_KEYS = ("from", "to")
MATH_NAMES = (
    "sin",
    "cos",
    "tan",
    "asin",
    "acos",
    "atan",
    "atan2",
    "sqrt",
    "hypot",
    "radians",
    "degrees",
    "pi",
)
TIMELINE_NAMES = (
    "frame",
    "time",
    "fps",
    "frames",
    "seconds",
    "lerp",
    "clamp",
    "smoothstep",
) + MATH_NAMES
JINJA_GLOBALS = ("range", "dict", "namespace", "cycler", "joiner", "lipsum")
RESERVED_NAMES = frozenset(TIMELINE_NAMES + JINJA_GLOBALS)


def lerp(a, b, u):
    return a + (b - a) * u


def clamp(x, lo, hi):
    return min(max(x, lo), hi)


def smoothstep(e0, e1, x):
    t = clamp((x - e0) / (e1 - e0), 0, 1)
    return t * t * (3 - 2 * t)


def is_integer(value):
    return isinstance(value, int) and not isinstance(value, bool)


def is_number(value):
    return is_integer(value) or isinstance(value, float)


def is_finite_number(value):
    return is_number(value) and math.isfinite(value)


@dataclass(frozen=True)
class Animation:
    fps: int
    seconds: int | float
    frames: int
    channels: dict[str, tuple[Fraction, Fraction]]
    description: str | None = None

    def length(self) -> str:
        return f"{self.frames} frames, {self.fps} fps, {self.seconds} s"

    def context(self, frame: int) -> dict:
        names = {
            "frame": frame,
            "time": (frame - 1) / self.fps,
            "fps": self.fps,
            "frames": self.frames,
            "seconds": self.seconds,
            "lerp": lerp,
            "clamp": clamp,
            "smoothstep": smoothstep,
        }
        names.update({name: getattr(math, name) for name in MATH_NAMES})
        for name, (start, end) in self.channels.items():
            names[name] = float(start + (end - start) * (frame - 1) / self.frames)
        return names


def reject_constant(token):
    raise ValueError(f"{token} is not a JSON number")


def load_animation(path: Path) -> Animation:
    try:
        with open(path) as f:
            data = json.load(f, parse_constant=reject_constant)
    except (OSError, ValueError) as error:
        raise GstudioError(f"{path}: {error}") from error
    if not isinstance(data, dict):
        raise GstudioError(f"{path}: an animation is a JSON object")
    for key in data:
        if key not in TOP_KEYS:
            raise GstudioError(f'{path}: unknown key "{key}"')
    description = data.get("description")
    if "description" in data and not isinstance(description, str):
        raise GstudioError(f'{path}: "description" is a string')
    fps = data.get("fps")
    if not is_integer(fps) or fps < 1:
        raise GstudioError(f'{path}: "fps" is a positive integer')
    seconds = data.get("seconds")
    if not is_finite_number(seconds) or seconds <= 0:
        raise GstudioError(f'{path}: "seconds" is a positive finite number')
    frames = fps * Fraction(str(seconds))
    if frames.denominator != 1:
        raise GstudioError(f'{path}: "fps" times "seconds" is {frames}, not a whole frame count')
    return Animation(
        fps=fps,
        seconds=seconds,
        frames=int(frames),
        channels=load_channels(path, data.get("channels", {})),
        description=description,
    )


def load_channels(path, channels):
    if not isinstance(channels, dict):
        raise GstudioError(f'{path}: "channels" maps names to {{"from", "to"}}')
    loaded = {}
    for name, channel in channels.items():
        if not name.isidentifier():
            raise GstudioError(f'{path}: channel "{name}" is not a Python identifier')
        if name in RESERVED_NAMES:
            raise GstudioError(f'{path}: channel "{name}" is a name the template already reads')
        if not isinstance(channel, dict):
            raise GstudioError(f'{path}: channel "{name}" is {{"from", "to"}}')
        for key in channel:
            if key not in CHANNEL_KEYS:
                raise GstudioError(f'{path}: channel "{name}" has unknown key "{key}"')
        for key in CHANNEL_KEYS:
            if not is_finite_number(channel.get(key)):
                raise GstudioError(f'{path}: channel "{name}" needs a finite number "{key}"')
        loaded[name] = (Fraction(str(channel["from"])), Fraction(str(channel["to"])))
    return loaded
