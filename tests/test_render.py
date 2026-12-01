import json
import os
import shutil
import stat
import subprocess
import unittest
from unittest import mock

from support import ANIM, TEMPLATE, ProjectCase

from gstudio.errors import GstudioError

FRAMES = 8


def probe(movie):
    done = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-count_frames",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=codec_name,pix_fmt,width,height,r_frame_rate,nb_read_frames",
            "-of",
            "json",
            str(movie),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(done.stdout)["streams"][0]


def luma(movie):
    done = subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            str(movie),
            "-frames:v",
            "1",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "yuv420p",
            "-",
        ],
        capture_output=True,
        check=True,
    )
    return done.stdout[0]


class FrameFilesTest(ProjectCase):
    def test_frame_rib_and_png_paths_and_content(self):
        self.write_anim()
        self.render()
        rib = (self.root / "build/frames/spin_f0003.rib").read_text()
        lines = rib.splitlines()
        self.assertEqual(lines[0], 'Display "renders/spin/frames/spin_f0003.png" "file" "rgba"')
        self.assertIn("gmanraytracer", lines[1])
        self.assertEqual(
            lines[2:],
            ["Format 100 100 1", "Rotate 90 0 1 0", 'ReadArchive "../../assets/thing.rib"'],
        )
        for frame in range(1, FRAMES + 1):
            self.assertTrue((self.root / f"renders/spin/frames/spin_f{frame:04d}.png").is_file())
            self.assertTrue((self.root / f"build/frames/spin_f{frame:04d}.rib").is_file())

    def test_gman_runs_in_the_project_root_one_frame_at_a_time_in_order(self):
        self.write_anim()
        self.render()
        calls = self.calls()
        self.assertEqual(self.frame_numbers(calls), list(range(1, FRAMES + 1)))
        self.assertTrue(all(call["renderer"] == "gmanraytracer" for call in calls))

    def test_timeline_names_reach_the_template(self):
        template = "A ${frame} ${time} ${fps} ${frames} ${seconds} ${ROT}\n"
        self.write_anim(template=template)
        self.render()
        first = (self.root / "build/frames/spin_f0001.rib").read_text().splitlines()[-1]
        last = (self.root / "build/frames/spin_f0008.rib").read_text().splitlines()[-1]
        self.assertEqual(first, "A 1 0 4 8 2 0")
        self.assertEqual(last, "A 8 1.75 4 8 2 315")

    def test_rib_comments_survive_into_the_frame(self):
        self.write_anim(template="## keep ${ROT}\n% if time > 100\nx\n% endif\n")
        self.render()
        text = (self.root / "build/frames/spin_f0002.rib").read_text()
        self.assertTrue(text.endswith("## keep 45\n"))


class UpFrontErrorsTest(ProjectCase):
    def assert_fails_before_gman(self, pattern):
        with self.assertRaisesRegex(GstudioError, pattern):
            self.render()
        self.assertEqual(self.calls(), [])
        self.assertFalse((self.root / "renders").exists())

    def test_unread_channel(self):
        self.write_anim(template="Format 10 10 1\n")
        self.assert_fails_before_gman('never reads channel "ROT"')

    def test_misspelled_name_in_the_last_frame_only(self):
        template = "Rotate ${ROT} 0 1 0\n% if frame == frames\n${ roT }\n% endif\n"
        self.write_anim(template=template)
        self.assert_fails_before_gman(r"frame 8: .*shot.ribt:3: 'roT' is undefined")

    def test_whitespace_control(self):
        self.write_anim(template="Rotate ${-ROT} 0 1 0\n")
        self.assert_fails_before_gman(r"shot.ribt:1: .*whitespace control")

    def test_sandbox(self):
        self.write_anim(template="${ROT}\n${ ''.__class__.__mro__ }\n")
        self.assert_fails_before_gman("unsafe")

    def test_include(self):
        self.write_anim(template='${ROT}\n{% include "x" %}\n')
        (self.root / "anims/spin/x").write_text("INCLUDED\n")
        self.assert_fails_before_gman("no loader")

    def test_inf_names_the_frame(self):
        anim = {"fps": 4, "seconds": 2, "channels": {"A": {"from": 1, "to": 2}}}
        self.write_anim(template="${ A * 1e308 * 10 }\n", anim=anim)
        self.assert_fails_before_gman("frame 1: .*not a number")

    def test_math_error_names_the_frame_and_line(self):
        self.write_anim(template="${ROT}\n% if frame == 3\n${ sqrt(-1) }\n% endif\n")
        self.assert_fails_before_gman(r"frame 3: anims/spin/shot.ribt:3: math domain error")

    def test_missing_animation(self):
        with self.assertRaisesRegex(GstudioError, "no animation: anims/spin"):
            self.render()

    def test_bad_name(self):
        with self.assertRaisesRegex(GstudioError, "not an animation name"):
            self.render(name="../spin")


class SkipRuleTest(ProjectCase):
    def test_unchanged_rerun_calls_no_gman(self):
        self.write_anim()
        self.render()
        before = len(self.calls())
        _, output = self.render()
        self.assertEqual(len(self.calls()), before)
        self.assertIn(f"{FRAMES} frames, 0 rendered, {FRAMES} skipped", output)

    def test_changed_channel_rerenders_the_frames_it_changes(self):
        self.write_anim()
        self.render()
        before = len(self.calls())
        self.write_anim(anim={**ANIM, "channels": {"ROT": {"from": 0, "to": 180}}})
        self.render()
        self.assertEqual(self.frame_numbers(self.calls()[before:]), list(range(2, FRAMES + 1)))

    def test_changed_template_rerenders_every_frame(self):
        self.write_anim()
        self.render()
        before = len(self.calls())
        self.write_anim(template=TEMPLATE + "Sphere 1 -1 1 360\n")
        self.render()
        self.assertEqual(len(self.calls()) - before, FRAMES)

    def test_changed_frame_count_rerenders_the_frames_it_changes(self):
        self.write_anim()
        self.render()
        before = len(self.calls())
        self.write_anim(anim={**ANIM, "seconds": 4})
        self.render()
        self.assertEqual(self.frame_numbers(self.calls()[before:]), list(range(2, 17)))

    def test_changed_renderer_rerenders_every_frame(self):
        self.write_anim()
        self.render()
        before = len(self.calls())
        self.render(renderer="gmanpathtracer")
        later = self.calls()[before:]
        self.assertEqual(len(later), FRAMES)
        self.assertTrue(all(call["renderer"] == "gmanpathtracer" for call in later))

    def test_deleted_png_rerenders_that_frame(self):
        self.write_anim()
        self.render()
        before = len(self.calls())
        (self.root / "renders/spin/frames/spin_f0004.png").unlink()
        self.render()
        self.assertEqual(self.frame_numbers(self.calls()[before:]), [4])


class FailureTest(ProjectCase):
    def test_failed_gman_stops_the_run_names_the_frame_and_keeps_earlier_frames(self):
        self.write_anim()
        self.configure_stub(fail_frames=[3])
        with self.assertRaisesRegex(GstudioError, "frame 3: .*exited 3"):
            self.render()
        self.assertEqual(self.frame_numbers(self.calls()), [1, 2, 3])
        self.assertEqual(list((self.root / "renders/spin").glob("*.mp4")), [])
        self.assertTrue((self.root / "build/frames/spin_f0002.rib").is_file())

    def test_interrupted_frame_renders_again(self):
        self.write_anim()
        self.configure_stub(fail_frames=[3])
        with self.assertRaises(GstudioError):
            self.render()
        self.assertFalse((self.root / "build/frames/spin_f0003.rib").exists())
        self.assertTrue((self.root / "renders/spin/frames/spin_f0003.png").exists())
        before = len(self.calls())
        self.configure_stub()
        self.render()
        self.assertEqual(self.frame_numbers(self.calls()[before:]), [3, 4, 5, 6, 7, 8])

    def fail_a_rerender_under_a_changed_channel(self):
        self.write_anim()
        self.render()
        self.write_anim(anim={**ANIM, "channels": {"ROT": {"from": 0, "to": 180}}})
        self.configure_stub(fail_frames=[2])
        with self.assertRaisesRegex(GstudioError, "frame 2"):
            self.render()
        self.configure_stub()
        return len(self.calls())

    def test_stale_png_is_not_skipped_when_the_channel_stays_changed(self):
        before = self.fail_a_rerender_under_a_changed_channel()
        self.render()
        self.assertEqual(self.frame_numbers(self.calls()[before:]), [2, 3, 4, 5, 6, 7, 8])

    def test_stale_png_is_not_skipped_when_the_channel_is_restored(self):
        before = self.fail_a_rerender_under_a_changed_channel()
        self.write_anim()
        self.render()
        self.assertEqual(self.frame_numbers(self.calls()[before:]), [2])

    def test_gman_that_writes_no_png_cannot_reuse_a_stale_one(self):
        self.write_anim()
        self.render()
        before = len(self.calls())
        self.write_anim(template=TEMPLATE + "Sphere 1 -1 1 360\n")
        silent = self.tools / "silent"
        silent.write_text("#!/bin/sh\nexit 0\n")
        silent.chmod(silent.stat().st_mode | stat.S_IXUSR)
        with self.assertRaisesRegex(GstudioError, "frame 1: .*wrote no"):
            self.render(gman=silent)
        self.assertFalse((self.root / "renders/spin/frames/spin_f0001.png").exists())
        self.assertFalse((self.root / "build/frames/spin_f0001.rib").exists())
        self.render()
        self.assertEqual(self.frame_numbers(self.calls()[before:]), list(range(1, FRAMES + 1)))

    def test_missing_gman(self):
        self.write_anim()
        with self.assertRaisesRegex(GstudioError, "cannot run"):
            self.render(gman=self.tools / "absent")


class MovieTest(ProjectCase):
    def test_format(self):
        self.write_anim()
        self.configure_stub(size=(16, 12))
        movie, output = self.render()
        self.assertEqual(movie, self.root / "renders/spin/spin_v001.mp4")
        self.assertIn("renders/spin/spin_v001.mp4", output)
        self.assertEqual(
            probe(movie),
            {
                "codec_name": "h264",
                "width": 16,
                "height": 12,
                "pix_fmt": "yuv420p",
                "r_frame_rate": "4/1",
                "nb_read_frames": str(FRAMES),
            },
        )

    def test_a_shortened_animation_leaves_stale_frames_out_of_the_movie(self):
        self.write_anim()
        self.render()
        self.write_anim(anim={**ANIM, "seconds": 1})
        movie, _ = self.render()
        self.assertEqual(movie.name, "spin_v002.mp4")
        self.assertEqual(probe(movie)["nb_read_frames"], "4")

    def test_a_second_run_writes_the_next_version(self):
        self.write_anim()
        first, _ = self.render()
        original = first.read_bytes()
        second, _ = self.render()
        self.assertEqual(second.name, "spin_v002.mp4")
        self.assertEqual(first.read_bytes(), original)
        self.assertEqual(self.render()[0].name, "spin_v003.mp4")

    def test_version_counts_files_of_any_extension(self):
        self.write_anim()
        (self.root / "renders/spin").mkdir(parents=True)
        (self.root / "renders/spin/spin_v001.png").write_bytes(b"")
        (self.root / "renders/spin/spin_v002.exr").write_bytes(b"")
        self.assertEqual(self.render()[0].name, "spin_v003.mp4")

    def test_straight_alpha_is_composited_over_black(self):
        self.write_anim()
        self.configure_stub(pixel=(255, 255, 255, 128))
        movie, _ = self.render()
        self.assertTrue(110 <= luma(movie) <= 140, luma(movie))

    def test_opaque_white_stays_white(self):
        self.write_anim()
        self.configure_stub(pixel=(255, 255, 255, 255))
        self.assertGreater(luma(self.render()[0]), 220)

    def test_transparent_pixels_are_black(self):
        self.write_anim()
        self.configure_stub(pixel=(255, 255, 255, 0))
        self.assertLess(luma(self.render()[0]), 20)


class OddSizeTest(ProjectCase):
    def fake_ffmpeg(self):
        marker = self.tools / "ffmpeg-ran"
        fake = self.tools / "ffmpeg"
        fake.write_text(f"#!/bin/sh\ntouch {marker}\nexit 0\n")
        fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
        return marker

    def test_odd_size_stops_before_ffmpeg_and_after_the_first_frame(self):
        marker = self.fake_ffmpeg()
        self.write_anim()
        for size in ((9, 8), (8, 9)):
            with self.subTest(size=size):
                shutil.rmtree(self.root / "renders", ignore_errors=True)
                shutil.rmtree(self.root / "build", ignore_errors=True)
                self.configure_stub(size=size)
                before = len(self.calls())
                path = f"{self.tools}{os.pathsep}{os.environ['PATH']}"
                with mock.patch.dict(os.environ, {"PATH": path}):
                    with self.assertRaisesRegex(GstudioError, f"{size[0]}x{size[1]} is odd"):
                        self.render()
                self.assertFalse(marker.exists())
                self.assertEqual(self.frame_numbers(self.calls()[before:]), [1])

    def test_frames_of_differing_size_stop_before_ffmpeg(self):
        marker = self.fake_ffmpeg()
        self.write_anim()
        self.render()
        png = self.root / "renders/spin/frames/spin_f0005.png"
        stub_png = (self.root / "renders/spin/frames/spin_f0001.png").read_bytes()
        png.write_bytes(stub_png[:16] + (12).to_bytes(4, "big") + stub_png[20:])
        path = f"{self.tools}{os.pathsep}{os.environ['PATH']}"
        with mock.patch.dict(os.environ, {"PATH": path}):
            with self.assertRaisesRegex(GstudioError, "size differs"):
                self.render()
        self.assertFalse(marker.exists())


if __name__ == "__main__":
    unittest.main()
