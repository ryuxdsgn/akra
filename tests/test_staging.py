"""staging.py: blocking plan checks (one FAIL rule per test) on a synthetic pinhole env, plus the validator gate."""
import json
import tempfile
import textwrap
import unittest
from pathlib import Path

import helpers  # noqa: F401  (puts skills/akra/scripts on sys.path)
import staging
import validate_episode as V

# A room seen from a camera at map (0, 500), 110 cm up, looking north (-y). f = 1500 px, so at depth Z (cm) one cm is
# 1500 / Z px; at y = 200 (Z 300) that is 5 px/cm and the feet land at y 800 + 165000 / 300 = 1350.
FAKE_ENV = textwrap.dedent('''
    BODY_CM = {"alex": (168, 26), "bea": (150, 26), "gus": (160, 26), "cat": (34, 22)}
    LAYOUT = {"gus": (0, 200), "bea": (-50, 200), "alex": (42, 200), "cat": (82, 200)}

    class Cam:
        w, h_px, f, cx, cy, pos, yaw = 1080, 1920, 1500.0, 540.0, 800.0, (0.0, 500.0), 0.0

        def depth(self, p):
            return 500.0 - p[1]

        def project(self, p):
            z = 500.0 - p[1]
            if z < 10:
                return None
            return (self.cx + self.f * p[0] / z, self.cy + self.f * (110.0 - (p[2] if len(p) > 2 else 0.0)) / z, z)

        def px_per_cm(self, x, y, z=0.0):
            return self.f / (500.0 - y)

    def camera(variant, frame=None):
        return Cam()

    def floor_to_screen(variant, x, y, frame=None):
        p = Cam().project((x, y, 0.0))
        return p[:2] if p else None

    def rig_scale(variant, x, y, frame=None):
        return Cam().px_per_cm(x, y) / 3.77

    def stage(variant="default", cast=("gus", "bea", "alex", "cat"), avoid=(), frame=None):
        return {w: LAYOUT[w] for w in cast}

    def split3(variant, frame=None):
        return "front", "day", frame or ("medium" if variant.endswith("_medium") else "wide")
''')
NO_HELPERS_ENV = "def build(rnd, fl, variant='default'):\n    return '', ''\n"


def entry(cast, **kw):
    e = {"t_start": 0, "t_end": 4, "env": "fake_room", "variant": "front_day_medium", "cast": cast}
    e.update(kw)
    return e


def pos(x, y, **kw):
    return dict({"x": x, "y": y}, **kw)


class StagingRules(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmp.name)
        (cls.root / "library" / "envs").mkdir(parents=True)
        (cls.root / "library" / "envs" / "fake_room.py").write_text(FAKE_ENV)
        (cls.root / "library" / "envs" / "old_room.py").write_text(NO_HELPERS_ENV)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def run_plan(self, *entries):
        return staging.check_episode({"shots": [], "blocking": list(entries)}, self.root)

    def rules(self, *entries, level="FAIL"):
        return {(f["rule"], f["who"]) for f in self.run_plan(*entries)[1] if f["level"] == level}

    def row(self):
        return {"GUS": pos(0, 200), "BEA": pos(-50, 200), "ALEX": pos(42, 200)}

    def test_layout_row_passes(self):
        res, finds = self.run_plan(entry("layout"), entry(self.row(), interacts=[["GUS", "ALEX"]]))
        self.assertEqual(staging.status(finds), "PASS", finds)
        gus = next(m for m in res[1]["rows"] if m["who"] == "GUS")
        self.assertAlmostEqual(gus["h_px"], 160 * 5, places=3)
        self.assertEqual((round(gus["sx"]), round(gus["sy"])), (540, 1350))
        self.assertIn("GUS", staging.table(res))

    def test_height_ratio(self):
        cast = dict(self.row(), BEA=pos(-50, 170))       # 30 cm deeper: 300/330 = 0.91 of her real ratio
        self.assertIn(("height_ratio", "BEA"), self.rules(entry(cast)))

    def test_animal_counts_at_normal_size(self):
        cast = dict(self.row(), CAT=pos(82, 230))         # nearer than the row: 300/270 = 1.11
        self.assertIn(("height_ratio", "CAT"), self.rules(entry(cast)))
        cast["CAT"] = pos(82, 200)
        self.assertNotIn(("height_ratio", "CAT"), self.rules(entry(cast)))

    def test_too_far_and_too_close(self):
        cast = {"GUS": pos(-80, 200), "ALEX": pos(80, 200)}
        self.assertIn(("too_far", "ALEX"), self.rules(entry(cast, interacts=[["GUS", "ALEX"]])))
        cast = {"GUS": pos(0, 200), "ALEX": pos(30, 200)}
        self.assertIn(("too_far", "ALEX"), self.rules(entry(cast, interacts=[["GUS", "ALEX"]])))

    def test_lost_in_the_back(self):
        cast = dict(self.row(), GUS=pos(0, 50))           # depth 450: 0.67 of the nearest scale
        got = self.rules(entry(cast))
        self.assertIn(("lost_in_back", "GUS"), got)
        self.assertIn(("height_ratio", "GUS"), got)
        why = "Gus watches from the doorway on purpose: the joke is that he is far away."
        warn = self.rules(entry(cast, layout_deviation_reason={"GUS": why}), level="WARN")
        self.assertIn(("lost_in_back", "GUS"), warn)

    def test_layout_deviation_needs_a_long_reason(self):
        cast = dict(self.row(), GUS=pos(-10, 270))        # 71 cm from the layout spot, still on screen
        e = entry({"GUS": cast["GUS"]})
        self.assertIn(("layout_deviation", "GUS"), self.rules(e))
        e["layout_deviation_reason"] = "too short"
        self.assertIn(("layout_deviation", "GUS"), self.rules(e))
        e["layout_deviation_reason"] = "Gus stands by the door to block it, the story needs him there."
        self.assertNotIn(("layout_deviation", "GUS"), self.rules(e))

    def test_off_frame_sides_and_caption_band(self):
        self.assertIn(("off_frame", "ALEX"), self.rules(entry({"ALEX": pos(110, 200)}, layout_deviation_reason="x" * 40)))
        # depth 240 cm: feet at y 1487, under the caption band top 1455 in a medium framing
        self.assertIn(("off_frame", "GUS"), self.rules(entry({"GUS": pos(0, 260)})))
        wide = entry({"GUS": pos(0, 260)}, variant="front_day")
        self.assertNotIn(("off_frame", "GUS"), self.rules(wide))

    def test_overlap_and_face(self):
        cast = {"GUS": pos(0, 200), "BEA": pos(5, 190)}  # Gus right in front of Bea
        got = self.rules(entry(cast))
        self.assertIn(("overlap", "BEA"), got)

    def test_reach_envelope(self):
        cast = {"ALEX": pos(0, 200, facing=90), "CAT": pos(-60, 200)}   # leg goes back = west
        reach = {"who": "ALEX", "limb": "leg_back", "cm": 45, "height_cm": 30}
        self.assertIn(("reach", "CAT"), self.rules(entry(cast, reach=reach, layout_deviation_reason="x" * 40)))
        cast["CAT"] = pos(-90, 200)
        self.assertNotIn(("reach", "CAT"), self.rules(entry(cast, reach=reach, layout_deviation_reason="x" * 40)))
        props = {"remote": {"x": -50, "y": 200, "r": 9}}
        self.assertIn(("reach", "remote"), self.rules(entry(cast, reach=reach, props=props, layout_deviation_reason="x" * 40)))
        props = {"chair": {"rect": [-70, 190, 20, 20]}}
        self.assertIn(("reach", "chair"), self.rules(entry(cast, reach=reach, props=props, layout_deviation_reason="x" * 40)))

    def test_reach_needs_facing_for_relative_dir(self):
        e = entry({"ALEX": pos(0, 200)}, reach={"who": "ALEX", "cm": 45})
        self.assertIn(("reach", None), {(f["rule"], None) for f in self.run_plan(e)[1] if f["level"] == "FAIL"})

    def test_env_without_helpers_warns(self):
        res, finds = self.run_plan(entry({"GUS": pos(0, 200)}, env="old_room"), entry({"GUS": pos(0, 200)}, env="nope"))
        self.assertEqual(staging.status(finds), "PASS")
        self.assertEqual([f["rule"] for f in finds], ["env", "env"])

    def test_schema(self):
        bad = {"blocking": [{"t_start": 3, "t_end": 1, "env": "fake_room", "cast": {"GUS": {"x": 1}},
                             "interacts": [["GUS", "ZED"]], "reach": {"who": "ZED", "cm": 10}}]}
        errs = staging.schema_errors(bad)
        for frag in ("t_end must be after", ".variant", "cast.GUS", "interacts", "reach"):
            self.assertTrue(any(frag in e for e in errs), (frag, errs))
        shots = [{"t_start": 0, "t_end": 2}, {"t_start": 2, "t_end": 5}]
        self.assertEqual(staging.entry_times({"shots": [0, 1]}, shots), (0.0, 5.0))

    def test_plan_points_for_pose_qa(self):
        ep = {"shots": [], "blocking": [entry({"GUS": pos(0, 200), "BEA": pos(-50, 200, moving=True)})]}
        pts = {p["who"]: p for p in staging.plan_points(ep, self.root)}
        self.assertEqual((round(pts["GUS"]["sx"]), round(pts["GUS"]["sy"])), (540, 1350))
        self.assertAlmostEqual(pts["GUS"]["scale"], 5 / 3.77, places=4)
        self.assertTrue(pts["BEA"]["moving"])

    def test_cli_exit_codes(self):
        good = self.root / "good.json"
        good.write_text(json.dumps({"shots": [], "blocking": [entry("layout")]}))
        bad = self.root / "bad.json"
        bad.write_text(json.dumps({"shots": [], "blocking": [entry({"GUS": pos(0, 50), "ALEX": pos(50, 200)})]}))
        import contextlib
        import io
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(staging.main(["check", str(good), "--root", str(self.root)]), 0)
            self.assertEqual(staging.main(["check", str(bad), "--root", str(self.root)]), 1)
        self.assertIn("staging FAIL", out.getvalue())


class ValidatorGate(unittest.TestCase):
    def test_house_env_shot_needs_blocking(self):
        ep = {"shots": [{"t_start": 0, "t_end": 5, "env": "house_demo"}], "status": "scripted"}
        errs = V.check_blocking(ep)
        self.assertTrue(errs and errs[0].startswith("blocking: required"), errs)

    def test_published_or_old_is_exempt(self):
        ep = {"shots": [{"t_start": 0, "t_end": 5, "env": "house_demo"}], "status": "published"}
        self.assertEqual(V.check_blocking(ep), [])
        ep = {"shots": [{"t_start": 0, "t_end": 5, "env": "house_demo"}], "status": "edited",
              "created_on": "2026-11-29", "policy_check": {}}
        self.assertEqual(V.check_blocking(ep), [])

    def test_non_house_env_needs_nothing(self):
        self.assertEqual(V.check_blocking({"shots": [{"t_start": 0, "t_end": 5, "env": "kitchen"}]}), [])

    def test_bad_blocking_schema_is_an_error(self):
        errs = V.check_blocking({"shots": [], "blocking": [{"t_start": 0}]})
        self.assertTrue(any(e.startswith("blocking[0]") for e in errs), errs)

    def test_render_project_records_house_env(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ep_path = root / "channels" / "demo" / "episodes" / "ep-001.json"
            ep_path.parent.mkdir(parents=True)
            proj = root / "render" / "demo" / "ep-001"
            proj.mkdir(parents=True)
            (proj / ".lib_used.json").write_text(json.dumps({"items": {"house_demo": "vetted"}}))
            self.assertEqual(V.render_project(ep_path), proj.resolve())
            errs = V.check_blocking({"shots": [], "status": "visuals"}, proj)
            self.assertTrue(errs and "house_demo" in errs[0], errs)

    def test_valid_episode_still_ok(self):
        ep = helpers.make_valid()
        self.assertEqual(V.validate(ep), [])
        self.assertEqual([e for e in V.validate(ep) if "blocking" in e or "staging" in e], [])


class HousePrefixes(unittest.TestCase):
    def test_default_prefix_and_local_extra(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(staging.house_prefixes(d), ("house_",))
            (Path(d) / "library").mkdir()
            (Path(d) / "library" / "house_map.json").write_text(json.dumps({"prefixes": ["home2_"]}))
            self.assertEqual(staging.house_prefixes(d), ("house_", "home2_"))
            ep = {"shots": [{"env": "home2_kitchen"}, {"env": "street"}]}
            self.assertEqual(staging.house_envs(ep, root=d), ["home2_kitchen"])


if __name__ == "__main__":
    unittest.main()
