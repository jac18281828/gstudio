import io
import json
import os
import shlex
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from gstudio.render import render

STUB = """#!{python}
import json
import os
import re
import struct
import sys
import zlib

here = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(here, "stub.json")) as f:
    config = json.load(f)
rib, output = sys.argv[1], sys.argv[2]
with open(rib) as f:
    text = f.read()
with open(os.path.join(here, "calls.log"), "a") as f:
    entry = {{"argv": sys.argv[1:], "cwd": os.getcwd(), "text": text}}
    f.write(json.dumps(entry) + "\\n")


def chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


def png(width, height, pixel):
    raw = b"".join(b"\\0" + bytes(pixel) * width for _ in range(height))
    header = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    body = chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")
    return b"\\x89PNG\\r\\n\\x1a\\n" + body


frame = int(re.search(r"_f(\\d+)\\.png$", output).group(1))
if config.get("chatter"):
    print(f"stub says {{frame}}", flush=True)
    print(f"stub warns {{frame}}", file=sys.stderr, flush=True)
if frame in config.get("fail_frames", []):
    os.makedirs(os.path.dirname(output), exist_ok=True)
    with open(output, "wb") as f:
        f.write(b"partial")
    sys.exit(3)
if frame in config.get("silent_frames", []):
    sys.exit(0)
os.makedirs(os.path.dirname(output), exist_ok=True)
with open(output, "wb") as f:
    f.write(png(*config["size"], config["pixel"]))
"""

TEMPLATE = """Format 100 100 1
Rotate ${ROT} 0 1 0
ReadArchive "../../assets/thing.rib"
"""

ANIM = {"fps": 4, "seconds": 2, "channels": {"ROT": {"from": 0, "to": 360}}}


class ProjectCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "project"
        self.root.mkdir()
        self.tools = Path(self.tmp.name) / "tools"
        self.tools.mkdir()
        self.stub = self.tools / "stub"
        self.stub.write_text(STUB.format(python=sys.executable))
        self.stub.chmod(self.stub.stat().st_mode | stat.S_IXUSR)
        self.configure_stub()

    def configure_stub(
        self,
        size=(8, 8),
        pixel=(200, 100, 50, 255),
        fail_frames=(),
        silent_frames=(),
        chatter=False,
    ):
        (self.tools / "stub.json").write_text(
            json.dumps(
                {
                    "size": size,
                    "pixel": pixel,
                    "fail_frames": list(fail_frames),
                    "silent_frames": list(silent_frames),
                    "chatter": chatter,
                }
            )
        )

    @property
    def command(self):
        return f"{shlex.quote(str(self.stub))} {{input}} {{output}}"

    def write_project(self, render=None, template="shot.ribt", parameters=None):
        config = {"render": render or self.command, "template": template}
        if parameters is not None:
            config["parameters"] = parameters
        self.write_config(config)

    def write_config(self, config):
        text = config if isinstance(config, str) else json.dumps(config)
        (self.root / "gstudio.json").write_text(text)

    def write_anim(self, name="spin", template=TEMPLATE, anim=ANIM, file="shot.ribt"):
        directory = self.root / "anims" / name
        directory.mkdir(parents=True, exist_ok=True)
        (directory / file).write_text(template)
        (directory / "anim.json").write_text(json.dumps(anim))
        if not (self.root / "gstudio.json").exists():
            self.write_project()

    def render(self, name="spin", environ=None, jobs=1):
        out = io.StringIO()
        movie = render(self.root, name, environ or {}, out, jobs)
        return movie, out.getvalue()

    def run_gstudio(self, *args, **env):
        base = {
            key: value for key, value in os.environ.items() if not key.startswith("GSTUDIO_TEST_")
        }
        return subprocess.run(
            [sys.executable, "-I", "-c", "import sys, gstudio; sys.exit(gstudio.main())", *args],
            cwd=self.root,
            env={**base, "HOME": str(self.tools), **env},
            capture_output=True,
            text=True,
        )

    def calls(self):
        log = self.tools / "calls.log"
        if not log.exists():
            return []
        return [json.loads(line) for line in log.read_text().splitlines()]

    def frame_numbers(self, calls):
        return [int(call["argv"][1].rsplit("_f", 1)[1][:-4]) for call in calls]


STEP = """#!{python}
import json
import os
import signal
import sys
import time

here = os.path.dirname(os.path.abspath(__file__))
step, *arguments, output = sys.argv[1:]
with open(os.path.join(here, "step.json")) as f:
    config = json.load(f).get(step, {{}})
with open(os.path.join(here, "steps.log"), "a") as f:
    entry = {{"step": step, "argv": arguments, "output": output, "cwd": os.getcwd()}}
    f.write(json.dumps(entry) + "\\n")
mode = config.get("mode")
if config.get("only", arguments[0] if arguments else None) not in arguments[:1]:
    mode = None
time.sleep(config.get("sleep", 0))
if mode == "silent":
    sys.exit(0)
inputs = {{}}
for argument in arguments:
    if os.path.isfile(argument):
        with open(argument) as f:
            inputs[argument] = f.read()
text = json.dumps({{"argv": arguments, "inputs": inputs}})
if config.get("directory"):
    os.mkdir(output)
    output = os.path.join(output, "made.json")
with open(output, "w") as f:
    f.write(text[: len(text) // 2])
    f.flush()
    time.sleep(config.get("linger", 0))
    if mode == "kill":
        os.kill(os.getpid(), signal.SIGKILL)
    if mode == "fail":
        sys.exit(2)
    f.write(text[len(text) // 2 :])
"""

POSES = ("walk_a", "walk_b", "walk_c", "walk_d", "walk_e", "walk_f")

WALK_KEYS = {
    "0": "walk_a",
    "0.2": "walk_b",
    "0.4": "walk_c",
    "0.6": "walk_d",
    "0.8": "walk_e",
    "1": "walk_f",
    "1.2": "walk_a",
}

WALK_TEMPLATE = """Format 100 100 1
Display "${output}" "file" "rgba"
ReadArchive "../../${pose}"
"""


class StepCase(ProjectCase):
    keys = WALK_KEYS
    seconds = 1.2

    def setUp(self):
        super().setUp()
        self.step_stub = self.tools / "step"
        self.step_stub.write_text(STEP.format(python=sys.executable))
        self.step_stub.chmod(self.step_stub.stat().st_mode | stat.S_IXUSR)
        self.configure_steps()

    def configure_steps(self, **steps):
        (self.tools / "step.json").write_text(json.dumps(steps))

    def step_run(self, name, arguments=""):
        return f"{shlex.quote(str(self.step_stub))} {name} {arguments} {{output}}"

    @property
    def pose_step(self):
        return {
            "name": "pose",
            "run": self.step_run("pose", "{POSE.from} {POSE.to} {POSE.mix}"),
            "reads": ["poses/{POSE.from}.json", "poses/{POSE.to}.json"],
        }

    def step_project(self, *steps, **changes):
        config = {"render": self.command, "template": "shot.ribt", "steps": list(steps)}
        config.update(changes)
        self.write_config(config)

    def write_poses(self, *names, text="{}"):
        (self.root / "poses").mkdir(exist_ok=True)
        for name in names or POSES:
            (self.root / "poses" / f"{name}.json").write_text(text)

    def write_walk(self, name="walk", template=WALK_TEMPLATE, **channel):
        pose = {"keys": self.keys, **channel}
        anim = {"fps": 20, "seconds": self.seconds, "channels": {"POSE": pose}}
        self.write_anim(name, template=template, anim=anim)

    def walk(self, **channel):
        self.write_poses()
        self.step_project(self.pose_step)
        self.write_walk(**channel)

    def step_calls(self, step=None):
        log = self.tools / "steps.log"
        lines = log.read_text().splitlines() if log.exists() else []
        calls = [json.loads(line) for line in lines]
        return [call for call in calls if step in (None, call["step"])]

    def read_by(self, frame, name="walk"):
        record = (self.root / f"build/frames/{name}_f{frame:04d}.rib").read_text()
        path = record.split('ReadArchive "../../')[1].split('"')[0]
        return path, json.loads((self.root / path).read_text())

    def outputs(self, name="walk"):
        home = self.root / "build/steps" / name
        return sorted(
            path.relative_to(self.root).as_posix() for path in home.glob("*/*") if home.is_dir()
        )
