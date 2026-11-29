"""Drama format: 3-minute family stories (Shorts max 180 s)."""
import unittest

from helpers import HOOK, make_shots, make_valid

import qa_render
import validate_episode as ve


def drama(words: int) -> dict:
    ep = make_valid()
    ep["format"] = "drama"
    ep["script"] = HOOK + " " + " ".join(["kata"] * (words - len(HOOK.split()))) + "."
    end = round(ve.est_seconds(words, ve.WPM)) + 1
    ep["shots"] = make_shots(tuple(range(8, end, 8)) + (end,))
    return ep


def script_errors(ep):
    return [e for e in ve.validate(ep) if e.startswith("script")]


class DramaScript(unittest.TestCase):
    def test_short_rules_unchanged(self):
        self.assertEqual(ve.script_rules("en", None)["max_words"], 150)

    def test_drama_word_range_en(self):
        r = ve.script_rules("en", "drama")
        self.assertEqual((r["min_seconds"], r["max_seconds"]), (135, 175))
        self.assertEqual((r["min_words"], r["max_words"]), (337, 437))

    def test_drama_word_range_id(self):
        r = ve.script_rules("id", "drama")
        self.assertEqual((r["min_words"], r["max_words"]), (281, 364))

    def test_drama_length_ok(self):
        self.assertEqual(script_errors(drama(400)), [])

    def test_drama_too_long_for_shorts(self):
        errs = script_errors(drama(460))
        self.assertTrue(errs and "135-175s" in errs[0], errs)

    def test_short_script_rejected_as_drama(self):
        self.assertTrue(script_errors(drama(200)))

    def test_unknown_format(self):
        ep = make_valid()
        ep["format"] = "movie"
        self.assertTrue(any(e.startswith("format") for e in ve.validate(ep)))


class DramaQA(unittest.TestCase):
    def test_duration_limits(self):
        self.assertEqual(qa_render.duration_range("short"), (15, 60))
        self.assertEqual(qa_render.duration_range("drama"), (90, 178))
        self.assertEqual(qa_render.duration_range(None), (15, 60))

    def test_loop_only_required_for_short(self):
        self.assertTrue(qa_render.loop_required("short"))
        self.assertFalse(qa_render.loop_required("drama"))


if __name__ == "__main__":
    unittest.main()
