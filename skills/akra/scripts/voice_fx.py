#!/usr/bin/env python3
"""Voice finishing for a cast voiceover: per-speaker tone, per-room acoustics and a quiet room tone.

Run it after `elevenlabs_tts.py cast` (or any voiceover whose transcript words carry "speaker" and "line"), before
the build normalizes the voice:

  python3 voice_fx.py render/<channel-id>/<ep-id>/assets --text-file channels/<id>/episodes/<ep>-assets/tts.txt
  python3 voice_fx.py <assets> --text-file <tts.txt> --stem voice_preview      # the voice preview, same sound

- The first run copies assets/voiceover.mp3 to voiceover_raw.mp3; every run starts again from that raw take, so it
  can be re-run after changing settings without stacking effects. Word timings do not move: transcript.json,
  captions and lip-sync stay valid.
- Rooms: a comment line `# @room <name>` in tts.txt sets the room for the lines below it (TTS skips comments).
  Lines before the first marker are dry. A room name is a preset name or maps to one in channel.json.
- Settings live in channel.json -> voice.fx:
    "speakers": {"GRANDPA": {"pitch": -1.5, "highpass": 70, "bass_db": 3, "presence_db": -1.5, "treble_db": -1, "lowpass": 9000,
                           "comp": true}, ...}
    "rooms": {"teras": "open", "kamar": "small", "dapur": {"preset": "tile", "tone_db": -54}, ...}
  pitch = semitones (e.g. -1.5 deeper, +1 brighter; length unchanged), to pull two similar voices apart.
  Room presets: dry, small (bedroom), medium (living room), tile (kitchen, bathroom), open (porch, yard, street).
  tone_db = level of the room tone (pink or brown noise, low-passed) in dBFS; null turns it off.
No downloads and no paid calls: ffmpeg only (needs the aecho, anoisesrc, equalizer, bass, treble filters).
"""
import argparse
import json
import os
import shutil
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from elevenlabs_tts import _PAUSE  # noqa: E402  (same pause syntax as the cast parser)

SR = 44100
PRE, POST = 0.08, 0.3          # seconds of the raw take kept around each line (breath in, echo tail)
PRESETS = {
    "dry": {"chain": "anull", "tone_db": None},
    "small": {"chain": "aecho=0.85:0.9:17|29:0.16|0.10", "tone_db": -56, "tone": "pink", "tone_lp": 3000},
    "medium": {"chain": "aecho=0.85:0.9:26|43|61:0.17|0.11|0.07", "tone_db": -56, "tone": "pink", "tone_lp": 2500},
    "tile": {"chain": "aecho=0.85:0.9:19|33|52:0.24|0.17|0.10,treble=g=1:f=5000", "tone_db": -55, "tone": "pink",
             "tone_lp": 4000},
    "open": {"chain": "aecho=0.9:0.9:85:0.06,highpass=f=70", "tone_db": -50, "tone": "brown", "tone_lp": 1500},
}


def line_rooms(text):
    """Room name (or None) for every spoken line, in the order elevenlabs_tts.cast_lines reads them."""
    room, out = None, []
    for ln in text.split("\n"):
        s = ln.strip()
        if s.startswith("#"):
            if s[1:].strip().startswith("@room"):
                room = s[1:].strip()[len("@room"):].strip() or None
            continue
        if not s or _PAUSE.match(ln):
            continue
        out.append(room)
    return out


def line_spans(words):
    """{line: (speaker, start, end)} from transcript words."""
    spans = {}
    for w in words:
        if "line" not in w:
            sys.exit("transcript words have no 'line' field: run `elevenlabs_tts.py cast` again (cached lines cost nothing)")
        spk, a, b = spans.get(w["line"], (w.get("speaker"), w["start"], w["end"]))
        spans[w["line"]] = (spk, min(a, w["start"]), max(b, w["end"]))
    return spans


def speaker_chain(p):
    """ffmpeg filters for one speaker's tone."""
    f = []
    if p.get("pitch"):            # semitones; resample + tempo back, so the length (and every word time) stays the same
        r = 2 ** (p["pitch"] / 12)
        f.append(f"asetrate={SR}*{r:.5f},aresample={SR},atempo={1 / r:.5f}")
    if p.get("highpass"):
        f.append(f"highpass=f={p['highpass']}")
    if p.get("bass_db"):
        f.append(f"bass=g={p['bass_db']}:f=150")
    if p.get("presence_db"):
        f.append(f"equalizer=f=3000:t=q:w=1:g={p['presence_db']}")
    if p.get("treble_db"):
        f.append(f"treble=g={p['treble_db']}:f=6000")
    if p.get("lowpass"):
        f.append(f"lowpass=f={p['lowpass']}")
    if p.get("comp"):
        f.append("acompressor=threshold=-20dB:ratio=2:attack=10:release=150")
    return ",".join(f) or "anull"


def room_settings(name, fx):
    if name is None:
        return {"preset": "dry"}
    v = (fx.get("rooms") or {}).get(name)
    if isinstance(v, str):
        return {"preset": v}
    if isinstance(v, dict):
        return v
    if name in PRESETS:
        return {"preset": name}
    print(f"! room '{name}' has no preset in voice.fx.rooms: using medium")
    return {"preset": "medium"}


def room_chain(preset):
    if preset not in PRESETS:
        sys.exit(f"unknown room preset '{preset}' (use {', '.join(PRESETS)})")
    return PRESETS[preset]["chain"]


def duration(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
                         capture_output=True, text=True, check=True).stdout
    return float(out)


def loudness(path):
    """Integrated loudness in LUFS (ffmpeg ebur128)."""
    err = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", path, "-af", "ebur128", "-f", "null", "-"],
                         capture_output=True, text=True).stderr
    vals = [float(x.split("I:")[1].split("LUFS")[0]) for x in err.splitlines() if " I:" in x and "LUFS" in x]
    return vals[-1] if vals else -70.0


def _tone(room, t0, t1):
    """lavfi source + filters for one room's tone between t0 and t1 (None when off)."""
    pre = PRESETS[room["preset"]]
    db = room.get("tone_db", pre.get("tone_db"))
    if db is None or t1 - t0 < 0.2:
        return None
    amp = round(10 ** (db / 20), 6)
    color = room.get("tone", pre.get("tone", "pink"))
    lp = room.get("tone_lp", pre.get("tone_lp", 3000))
    d = round(t1 - t0, 3)
    return (f"anoisesrc=d={d}:c={color}:a={amp}:r={SR},lowpass=f={lp},highpass=f=60,"
            f"afade=t=in:d=0.15,afade=t=out:st={max(0.0, d - 0.15)}:d=0.15,adelay={int(t0 * 1000)}:all=1")


def graph(spans, rooms, fx, total):
    """filter_complex string: every line cut, toned and placed back at its own time, plus room tones."""
    order = sorted(spans)
    if len(rooms) < len(order):
        sys.exit(f"tts.txt has {len(rooms)} spoken lines but the transcript has {len(order)}: wrong --text-file?")
    # a silent base of the exact take length fixes the output length; every piece is placed on it with adelay
    parts = [f"anullsrc=r={SR}:cl=mono,atrim=end={total:.3f}[z]",
             f"[0:a]asplit={len(order)}" + "".join(f"[s{i}]" for i in range(len(order)))]
    outs = ["[z]"]
    for k, line in enumerate(order):
        spk, a, b = spans[line]
        a, b = max(0.0, a - PRE), min(total, b + POST)
        room = room_settings(rooms[line], fx)
        chain = ",".join([speaker_chain((fx.get("speakers") or {}).get(spk, {})), room_chain(room["preset"])])
        parts.append(f"[s{k}]atrim=start={a:.3f}:end={b:.3f},asetpts=PTS-STARTPTS,{chain},adelay={int(a * 1000)}:all=1[v{k}]")
        outs.append(f"[v{k}]")
    # room tone: one stretch per run of lines in the same room, from its first line to the next room's first line
    runs, cur = [], None
    for line in order:
        if cur and cur[0] == rooms[line]:
            continue
        start = spans[line][1] - 0.3 if runs else 0.0
        if runs:
            runs[-1][2] = start
        cur = [rooms[line], max(0.0, start), total]
        runs.append(cur)
    for j, (name, t0, t1) in enumerate(runs):
        src = _tone(room_settings(name, fx), t0, t1)
        if src:
            parts.append(f"{src}[t{j}]")
            outs.append(f"[t{j}]")
    parts.append("".join(outs) + f"amix=inputs={len(outs)}:normalize=0:duration=first[out]")
    return ";".join(parts)


def process(assets, text_file, fx, stem="voiceover"):
    """stem voiceover = voiceover.mp3 + transcript.json; another stem (voice_preview) = <stem>.mp3 + <stem>.json."""
    vo, raw = os.path.join(assets, stem + ".mp3"), os.path.join(assets, stem + "_raw.mp3")
    if not os.path.exists(raw):
        if not os.path.exists(vo):
            sys.exit(f"no {vo}")
        shutil.copyfile(vo, raw)
    words = json.load(open(os.path.join(assets, "transcript.json" if stem == "voiceover" else stem + ".json")))
    spans = line_spans(words)
    rooms = line_rooms(open(text_file, encoding="utf-8").read())
    total = duration(raw)
    tmp = vo + ".tmp.mp3"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", raw, "-filter_complex", graph(spans, rooms, fx, total),
                    "-map", "[out]", "-t", f"{total:.3f}", "-ac", "1", "-ar", str(SR), "-b:a", "128k", tmp], check=True)
    gain = loudness(raw) - loudness(tmp)          # EQ, compression and echo lower the level: match the raw take
    if abs(gain) > 0.3:
        tmp2 = vo + ".tmp2.mp3"
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", tmp, "-af", f"volume={gain:.2f}dB,alimiter=limit=0.97",
                        "-ar", str(SR), "-b:a", "128k", tmp2], check=True)
        os.replace(tmp2, tmp)
    os.replace(tmp, vo)
    print(f"voice_fx: {len(spans)} lines, {len(set(r for r in rooms if r))} rooms -> {vo} ({total:.2f}s, raw kept)")


def channel_fx(assets, channel):
    """voice.fx from --channel, or from channels/<id>/channel.json for render/<id>/<ep>/assets."""
    if not channel:
        parts = os.path.abspath(assets).split(os.sep)
        if "render" in parts and len(parts) > parts.index("render") + 2:
            root = os.sep.join(parts[:parts.index("render")])
            channel = os.path.join(root, "channels", parts[parts.index("render") + 1], "channel.json")
    if channel and os.path.exists(channel):
        return (json.load(open(channel)).get("voice") or {}).get("fx") or {}
    print("! no channel.json voice.fx found: room presets by name, no speaker tone")
    return {}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("assets", help="episode assets folder with voiceover.mp3 + transcript.json")
    ap.add_argument("--text-file", required=True, help="the tts.txt the voiceover was made from (with # @room markers)")
    ap.add_argument("--channel", help="channel.json (default: from render/<channel-id>/<ep-id>/assets)")
    ap.add_argument("--stem", default="voiceover", help="voiceover (default) or voice_preview")
    a = ap.parse_args()
    process(a.assets, a.text_file, channel_fx(a.assets, a.channel), a.stem)


if __name__ == "__main__":
    main()
