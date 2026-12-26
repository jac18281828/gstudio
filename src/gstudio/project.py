"""Read a project's gstudio.json and expand its render and step commands for one frame."""

import json
import re
import shlex
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from gstudio.animation import RESERVED_NAMES, is_nonblank_string
from gstudio.errors import GstudioError

CONFIG_FILE = "gstudio.json"
KEYS = ("render", "template", "parameters", "reads", "steps")
FRAME_FIELDS = ("input", "output", "frame", "name")
STEP_KEYS = ("name", "run", "reads")
STEP_FIELDS = ("output", "frame", "name")
STEP_NAME = re.compile(r"[a-z][a-z0-9_]*")
TAKEN_NAMES = RESERVED_NAMES | set(FRAME_FIELDS)
CHANNEL_FIELDS = ("from", "to", "mix")
PARAMETER_NAME = re.compile(r"[A-Z][A-Z0-9_]*")
TOKEN = re.compile(r"\{\{|\}\}|\{([^{}]*)\}|(?P<stray>[{}])|[^{}]+")


@dataclass(frozen=True)
class Placeholder:
    name: str


Parts = tuple[str | Placeholder, ...]


def placeholders(parts: Parts) -> set[str]:
    return {part.name for part in parts if isinstance(part, Placeholder)}


def expand(parts: Parts, values: Mapping[str, str]) -> str:
    return "".join(values[part.name] if isinstance(part, Placeholder) else part for part in parts)


def quoted(parts: Parts, values: Mapping[str, str]) -> str:
    return "".join(
        shlex.quote(values[part.name]) if isinstance(part, Placeholder) else part for part in parts
    )


def channel_reference(name: str) -> tuple[str, str | None] | None:
    base, dot, field = name.partition(".")
    if not base.isidentifier() or (dot and field not in CHANNEL_FIELDS):
        return None
    return base, field if dot else None


@dataclass(frozen=True)
class Step:
    name: str
    run: Parts
    reads: tuple[Parts, ...] = ()

    def placeholders(self) -> set[str]:
        return placeholders(self.run).union(*map(placeholders, self.reads))


@dataclass(frozen=True)
class Project:
    command: Parts
    template: str
    parameters: dict[str, str]
    steps: tuple[Step, ...] = ()
    reads: tuple[str, ...] = ()

    def command_line(
        self,
        input: Path,
        output: Path,
        frame: int,
        name: str,
        outputs: Mapping[str, str] | None = None,
    ) -> str:
        values = {
            **self.parameters,
            **(outputs or {}),
            "input": str(input),
            "output": str(output),
            "frame": str(frame),
            "name": name,
        }
        return quoted(self.command, values)


def fail(message: str) -> GstudioError:
    return GstudioError(f"{CONFIG_FILE}: {message}")


def parse_command(text: str, label: str = '"render"') -> Parts:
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
                f'{label}: "{token}" at column {match.start() + 1} is not a placeholder; '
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


def check_reads(value, label: str) -> tuple[Parts, ...]:
    if not isinstance(value, list) or not all(map(is_nonblank_string, value)):
        raise fail(f"{label} is a list of paths, each a non-blank string")
    return tuple(parse_command(entry, label) for entry in value)


def check_step_placeholder(
    where: str, name: str, parameters: Mapping, names: list[str], index: int
) -> None:
    if name in STEP_FIELDS or name in parameters:
        return
    if name in names:
        if names.index(name) >= index:
            raise fail(f"{where}: {{{name}}} names a step that does not run before this one")
        return
    reference = channel_reference(name)
    if reference is None or reference[0] in RESERVED_NAMES or reference[0] in (*names, "output"):
        raise fail(f"{where}: unknown placeholder {{{name}}}")


def check_step_name(entry, names: list[str]) -> str:
    if not isinstance(entry, dict):
        raise fail('"steps": a step is an object with "name", "run" and "reads"')
    for key in entry:
        if key not in STEP_KEYS:
            raise fail(f'"steps": unknown key "{key}"')
    name = entry.get("name")
    if not isinstance(name, str) or not STEP_NAME.fullmatch(name):
        raise fail(f'"steps": a "name" matches {STEP_NAME.pattern}, not {json.dumps(name)}')
    if name in TAKEN_NAMES:
        raise fail(f'step "{name}" takes a name gstudio already uses')
    if name in names:
        raise fail(f'two steps are named "{name}"')
    return name


def check_step(entry: dict, parameters: Mapping, names: list[str], index: int) -> Step:
    label = f'step "{names[index]}"'
    if not is_nonblank_string(entry.get("run")):
        raise fail(f'{label}: "run" is a non-blank string, the command that runs the step')
    run = parse_command(entry["run"], f'{label}: "run"')
    if "output" not in placeholders(run):
        raise fail(f'{label}: "run" never names {{output}}')
    for name in sorted(placeholders(run)):
        check_step_placeholder(f'{label}: "run"', name, parameters, names, index)
    reads = check_reads(entry.get("reads", []), f'{label}: "reads"')
    for name in sorted(set().union(*map(placeholders, reads))):
        if name == "output":
            raise fail(f'{label}: "reads": {{output}} is what the step writes')
        if name in names[:index]:
            raise fail(f'{label}: "reads": {{{name}}} is already part of the hash')
        check_step_placeholder(f'{label}: "reads"', name, parameters, names, index)
    return Step(names[index], run, reads)


def check_steps(value, parameters: Mapping) -> tuple[Step, ...]:
    if not isinstance(value, list):
        raise fail('"steps" is a list of steps')
    names: list[str] = []
    for entry in value:
        names.append(check_step_name(entry, names))
    return tuple(check_step(entry, parameters, names, index) for index, entry in enumerate(value))


def check_project_reads(value, parameters: Mapping[str, str]) -> tuple[str, ...]:
    reads = check_reads(value, '"reads"')
    for name in sorted(set().union(*map(placeholders, reads))):
        if name not in parameters:
            raise fail(f'"reads": unknown placeholder {{{name}}}: it takes the parameters only')
    return tuple(expand(parts, parameters) for parts in reads)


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
    steps = check_steps(data.get("steps", []), declared)
    command = parse_command(data["render"])
    used = placeholders(command)
    unknown = sorted(used - set(FRAME_FIELDS) - set(declared) - {step.name for step in steps})
    if unknown:
        raise fail(f'"render": unknown placeholder {{{unknown[0]}}}')
    used |= {name.partition(".")[0] for step in steps for name in step.placeholders()}
    unused = [name for name in declared if name not in used]
    if unused:
        raise fail(f'parameter "{unused[0]}" is never used in "render" or a step')
    parameters = {name: environ.get(name, default) for name, default in declared.items()}
    reads = check_project_reads(data.get("reads", []), parameters)
    return Project(
        command=command, template=template, parameters=parameters, steps=steps, reads=reads
    )
