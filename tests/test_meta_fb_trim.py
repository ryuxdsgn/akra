"""meta_upload --fb-trim: the Facebook Reels length limit, the cut point and the ffmpeg command (no network, ffmpeg mocked)."""
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, "..", "skills", "akra", "scripts"))
import meta_upload as mu  # noqa: E402


class Limit(unittest.TestCase):
    def test_limit_is_one_constant(self):
        self.assertEqual(mu.FB_REELS_MAX_SECONDS, 90)
        self.assertFalse(mu.fb_over_limit(90.0))
        self.assertTrue(mu.fb_over_limit(90.5))
        self.assertFalse(mu.fb_over_limit(None))


class CutPoint(unittest.TestCase):
    def test_flag_wins(self):
        self.assertEqual(mu.fb_trim_point({"vo_end": 80}, 100.0, at=70.0), 70.0)

    def test_vo_end_plus_margin(self):
        self.assertEqual(mu.fb_trim_point({"vo_end": 86.2}, 100.0), 86.25)

    def test_default_is_limit_minus_margin(self):
        self.assertEqual(mu.fb_trim_point({}, 100.0), 89.9)
        self.assertEqual(mu.fb_trim_point({}, 91.0), 89.9)

    def test_never_beyond_limit(self):
        self.assertEqual(mu.fb_trim_point({"vo_end": 95}, 100.0), 89.9)


class Command(unittest.TestCase):
    def test_encode_settings_and_fade(self):
        cmd = mu.fb_trim_command("in.mp4", "out.mp4", 86.25)
        self.assertEqual(cmd[0], "ffmpeg")
        self.assertIn("libx264", cmd)
        self.assertEqual(cmd[cmd.index("-crf") + 1], "18")
        self.assertEqual(cmd[cmd.index("-b:a") + 1], "192k")
        self.assertEqual(cmd[cmd.index("-t") + 1], "86.25")
        self.assertIn("afade=t=out:st=85.75:d=0.5", cmd)
        self.assertEqual(cmd[-1], "out.mp4")

    def test_trim_writes_next_to_assets(self):
        with tempfile.TemporaryDirectory() as d:
            ep_path = os.path.join(d, "ep-001.json")
            run = mock.Mock()
            out = mu.trim_for_facebook({"id": "ep-001", "vo_end": 85.0}, ep_path, "/x/ep-001.mp4", 100.0, run=run)
            self.assertEqual(out, os.path.join(d, "ep-001-assets", "ep-001-fb.mp4"))
            self.assertTrue(os.path.isdir(os.path.join(d, "ep-001-assets")))
            cmd = run.call_args[0][0]
            self.assertEqual(cmd[cmd.index("-t") + 1], "85.05")


class UploadFlow(unittest.TestCase):
    def _run(self, trim, duration=100.0, extra=None):
        with tempfile.TemporaryDirectory() as d:
            ep_path = os.path.join(d, "ep-001.json")
            ep = {"id": "ep-001", "description": "d", "hashtags": [], "render": "render/c/ep-001/renders/ep-001.mp4"}
            ep.update(extra or {})
            json.dump(ep, open(ep_path, "w"))
            args = mock.Mock(episode=ep_path, file=None, at=None, only=None, dry_run=False, force=False, schedule=True,
                             fb_trim=trim, fb_trim_at=None)
            run = mock.Mock()
            posted = []
            with mock.patch.object(mu, "channel_for", return_value={}), mock.patch.object(mu, "load_token", return_value={}), \
                    mock.patch.object(mu, "video_file", return_value="/x/ep-001.mp4"), \
                    mock.patch.object(mu, "video_duration", return_value=duration), \
                    mock.patch.object(mu, "channel_platforms", return_value=["facebook"]), \
                    mock.patch.object(mu, "root", return_value=d), \
                    mock.patch.object(mu.subprocess, "run", run), \
                    mock.patch.object(mu, "post_facebook", side_effect=lambda ep, f, tok, sch: posted.append(f)), \
                    mock.patch("builtins.print") as pr:
                mu.upload(args)
            return posted, run, "\n".join(str(c.args[0]) for c in pr.call_args_list if c.args)

    def test_warns_without_trim(self):
        posted, run, out = self._run(False)
        self.assertIn("WARNING", out)
        self.assertIn("--fb-trim", out)
        self.assertEqual(posted, ["/x/ep-001.mp4"])
        run.assert_not_called()

    def test_trim_posts_the_copy(self):
        posted, run, out = self._run(True, extra={"vo_end": 84.0})
        self.assertTrue(posted[0].endswith("ep-001-fb.mp4"))
        self.assertEqual(run.call_args[0][0][0], "ffmpeg")

    def test_short_video_untouched(self):
        posted, run, out = self._run(True, duration=45.0)
        self.assertEqual(posted, ["/x/ep-001.mp4"])
        self.assertNotIn("WARNING", out)
        run.assert_not_called()


class ValidatorWarning(unittest.TestCase):
    def test_warns_over_limit_on_facebook_channels(self):
        import validate_episode as ve
        prof = {"meta": {"platforms": ["facebook"]}}
        w = ve._facebook_length_warning({"vo_duration": 120.0}, prof)
        self.assertEqual(len(w), 1)
        self.assertIn("--fb-trim", w[0])
        self.assertEqual(len(ve._facebook_length_warning({"vo_duration": 120.0}, {"platforms": ["youtube", "facebook"]})), 1)

    def test_quiet_when_short_or_not_facebook(self):
        import validate_episode as ve
        self.assertEqual(ve._facebook_length_warning({"vo_duration": 60.0}, {"meta": {"platforms": ["facebook"]}}), [])
        self.assertEqual(ve._facebook_length_warning({"vo_duration": 120.0}, {"meta": {"platforms": ["instagram"]}}), [])
        self.assertEqual(ve._facebook_length_warning({"vo_duration": 120.0}, {}), [])
        self.assertEqual(ve._facebook_length_warning({}, {"platforms": ["facebook"]}), [])


if __name__ == "__main__":
    unittest.main()
