import json
import math
import tempfile
import unittest
from pathlib import Path

from gstudio.animation import Blend, clamp, lerp, load_animation, smoothstep
from gstudio.errors import GstudioError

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
VALID = {
    "description": "One full turn about y in 5 seconds.",
    "fps": 24,
    "seconds": 5,
    "channels": {"BODY_Y_ROTATION": {"from": 0, "to": 360}},
}


WALK = {
    "fps": 20,
    "seconds": 1.2,
    "channels": {
        "POSE": {
            "keys": {
                "0": "walk_a",
                "0.2": "walk_b",
                "0.4": "walk_c",
                "0.6": "walk_d",
                "0.8": "walk_e",
                "1": "walk_f",
                "1.2": "walk_a",
            }
        }
    },
}


def load(data):
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "anim.json"
        path.write_text(data if isinstance(data, str) else json.dumps(data))
        return load_animation(path)


def with_changes(**changes):
    return {**VALID, **changes}


def keyed(keys, fps=10, seconds=2, **channel):
    channels = {"A": {"keys": keys, **channel}}
    return load({"fps": fps, "seconds": seconds, "channels": channels})


def values(animation, name, *frames):
    return [animation.value(name, frame) for frame in frames]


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
        for name in ("not-an-identifier", "1x", "frame", "time", "lerp", "range", "namespace"):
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


class KeyTest(unittest.TestCase):
    def test_a_walk_blends_the_two_poses_either_side_of_a_frame(self):
        animation = load(WALK)
        self.assertEqual(
            values(animation, "POSE", 1, 5, 6, 8, 9, 24),
            [
                Blend("walk_a", "walk_a", 0),
                Blend("walk_b", "walk_b", 0),
                Blend("walk_b", "walk_c", 0.25),
                Blend("walk_b", "walk_c", 0.75),
                Blend("walk_c", "walk_c", 0),
                Blend("walk_f", "walk_a", 0.75),
            ],
        )

    def test_hold_keeps_the_earlier_key_until_the_next(self):
        animation = keyed({"0": "a", "1": "b"}, hold=True)
        self.assertEqual(
            values(animation, "A", 2, 10, 11, 12),
            [Blend("a", "a", 0), Blend("a", "a", 0), Blend("b", "b", 0), Blend("b", "b", 0)],
        )
        self.assertEqual(values(keyed({"0": 1, "1": 9}, hold=True), "A", 6, 11), [1, 9])

    def test_numbers_interpolate_and_the_ends_hold_outside_the_keys(self):
        animation = keyed({"0.5": 10, "1": 20})
        self.assertEqual(values(animation, "A", 1, 6, 7, 11, 20), [10, 10, 12, 20, 20])
        self.assertEqual(animation.context(7)["A"], 12)

    def test_entries_come_in_any_order_and_times_are_exact_decimals(self):
        animation = keyed({"0.3": "b", "0": "a", "2": "c"})
        self.assertEqual(animation.value("A", 4), Blend("b", "b", 0))

    def test_equal_ends_are_one_pose(self):
        animation = keyed({"0": "a", "1": "a"})
        self.assertEqual(animation.value("A", 6), Blend("a", "a", 0))

    def test_one_key_holds_throughout(self):
        animation = keyed({"1": "a"})
        self.assertEqual(values(animation, "A", 1, 20), [Blend("a", "a", 0)] * 2)

    def test_a_template_reads_no_channel_of_names(self):
        self.assertNotIn("POSE", load(WALK).context(1))

    def test_a_key_time_may_be_the_last_moment(self):
        self.assertEqual(keyed({"2": "a", "0": "b"}).value("A", 1), Blend("b", "b", 0))


class KeyErrorTest(unittest.TestCase):
    def assert_refused(self, channel, pattern, seconds=2):
        with self.assertRaisesRegex(GstudioError, rf'anim\.json: channel "A".*{pattern}'):
            load({"fps": 10, "seconds": seconds, "channels": {"A": channel}})

    def test_another_key_or_a_mixture_of_the_two_forms(self):
        keys = {"0": 1}
        self.assert_refused({"keys": keys, "ease": "in"}, 'unknown key "ease"')
        self.assert_refused({"keys": keys, "from": 0}, 'mixes "from"')
        self.assert_refused({"from": 0, "to": 1, "hold": True}, 'mixes "from"')
        self.assert_refused({"hold": True}, '"keys" is an object')

    def test_hold_is_a_boolean(self):
        for hold in (1, 0, "true", None):
            with self.subTest(hold=hold):
                self.assert_refused({"keys": {"0": 1}, "hold": hold}, '"hold" is true or false')

    def test_keys_is_an_object_with_an_entry(self):
        for keys in ({}, [], "0", 3, None):
            with self.subTest(keys=keys):
                self.assert_refused({"keys": keys}, '"keys" is an object')

    def test_a_time_is_a_plain_number_within_the_animation(self):
        for time in ("a", "", " 1", "1 ", "+1", "01", "1.", ".5", "1e0", "NaN", "-1", "2.1", "1/2"):
            with self.subTest(time=time):
                self.assert_refused({"keys": {time: 1}}, "is not a time from 0")

    def test_the_same_time_twice(self):
        for keys in ('{"1": 1, "1.0": 2}', '{"0": 1, "0": 2}', '{"1": 1, "1": 1}'):
            with self.subTest(keys=keys), self.assertRaisesRegex(GstudioError, "twice"):
                load(f'{{"fps": 1, "seconds": 2, "channels": {{"A": {{"keys": {keys}}}}}}}')

    def test_values_are_all_numbers_or_all_names(self):
        for values_ in (
            (1, "a"),
            ("a", ""),
            ("  ",),
            (True,),
            (None,),
            ([1],),
            ({},),
        ):
            with self.subTest(values=values_):
                keys = {str(time): value for time, value in enumerate(values_)}
                self.assert_refused({"keys": keys}, "all finite numbers or all non-blank strings")


class MathNamesTest(unittest.TestCase):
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
