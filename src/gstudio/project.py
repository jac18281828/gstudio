"""Read a project's gstudio.json and expand its render command for one frame."""

import json
import re
import shlex
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from gstudio.errors import GstudioError

CONFIG_FILE = "gstudio.json"
KEYS = ("render", "template", "parameters")
FRAME_FIELDS = ("input", "output", "frame", "name")
PARAMETER_NAME = re.compile(r"[A-Z][A-Z0-9_]*")
TOKEN = re.compile(r"\{\{|\}\}|\{([^{}]*)\}|(?P<stray>[{}])|[^{}]+")


@dataclass(frozen=True)
class Placeholder:
    name: str


@dataclass(frozen=True)
class Project:
    command: tuple[str | Placeholder, ...]
    template: str
    parameters: dict[str, str]

    def command_line(self, input: Path, output: Path, frame: int, name: str) -> str:
        values = {
            **self.parameters,
            "input": str(input),
            "output": str(output),
            "frame": str(frame),
            "name": name,
        }
        return "".join(
            shlex.quote(values[part.name]) if isinstance(part, Placeholder) else part
            for part in self.command
        )


def fail(message: str) -> GstudioError:
    return GstudioError(f"{CONFIG_FILE}: {message}")


def is_nonblank_string(value) -> bool:
    return isinstance(value, str) and bool(value.strip())


def parse_command(text: str) -> tuple[str | Placeholder, ...]:
    parts: list[str | Placeholder] = []
    for match in TOKEN.finditer(text):
        token = match.group()
        if token == "{{":
            parts.append("{")
        elif token == "}}":
            parts.append("}")
        elif match.group(1) is not None:
            parts.append(Placeholder(match.group(1)))
        elif match.group("stray"):
            raise fail(
                f'"render": "{token}" at column {match.start() + 1} is not a placeholder; '
                "write {{ or }} for a brace"
            )
        else:
            parts.append(token)
    return tuple(parts)


def check_template(value) -> str:
    if not is_nonblank_string(value):
        raise fail('"template" is a non-blank string naming a file in anims/NAME/')
    if "/" in value or "\0" in value or value in (".", ".."):
        raise fail(f'"template" is one path component, not "{value}"')
    return value


def check_parameters(value) -> dict[str, str]:
    if not isinstance(value, dict):
        raise fail('"parameters" maps names to string defaults')
    for name, default in value.items():
        if not PARAMETER_NAME.fullmatch(name):
            raise fail(f'parameter "{name}" does not match {PARAMETER_NAME.pattern}')
        if not isinstance(default, str):
            raise fail(f'parameter "{name}" has a default that is not a string')
    return dict(value)


def read_config(root: Path) -> dict:
    try:
        with open(root / CONFIG_FILE) as f:
            data = json.load(f)
    except FileNotFoundError as error:
        raise fail("not found in the project root; it names the render command") from error
    except (OSError, ValueError) as error:
        raise fail(getattr(error, "strerror", None) or str(error)) from error
    if not isinstance(data, dict):
        raise fail("a project is a JSON object")
    for key in data:
        if key not in KEYS:
            raise fail(f'unknown key "{key}"')
    return data


def load_project(root: Path, environ: Mapping[str, str]) -> Project:
    data = read_config(root)
    if not is_nonblank_string(data.get("render")):
        raise fail('"render" is a non-blank string, the command that renders one frame')
    template = check_template(data.get("template"))
    declared = check_parameters(data.get("parameters", {}))
    command = parse_command(data["render"])
    used = {part.name for part in command if isinstance(part, Placeholder)}
    unknown = sorted(used - set(FRAME_FIELDS) - set(declared))
    if unknown:
        raise fail(f'"render": unknown placeholder {{{unknown[0]}}}')
    unused = [name for name in declared if name not in used]
    if unused:
        raise fail(f'parameter "{unused[0]}" is never used in "render"')
    parameters = {name: environ.get(name, default) for name, default in declared.items()}
    return Project(command=command, template=template, parameters=parameters)
