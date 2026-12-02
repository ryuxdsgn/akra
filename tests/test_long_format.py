"""format "long": a Short whose story needs more than a minute (challenge, how-to), up to the 3-minute limit."""
import unittest

import helpers  # noqa: F401
import qa_render
import validate_episode as ve


class LongFormat(unittest.TestCase):
    def test_script_range_follows_seconds(self):
        r = ve.script_rules("id", "long")
        self.assertEqual((r["min_seconds"], r["max_seconds"]), (30, 175))
        self.assertEqual(r["min_words"], 62)
        self.assertEqual(r["max_words"], 364)

    def test_render_range_and_loop(self):
        self.assertEqual(qa_render.duration_range("long"), (15, 178))
        self.assertTrue(qa_render.loop_required("long"))   # still a Short: it replays seamlessly

    def test_short_unchanged(self):
        self.assertEqual(qa_render.duration_range("short"), (15, 60))
        self.assertEqual(ve.script_rules("id", None)["max_words"], 125)


if __name__ == "__main__":
    unittest.main()
