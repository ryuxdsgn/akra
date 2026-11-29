"""voice_fx: per-speaker tone, per-room acoustics and room tone after the voiceover, timings unchanged."""
import json
import os
import subprocess
import tempfile
import unittest

import helpers  # noqa: F401  (puts skills/akra/scripts on sys.path)

import elevenlabs_tts as el
import voice_fx as vf

TTS = """# note
# @room teras
NARRATOR: Satu dua.
[jeda 0.5]
GRANDPA: [proud] Tiga empat lima.

# @room kamar
GRANDMA: Enam.
# plain comment
GRANDSON: Tujuh delapan.
"""


class ParseRooms(unittest.TestCase):
    def test_room_per_spoken_line(self):
        self.assertEqual(vf.line_rooms(TTS), ["teras", "teras", "kamar", "kamar"])

    def test_same_line_count_as_cast_parser(self):
        cast = {"NARRATOR": {}, "GRANDPA": {}, "GRANDMA": {}, "GRANDSON": {}}
        self.assertEqual(len(vf.line_rooms(TTS)), len(el.cast_lines(TTS, cast)))

    def test_lines_before_first_marker_have_no_room(self):
        self.assertEqual(vf.line_rooms("A: hi\n# @room dapur\nB: yo\n"), [None, "dapur"])


class Spans(unittest.TestCase):
    def test_spans_from_line_field(self):
        words = [{"start": 0.1, "end": 0.4, "line": 0, "speaker": "A"}, {"start": 0.5, "end": 0.9, "line": 0, "speaker": "A"},
                 {"start": 1.4, "end": 1.8, "line": 1, "speaker": "B"}]
        self.assertEqual(vf.line_spans(words), {0: ("A", 0.1, 0.9), 1: ("B", 1.4, 1.8)})

    def test_missing_line_field_fails_with_hint(self):
        with self.assertRaises(SystemExit) as cm:
            vf.line_spans([{"start": 0, "end": 1, "speaker": "A"}])
        self.assertIn("cast", str(cm.exception))


class Chains(unittest.TestCase):
    def test_speaker_chain(self):
        c = vf.speaker_chain({"highpass": 80, "bass_db": 3, "presence_db": -2, "treble_db": 1, "lowpass": 9000})
        for part in ("highpass=f=80", "bass=g=3", "equalizer=f=3000", "treble=g=1", "lowpass=f=9000"):
            self.assertIn(part, c)

    def test_pitch_keeps_length(self):
        c = vf.speaker_chain({"pitch": -2})
        self.assertIn("asetrate", c)
        self.assertIn("atempo", c)

    def test_empty_speaker_chain_is_passthrough(self):
        self.assertEqual(vf.speaker_chain({}), "anull")

    def test_room_presets(self):
        self.assertIn("aecho", vf.room_chain("small"))
        self.assertEqual(vf.room_chain("dry"), "anull")
        with self.assertRaises(SystemExit):
            vf.room_chain("castle")

    def test_room_name_maps_to_preset(self):
        fx = {"rooms": {"teras": "open", "kamar": {"preset": "small", "tone_db": -60}}}
        self.assertEqual(vf.room_settings("teras", fx)["preset"], "open")
        self.assertEqual(vf.room_settings("kamar", fx), {"preset": "small", "tone_db": -60})
        self.assertEqual(vf.room_settings("small", {})["preset"], "small")   # a preset name works directly
        self.assertEqual(vf.room_settings(None, {})["preset"], "dry")


def _tone(path, seconds):
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"sine=f=220:d={seconds}", "-ar", "44100", "-ac", "1",
                    "-b:a", "128k", path], check=True)


def _dur(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
                         capture_output=True, text=True, check=True).stdout
    return float(out)


class Process(unittest.TestCase):
    def test_keeps_raw_keeps_length_and_is_rerunnable(self):
        with tempfile.TemporaryDirectory() as d:
            _tone(os.path.join(d, "voiceover.mp3"), 4.0)
            words = [{"text": "a", "start": 0.2, "end": 1.2, "line": 0, "speaker": "NARRATOR"},
                     {"text": "b", "start": 2.0, "end": 3.4, "line": 1, "speaker": "GRANDPA"}]
            json.dump(words, open(os.path.join(d, "transcript.json"), "w"))
            tts = os.path.join(d, "tts.txt")
            open(tts, "w").write("# @room teras\nNARRATOR: a\n# @room kamar\nGRANDPA: b\n")
            fx = {"speakers": {"GRANDPA": {"bass_db": 3}}, "rooms": {"teras": "open", "kamar": "small"}}
            vf.process(d, tts, fx)
            raw, out = os.path.join(d, "voiceover_raw.mp3"), os.path.join(d, "voiceover.mp3")
            self.assertTrue(os.path.exists(raw))
            self.assertAlmostEqual(_dur(out), _dur(raw), delta=0.1)
            first = open(out, "rb").read()
            vf.process(d, tts, fx)                       # second run starts again from the raw take
            self.assertAlmostEqual(_dur(out), _dur(raw), delta=0.1)
            self.assertEqual(len(open(out, "rb").read()) > 0, len(first) > 0)
            self.assertAlmostEqual(vf.loudness(out), vf.loudness(raw), delta=1.0)   # level matched to the raw take

    def test_speech_stays_at_its_time(self):
        with tempfile.TemporaryDirectory() as d:
            vo = os.path.join(d, "voiceover.mp3")
            subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "sine=f=300:d=0.5", "-af",
                            "adelay=2000:all=1,apad=whole_dur=4", "-ar", "44100", "-ac", "1", "-b:a", "128k", vo], check=True)
            json.dump([{"text": "a", "start": 2.0, "end": 2.5, "line": 0, "speaker": "GRANDPA"}],
                      open(os.path.join(d, "transcript.json"), "w"))
            tts = os.path.join(d, "tts.txt")
            open(tts, "w").write("# @room dry\nGRANDPA: a\n")
            vf.process(d, tts, {"speakers": {"GRANDPA": {"bass_db": 3}}})
            err = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", vo, "-af", "silencedetect=n=-40dB:d=0.2",
                                  "-f", "null", "-"], capture_output=True, text=True).stderr
            first_end = float(err.split("silence_end: ")[1].split()[0])
            self.assertAlmostEqual(first_end, 2.0, delta=0.06)

    def test_preview_stem(self):
        with tempfile.TemporaryDirectory() as d:
            _tone(os.path.join(d, "voice_preview.mp3"), 3.0)
            json.dump([{"text": "a", "start": 0.5, "end": 1.5, "line": 7, "speaker": "GRANDPA"}],
                      open(os.path.join(d, "voice_preview.json"), "w"))
            tts = os.path.join(d, "tts.txt")
            open(tts, "w").write("# @room teras\n" + "X: a\n" * 8)
            vf.process(d, tts, {}, stem="voice_preview")
            self.assertTrue(os.path.exists(os.path.join(d, "voice_preview_raw.mp3")))
            self.assertFalse(os.path.exists(os.path.join(d, "voiceover_raw.mp3")))


class CastLineIndex(unittest.TestCase):
    def test_words_carry_line_index(self):
        lw = [{"text": "hi", "start": 0.0, "end": 0.3}]
        self.assertEqual(el.place_words(lw, 2.0, "GRANDPA", 5), [{"text": "hi", "start": 2.0, "end": 2.3, "speaker": "GRANDPA", "line": 5}])


if __name__ == "__main__":
    unittest.main()
