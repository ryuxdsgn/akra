"""Per-channel pronunciation dictionary (pronounce.py) and its use in the TTS scripts and the channel validator."""
import unittest

from helpers import ROOT  # noqa: F401  (puts skills/akra/scripts on sys.path)

import elevenlabs_tts as el
import pronounce as pr
import validate_episode as ve

TABLE = {"HP": "hape", "HP-nya": "hapenya"}


class ApplyTests(unittest.TestCase):
    def test_whole_word_longest_first(self):
        out = pr.apply("Taruh HP-nya dulu, HP itu.", TABLE)
        self.assertEqual(out, "Taruh HP-nya{hapenya} dulu, HP{hape} itu.")
        self.assertEqual(pr.shown(out), "Taruh HP-nya dulu, HP itu.")
        self.assertEqual(pr.spoken(out), "Taruh hapenya dulu, hape itu.")

    def test_case_sensitive_and_not_inside_words(self):
        self.assertEqual(pr.apply("hp HPX XHP HP", TABLE), "hp HPX XHP HP{hape}")

    def test_hyphenated_word_needs_its_own_entry(self):
        self.assertEqual(pr.apply("HP-mu", {"HP": "hape"}), "HP-mu")

    def test_inline_override_wins_and_tags_untouched(self):
        self.assertEqual(pr.apply("HP{ha pe} [HP] HP", TABLE), "HP{ha pe} [HP] HP{hape}")

    def test_empty_table_is_identity(self):
        self.assertEqual(pr.apply("HP", {}), "HP")

    def test_table_shape(self):
        self.assertEqual(pr.table_from_voice({"pronunciations": TABLE}), TABLE)
        self.assertEqual(pr.table_from_voice({}), {})
        with self.assertRaises(ValueError):
            pr.table_from_voice({"pronunciations": {"HP": ""}})


class CastTests(unittest.TestCase):
    def test_cast_line_keeps_written_form_for_word_check(self):
        lines = el.cast_lines("GRANDSON: Mana HP-nya?", {"NARRATOR": {}, "GRANDSON": {}})
        say = pr.apply(lines[0][1], TABLE)
        self.assertEqual(el._shown(say), "Mana HP-nya?")
        self.assertEqual(el._spoken(say), "Mana hapenya?")

    def test_preview_picks_first_lines_per_voice(self):
        lines = [["A", "1", 0], ["B", "2", 0], ["A", "3", 0], ["B", "4", 0], ["C", "5", 0]]
        self.assertEqual(el.preview_lines(lines, 1), [0, 1, 4])
        self.assertEqual(el.preview_lines(lines, 2), [0, 1, 2, 3, 4])


class ValidatorTests(unittest.TestCase):
    def _profile(self, pron):
        import json
        p = json.loads((ROOT / "skills" / "akra" / "templates" / "channel.example.json").read_text())
        p["voice"]["pronunciations"] = pron
        return p

    def test_example_valid(self):
        self.assertEqual(ve.validate_channel(self._profile({"HP": "hape", "HP-nya": "hapenya"})), [])

    def test_bad_shapes_rejected(self):
        for bad in (["HP"], {"HP": 3}, {"two words": "x"}, {"HP": " "}):
            errs = ve.validate_channel(self._profile(bad))
            self.assertTrue(any("pronunciations" in e for e in errs), (bad, errs))


if __name__ == "__main__":
    unittest.main()
