"""The Jinja2 dialect a shot template is written in, configured and never extended."""

import math
import re
from decimal import Decimal
from pathlib import Path

from jinja2 import StrictUndefined, TemplateError, meta
from jinja2.sandbox import ImmutableSandboxedEnvironment

from gstudio.animation import is_number
from gstudio.errors import GstudioError

SIGNIFICANT_DIGITS = 12
WHITESPACE_CONTROL = re.compile(r"\$\{-|-\}")
LINE_BREAK = re.compile(r"\r\n|\r|\n")


def format_number(value):
    if isinstance(value, int):
        return str(value)
    if not math.isfinite(value):
        raise GstudioError(f"{value} is not a number RIB can hold")
    text = format(Decimal(f"{value:.{SIGNIFICANT_DIGITS}g}"), "f")
    return "0" if text == "-0" else text


def format_value(value):
    if not is_number(value):
        return value
    return format_number(value)


def build_environment():
    return ImmutableSandboxedEnvironment(
        variable_start_string="${",
        variable_end_string="}",
        block_start_string="{%",
        block_end_string="%}",
        comment_start_string="{#",
        comment_end_string="#}",
        line_statement_prefix="%",
        keep_trailing_newline=True,
        autoescape=False,
        undefined=StrictUndefined,
        finalize=format_value,
        loader=None,
    )


def template_line(error, filename):
    line = getattr(error, "lineno", None)
    traceback = error.__traceback__
    while traceback is not None:
        if traceback.tb_frame.f_code.co_filename == filename:
            line = traceback.tb_lineno
        traceback = traceback.tb_next
    return line


def reject_whitespace_control(source, label):
    for number, line in enumerate(LINE_BREAK.split(source), start=1):
        found = WHITESPACE_CONTROL.search(line)
        if found:
            raise GstudioError(
                f'{label}:{number}: "{found.group()}" is whitespace control, not a sign; '
                "write ${ -x } for a negative"
            )


def describe(error, filename):
    message = " ".join(str(getattr(error, "message", None) or error).split())
    line = template_line(error, filename)
    where = filename if line is None else f"{filename}:{line}"
    return f"{where}: {message}"


class ShotTemplate:
    def __init__(self, path: Path, label: str):
        self.label = label
        self.environment = build_environment()
        try:
            source = path.read_text()
            reject_whitespace_control(source, label)
            self.syntax = self.environment.parse(source, label, label)
            code = self.environment.compile(self.syntax, label, label)
            self.template = self.environment.template_class.from_code(
                self.environment, code, self.environment.make_globals(None)
            )
        except (OSError, UnicodeError) as error:
            raise GstudioError(f"{label}: {error}") from error
        except TemplateError as error:
            raise GstudioError(describe(error, label)) from error

    def names(self) -> set[str]:
        return meta.find_undeclared_variables(self.syntax)

    def render(self, context: dict) -> str:
        try:
            return self.template.render(context)
        except Exception as error:
            raise GstudioError(describe(error, self.label)) from error
