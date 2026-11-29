"""closeup_sheet.py: the parts that need no video (parsing, camera, boxes, picking, layout)."""
import os
import tempfile
import time
import unittest

from helpers import ROOT  # noqa: F401  (puts skills/akra/scripts on sys.path)

import closeup_sheet as cs


def sample(t, hN="open", hF="open", shx=0.0, shy=0.0, sq=0.0, sit=True, lie=False, wy=1100):
    S = {"pel": (400, 1250), "hipN": (410, 1250), "kneeN": (520, 1260), "kneeF": (515, 1255), "ankN": (530, 1400), "ankF": (525, 1400),
         "shN": (400, 1000), "shF": (390, 1000), "neck": (398, 980), "head": (410, 900), "elN": (430, 1100), "elF": (420, 1100),
         "wrN": (500, wy), "wrF": (490, wy)}
    return {"t": t, "S": S, "hN": hN, "hF": hF, "shx": shx, "shy": shy, "sq": sq, "sit": sit, "lie": lie}


class ParseTests(unittest.TestCase):
    def test_times_and_boxes(self):
        self.assertEqual(cs.parse_times("1.2, 3.456,7"), [1.2, 3.456, 7.0])
        self.assertEqual(cs.parse_boxes("10,20,100,50;0,0,5,5"), [(10, 20, 110, 70), (0, 0, 5, 5)])
        self.assertEqual(cs.parse_times(None), [])

    def test_latest_render(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "renders"))
            a, b = os.path.join(d, "renders", "a.mp4"), os.path.join(d, "renders", "b.mp4")
            open(a, "w").close(); open(b, "w").close()
            os.utime(a, (time.time() - 100, time.time() - 100))
            self.assertEqual(cs.latest_render(d), b)
            with self.assertRaises(SystemExit):
                cs.latest_render(os.path.join(d, "none"))


class CameraTests(unittest.TestCase):
    HTML = ('tl.set("#s05-cam",{scale:1.2000,svgOrigin:"500 1250"},0);'
            'tl.fromTo("#s05-cam",{scale:1.2000,svgOrigin:"500 1250"},{scale:1.4000,svgOrigin:"500 1250",duration:2.0000,ease:"none",immediateRender:false},1.0000);')

    def test_track_and_interpolation(self):
        tr = cs.camera_track(self.HTML, "s05")
        self.assertEqual(len(tr), 2)
        self.assertAlmostEqual(cs.cam_at(tr, 0.5)[0], 1.2)
        self.assertAlmostEqual(cs.cam_at(tr, 2.0)[0], 1.3)
        self.assertAlmostEqual(cs.cam_at(tr, 9.0)[0], 1.4)
        self.assertEqual(cs.cam_at([], 1.0), (1.0, 540.0, 960.0))

    def test_to_screen_mirror_and_zoom(self):
        cast = {"x": 800, "y": 1420, "s": 1.0, "mirror": True}
        self.assertEqual(cs.to_screen(cast, (10, -20), (1.0, 0, 0)), (790, 1400))
        x, y = cs.to_screen({"x": 500, "y": 1250, "s": 1}, (100, 0), (2.0, 500, 1250))
        self.assertEqual((x, y), (700, 1250))

    def test_box_stays_in_frame_and_square(self):
        b = cs.box_around([(5, 5)])
        self.assertEqual((b[0], b[1]), (0, 0))
        self.assertEqual(b[2] - b[0], b[3] - b[1])
        b = cs.box_around([(1075, 1915)])
        self.assertEqual((b[2], b[3]), (1080, 1920))


class PickTests(unittest.TestCase):
    def scenes(self):
        sm = [sample(k / 10) for k in range(10)] + [sample(1.0 + k / 10, hN="ballback", sq=min(1.0, k / 5)) for k in range(12)] \
             + [sample(2.2 + k / 10, shy=30 * (k == 5), shx=-10 * (k == 5)) for k in range(10)]
        return [{"sid": "s01", "t0": 0.0, "dur": 3.2, "casts": [{"id": "s01-mm", "samples": sm}]}]

    def test_picks_cover_the_risky_moments(self):
        ev = cs.pick_events(self.scenes(), 3.2, max_n=40)
        labels = " | ".join(e["label"] for e in ev)
        for want in ("first frame", "last frame", "open->ballback", "squeeze", "shoulder", "seat contact", "far arm"):
            self.assertIn(want, labels)
        self.assertEqual([e["t"] for e in ev], sorted(e["t"] for e in ev))

    def test_mid_grip_without_squeeze(self):
        sm = [sample(k / 10, hF="fist") for k in range(20)]
        ev = cs.pick_events([{"sid": "s01", "t0": 0.0, "dur": 2.0, "casts": [{"id": "s01-nn", "samples": sm}]}], 2.0, 40)
        self.assertTrue(any(e["label"] == "nn F grip fist" for e in ev))

    def test_max_keeps_priority(self):
        ev = cs.pick_events(self.scenes(), 3.2, max_n=4)
        self.assertEqual(len(ev), 4)
        self.assertTrue(all(e["prio"] <= 1 for e in ev))

    def test_duplicates_dropped(self):
        e = {"t": 1.0, "label": "a", "box": (0, 0, 200, 200), "prio": 1}
        out = cs.select([e, dict(e, t=1.1, label="b"), dict(e, t=1.1, box=(600, 600, 800, 800))], 10)
        self.assertEqual(len(out), 2)

    def test_manual_events_and_layout(self):
        ev = cs.manual_events([1.0, 2.0], [(0, 0, 100, 100)])
        self.assertEqual([e["t"] for e in ev], [1.0, 2.0])
        w, h, pos = cs.layout(5, cols=4, cell=400, label_h=44)
        self.assertEqual((w, h, pos[4]), (1600, 888, (0, 444)))


if __name__ == "__main__":
    unittest.main()
