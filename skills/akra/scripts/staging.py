#!/usr/bin/env python3
"""Blocking (staging) checks for an episode, before build: where each character stands per beat, how big they come
out on screen, and whether the plan reads. Pure Python (no Chrome) for `check`; `sheet` shoots each env variant's
background once with one headless Chrome and caches it.

  python3 staging.py check <episode.json> [--channel-json PATH] [--json]
  python3 staging.py sheet <episode.json> [--out PNG] [--channel-json PATH]

The plan is the episode's optional `blocking` list (schema: references/shot-plan.md, "Blocking plan"). Each entry is
one beat: t_start/t_end (or "shots": [first, last] shot indices), env + variant, cast {NAME: {x, y[, facing, moving,
offscreen]} | "layout"} or "layout", optional reach / interacts / props / acting / layout_deviation_reason.

The checks use the env module's own staging helpers (library/envs/<env>.py): camera(variant), floor_to_screen,
rig_scale and stage(variant), and the real body sizes of the house cast (BODY_CM in the env's rooms package). An env
without those helpers is skipped with a WARN. Exit 1 when any FAIL. Thresholds below.
"""
import argparse
import hashlib
import importlib.util
import json
import math
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]

RATIO_TOL = 0.08          # on-screen height vs real height ratio (relative to the shot's main row: reference())
LOST_MIN = 0.70           # an acting character's on-screen height / the tallest one's (animals: scale / largest scale)
INTERACT_CM = (40, 150)   # an interacting pair stands this far apart (map cm, feet to feet)
LAYOUT_CM = 60            # farther than this from the env's layout spot needs a reason
REASON_MIN = 40           # characters in a layout_deviation_reason
HIDE_MAX = 0.15           # a nearer body covers at most this share of another's body box
FACE_MAX = 0.05           # ... and (almost) none of a face
REACH_MARGIN = 15         # cm of air between a reach envelope and anyone / any named prop (map)
PERSON_CM = 100           # real height at or above this = a person; below = an animal (scale-normalised checks)
UNITS_PER_CM = 3.77       # rig34 units per cm (house rooms geom.UNITS_PER_CM)
CAP_TOP = 1455            # caption band top when the channel sets none
CAP_H = 140
BODY_K = 0.7              # body box width share (arms in) used for overlap, like the house layout search
FRAMES = ("wide", "medium", "close")
REL_DIRS = {"front": 0.0, "right": 90.0, "back": 180.0, "left": 270.0}


# ---------------------------------------------------------------- env access
_ENVS = {}


def load_env(name, root=ROOT):
    """The env module library/envs/<name>.py, or None when it does not exist (public tree) or fails to load."""
    key = (str(root), name)
    if key not in _ENVS:
        path = Path(root) / "library" / "envs" / f"{name}.py"
        mod = None
        if path.is_file():
            try:
                spec = importlib.util.spec_from_file_location(
                    "_staging_env_" + name + "_" + hashlib.md5(str(path).encode()).hexdigest()[:6], path)
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
            except Exception:  # noqa: BLE001  (a broken env is reported as a WARN, never a crash)
                mod = None
        _ENVS[key] = mod
    return _ENVS[key]


def body_sizes(mod):
    """{who (lowercase): (height cm, half width cm)} from the env (BODY_CM on the module or its rooms package)."""
    got = getattr(mod, "BODY_CM", None)
    if got is None and hasattr(mod, "_rooms"):
        try:
            got = getattr(mod._rooms()[1], "BODY_CM", None)
        except Exception:  # noqa: BLE001
            got = None
    return dict(got) if got else None


def has_helpers(mod):
    return mod is not None and all(callable(getattr(mod, f, None)) for f in ("floor_to_screen", "rig_scale", "stage", "camera"))


def frame_of(mod, variant):
    if hasattr(mod, "split3"):
        try:
            return mod.split3(variant)[2]
        except Exception:  # noqa: BLE001
            pass
    for f in FRAMES[1:]:
        if variant.endswith("_" + f):
            return f
    return "wide"


def px_per_cm(mod, variant, cam, x, y):
    if hasattr(cam, "px_per_cm"):
        return cam.px_per_cm(x, y)
    return mod.rig_scale(variant, x, y) * UNITS_PER_CM


def bearing_vec(b):
    """Compass bearing (0 = north = -y on the map, 90 = east = +x) -> unit map vector."""
    a = math.radians(b)
    return (math.sin(a), -math.cos(a))


# ---------------------------------------------------------------- plan parsing
def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def entry_times(entry, shots):
    """(t_start, t_end) of a blocking entry: its own times, or the span of its "shots": [first, last] indices."""
    if _num(entry.get("t_start")) and _num(entry.get("t_end")):
        return float(entry["t_start"]), float(entry["t_end"])
    idx = entry.get("shots")
    if isinstance(idx, int) and not isinstance(idx, bool):
        idx = [idx, idx]
    if isinstance(idx, list) and len(idx) == 2 and all(isinstance(i, int) and 0 <= i < len(shots or []) for i in idx):
        return float(shots[idx[0]]["t_start"]), float(shots[idx[1]]["t_end"])
    return None


def schema_errors(ep):
    """Problems with the shape of `blocking` (empty = well formed). Does not need the env."""
    bl = ep.get("blocking")
    if bl is None:
        return []
    if not isinstance(bl, list) or not bl:
        return ["blocking: must be a non-empty list of beats"]
    out = []
    shots = ep.get("shots") if isinstance(ep.get("shots"), list) else []
    for i, e in enumerate(bl):
        p = f"blocking[{i}]"
        if not isinstance(e, dict):
            out.append(f"{p}: must be an object")
            continue
        tt = entry_times(e, shots)
        if tt is None:
            out.append(f"{p}: needs t_start/t_end or shots [first, last]")
        elif tt[1] <= tt[0]:
            out.append(f"{p}: t_end must be after t_start")
        for k in ("env", "variant"):
            if not isinstance(e.get(k), str) or not e.get(k):
                out.append(f"{p}.{k}: required string")
        cast = e.get("cast")
        if cast != "layout":
            if not isinstance(cast, dict) or not cast:
                out.append(f"{p}.cast: {{NAME: {{x, y}}}} or \"layout\"")
            else:
                for who, v in cast.items():
                    if v == "layout":
                        continue
                    if not (isinstance(v, dict) and _num(v.get("x")) and _num(v.get("y"))):
                        out.append(f"{p}.cast.{who}: needs x and y (map cm) or \"layout\"")
                    elif "facing" in v and not _num(v["facing"]):
                        out.append(f"{p}.cast.{who}.facing: compass degrees")
        names = set(cast) if isinstance(cast, dict) else None
        for r in _list(e.get("reach")):
            if not (isinstance(r, dict) and isinstance(r.get("who"), str) and _num(r.get("cm")) and r["cm"] > 0):
                out.append(f"{p}.reach: each needs who and cm > 0")
            elif names is not None and r["who"] not in names:
                out.append(f"{p}.reach: {r['who']} is not in the cast")
        for pair in e.get("interacts") or []:
            if not (isinstance(pair, list) and len(pair) == 2 and all(isinstance(w, str) for w in pair)):
                out.append(f"{p}.interacts: pairs of names")
            elif names is not None and not set(pair) <= names:
                out.append(f"{p}.interacts: {pair} not both in the cast")
        props = e.get("props")
        if props is not None and not (isinstance(props, dict) and all(
                isinstance(v, dict) and (("rect" in v and isinstance(v["rect"], list) and len(v["rect"]) == 4)
                                         or (_num(v.get("x")) and _num(v.get("y")))) for v in props.values())):
            out.append(f"{p}.props: {{name: {{x, y[, r, h]}} | {{rect: [x, y, w, h][, h_cm]}}}}")
        r = e.get("layout_deviation_reason")
        if r is not None and not isinstance(r, (str, dict)):
            out.append(f"{p}.layout_deviation_reason: a string, or {{NAME: string}}")
    return out


def _list(v):
    if v is None:
        return []
    return v if isinstance(v, list) else [v]


def reason_for(entry, who):
    r = entry.get("layout_deviation_reason")
    if isinstance(r, dict):
        r = r.get(who)
    return r if isinstance(r, str) else None


def resolve_cast(entry, mod, variant):
    """{NAME: {"x", "y", "facing", "moving", "offscreen", "layout": True when taken from stage()}}."""
    try:
        lay = {k.lower(): v for k, v in mod.stage(variant).items()}
    except Exception:  # noqa: BLE001
        lay = {}
    cast = entry["cast"]
    if cast == "layout":
        cast = {w.upper(): "layout" for w in lay}
    out = {}
    for who, v in cast.items():
        if v == "layout":
            p = lay.get(who.lower())
            if p is None:
                raise ValueError(f"{who}: no layout spot in {entry['env']} {variant}")
            out[who] = {"x": float(p[0]), "y": float(p[1]), "layout": True}
        else:
            out[who] = {"x": float(v["x"]), "y": float(v["y"]), "facing": v.get("facing"), "moving": bool(v.get("moving")),
                        "offscreen": bool(v.get("offscreen"))}
    return out, lay


# ---------------------------------------------------------------- geometry
def _inter(a, b):
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    return ix * iy


def _area(b):
    return max(1.0, (b[2] - b[0]) * (b[3] - b[1]))


def _narrow(b, k=BODY_K):
    cx, hw = (b[0] + b[2]) / 2, (b[2] - b[0]) / 2 * k
    return (cx - hw, b[1], cx + hw, b[3])


def _face(b, animal):
    cx, w, h = (b[0] + b[2]) / 2, b[2] - b[0], b[3] - b[1]
    return (cx - w * 0.22, b[1], cx + w * 0.22, b[1] + h * (0.5 if animal else 0.17))


def _seg_dist(p, a, b):
    ax, ay = b[0] - a[0], b[1] - a[1]
    L2 = ax * ax + ay * ay
    u = 0.0 if L2 == 0 else max(0.0, min(1.0, ((p[0] - a[0]) * ax + (p[1] - a[1]) * ay) / L2))
    return math.hypot(p[0] - a[0] - u * ax, p[1] - a[1] - u * ay)


def _rect_dist(seg_a, seg_b, rect):
    """Map distance from a segment to a rectangle [x, y, w, h] (0 when they touch)."""
    x, y, w, h = rect
    if any(x <= q[0] <= x + w and y <= q[1] <= y + h for q in (seg_a, seg_b)):
        return 0.0
    corners = [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]
    d = min(_seg_dist(c, seg_a, seg_b) for c in corners)
    for i in range(4):
        c0, c1 = corners[i], corners[(i + 1) % 4]
        d = min(d, _seg_dist(seg_a, c0, c1), _seg_dist(seg_b, c0, c1))
    return d


def reach_dir(r, m):
    """Map unit vector of a reach: r["dir"] = compass degrees, or front/back/left/right of the character's facing."""
    d = r.get("dir", "back")
    if _num(d):
        return bearing_vec(d)
    if d in REL_DIRS and _num(m.get("facing")):
        return bearing_vec(m["facing"] + REL_DIRS[d])
    return None


# ---------------------------------------------------------------- one beat
def reference(members):
    """The member whose scale anchors the height-ratio check: the one with the most other people within RATIO_TOL of
    its scale (the shot's main row), ties to the nearest. A lone far character is then the one reported."""
    if not members:
        return None

    def score(r):
        return (sum(abs(m["k"] / r["k"] - 1) <= RATIO_TOL for m in members), r["k"])
    return max(members, key=score)


def measure(entry, i, mod, shots=(), cap_top=CAP_TOP):
    """-> {"i", "t", "env", "variant", "rows": [...], "pairs": [...], "reach": [...], "findings": [...]}."""
    variant = entry["variant"]
    res = {"i": i, "t": entry_times(entry, shots), "env": entry["env"], "variant": variant, "rows": [], "pairs": [],
           "reach": [], "findings": []}

    def find(level, rule, msg, who=None):
        res["findings"].append({"level": level, "rule": rule, "entry": i, "who": who, "msg": msg})
    if not has_helpers(mod):
        find("WARN", "env", f"{entry['env']}: no staging helpers (floor_to_screen / rig_scale / stage / camera); skipped")
        return res
    sizes = body_sizes(mod)
    if not sizes:
        find("WARN", "env", f"{entry['env']}: no body sizes (BODY_CM); skipped")
        return res
    try:
        cam = mod.camera(variant)
        cast, lay = resolve_cast(entry, mod, variant)
    except Exception as exc:  # noqa: BLE001
        find("FAIL", "plan", f"{variant}: {exc}")
        return res
    res["cam"] = cam
    W, H = getattr(cam, "w", 1080), getattr(cam, "h_px", 1920)
    frame = frame_of(mod, variant)
    res["frame"], res["size"], res["cap_top"] = frame, (W, H), cap_top
    acting = set(entry.get("acting") or cast)
    M = {}
    for who, m in cast.items():
        key = who.lower()
        if key not in sizes:
            find("WARN", "plan", f"{who}: no real size known in {entry['env']}; not checked", who)
            continue
        h_cm, hw_cm = sizes[key]
        s = mod.floor_to_screen(variant, m["x"], m["y"])
        k = px_per_cm(mod, variant, cam, m["x"], m["y"]) if s else 0.0
        if not s or k <= 0:
            find("FAIL", "off_frame", f"{who} at map ({m['x']:g},{m['y']:g}) is behind the camera", who)
            continue
        box = (s[0] - hw_cm * k, s[1] - h_cm * k, s[0] + hw_cm * k, s[1] + 5 * k)
        M[who] = dict(m, who=who, h_cm=h_cm, hw_cm=hw_cm, animal=h_cm < PERSON_CM, sx=s[0], sy=s[1], k=k,
                      h_px=h_cm * k, box=box, scale=mod.rig_scale(variant, m["x"], m["y"]))
    people = [m for m in M.values() if not m["animal"]]
    ref = reference(people or list(M.values()))
    tallest = max((m["h_px"] for m in people), default=None)
    kmax_people = max((m["k"] for m in people), default=None)
    for who, m in M.items():
        m["ratio"] = m["k"] / ref["k"]
        lay_p = lay.get(who.lower())
        m["layout_cm"] = None if lay_p is None else math.hypot(m["x"] - lay_p[0], m["y"] - lay_p[1])
        m["reason"] = reason_for(entry, who)
        if abs(m["ratio"] - 1) > RATIO_TOL:
            find("FAIL", "height_ratio", f"{who}: on-screen height is {m['ratio']:.2f} of its real ratio to {ref['who']} "
                 f"(limit 1 +-{RATIO_TOL:g}): {'too far back' if m['ratio'] < 1 else 'too near'}", who)
        if who in acting and tallest:
            lost = (m["k"] / kmax_people) if m["animal"] else (m["h_px"] / tallest)
            m["lost"] = lost
            if lost < LOST_MIN:
                if m["reason"] and len(m["reason"]) >= REASON_MIN:
                    find("WARN", "lost_in_back", f"{who}: {lost:.2f} of the tallest (< {LOST_MIN:g}), reason given", who)
                else:
                    find("FAIL", "lost_in_back", f"{who}: on-screen size {lost:.2f} of the tallest (< {LOST_MIN:g}); "
                         "bring them forward to the cast row", who)
        if m["layout_cm"] is not None and m["layout_cm"] > LAYOUT_CM and not m.get("layout"):
            if not m["reason"]:
                find("FAIL", "layout_deviation", f"{who}: {m['layout_cm']:.0f} cm from the layout spot (> {LAYOUT_CM}) "
                     "without layout_deviation_reason", who)
            elif len(m["reason"]) < REASON_MIN:
                find("FAIL", "layout_deviation", f"{who}: layout_deviation_reason under {REASON_MIN} characters", who)
        if not m.get("offscreen"):
            x0, y0, x1, y1 = m["box"]
            why = []
            if x0 < 0 or x1 > W:
                why.append(f"sides {x0:.0f}..{x1:.0f} px of 0..{W}")
            if y0 < 0:
                why.append(f"head at y {y0:.0f}")
            if frame == "medium" and m["sy"] > cap_top:
                why.append(f"feet y {m['sy']:.0f} below the caption band top {cap_top}")
            elif frame == "wide" and y1 > H:
                why.append(f"feet y {m['sy']:.0f} below the frame")
            if why:
                find("FAIL", "off_frame", f"{who}: body box leaves the frame ({'; '.join(why)})", who)
    # pairs: overlap, faces, distances
    names = list(M)
    inter = {frozenset(p) for p in entry.get("interacts") or [] if isinstance(p, list) and len(p) == 2}
    for a_i, a in enumerate(names):
        for b in names[a_i + 1:]:
            A, B = M[a], M[b]
            near, far = (A, B) if A["k"] >= B["k"] else (B, A)
            hid = _inter(near["box"], _narrow(far["box"])) / _area(_narrow(far["box"]))
            fc = _face(far["box"], far["animal"])
            face = _inter(_narrow(near["box"], 1.0), fc) / _area(fc)
            dist = math.hypot(A["x"] - B["x"], A["y"] - B["y"])
            gap_px = max(_narrow(A["box"])[0], _narrow(B["box"])[0]) - min(_narrow(A["box"])[2], _narrow(B["box"])[2])
            res["pairs"].append({"a": a, "b": b, "cm": dist, "gap_px": gap_px, "hidden": hid, "face": face,
                                 "interacts": frozenset((a, b)) in inter})
            if hid > HIDE_MAX:
                find("FAIL", "overlap", f"{near['who']} covers {hid:.0%} of {far['who']}'s body (> {HIDE_MAX:.0%})", far["who"])
            if face > FACE_MAX:
                find("FAIL", "overlap", f"{near['who']} covers {far['who']}'s face ({face:.0%})", far["who"])
    for pair in inter:
        a, b = sorted(pair)
        if a in cast and b in cast and a in M and b in M:
            d = math.hypot(M[a]["x"] - M[b]["x"], M[a]["y"] - M[b]["y"])
            if d > INTERACT_CM[1]:
                find("FAIL", "too_far", f"{a}-{b} interact but stand {d:.0f} cm apart (> {INTERACT_CM[1]})", a)
            elif d < INTERACT_CM[0]:
                find("FAIL", "too_far", f"{a}-{b} stand {d:.0f} cm apart (< {INTERACT_CM[0]}: too close)", a)
    # reach envelopes
    props = entry.get("props") or {}
    for r in _list(entry.get("reach")):
        who = r["who"]
        if who not in M:
            continue
        m = M[who]
        v = reach_dir(r, m)
        if v is None:
            find("FAIL", "reach", f"{who}: reach dir {r.get('dir', 'back')!r} needs the character's facing (compass deg)", who)
            continue
        a = (m["x"], m["y"])
        b = (m["x"] + v[0] * r["cm"], m["y"] + v[1] * r["cm"])
        hz = float(r.get("height_cm", 0) or 0)
        env_px = None
        if hasattr(cam, "project"):
            pts = [cam.project((q[0], q[1], z)) for q in (a, b) for z in (0.0, hz)]
            pts = [p for p in pts if p]
            if pts:
                env_px = (min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts))
        rec = {"who": who, "limb": r.get("limb", ""), "cm": r["cm"], "height_cm": hz, "a": a, "b": b, "box": env_px, "gaps": {}}
        res["reach"].append(rec)
        for o, om in M.items():
            if o == who:
                continue
            gap = _seg_dist((om["x"], om["y"]), a, b) - om["hw_cm"] * BODY_K
            on_screen = env_px is not None and _inter(env_px, _narrow(om["box"])) > 0
            rec["gaps"][o] = (gap, on_screen)
            if gap < REACH_MARGIN:
                find("FAIL", "reach", f"{who} {rec['limb'] or 'reach'} {r['cm']:g} cm: {o} is {gap:.0f} cm from the envelope "
                     f"(< {REACH_MARGIN} cm margin)", o)
            elif on_screen:
                find("FAIL", "reach", f"{who} {rec['limb'] or 'reach'} {r['cm']:g} cm: on screen the envelope touches {o}", o)
        for pn, pv in props.items():
            if "rect" in pv:
                gap = _rect_dist(a, b, pv["rect"])
            else:
                gap = _seg_dist((pv["x"], pv["y"]), a, b) - float(pv.get("r", 10))
            rec["gaps"][pn] = (gap, False)
            if gap < REACH_MARGIN:
                find("FAIL", "reach", f"{who} {rec['limb'] or 'reach'} {r['cm']:g} cm: prop {pn} is {gap:.0f} cm from the envelope "
                     f"(< {REACH_MARGIN} cm margin)", pn)
    res["rows"] = [M[w] for w in names]
    return res


# ---------------------------------------------------------------- episode
HOUSE_PREFIXES = ("house_",)   # env ids drawn from a house map; library/house_map.json {"prefixes": [...]} adds more


def house_prefixes(root=ROOT):
    """Env-id prefixes that mark a house-map env: "house_" plus the "prefixes" list of library/house_map.json (local)."""
    try:
        extra = json.loads((Path(root) / "library" / "house_map.json").read_text(encoding="utf-8")).get("prefixes") or []
    except (OSError, ValueError):
        extra = []
    return tuple(dict.fromkeys(list(HOUSE_PREFIXES) + [str(x) for x in extra]))


def house_envs(ep, project=None, root=ROOT):
    """House-map envs an episode uses (ids with a house_prefixes() prefix): in its shots, its blocking, or its render
    project's library record."""
    pre, out = house_prefixes(root), set()
    for s in ep.get("shots") or []:
        if isinstance(s, dict) and str(s.get("env", "")).startswith(pre):
            out.add(s["env"])
    for e in ep.get("blocking") or []:
        if isinstance(e, dict) and str(e.get("env", "")).startswith(pre):
            out.add(e["env"])
    if project:
        try:
            rec = json.loads((Path(project) / ".lib_used.json").read_text(encoding="utf-8"))
            out |= {k for k in (rec.get("items") or {}) if k.startswith(pre)}
        except (OSError, ValueError):
            pass
    return sorted(out)


def check_episode(ep, root=ROOT, cap_top=CAP_TOP):
    """-> (results per entry, findings). Schema problems are FAIL findings with entry None."""
    errs = schema_errors(ep)
    if errs:
        return [], [{"level": "FAIL", "rule": "schema", "entry": None, "who": None, "msg": e} for e in errs]
    results, finds = [], []
    shots = ep.get("shots") or []
    for i, e in enumerate(ep.get("blocking") or []):
        mod = load_env(e["env"], root)
        r = measure(e, i, mod, shots, cap_top)
        results.append(r)
        finds += r["findings"]
    return results, finds


def status(findings):
    return "FAIL" if any(f["level"] == "FAIL" for f in findings) else "PASS"


def cap_top_of(channel):
    try:
        return int(((channel or {}).get("brand") or {}).get("cap_top") or CAP_TOP)
    except (TypeError, ValueError):
        return CAP_TOP


def channel_for(episode_path):
    """The channel.json next to channels/<id>/episodes/<ep>.json, or {}."""
    p = Path(episode_path).resolve()
    cj = p.parent.parent / "channel.json"
    try:
        return json.loads(cj.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _sig(r):
    return (r["env"], r["variant"], tuple((m["who"], round(m["x"], 1), round(m["y"], 1), bool(m.get("moving"))) for m in r["rows"]))


def table(results):
    lines, prev = [], None
    for r in results:
        t = r["t"] or (0, 0)
        lines.append(f"#{r['i']:<2} {t[0]:6.2f}-{t[1]:6.2f}s  {r['env']} {r['variant']}")
        if not r["rows"]:
            continue
        same = prev is not None and _sig(prev) == _sig(r)
        prev = r
        if same:
            lines.append("    cast as above")
        else:
            lines += _cast_rows(r)
        lines += _extra_rows(r)
    return "\n".join(lines)


def _cast_rows(r):
    lines = []
    lines.append(f"    {'who':8} {'map x,y cm':>15} {'feet px':>12} {'h px':>6} {'ratio':>6} {'size':>5} {'layout':>7}  nearest")
    for m in r["rows"]:
        near = [p for p in r["pairs"] if m["who"] in (p["a"], p["b"])]
        nb = min(near, key=lambda p: p["cm"]) if near else None
        nb_s = (f"{(nb['b'] if nb['a'] == m['who'] else nb['a'])} {nb['cm']:.0f} cm / {nb['gap_px']:.0f} px"
                if nb else "-")
        lay = "-" if m["layout_cm"] is None else ("spot" if m.get("layout") else f"{m['layout_cm']:.0f}cm")
        flags = "".join(f for f, on in ((" moving", m.get("moving")), (" reason", m.get("reason"))) if on)
        lines.append(f"    {m['who']:8} {m['x']:7.1f},{m['y']:6.1f} {m['sx']:6.0f},{m['sy']:5.0f} {m['h_px']:6.0f} "
                     f"{m['ratio']:6.2f} {m.get('lost', 1.0):5.2f} {lay:>7}  {nb_s}{flags}")
    return lines


def _extra_rows(r):
    lines = []
    for p in r["pairs"]:
        if p["interacts"]:
            lines.append(f"    interacts {p['a']}-{p['b']}: {p['cm']:.0f} cm (limit {INTERACT_CM[0]}..{INTERACT_CM[1]})")
    for rc in r["reach"]:
        g = ", ".join(f"{o} {v[0]:.0f} cm{' (screen hit)' if v[1] else ''}" for o, v in rc["gaps"].items())
        lines.append(f"    reach {rc['who']} {rc['limb']} {rc['cm']:g} cm up {rc['height_cm']:g}: gaps {g} (min {REACH_MARGIN})")
    return lines


def plan_points(ep, root=ROOT):
    """The planned screen feet and rig scale per beat (for pose QA): [{"i", "t0", "t1", "who", "sx", "sy", "scale",
    "moving", "animal"}]. Beats whose env has no helpers are left out."""
    out = []
    if schema_errors(ep):
        return out
    shots = ep.get("shots") or []
    for i, e in enumerate(ep.get("blocking") or []):
        mod = load_env(e["env"], root)
        if not has_helpers(mod):
            continue
        tt = entry_times(e, shots)
        try:
            cast, _ = resolve_cast(e, mod, e["variant"])
        except Exception:  # noqa: BLE001
            continue
        sizes = body_sizes(mod) or {}
        for who, m in cast.items():
            s = mod.floor_to_screen(e["variant"], m["x"], m["y"])
            if not s:
                continue
            h = (sizes.get(who.lower()) or (PERSON_CM, 0))[0]
            out.append({"i": i, "t0": tt[0], "t1": tt[1], "who": who, "sx": s[0], "sy": s[1],
                        "scale": mod.rig_scale(e["variant"], m["x"], m["y"]), "moving": bool(m.get("moving")),
                        "animal": h < PERSON_CM})
    return out


# ---------------------------------------------------------------- sheet
SHEET_K = 0.36                     # camera frame scale on the sheet
MAP_W = 640
COL = {"ok": (46, 156, 126), "bad": (226, 70, 60), "ink": (43, 26, 18), "cone": (242, 102, 31), "reach": (226, 93, 79)}
PALETTE = [(229, 179, 58), (212, 106, 94), (126, 142, 88), (233, 150, 63), (79, 163, 200), (142, 91, 208)]


def _font(size):
    from PIL import ImageFont
    for f in ("/System/Library/Fonts/Helvetica.ttc", "/Library/Fonts/Arial.ttf",
              "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(f, size)
        except OSError:
            continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def _shoot_cjs(mod):
    rooms = getattr(mod, "_ROOMS", None)
    p = Path(rooms) / "shoot.cjs" if rooms else None
    return p if p and p.is_file() else None


def backgrounds(pairs, root=ROOT, cache=None):
    """{(env, variant): PNG path or None}: each env variant's room drawn once (one headless Chrome for all of them),
    cached under render/_cache/staging by a hash of the SVG."""
    cache = Path(cache or Path(root) / "render" / "_cache" / "staging")
    cache.mkdir(parents=True, exist_ok=True)
    out, jobs, shooter = {}, [], None
    tmp = tempfile.mkdtemp(prefix="staging-")
    for env, variant in pairs:
        mod = load_env(env, root)
        out[(env, variant)] = None
        if mod is None or not callable(getattr(mod, "build", None)):
            continue
        try:
            far, mid = mod.build(None, None, variant)
            cam = mod.camera(variant)
        except Exception:  # noqa: BLE001
            continue
        W, H = getattr(cam, "w", 1080), getattr(cam, "h_px", 1920)
        svg = f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">{far}{mid}</svg>'
        png = cache / f"{env}-{variant}-{hashlib.sha256(svg.encode()).hexdigest()[:12]}.png"
        out[(env, variant)] = png
        if png.is_file():
            continue
        shooter = shooter or _shoot_cjs(mod)
        html = Path(tmp) / (png.stem + ".html")
        html.write_text('<!doctype html><html><head><meta charset="utf-8"></head><body style="margin:0;background:#000">'
                        + svg + "</body></html>", encoding="utf-8")
        jobs.append({"html": str(html), "png": str(png), "w": W, "h": H, "wait": 300})
    if jobs:
        if shooter is None:
            for j in jobs:
                out = {k: (None if v and str(v) == j["png"] else v) for k, v in out.items()}
        else:
            jf = Path(tmp) / "jobs.json"
            jf.write_text(json.dumps(jobs), encoding="utf-8")
            r = subprocess.run(["node", str(shooter), str(jf)], capture_output=True, text=True)
            if r.returncode != 0:
                out = {k: (v if v and Path(v).is_file() else None) for k, v in out.items()}
    return out


class _Labels:
    """Places text labels so they do not sit on top of each other (shifts each new one by a line until it is clear)."""

    def __init__(self, draw, font, step):
        self.d, self.f, self.step, self.taken = draw, font, step, []

    def put(self, xy, text, fill, right=None, **kw):
        x, y = xy
        if right is not None:                      # keep the label inside the panel
            x = min(x, right - (self.d.textbbox((0, 0), text, font=self.f)[2] + 6))
        for _ in range(12):
            b = self.d.textbbox((x, y), text, font=self.f)
            if not any(b[0] < t[2] and t[0] < b[2] and b[1] < t[3] and t[1] < b[3] for t in self.taken):
                break
            y += self.step
        self.taken.append(self.d.textbbox((x, y), text, font=self.f))
        self.d.text((x, y), text, fill=fill, font=self.f, **kw)


def _map_panel(r, mod, w, h):
    from PIL import Image, ImageDraw
    im = Image.new("RGB", (w, h), (251, 243, 228))
    d = ImageDraw.Draw(im)
    f, fs = _font(20), _font(15)
    scene = None
    if hasattr(mod, "_scene"):
        try:
            scene = mod._scene()
        except Exception:  # noqa: BLE001
            scene = None
    cam = r.get("cam")
    if scene is not None:
        bx0, by0, bx1, by1 = scene.box
    else:
        xs = [m["x"] for m in r["rows"]] + ([cam.pos[0]] if cam else [])
        ys = [m["y"] for m in r["rows"]] + ([cam.pos[1]] if cam else [])
        bx0, by0, bx1, by1 = min(xs) - 100, min(ys) - 100, max(xs) + 100, max(ys) + 100
    pad = 34
    k = min((w - 2 * pad) / (bx1 - bx0), (h - 2 * pad - 30) / (by1 - by0))
    ox, oy = (w - (bx1 - bx0) * k) / 2, 30 + (h - 30 - (by1 - by0) * k) / 2

    def P(x, y):
        return (ox + (x - bx0) * k, oy + (y - by0) * k)
    if scene is not None:
        poly = scene.room.get("polygon") or [[bx0, by0], [bx1, by0], [bx1, by1], [bx0, by1]]
        d.polygon([P(*p) for p in poly], fill=(234, 210, 174), outline=COL["ink"], width=3)
        z = scene.room.get("exercise_zone")
        if z:
            zx, zy, zw, zh = z["rect"]
            d.rectangle([P(zx, zy), P(zx + zw, zy + zh)], outline=COL["cone"], width=1)
        for it in scene.room.get("items", []):
            if it.get("kind") in ("spot", "wall_clear") or it.get("on") or it.get("mount") == "ceiling":
                continue
            x, y, ww, hh = it["rect"]
            col = (201, 162, 122) if it.get("mount") == "floor" else (156, 140, 122)
            d.rectangle([P(x, y), P(x + max(ww, 2), y + max(hh, 2))], fill=col, outline=COL["ink"])
        for wd in scene.room.get("windows", []):
            d.line([P(*wd["from"]), P(*wd["to"])], fill=(79, 163, 200), width=5)
        for dr in scene.room.get("doors", []):
            d.line([P(*dr["from"]), P(*dr["to"])], fill=(251, 243, 228), width=5)
    prop_labels = []
    for pn, pv in (r.get("props") or {}).items():
        if "rect" in pv:
            x, y, ww, hh = pv["rect"]
            d.rectangle([P(x, y), P(x + ww, y + hh)], outline=(30, 30, 160), width=2)
            prop_labels.append((P(x + ww, y + hh), pn))
        else:
            c, rr = P(pv["x"], pv["y"]), float(pv.get("r", 10)) * k
            d.ellipse([c[0] - rr, c[1] - rr, c[0] + rr, c[1] + rr], outline=(30, 30, 160), width=2)
            prop_labels.append(((c[0] - rr, c[1] + rr + 2), pn))
    if cam is not None:
        cx = getattr(cam, "cx", 540)
        fpx = getattr(cam, "f", None)
        W = getattr(cam, "w", 1080)
        if fpx:
            angs = [math.degrees(math.atan((sx - cx) / fpx)) for sx in (0, W)]
            cone = [cam.pos] + [(cam.pos[0] + bearing_vec(cam.yaw + a)[0] * 650, cam.pos[1] + bearing_vec(cam.yaw + a)[1] * 650)
                                for a in angs]
            ov = Image.new("RGBA", im.size, (0, 0, 0, 0))
            ImageDraw.Draw(ov).polygon([P(*p) for p in cone], fill=COL["cone"] + (60,), outline=COL["cone"] + (255,))
            im.paste(ov, (0, 0), ov)
            d = ImageDraw.Draw(im)
        c = P(*cam.pos)
        d.ellipse([c[0] - 8, c[1] - 8, c[0] + 8, c[1] + 8], fill=COL["cone"], outline=COL["ink"], width=2)
        d.text((c[0] + 10, c[1] - 10), "cam", fill=COL["ink"], font=fs)
    for rc in r["reach"]:
        a, b = P(*rc["a"]), P(*rc["b"])
        rr = REACH_MARGIN * k
        d.line([a, b], fill=COL["reach"], width=max(2, int(2 * rr)))
        d.ellipse([b[0] - rr, b[1] - rr, b[0] + rr, b[1] + rr], fill=COL["reach"])
    lab = _Labels(d, fs, 17)
    for n, m in enumerate(r["rows"]):
        col = PALETTE[n % len(PALETTE)]
        c = P(m["x"], m["y"])
        rr = m["hw_cm"] * BODY_K * k
        d.ellipse([c[0] - rr, c[1] - rr, c[0] + rr, c[1] + rr], fill=col, outline=COL["ink"], width=2)
        if _num(m.get("facing")):
            v = bearing_vec(m["facing"])
            d.line([c, (c[0] + v[0] * rr * 1.8, c[1] + v[1] * rr * 1.8)], fill=COL["ink"], width=3)
    for n, m in enumerate(r["rows"]):
        c = P(m["x"], m["y"])
        rr = m["hw_cm"] * BODY_K * k
        lab.put((c[0] + rr + 4, c[1] - 9), m["who"] + (" (moving)" if m.get("moving") else ""), COL["ink"])
    for xy, pn in prop_labels:
        lab.put(xy, pn, (30, 30, 160))
    d.text((10, 6), f"map (cm): {r['env']}  N up", fill=COL["ink"], font=f)
    return im


def _frame_panel(r, bg, sk):
    from PIL import Image, ImageDraw
    W, H = r.get("size", (1080, 1920))
    im = Image.open(bg).convert("RGB") if bg else Image.new("RGB", (W, H), (90, 90, 110))
    d = ImageDraw.Draw(im, "RGBA")
    f = _font(34)
    cap = r.get("cap_top", CAP_TOP)
    d.rectangle([0, cap, W, cap + CAP_H], fill=(255, 255, 255, 70), outline=(255, 255, 255, 200), width=3)
    d.text((16, cap + 8), "caption band", fill=(255, 255, 255, 230), font=f)
    bad = {x["who"] for x in r["findings"] if x["level"] == "FAIL"}
    lab = _Labels(d, f, -42)
    cam = r.get("cam")
    for pn, pv in (r.get("props") or {}).items():        # planned props: floor footprint (the background may not show them)
        if cam is None or not hasattr(cam, "project"):
            break
        if "rect" in pv:
            x, y, ww, hh = pv["rect"]
            foot = [(x, y), (x + ww, y), (x + ww, y + hh), (x, y + hh)]
        else:
            rr = float(pv.get("r", 10))
            foot = [(pv["x"] + rr * math.cos(a / 8 * math.pi), pv["y"] + rr * math.sin(a / 8 * math.pi)) for a in range(16)]
        q = [cam.project((fx, fy, 0.0)) for fx, fy in foot]
        if all(q):
            d.polygon([(v[0], v[1]) for v in q], outline=(90, 120, 255, 255), width=5)
            lab.put((min(v[0] for v in q), max(v[1] for v in q) + 4), pn, (200, 210, 255, 255), right=W,
                    stroke_width=3, stroke_fill=COL["ink"] + (255,))
    for rc in r["reach"]:
        if rc["box"]:
            d.rectangle(rc["box"], fill=COL["reach"] + (90,), outline=COL["reach"] + (255,), width=3)
    for n, m in enumerate(r["rows"]):
        col = PALETTE[n % len(PALETTE)]
        ok = m["who"] not in bad
        d.rectangle(m["box"], outline=(COL["ok"] if ok else COL["bad"]) + (255,), width=6)
        d.rectangle(_narrow(m["box"]), fill=col + (70,))
        d.ellipse([m["sx"] - 10, m["sy"] - 10, m["sx"] + 10, m["sy"] + 10], fill=col + (255,), outline=COL["ink"] + (255,))
        lab.put((m["box"][0] + 6, m["box"][1] - 40), f"{m['who']} {m['h_px']:.0f}px x{m['ratio']:.2f}",
                (255, 255, 255, 255), right=W, stroke_width=3, stroke_fill=COL["ink"] + (255,))
    return im.resize((int(W * sk), int(H * sk)))


def sheet(ep, out, root=ROOT, cap_top=CAP_TOP):
    """Write the blocking sheet PNG (one row per blocking entry: map | camera frame) -> (path, results, findings)."""
    from PIL import Image, ImageDraw
    results, finds = check_episode(ep, root, cap_top)
    if not results:
        raise SystemExit("staging sheet: no blocking entries to draw (" + "; ".join(f["msg"] for f in finds) + ")")
    bgs = backgrounds(sorted({(r["env"], r["variant"]) for r in results}), root)
    fh, fw = int(1920 * SHEET_K), int(1080 * SHEET_K)
    row_h, head = fh + 8, 40
    sheet_im = Image.new("RGB", (MAP_W + fw + 24, len(results) * (row_h + head) + 10), (255, 255, 255))
    d = ImageDraw.Draw(sheet_im)
    f = _font(24)
    y = 6
    for r in results:
        e = ep["blocking"][r["i"]]
        r["props"] = e.get("props") or {}
        mod = load_env(r["env"], root)
        st = status(r["findings"])
        t = r["t"] or (0, 0)
        fails = [x for x in r["findings"] if x["level"] == "FAIL"]
        d.text((8, y + 6), f"#{r['i']}  {t[0]:.2f}-{t[1]:.2f}s  {r['variant']}  {st}"
               + (f"  ({'; '.join(x['rule'] + ' ' + (x['who'] or '') for x in fails)[:90]})" if fails else ""),
               fill=COL["ok"] if st == "PASS" else COL["bad"], font=f)
        y += head
        if r["rows"]:
            sheet_im.paste(_map_panel(r, mod, MAP_W, fh), (6, y))
            sheet_im.paste(_frame_panel(r, bgs.get((r["env"], r["variant"])), SHEET_K), (MAP_W + 14, y))
        y += row_h
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    sheet_im.save(out)
    return out, results, finds


# ---------------------------------------------------------------- CLI
def _load(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SystemExit(f"error: {exc}")


def _print(results, finds, as_json=False):
    if as_json:
        print(json.dumps({"status": status(finds), "findings": finds}, indent=1))
        return
    if results:
        print(table(results))
    order = {"FAIL": 0, "WARN": 1}
    for x in sorted(finds, key=lambda x: (order.get(x["level"], 2), x["entry"] if x["entry"] is not None else -1)):
        where = f"#{x['entry']}" if x["entry"] is not None else "--"
        print(f"{x['level']:4} {x['rule']:16} {where:4} {x['msg']}")
    print(f"staging {status(finds)}: {sum(x['level'] == 'FAIL' for x in finds)} FAIL, "
          f"{sum(x['level'] == 'WARN' for x in finds)} WARN")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("check", "sheet"):
        p = sub.add_parser(name)
        p.add_argument("episode")
        p.add_argument("--channel-json", help="default: channels/<id>/channel.json next to the episode")
        p.add_argument("--root", default=str(ROOT), help=argparse.SUPPRESS)
        if name == "check":
            p.add_argument("--json", action="store_true")
        else:
            p.add_argument("--out", help="default: <render_path>/blocking_sheet.png, else next to the episode")
    a = ap.parse_args(argv)
    ep = _load(a.episode)
    channel = _load(a.channel_json) if a.channel_json else channel_for(a.episode)
    cap = cap_top_of(channel)
    if not ep.get("blocking"):
        print("staging: no blocking in this episode")
        return 1 if house_envs(ep) else 0
    if a.cmd == "check":
        results, finds = check_episode(ep, Path(a.root), cap)
        _print(results, finds, a.json)
        return 1 if status(finds) == "FAIL" else 0
    out = a.out
    if not out:
        rp = ep.get("render_path")
        out = str(Path(a.root) / rp / "blocking_sheet.png") if rp else str(Path(a.episode).with_suffix(".blocking.png"))
    path, results, finds = sheet(ep, out, Path(a.root), cap)
    _print(results, finds)
    print("sheet:", path)
    return 1 if status(finds) == "FAIL" else 0


if __name__ == "__main__":
    sys.exit(main())
