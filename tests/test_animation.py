import json
import math
import tempfile
import unittest
from pathlib import Path

from gstudio.animation import MATH_NAMES, clamp, lerp, load_animation, smoothstep
from gstudio.errors import GstudioError

VALID = {
    "description": "One full turn about y in 5 seconds.",
    "fps": 24,
    "seconds": 5,
    "channels": {"BODY_Y_ROTATION": {"from": 0, "to": 360}},
}


def load(data):
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "anim.json"
        path.write_text(data if isinstance(data, str) else json.dumps(data))
        return load_animation(path)


def with_changes(**changes):
    return {**VALID, **changes}


class ValidationTest(unittest.TestCase):
    def test_the_documented_shape_loads(self):
        animation = load(VALID)
        self.assertEqual((animation.fps, animation.seconds, animation.frames), (24, 5, 120))
        self.assertEqual(animation.description, VALID["description"])

    def test_description_and_channels_are_optional(self):
        animation = load({"fps": 2, "seconds": 3})
        self.assertEqual((animation.frames, animation.channels), (6, {}))

    def test_unknown_top_level_key(self):
        with self.assertRaisesRegex(GstudioError, 'unknown key "loop"'):
            load(with_changes(loop=True))

    def test_unknown_channel_key(self):
        channels = {"A": {"from": 0, "to": 1, "ease": "in"}}
        with self.assertRaisesRegex(GstudioError, 'unknown key "ease"'):
            load(with_changes(channels=channels))

    def test_channel_needs_both_ends(self):
        with self.assertRaisesRegex(GstudioError, 'needs a finite number "to"'):
            load(with_changes(channels={"A": {"from": 0}}))

    def test_fps_is_a_positive_integer(self):
        for fps in (24.5, 24.0, 0, -1, "24", True, None):
            with self.subTest(fps=fps), self.assertRaisesRegex(GstudioError, '"fps"'):
                load(with_changes(fps=fps))

    def test_seconds_is_a_positive_finite_number(self):
        for seconds in (0, -1, "5", True, None):
            with self.subTest(seconds=seconds), self.assertRaisesRegex(GstudioError, '"seconds"'):
                load(with_changes(seconds=seconds))
        for constant in ("NaN", "Infinity"):
            with self.subTest(constant=constant), self.assertRaisesRegex(GstudioError, constant):
                load(f'{{"fps": 24, "seconds": {constant}}}')

    def test_fractional_frame_count(self):
        with self.assertRaisesRegex(GstudioError, "not a whole frame count"):
            load(with_changes(fps=24, seconds=2.51))

    def test_frame_count_is_exact_from_the_decimal(self):
        self.assertEqual(load({"fps": 30, "seconds": 0.1}).frames, 3)

    def test_channel_names(self):
        names = ("not-an-identifier", "1x", "frame", "time", "lerp", "range", "namespace")
        for name in names:
            with self.subTest(name=name), self.assertRaisesRegex(GstudioError, f'"{name}"'):
                load(with_changes(channels={name: {"from": 0, "to": 1}}))

    def test_math_names_are_reserved(self):
        for name in MATH_NAMES:
            with self.subTest(name=name), self.assertRaisesRegex(GstudioError, f'"{name}"'):
                load(with_changes(channels={name: {"from": 0, "to": 1}}))
        for name in ("sin", "pi"):
            with self.subTest(name=name), self.assertRaisesRegex(GstudioError, "already reads"):
                load(with_changes(channels={name: {"from": 0, "to": 1}}))

    def test_not_an_object_and_not_json(self):
        with self.assertRaisesRegex(GstudioError, "JSON object"):
            load("[]")
        with self.assertRaisesRegex(GstudioError, "anim.json"):
            load("{")

    def test_missing_file_names_the_path(self):
        with self.assertRaisesRegex(GstudioError, "nowhere.json"):
            load_animation(Path("nowhere.json"))


class TimelineTest(unittest.TestCase):
    def setUp(self):
        self.animation = load(VALID)

    def test_first_frame(self):
        context = self.animation.context(1)
        self.assertEqual(context["frame"], 1)
        self.assertEqual(context["time"], 0)
        self.assertEqual(context["BODY_Y_ROTATION"], 0)

    def test_last_frame(self):
        context = self.animation.context(120)
        self.assertEqual(context["frame"], 120)
        self.assertAlmostEqual(context["time"], 119 / 24)
        self.assertEqual(context["frames"], 120)
        self.assertEqual(context["fps"], 24)
        self.assertEqual(context["seconds"], 5)

    def test_channel_values_stop_one_step_short(self):
        values = [self.animation.context(k)["BODY_Y_ROTATION"] for k in (1, 61, 120)]
        self.assertEqual(values, [0, 180, 357])

    def test_channel_in_a_decreasing_move(self):
        animation = load({"fps": 2, "seconds": 2, "channels": {"A": {"from": 10, "to": 2}}})
        self.assertEqual([animation.context(k)["A"] for k in (1, 2, 3, 4)], [10, 8, 6, 4])

    def test_functions_are_in_the_context(self):
        context = self.animation.context(1)
        self.assertIs(context["lerp"], lerp)
        self.assertIs(context["clamp"], clamp)
        self.assertIs(context["smoothstep"], smoothstep)


class MathNamesTest(unittest.TestCase):
    def test_there_are_twelve(self):
        self.assertEqual(len(MATH_NAMES), 12)
        self.assertEqual(MATH_NAMES[-1], "pi")

    def test_every_frame_reads_pythons_math(self):
        animation = load(VALID)
        for frame in (1, 60, 120):
            context = animation.context(frame)
            for name in MATH_NAMES:
                with self.subTest(frame=frame, name=name):
                    self.assertIs(context[name], getattr(math, name))


class FunctionTest(unittest.TestCase):
    def test_lerp(self):
        self.assertEqual(lerp(2, 10, 0), 2)
        self.assertEqual(lerp(2, 10, 1), 10)
        self.assertEqual(lerp(2, 10, 0.25), 4)

    def test_clamp(self):
        self.assertEqual((clamp(-1, 0, 5), clamp(3, 0, 5), clamp(9, 0, 5)), (0, 3, 5))

    def test_smoothstep(self):
        self.assertEqual(smoothstep(1, 3, 0), 0)
        self.assertEqual(smoothstep(1, 3, 1), 0)
        self.assertEqual(smoothstep(1, 3, 2), 0.5)
        self.assertEqual(smoothstep(1, 3, 3), 1)
        self.assertEqual(smoothstep(1, 3, 9), 1)
        self.assertAlmostEqual(smoothstep(0, 1, 0.25), 0.15625)


if __name__ == "__main__":
    unittest.main()
