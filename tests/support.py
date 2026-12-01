import io
import json
import os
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
renderer, rib = sys.argv[2], sys.argv[3]
with open(rib) as f:
    text = f.read()
display = re.search(r'^Display "([^"]+)"', text, re.M).group(1)
with open(os.path.join(here, "calls.log"), "a") as f:
    entry = {{"rib": rib, "display": display, "renderer": renderer, "text": text}}
    f.write(json.dumps(entry) + "\\n")


def chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


def png(width, height, pixel):
    raw = b"".join(b"\\0" + bytes(pixel) * width for _ in range(height))
    header = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    body = chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")
    return b"\\x89PNG\\r\\n\\x1a\\n" + body


os.makedirs(os.path.dirname(display), exist_ok=True)
frame = int(re.search(r"_f(\\d+)\\.png$", display).group(1))
if frame in config.get("fail_frames", []):
    with open(display, "wb") as f:
        f.write(b"partial")
    sys.exit(3)
with open(display, "wb") as f:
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
        self.gman = self.tools / "gman"
        self.gman.write_text(STUB.format(python=sys.executable))
        self.gman.chmod(self.gman.stat().st_mode | stat.S_IXUSR)
        self.configure_stub()

    def configure_stub(self, size=(8, 8), pixel=(200, 100, 50, 255), fail_frames=()):
        (self.tools / "stub.json").write_text(
            json.dumps({"size": size, "pixel": pixel, "fail_frames": list(fail_frames)})
        )

    def write_anim(self, name="spin", template=TEMPLATE, anim=ANIM):
        directory = self.root / "anims" / name
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "shot.ribt").write_text(template)
        (directory / "anim.json").write_text(json.dumps(anim))

    def render(self, name="spin", renderer="gmanraytracer", gman=None):
        out = io.StringIO()
        movie = render(self.root, name, str(gman or self.gman), renderer, out)
        return movie, out.getvalue()

    def run_gstudio(self, *args, **env):
        base = {key: value for key, value in os.environ.items() if key not in ("GMAN", "RENDERER")}
        return subprocess.run(
            [sys.executable, "-I", "-c", "import sys, gstudio; sys.exit(gstudio.main())", *args],
            cwd=self.root,
            env={**base, "GMAN": str(self.gman), **env},
            capture_output=True,
            text=True,
        )

    def calls(self):
        log = self.tools / "calls.log"
        if not log.exists():
            return []
        return [json.loads(line) for line in log.read_text().splitlines()]

    def frame_numbers(self, calls):
        return [int(call["display"].rsplit("_f", 1)[1][:-4]) for call in calls]
