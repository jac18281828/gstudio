"""Read and check an animation's channel file, and compute each frame's context."""

import json
import math
import re
from bisect import bisect_right
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

from gstudio.errors import GstudioError

TOP_KEYS = ("description", "fps", "seconds", "channels")
CHANNEL_KEYS = ("from", "to")
KEYED_KEYS = ("keys", "hold")
CHANNEL_SHAPE = '{"from", "to"} or {"keys"}'
TIME = re.compile(r"-?(0|[1-9][0-9]*)(\.[0-9]+)?")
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


def is_nonblank_string(value):
    return isinstance(value, str) and bool(value.strip())


@dataclass(frozen=True)
class Blend:
    start: str
    end: str
    mix: float


@dataclass(frozen=True)
class Keys:
    times: tuple[Fraction, ...]
    values: tuple[Fraction, ...] | tuple[str, ...]
    hold: bool

    @property
    def named(self) -> bool:
        return isinstance(self.values[0], str)

    def at(self, time: Fraction) -> float | Blend:
        after = bisect_right(self.times, time)
        first, second = max(after - 1, 0), min(after, len(self.times) - 1)
        start, end = self.values[first], self.values[second]
        mix = Fraction(0)
        if first != second and not self.hold:
            mix = (time - self.times[first]) / (self.times[second] - self.times[first])
        if mix == 0 or start == end:
            end, mix = start, Fraction(0)
        if self.named:
            return Blend(start, end, float(mix))
        return float(start + (end - start) * mix)


@dataclass(frozen=True)
class Animation:
    fps: int
    seconds: int | float
    frames: int
    channels: dict[str, tuple[Fraction, Fraction] | Keys]
    description: str | None = None

    def length(self) -> str:
        return f"{self.frames} frames, {self.fps} fps, {self.seconds} s"

    def named(self, name: str) -> bool:
        channel = self.channels[name]
        return isinstance(channel, Keys) and channel.named

    def value(self, name: str, frame: int) -> float | Blend:
        channel = self.channels[name]
        if isinstance(channel, Keys):
            return channel.at(Fraction(frame - 1, self.fps))
        start, end = channel
        return float(start + (end - start) * (frame - 1) / self.frames)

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
        for name in self.channels:
            if not self.named(name):
                names[name] = self.value(name, frame)
        return names


def reject_constant(token):
    raise ValueError(f"{token} is not a JSON number")


class JsonObject(dict):
    repeated: str | None = None


def json_object(pairs):
    loaded = JsonObject()
    for key, value in pairs:
        if key in loaded:
            loaded.repeated = key
        loaded[key] = value
    return loaded


def load_animation(path: Path) -> Animation:
    try:
        with open(path) as f:
            data = json.load(f, parse_constant=reject_constant, object_pairs_hook=json_object)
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
        channels=load_channels(path, data.get("channels", {}), Fraction(str(seconds))),
        description=description,
    )


def load_keys(where: str, channel: dict, seconds: Fraction) -> Keys:
    for key in channel:
        if key in CHANNEL_KEYS:
            raise GstudioError(f'{where} mixes "{key}" with keys: it is {CHANNEL_SHAPE}')
        if key not in KEYED_KEYS:
            raise GstudioError(f'{where} has unknown key "{key}"')
    hold = channel.get("hold", False)
    if not isinstance(hold, bool):
        raise GstudioError(f'{where}: "hold" is true or false')
    keys = channel.get("keys")
    if not isinstance(keys, dict) or not keys:
        raise GstudioError(f'{where}: "keys" is an object of times to values, with at least one')
    if isinstance(keys, JsonObject) and keys.repeated is not None:
        raise GstudioError(f'{where} gives the time "{keys.repeated}" twice')
    values = {}
    for text, value in keys.items():
        if not TIME.fullmatch(text) or not 0 <= Fraction(text) <= seconds:
            raise GstudioError(f'{where}: "{text}" is not a time from 0 to "seconds"')
        if Fraction(text) in values:
            raise GstudioError(f'{where} gives the time "{text}" twice')
        values[Fraction(text)] = value
    times = tuple(sorted(values))
    ordered = tuple(values[time] for time in times)
    if all(map(is_finite_number, ordered)):
        ordered = tuple(Fraction(str(value)) for value in ordered)
    elif not all(map(is_nonblank_string, ordered)):
        raise GstudioError(f"{where}: its values are all finite numbers or all non-blank strings")
    return Keys(times, ordered, hold)


def load_channels(path, channels, seconds: Fraction):
    if not isinstance(channels, dict):
        raise GstudioError(f'{path}: "channels" maps names to {CHANNEL_SHAPE}')
    loaded = {}
    for name, channel in channels.items():
        if not name.isidentifier():
            raise GstudioError(f'{path}: channel "{name}" is not a Python identifier')
        if name in RESERVED_NAMES:
            raise GstudioError(f'{path}: channel "{name}" is a name the template already reads')
        if not isinstance(channel, dict):
            raise GstudioError(f'{path}: channel "{name}" is {CHANNEL_SHAPE}')
        if any(key in channel for key in KEYED_KEYS):
            loaded[name] = load_keys(f'{path}: channel "{name}"', channel, seconds)
            continue
        for key in channel:
            if key not in CHANNEL_KEYS:
                raise GstudioError(f'{path}: channel "{name}" has unknown key "{key}"')
        for key in CHANNEL_KEYS:
            if not is_finite_number(channel.get(key)):
                raise GstudioError(f'{path}: channel "{name}" needs a finite number "{key}"')
        loaded[name] = (Fraction(str(channel["from"])), Fraction(str(channel["to"])))
    return loaded
