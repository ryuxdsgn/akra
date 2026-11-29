#!/usr/bin/env python3
"""Pronunciation overrides for the TTS scripts (elevenlabs_tts.py, kokoro_tts.py).

Two ways to make the voice say a word differently from how it is written, while captions keep the written form:
- inline, one place:      HP{hape}        (written "HP", spoken "hape")
- per channel, every line: channel.json -> voice.pronunciations = {"HP": "hape", "HP-nya": "hapenya"}

The channel dictionary is applied automatically to every TTS line: whole words only (a hyphen counts as part of the word,
so "HP" does not touch "HP-nya"), case-sensitive, longest entry first. Words that already carry an inline {…} and text
inside [audio/emotion tags] are left alone. apply() writes the inline form, so shown()/spoken() do the rest."""
import json
import os
import re

_INLINE = re.compile(r"\S*?\{([^}]*)\}")
_TAGS = re.compile(r"(\[[^\]]*\])")


def table_from_voice(voice):
    """voice dict (channel.json -> voice) -> {written: spoken}; validates the shape."""
    t = (voice or {}).get("pronunciations") or {}
    if not isinstance(t, dict) or not all(isinstance(k, str) and k.strip() and isinstance(v, str) and v.strip() for k, v in t.items()):
        raise ValueError("voice.pronunciations must be a map of written word -> spoken text (both non-empty strings)")
    return t


def channel_table(channel_json):
    if not channel_json or not os.path.isfile(channel_json):
        return {}
    return table_from_voice(json.load(open(channel_json, encoding="utf-8")).get("voice"))


def apply(text, table):
    """Mark every dictionary word in text with its spoken form (WORD -> WORD{spoken})."""
    if not table:
        return text
    keys = sorted(table, key=len, reverse=True)
    rx = re.compile(r"(?<![\w\-{}])(" + "|".join(re.escape(k) for k in keys) + r")(?![\w\-{])")

    def plain_part(s):
        return rx.sub(lambda m: f"{m.group(1)}{{{table[m.group(1)]}}}", s)
    return "".join(p if _TAGS.fullmatch(p) else plain_part(p) for p in _TAGS.split(text))


def shown(text):
    """Text as it appears in the script/captions: WORD{spoken} -> WORD."""
    return re.sub(r"\{[^}]*\}", "", text)


def spoken(text):
    """Text as sent to the TTS: WORD{spoken} -> spoken."""
    return _INLINE.sub(r"\1", text)
