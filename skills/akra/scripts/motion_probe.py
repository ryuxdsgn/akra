#!/usr/bin/env python3
"""Find fast camera moves and one-frame jumps before the render: frame-to-frame grey difference over time ranges.

  python3 motion_probe.py <project | video.mp4> --range 12.0,15.5 [--range 20,22] [--cuts 14.2,21.0] [--k 4]
  python3 motion_probe.py --frames-dir <folder of PNGs in time order> --fps 30

Source:
  a HyperFrames project folder   dense snapshots per range (`hyperframes snapshot --range a,b --frames N --no-end`)
  an .mp4                        frames are read with ffmpeg (-ss/-t, fps filter), no snapshot needed
  --frames-dir                   an existing PNG sequence (sorted by name), e.g. from an earlier snapshot run

For every range it prints the mean and the maximum mean-absolute grey difference between neighbouring frames, and the
spikes: a frame whose difference is more than K x the median of its window (default K 4, window 15 frames each side)
and above --min-diff grey levels (so a still shot's noise is not flagged). A fast pan or push-in over thin lines, a
pop or a snap shows up as a spike; a steady creep does not. Frames within --cut-pad frames of a time in --cuts
(shot cuts, where the picture is supposed to change at once) are ignored.
Exit 0 = no spikes, 1 = spikes found, 2 = usage problem. Pure Python + PIL (no numpy); ffmpeg only for .mp4 input.
"""
import argparse
import glob
import json
import os
import statistics
import subprocess
import sys
import tempfile

SCALE_W = 270            # frames are reduced to this width before comparing (speed, and it blurs sensor-like noise)
DEFAULT_K = 4.0
DEFAULT_MIN_DIFF = 1.5   # grey levels (0..255): a spike must also be at least this big
DEFAULT_WINDOW = 15      # frames on each side that make up the local median
DEFAULT_CUT_PAD = 2      # frames around a cut that are ignored
HF = "hyperframes@0.9.40"


def grey_small(img, width=SCALE_W):
    """PIL image -> small greyscale copy."""
    g = img.convert("L")
    if g.width > width:
        g = g.resize((width, max(1, round(g.height * width / g.width))))
    return g


def mad(a, b):
    """Mean absolute grey difference of two same-size 'L' images, 0..255."""
    from PIL import ImageChops
    hist = ImageChops.difference(a, b).histogram()
    n = a.width * a.height
    return sum(i * c for i, c in enumerate(hist)) / n if n else 0.0


def frame_diffs(images):
    """Difference between each frame and the previous one: len(images) - 1 values (diffs[i] is frame i+1 vs i)."""
    small = [grey_small(im) for im in images]
    return [mad(small[i], small[i + 1]) for i in range(len(small) - 1)]


def analyse(diffs, t0=0.0, fps=30.0, k=DEFAULT_K, min_diff=DEFAULT_MIN_DIFF, window=DEFAULT_WINDOW,
            cuts=(), cut_pad=DEFAULT_CUT_PAD):
    """{'n', 'mean', 'max', 'spikes': [{'t', 'diff', 'median'}]}. t is the time of the frame that jumped
    (t0 + (i + 1) / fps). Spikes near a cut are ignored."""
    spikes = []
    for i, d in enumerate(diffs):
        t = t0 + (i + 1) / fps
        if any(abs(t - c) <= cut_pad / fps + 1e-9 for c in cuts):
            continue
        around = diffs[max(0, i - window):i] + diffs[i + 1:i + 1 + window]
        med = statistics.median(around) if around else 0.0
        if d >= min_diff and d > k * med:
            spikes.append({"t": round(t, 3), "diff": round(d, 3), "median": round(med, 3)})
    return {"n": len(diffs), "mean": round(sum(diffs) / len(diffs), 3) if diffs else 0.0,
            "max": round(max(diffs), 3) if diffs else 0.0, "spikes": spikes}


# ---- frame sources ---------------------------------------------------------------------------------------------------

def _pngs(folder):
    return sorted(glob.glob(os.path.join(folder, "*.png")))


def _load(paths):
    from PIL import Image
    out = []
    for p in paths:
        with Image.open(p) as im:
            out.append(grey_small(im))
    return out


def frames_from_video(mp4, a, b, fps, out_dir):
    r = subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{a}", "-t", f"{b - a:.3f}", "-i", mp4,
                        "-vf", f"fps={fps:g},scale={SCALE_W}:-2", os.path.join(out_dir, "f%05d.png")],
                       capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError("ffmpeg failed: " + r.stderr.strip()[:400])
    return _pngs(out_dir)


def frames_from_project(project, a, b, fps, out_dir):
    n = max(2, round((b - a) * fps) + 1)
    r = subprocess.run(["npx", "--yes", HF, "snapshot", "--range", f"{a},{b}", "--frames", str(n), "--no-end",
                        "--keep", "--output", out_dir], cwd=project, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError("snapshot failed: " + (r.stderr.strip() or r.stdout.strip())[:400])
    return _pngs(out_dir)


def probe(source, ranges, fps=30.0, frames_dir=None, **kw):
    """One analysis dict per (a, b) range; `source` is a project folder or an .mp4 (ignored with frames_dir)."""
    results = []
    for a, b in ranges:
        with tempfile.TemporaryDirectory() as tmp:
            if frames_dir:
                paths = _pngs(frames_dir)
            elif str(source).lower().endswith(".mp4"):
                paths = frames_from_video(source, a, b, fps, tmp)
            else:
                paths = frames_from_project(source, a, b, fps, tmp)
            if len(paths) < 3:
                raise RuntimeError(f"range {a},{b}: only {len(paths)} frames, need at least 3")
            res = analyse(frame_diffs(_load(paths)), t0=a, fps=fps, **kw)
        res["range"] = [a, b]
        results.append(res)
    return results


def parse_range(text):
    try:
        a, b = (float(x) for x in text.split(","))
    except ValueError:
        raise argparse.ArgumentTypeError(f"range must be START,END in seconds: {text!r}")
    if not 0 <= a < b:
        raise argparse.ArgumentTypeError(f"range needs 0 <= START < END: {text!r}")
    return a, b


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("source", nargs="?", help="HyperFrames project folder or an .mp4")
    ap.add_argument("--range", dest="ranges", action="append", type=parse_range, help="START,END seconds (repeatable)")
    ap.add_argument("--frames-dir", help="folder of PNGs in time order instead of a project / mp4 (one --range, or none)")
    ap.add_argument("--fps", type=float, default=30.0)
    ap.add_argument("--k", type=float, default=DEFAULT_K, help="spike = diff > K x local median")
    ap.add_argument("--min-diff", type=float, default=DEFAULT_MIN_DIFF)
    ap.add_argument("--window", type=int, default=DEFAULT_WINDOW)
    ap.add_argument("--cuts", default="", help="shot cut times in seconds, comma separated (ignored)")
    ap.add_argument("--cut-pad", type=int, default=DEFAULT_CUT_PAD, help="frames ignored around each cut")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    if not a.source and not a.frames_dir:
        ap.error("give a project folder, an .mp4 or --frames-dir")
    ranges = a.ranges or ([(0.0, 0.0)] if a.frames_dir else None)
    if not ranges:
        ap.error("give at least one --range START,END")
    try:
        cuts = [float(x) for x in a.cuts.split(",") if x.strip()]
    except ValueError:
        ap.error("--cuts must be seconds, comma separated")
    try:
        results = probe(a.source, ranges, a.fps, a.frames_dir, k=a.k, min_diff=a.min_diff, window=a.window,
                        cuts=cuts, cut_pad=a.cut_pad)
    except (RuntimeError, OSError) as e:
        print(f"motion_probe: {e}", file=sys.stderr)
        return 2
    bad = sum(len(r["spikes"]) for r in results)
    if a.json:
        print(json.dumps({"ok": not bad, "results": results}, indent=2))
    else:
        for r in results:
            print(f"range {r['range'][0]:g}-{r['range'][1]:g}s: {r['n']} diffs, mean {r['mean']:.2f}, max {r['max']:.2f}, "
                  f"spikes {len(r['spikes'])}")
            for s in r["spikes"]:
                print(f"  SPIKE at {s['t']:.2f}s: diff {s['diff']:.2f} vs window median {s['median']:.2f}")
        print("PASS: no motion spikes" if not bad else f"FAIL: {bad} spike(s): slow the move, or add the cut to --cuts")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
