"""Make the recorded messages of the telephone line, sounds/phone-*.mp3, from messages.json, with Lotte's three voices.

A take is paid by the character: alone this counts what is missing, --apply buys it. Takes are kept in --takes, named by their
voice and text, so that only a text that changed is said again. The version of messages.json is in the names of the files and in each
consent: after a change of a text, raise it. Needs ffmpeg.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import urllib.request
from pathlib import Path

from setup import ELEVENLABS, HERE, MODEL, SOUNDS, VOICES, recordings

LANGS = ("fr", "nl", "en")
RATE = 24000
TRIM = "silenceremove=start_periods=1:start_threshold=-45dB,areverse,silenceremove=start_periods=1:start_threshold=-45dB,areverse"
LOUDNESS, PEAK = -18, -3      # LUFS and dBFS: one level for all, that a telephone line does not clip


def ffmpeg(*args):
    return subprocess.run(["ffmpeg", "-y", "-hide_banner", "-nostats", *args], check=True, capture_output=True, text=True).stderr


def take(folder, lang, text):
    said = f"{VOICES['Lotte' + lang.upper()]} {MODEL} {text}"
    return folder / f"{lang}-{hashlib.sha256(said.encode()).hexdigest()[:16]}.mp3"


def say(key, file, lang, text):
    voice = VOICES["Lotte" + lang.upper()]
    request = urllib.request.Request(f"{ELEVENLABS}/v1/text-to-speech/{voice}?output_format=mp3_44100_128",
                                     json.dumps({"text": text, "model_id": MODEL, "language_code": lang}).encode(), {"xi-api-key": key, "Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=90) as answer:
        file.write_bytes(answer.read())


def render(takes, out):
    """The takes one after the other: silence cut at both ends, the same loudness for each, half a second between two."""
    parts = []
    for n, file in enumerate(takes):
        heard = ffmpeg("-i", str(file), "-af", f"{TRIM},highpass=f=120,ebur128", "-f", "null", "-")
        gain = LOUDNESS - float(re.findall(r"I:\s+(-?[\d.]+) LUFS", heard)[-1])
        parts.append(f"[{n}:a]{TRIM},highpass=f=120,aresample={RATE},volume={gain:.2f}dB,alimiter=limit={PEAK}dB:level=false,"
                     f"adelay=100:all=1,apad=pad_dur={0.4 if n + 1 < len(takes) else 0.15}[p{n}]")
    chain = ";".join(parts) + ";" + "".join(f"[p{n}]" for n in range(len(takes))) + f"concat=n={len(takes)}:v=0:a=1[o]"
    ffmpeg(*(word for file in takes for word in ("-i", str(file))), "-filter_complex", chain, "-map", "[o]", "-ac", "1", "-ar", str(RATE), "-b:a", "48k",
           "-map_metadata", "-1", str(out))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--elevenlabs-key", required=True, metavar="FILE")
    parser.add_argument("--takes", required=True, type=Path, metavar="FOLDER")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)
    texts = json.loads((HERE / "messages.json").read_text(encoding="utf-8"))
    args.takes.mkdir(parents=True, exist_ok=True)
    missing = {take(args.takes, lang, text): (lang, text) for name in {*texts["all"], *texts["one"]} for lang, text in texts[name].items()}
    missing = {file: said for file, said in missing.items() if not file.exists()}
    print(f"{len(missing)} takes to buy, {sum(len(text) for _, text in missing.values())} characters")
    if missing and not args.apply:
        return
    key = Path(args.elevenlabs_key).read_text(encoding="utf-8").strip()
    for file, (lang, text) in missing.items():
        say(key, file, lang, text)
    for out in recordings():
        _, name, lang, _ = out.split("-")
        render([take(args.takes, one, texts[name][one]) for one in (LANGS if lang == "all" else (lang,))], SOUNDS / out)
        print(out)


if __name__ == "__main__":
    main()
