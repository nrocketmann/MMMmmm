#!/usr/bin/env python
"""Build the small export test from the plan and export it to every DAW format.

Three sine tones, each track testing one thing, so whoever opens the files can
check the features one at a time:

    Kick   440 Hz  two clips (0.5-2.0 s, 3.0-4.5 s), 0 dB, centre,
                   fade-in 0.5 s / fade-out 1.0 s on every clip
    Snare  220 Hz  one clip 0-5 s, -12 dB, hard left
    Hat    1 kHz   one clip 1-4 s, -6 dB, hard right, 50 ms fade-in

    python scripts/export_test.py [destination]      (default: ./export-test)

Never touches the repository: everything is written to the destination.
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

from roughmix import audio
from roughmix.export import export_session
from roughmix.session import save_session

TONES = {"kick_a": 440.0, "kick_b": 554.37, "snare": 220.0, "hat": 1000.0}
SR = 48000


def tone_files(stems: Path) -> dict[str, Path]:
    stems.mkdir(parents=True, exist_ok=True)
    t = np.arange(SR * 5, dtype=np.float64) / SR
    out = {}
    for name, freq in TONES.items():
        y = (0.5 * np.sin(2 * np.pi * freq * t)).astype(np.float32)
        p = stems / f"{name.replace('_', ' ')}.wav"
        audio.write_wav(p, y[None, :], SR, "PCM_24")
        out[name] = p
    return out


def build_session(stems: Path) -> dict:
    files = tone_files(stems)
    sources = {}
    for name, p in files.items():
        info = audio.probe(p)
        sources[name] = {"path": f"stems/{p.name}", "sample_rate": SR, "channels": 1, "frames": info["frames"], "duration_s": info["duration_s"], "subtype": info["subtype"]}

    def clip(source: str, start: float, length: float, position: float, fade_in: float = 0.0, fade_out: float = 0.0, name: str = "") -> dict:
        return {"source": source, "source_start": start, "length": length, "position": position, "fade_in": fade_in, "fade_out": fade_out, "name": name}

    tracks = [
        {"id": "kick", "name": "Kick", "instrument": "kick", "group": "drums", "bus": "master", "clips": [
            clip("kick_a", 0.0, 1.5, 0.5, 0.5, 1.0, "Kick A"),
            clip("kick_b", 0.0, 1.5, 3.0, 0.5, 1.0, "Kick B")], "gain_db": 0.0, "pan": 0.0},
        {"id": "snare", "name": "Snare", "instrument": "snare", "group": "drums", "bus": "master",
         "clips": [clip("snare", 0.0, 5.0, 0.0, 0.0, 0.0, "Snare")], "gain_db": -12.0, "pan": -1.0},
        {"id": "hat", "name": "Hat", "instrument": "hats", "group": "drums", "bus": "master",
         "clips": [clip("hat", 0.0, 3.0, 1.0, 0.05, 0.0, "Hat")], "gain_db": -6.0, "pan": 1.0},
    ]
    return {
        "schema_version": 1, "name": "Roughmix Export Test", "sample_rate": SR, "pan_law": "0db",
        "tempo": 120, "time_signature": [4, 4], "genre": "test", "target_daw": "logic",
        "notes": "Tones, not music: for checking that a DAW imports positions, faders, pan, fades and multi-clip tracks correctly.",
        "sources": sources, "tracks": tracks, "buses": [],
        "master": {"inserts": [], "gain_db": 0.0, "limiter": {"ceiling_dbtp": -1.0, "release_ms": 60.0, "lookahead_ms": 5.0, "true_peak": True, "enabled": False}},
        "render": {"target_lufs": None, "tail_seconds": 0.0, "mp3": True, "stem_subtype": "FLOAT"},
        "history": [],
    }


CHECKLIST = """
What to check, one feature per track
------------------------------------
Kick   two regions on one track: 0.500-2.000 s and 3.000-4.500 s.
       Fader 0.0 dB, pan centre. Each region fades in over 0.5 s and out over 1.0 s
       (in the "edited" folder these are DAW fades you can grab; in "processed" they are baked in).
       The first region is a lower note (440 Hz), the second higher (554 Hz).
Snare one region 0.000-5.000 s. Fader -12.0 dB, pan hard left (right channel silent).
Hat    one region 1.000-4.000 s. Fader -6.0 dB, pan hard right, 50 ms fade-in.

Each version folder also holds README.txt with the same numbers.
If something is wrong, note which format (aaf / dawproject / RPP), which folder
(processed / edited) and which track.
"""


def main(argv: list[str]) -> int:
    dest = Path(argv[1]) if len(argv) > 1 else Path("export-test")
    dest.mkdir(parents=True, exist_ok=True)
    stems = dest / "stems"
    session = build_session(stems)
    session_path = dest / "session.json"
    save_session(session, session_path)
    summary = export_session(session_path, dest / "daw")
    print(f"wrote {summary['out_dir']}")
    for v, d in summary["versions"].items():
        print(f"  {v}: " + ", ".join(Path(p).name for p in d["files"].values()) + f"  ({len(d['tracks'])} tracks, audio/ has {len(d['tracks'])} WAVs)")
    (dest / "CHECKLIST.txt").write_text(CHECKLIST.lstrip(), encoding="utf-8")
    print(CHECKLIST)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
