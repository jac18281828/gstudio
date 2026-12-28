import json
import os
import shutil
import stat
import subprocess
import unittest
from unittest import mock

from support import ANIM, ProjectCase
from test_render import luma

RED_LUMA_IN_BT709 = 63
FOREVER = 2**63 - 1


def streams(path):
    entries = (
        "stream=codec_name,pix_fmt,width,height,nb_read_frames,r_frame_rate,"
        "color_range,color_space,color_transfer,color_primaries"
    )
    done = subprocess.run(
        ["ffprobe", "-v", "error", "-count_frames", "-show_entries", entries, "-of", "json", path],
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(done.stdout)["streams"]


def repeats_forever(path):
    data = path.read_bytes()
    header, edits = data.index(b"tkhd"), data.index(b"elst")
    duration = int.from_bytes(data[header + 32 : header + 40], "big")
    return duration >= FOREVER and data[edits + 7] & 1 == 1


class LoopTest(ProjectCase):
    def setUp(self):
        super().setUp()
        self.configure_stub(size=(128, 64), pixel=(255, 0, 0, 255))
        self.write_anim()

    def names(self):
        return sorted(path.name for path in (self.root / "renders/spin").glob("*_v*"))

    def loop(self, *args):
        done = self.run_gstudio("render", "--loop", *args, "spin")
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        return done.stdout.splitlines()

    def with_ffmpeg(self, script):
        fake = self.tools / "ffmpeg"
        fake.write_text(f'#!/bin/sh\nreal={shutil.which("ffmpeg")}\n{script}\n')
        fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
        return {"PATH": f"{self.tools}{os.pathsep}{os.environ['PATH']}"}

    def test_a_loop_is_every_frame_at_the_animation_rate_and_repeats_forever(self):
        lines = self.loop()
        self.assertEqual(lines[-2:], ["renders/spin/spin_v001.mp4", "renders/spin/spin_v001.avif"])
        self.assertEqual(self.names(), ["spin_v001.avif", "spin_v001.mp4"])
        loop = self.root / "renders/spin/spin_v001.avif"
        self.assertEqual(
            streams(loop)[-1],
            {
                "codec_name": "av1",
                "width": 128,
                "height": 64,
                "pix_fmt": "yuv420p",
                "color_range": "tv",
                "color_space": "bt709",
                "color_transfer": "iec61966-2-1",
                "color_primaries": "bt709",
                "r_frame_rate": "4/1",
                "nb_read_frames": "8",
            },
        )
        self.assertTrue(repeats_forever(loop))

    def test_a_loop_holds_the_colours_its_tags_promise(self):
        self.loop()
        self.assertAlmostEqual(
            luma(self.root / "renders/spin/spin_v001.avif"), RED_LUMA_IN_BT709, delta=2
        )

    def test_a_loop_is_composited_over_black(self):
        self.configure_stub(size=(128, 64), pixel=(255, 255, 255, 0))
        self.loop()
        self.assertLess(luma(self.root / "renders/spin/spin_v001.avif"), 20)

    def test_a_loop_takes_the_version_of_its_movie_and_renders_no_frame_again(self):
        self.render()
        before = len(self.calls())
        self.loop()
        self.assertEqual(self.names(), ["spin_v001.mp4", "spin_v002.avif", "spin_v002.mp4"])
        (self.root / "renders/spin/spin_v002.mp4").unlink()
        self.loop()
        self.assertEqual(
            self.names(), ["spin_v001.mp4", "spin_v002.avif", "spin_v003.avif", "spin_v003.mp4"]
        )
        self.assertEqual(len(self.calls()), before)

    def test_a_farm_render_makes_a_loop_too(self):
        self.render()
        self.loop("--farm")
        self.assertEqual(self.names(), ["spin_v001.mp4", "spin_v002.avif", "spin_v002.mp4"])

    def test_a_shortened_animation_leaves_stale_frames_out_of_the_loop(self):
        self.render()
        self.write_anim(anim={**ANIM, "seconds": 1})
        self.loop()
        loop = self.root / "renders/spin/spin_v002.avif"
        self.assertEqual(streams(loop)[-1]["nb_read_frames"], "4")

    def test_without_the_option_there_is_no_loop_and_no_need_of_its_encoder(self):
        environ = self.with_ffmpeg('case "$*" in *-encoders*) exit 1;; esac; exec "$real" "$@"')
        with mock.patch.dict(os.environ, environ):
            self.render()
        self.assertEqual(self.names(), ["spin_v001.mp4"])

    def test_an_ffmpeg_without_the_encoder_stops_before_the_first_frame(self):
        done = self.run_gstudio(
            "render", "--loop", "spin", **self.with_ffmpeg("echo ' V..... libx264  H.264'")
        )
        self.assertEqual(
            (done.returncode, done.stdout, done.stderr),
            (1, "", "gstudio: --loop needs an ffmpeg with the libsvtav1 encoder\n"),
        )
        self.assertEqual(self.calls(), [])

    def test_a_failed_loop_keeps_the_movie_and_leaves_no_partial(self):
        script = (
            'case "$*" in *.partial.avif) for made; do :; done; echo half > "$made"; '
            'echo "no room" >&2; exit 7;; esac; exec "$real" "$@"'
        )
        done = self.run_gstudio("render", "--loop", "spin", **self.with_ffmpeg(script))
        self.assertEqual((done.returncode, done.stderr), (1, "gstudio: ffmpeg exited 7: no room\n"))
        self.assertEqual(done.stdout.splitlines()[-1], "renders/spin/spin_v001.mp4")
        left = sorted(path.name for path in (self.root / "renders/spin").iterdir())
        self.assertEqual(left, ["frames", "spin_v001.mp4"])


if __name__ == "__main__":
    unittest.main()
