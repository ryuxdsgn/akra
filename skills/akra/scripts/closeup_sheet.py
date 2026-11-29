#!/usr/bin/env python3
"""Close-up sheet from the FINAL render: 2x crops of the moments where cartoon bodies usually break, in one JPG with time labels.
Required before a video goes to the user (references/build.md, "Close-up sheet"): the reviewer LOOKS at every crop.

  python3 closeup_sheet.py render/<channel-id>/<ep-id> [--channel ID] [--times 1.2,8.5] [--boxes x,y,w,h;x,y,w,h]
                           [--mp4 path] [--max 30] [--out path.jpg]

It reads the newest MP4 in <project>/renders/ (never re-renders). What it crops:
- first and last frame (loop seam), whole frame scaled down + 2x of the main character;
- every hand grip (a hand kind other than "open", e.g. fist / ballback / bottle): at the grip change and mid-grip;
- shoulder/collar during shoulder rolls (P.shx/shy) and at arm-raise extremes (wrist above the shoulder);
- body contact with furniture (seated or lying): hips and back on the seat/mattress;
- far-side limbs (far elbow + wrist, far knee + ankle) once per scene.
On a rig34 episode the times and crop boxes come from the episode's own cast data (pose_scene + rig34 computeP, screen
joints through the scene camera). Elsewhere, or to add moments, pass --times (and --boxes; without --boxes a time gets
the centre of the art area). Output: <project>/renders/closeup_sheet.jpg (or --out).
Needs ffmpeg, Pillow; node for the automatic picks."""
import argparse
import glob
import json
import math
import os
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

W, H, FPS = 1080, 1920, 30
CROP = 200                 # source px of a crop box side (shown at 2x = 400 px)
GRIP_KINDS = {"fist", "ballback", "bottle", "whistle", "centong", "thumb", "wall", "floor", "pinch", "dumb"}
NUM = r"-?\d*\.?\d+(?:[eE][-+]?\d+)?"

# rig34 sampler: like pose_qa.cjs, plus the fields the close-up picker needs (hand kinds, shoulder roll, squeeze)
SAMPLER = r"""
const fs = require("fs"); global.window = {};
const q = JSON.parse(fs.readFileSync(0, "utf8"));
for (const f of q.scripts) (0, eval)(fs.readFileSync(f, "utf8"));
const R = window.Rig34, r1 = (v) => Math.round(v * 10) / 10, out = {};
const computeP = R.computeP || ((ch, t) => { ch.el = { innerHTML: "", isConnected: true }; R.frame([ch], t); return ch._P; });
for (const sc of q.scenes) {
  out[sc.sid] = {};
  for (const c of sc.casts) {
    const ch = c.cfg; ch.C = R[c.C];
    for (const m of ch.mocap || []) m.M = window.MOCAP_CURL;
    const n = Math.floor(sc.dur * q.fps + 1e-9), s = [];
    for (let k = 0; k <= n; k++) {
      const t = k / q.fps, P = computeP(ch, t), S = R.skeleton(ch.C, P), J = {};
      for (const key in S) if (Array.isArray(S[key])) J[key] = S[key].map(r1);
      s.push({ t, J, hN: P.handN || "open", hF: P.handF || "open", shx: P.shx || 0, shy: P.shy || 0,
               sq: Math.max(P.sqN || 0, P.sqF || 0), sit: !!P.sit, lie: !!(P.lie || (P.lean || 0) < -55), view: P.view || "3q" });
    }
    out[sc.sid][c.id] = s;
  }
}
process.stdout.write(JSON.stringify(out));
"""


# ---------------------------------------------------------------- inputs
def latest_render(project):
    """Newest MP4 in <project>/renders/ (the final render)."""
    mp4s = [p for p in glob.glob(os.path.join(project, "renders", "*.mp4"))]
    if not mp4s:
        raise SystemExit(f"no MP4 in {project}/renders/: render first")
    return max(mp4s, key=os.path.getmtime)


def parse_times(s):
    return [round(float(x), 3) for x in re.split(r"[,\s]+", s.strip()) if x] if s else []


def parse_boxes(s):
    """'x,y,w,h;x,y,w,h' -> [(x0, y0, x1, y1)]"""
    out = []
    for part in (s or "").split(";"):
        if part.strip():
            x, y, w, h = (float(v) for v in part.split(","))
            out.append((x, y, x + w, y + h))
    return out


def duration(mp4):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", mp4],
                       capture_output=True, text=True, check=True)
    return float(r.stdout.strip())


# ---------------------------------------------------------------- camera (every #sid-cam scale tween, not just the first)
def camera_track(html, sid):
    """[(t0, t1, s0, s1, ox, oy, linear)] from tl.set / tl.fromTo on #sid-cam (scene-local seconds)."""
    e = re.escape(sid)
    segs = []
    for m in re.finditer(r'tl\.set\("#%s-cam",\{([^{}]*)\},\s*(%s)\s*\)' % (e, NUM), html):
        sc, org = re.search(r"scale:(%s)" % NUM, m.group(1)), re.search(r'svgOrigin:"(%s)\s+(%s)"' % (NUM, NUM), m.group(1))
        if sc and org:
            t = float(m.group(2))
            segs.append((t, t, float(sc.group(1)), float(sc.group(1)), float(org.group(1)), float(org.group(2)), True))
    for m in re.finditer(r'tl\.fromTo\("#%s-cam",\{([^{}]*)\},\{([^{}]*)\},\s*(%s)\s*\)' % (e, NUM), html):
        a, b = m.group(1), m.group(2)
        s0, s1 = re.search(r"scale:(%s)" % NUM, a), re.search(r"scale:(%s)" % NUM, b)
        org = re.search(r'svgOrigin:"(%s)\s+(%s)"' % (NUM, NUM), a) or re.search(r'svgOrigin:"(%s)\s+(%s)"' % (NUM, NUM), b)
        d = re.search(r"duration:(%s)" % NUM, b)
        if s0 and s1 and org and d:
            t = float(m.group(3))
            segs.append((t, t + float(d.group(1)), float(s0.group(1)), float(s1.group(1)), float(org.group(1)), float(org.group(2)),
                         'ease:"none"' in b))
    return sorted(segs)


def cam_at(track, t):
    """(scale, ox, oy) of the scene camera at local time t."""
    cur = (1.0, 540.0, 960.0)
    for t0, t1, s0, s1, ox, oy, lin in track:
        if t < t0:
            break
        if t >= t1:
            cur = (s1, ox, oy)
        else:
            u = (t - t0) / (t1 - t0)
            u = u if lin else 0.5 - 0.5 * math.cos(math.pi * u)
            cur = (s0 + (s1 - s0) * u, ox, oy)
    return cur


def to_screen(cast, p, cam):
    s = cast["s"]
    x, y = cast["x"] + p[0] * (-s if cast.get("mirror") else s), cast["y"] + p[1] * s
    k, ox, oy = cam
    return ox + (x - ox) * k, oy + (y - oy) * k


def box_around(points, pad=60, min_side=CROP):
    """Square crop box (x0, y0, x1, y1) around points, at least min_side, kept inside the frame."""
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
    side = max(min_side, max(xs) - min(xs) + 2 * pad, max(ys) - min(ys) + 2 * pad)
    side = min(side, W)
    x0 = min(max(0, cx - side / 2), W - side)
    y0 = min(max(0, cy - side / 2), H - side)
    return (round(x0), round(y0), round(x0 + side), round(y0 + side))


# ---------------------------------------------------------------- picking
def pick_events(scenes, total, max_n=30):
    """scenes: [{sid, t0, dur, casts:[{id, ..., samples:[{t, S (screen joints), hN, hF, shx, shy, sq, sit, lie}]}]}]
    -> [{t, label, box, prio}] sorted by time, at most max_n (priority keeps grips, contact and seams)."""
    ev = []

    def add(t, label, pts, prio, pad=60):
        ev.append({"t": round(t, 2), "label": label, "box": box_around(pts, pad), "prio": prio})
    first_cast, seen = None, set()
    for sc in scenes:
        for c in sc["casts"]:
            sm = c["samples"]
            if not sm:
                continue
            first_cast = first_cast or (sc, c)
            name = c["id"].rsplit("-", 1)[-1]
            g = lambda s, *ks: [s["S"][k] for k in ks if k in s["S"]]
            # grips: hand kind change (pickup / release / switch) and the middle of each grip span
            for side in "NF":
                hk = "h" + side
                spans, start = [], None
                for i, s in enumerate(sm):
                    on = s[hk] in GRIP_KINDS
                    prev = sm[i - 1][hk] if i else None
                    if i and s[hk] != prev:      # taking hold = top priority; letting go = second
                        add(sc["t0"] + s["t"] + 0.1, f"{name} {side} hand {prev}->{s[hk]}", g(s, "wr" + side, "el" + side), 1 if on else 2)
                    if on and start is None:
                        start = i
                    if (not on or i == len(sm) - 1) and start is not None:
                        spans.append((start, i))
                        start = None
                for a, b in spans:
                    if sm[b]["t"] - sm[a]["t"] < 0.6:
                        continue
                    m = sm[(a + b) // 2]
                    add(sc["t0"] + m["t"], f"{name} {side} grip {m[hk]}", g(m, "wr" + side, "el" + side), 1)
            # squeeze extreme
            sq = max(sm, key=lambda s: s["sq"])
            if sq["sq"] > 0.5:
                side = "N" if sq["hN"] == "ballback" else "F"
                add(sc["t0"] + sq["t"], f"{name} squeeze {sq['sq']:.2f}", g(sq, "wr" + side), 1)
            # shoulder roll extremes (collar / yoke)
            for key, fn in (("shy", max), ("shy", min), ("shx", min)):
                s = fn(sm, key=lambda s: s[key])
                if abs(s[key]) > 8:
                    add(sc["t0"] + s["t"], f"{name} shoulder {key} {s[key]:+.0f}", g(s, "neck", "shN", "shF", "head"), 2, pad=40)
            # arm raise extreme: wrist highest above its shoulder
            for side in "NF":
                s = min(sm, key=lambda s: s["S"]["wr" + side][1] - s["S"]["sh" + side][1])
                if s["S"]["wr" + side][1] < s["S"]["sh" + side][1] - 20:
                    add(sc["t0"] + s["t"], f"{name} {side} arm up (collar)", g(s, "neck", "sh" + side, "el" + side), 2, pad=40)
            # body contact with furniture, far-side limbs: once per character at top priority, then once per scene
            mid = sm[len(sm) // 2]
            first = name not in seen
            seen.add(name)
            if mid["lie"]:
                add(sc["t0"] + mid["t"], f"{name} lying contact", g(mid, "pel", "shN", "head"), 1 if first else 2, pad=30)
            elif mid["sit"]:
                add(sc["t0"] + mid["t"], f"{name} seat contact", g(mid, "pel", "hipN", "kneeN"), 1 if first else 3, pad=40)
            add(sc["t0"] + mid["t"], f"{name} far arm", g(mid, "shF", "elF", "wrF"), 1 if first else 3, pad=40)
            add(sc["t0"] + mid["t"], f"{name} far leg", g(mid, "kneeF", "ankF"), 2 if first else 4, pad=40)
    if first_cast:
        sc, c = first_cast
        s0 = c["samples"][0]
        ev.append({"t": 0.0, "label": "first frame (whole)", "box": (0, 0, W, H), "prio": 0})
        add(0.0, "first frame", s0["S"].values(), 0, pad=80)
        last = None
        for sc2 in scenes:
            for c2 in sc2["casts"]:
                if c2["samples"] and sc2["t0"] + c2["samples"][-1]["t"] >= total - 0.5:
                    last = c2["samples"][-1]
        if last:
            tl = round(max(0.0, total - 1.0 / FPS), 3)
            ev.append({"t": tl, "label": "last frame (whole)", "box": (0, 0, W, H), "prio": 0})
            add(tl, "last frame", last["S"].values(), 0, pad=80)
    return select(ev, max_n)


def select(ev, max_n):
    """Drop near-duplicates (same time within 0.25 s and overlapping boxes), keep the highest priority first, sort by time."""
    out = []
    for e in sorted(ev, key=lambda e: (e["prio"], e["t"])):
        dup = any(abs(e["t"] - o["t"]) < 0.25 and _iou(e["box"], o["box"]) > 0.5 for o in out)
        if not dup:
            out.append(e)
        if len(out) >= max_n:
            break
    return sorted(out, key=lambda e: e["t"])


def _iou(a, b):
    ix = max(0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union else 0.0


def manual_events(times, boxes):
    boxes = boxes or [(W / 2 - 300, 500, W / 2 + 300, 1100)]
    return [{"t": t, "label": "manual", "box": tuple(round(v) for v in b), "prio": 0} for t in times for b in boxes]


def auto_scenes(project, channel=None, fps=10):
    """Screen-space samples of every rig34 cast, or None when the episode has no rig34."""
    try:
        import pose_scene
    except ImportError:          # installations without the rig34 pose kit: --times/--boxes only
        return None
    ex = pose_scene.extract(project, channel=channel)
    if ex is None:
        return None
    payload = {"scripts": ex["scripts"], "fps": fps,
               "scenes": [{"sid": s["sid"], "dur": s["dur"], "casts": [{"id": c["id"], "C": c["C"], "cfg": c["cfg"]} for c in s["casts"]]}
                          for s in ex["scenes"]]}
    r = subprocess.run(["node", "-e", SAMPLER], input=json.dumps(payload), capture_output=True, text=True, cwd=project)
    if r.returncode != 0:
        raise RuntimeError("rig sampler failed: " + (r.stderr or r.stdout)[:400])
    raw = json.loads(r.stdout)
    out = []
    for s in ex["scenes"]:
        html = Path(project, "compositions", s["sid"] + ".html").read_text(encoding="utf-8")
        track = camera_track(html, s["sid"])
        casts = []
        for c in s["casts"]:
            sm = raw[s["sid"]][c["id"]]
            for x in sm:
                cam = cam_at(track, x["t"])
                x["S"] = {k: to_screen(c, v, cam) for k, v in x.pop("J").items()}
            casts.append(dict(c, samples=sm))
        out.append({"sid": s["sid"], "t0": s["t0"], "dur": s["dur"], "casts": casts})
    return out


# ---------------------------------------------------------------- output
def grab(mp4, t, png):
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{t:.3f}", "-i", mp4, "-frames:v", "1", png], check=True)
    if not os.path.exists(png):   # a seek past the last decodable frame writes nothing: take the final frame instead
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-sseof", "-0.1", "-i", mp4, "-update", "1", "-frames:v", "1", png], check=True)


def layout(n, cols=4, cell=400, label_h=44):
    """(sheet width, height, [(x, y) of each cell])"""
    rows = max(1, math.ceil(n / cols))
    pos = [((i % cols) * cell, (i // cols) * (cell + label_h)) for i in range(n)]
    return cols * cell, rows * (cell + label_h), pos


def make_sheet(mp4, events, out, tmp):
    from PIL import Image, ImageDraw, ImageFont
    cell, lh = 400, 44
    sw, sh, pos = layout(len(events), cell=cell, label_h=lh)
    sheet = Image.new("RGB", (sw, sh), "white")
    dr = ImageDraw.Draw(sheet)
    try:
        font = ImageFont.truetype("/System/Library/Fonts/Supplemental/Arial.ttf", 17)
    except OSError:
        font = ImageFont.load_default()
    frames = {}
    for e in events:
        if e["t"] not in frames:
            p = os.path.join(tmp, f"f_{e['t']:.2f}.png")
            grab(mp4, e["t"], p)
            frames[e["t"]] = Image.open(p).convert("RGB")
        im = frames[e["t"]]
        x0, y0, x1, y1 = e["box"]
        crop = im.crop((x0, y0, x1, y1))
        k = min(cell / crop.width, cell / crop.height)            # keep the aspect (whole frames are 9:16)
        crop = crop.resize((max(1, round(crop.width * k)), max(1, round(crop.height * k))), Image.LANCZOS)
        cx, cy = pos[events.index(e)]
        sheet.paste(crop, (cx + (cell - crop.width) // 2, cy + lh + (cell - crop.height) // 2))
        dr.rectangle([cx, cy, cx + cell - 1, cy + lh - 1], fill="#222222")
        zoom = k
        dr.text((cx + 8, cy + 4), f"{e['t']:.2f}s  x{zoom:.1f}", fill="#FFD84D", font=font)
        dr.text((cx + 8, cy + 23), e["label"][:44], fill="#FFFFFF", font=font)
        dr.rectangle([cx, cy, cx + cell - 1, cy + cell + lh - 1], outline="#888888")
    sheet.save(out, quality=88)
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("project")
    ap.add_argument("--channel")
    ap.add_argument("--times", help="extra times in seconds, comma separated")
    ap.add_argument("--boxes", help="crop boxes x,y,w,h;... for --times (default: centre of the art area)")
    ap.add_argument("--mp4", help="render to read (default: newest in renders/)")
    ap.add_argument("--max", type=int, default=36, help="most automatic crops")
    ap.add_argument("--no-auto", action="store_true", help="only --times/--boxes")
    ap.add_argument("--out")
    a = ap.parse_args()
    project = os.path.abspath(a.project)
    mp4 = a.mp4 or latest_render(project)
    total = duration(mp4)
    channel = None
    if a.channel:
        cj = Path(HERE).parents[2] / "channels" / a.channel / "channel.json"
        channel = json.loads(cj.read_text()) if cj.is_file() else None
    events = []
    if not a.no_auto:
        sc = auto_scenes(project, channel)
        if sc is None:
            print("no rig34 casts found: pass --times (and --boxes)")
        else:
            events = pick_events(sc, total, a.max)
    events += manual_events(parse_times(a.times), parse_boxes(a.boxes))
    if not events:
        events = manual_events([0.0, max(0.0, total - 1.0 / FPS)], [(0, 0, W, H)])
    events = [dict(e, t=min(max(0.0, e["t"]), total - 1.0 / FPS)) for e in events]
    events.sort(key=lambda e: e["t"])
    out = a.out or os.path.join(project, "renders", "closeup_sheet.jpg")
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        make_sheet(mp4, events, out, tmp)
    print(f"{mp4} -> {out}  ({len(events)} crops). LOOK at every crop before sending the video:")
    print("  grips (back of the near hand, fingers of the far hand, no prop through a hand), collar/neck (no skin gap),")
    print("  contact (body ON the seat/mattress), far limbs (behind torso and surfaces), first = last frame.")


if __name__ == "__main__":
    main()
