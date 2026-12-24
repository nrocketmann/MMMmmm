"""Build a session.json from a folder of stems.

What it decides on its own: which files are audio, each track's instrument (from
the file name, cross-checked against the audio), groups and buses, the session
sample rate, stereo pairs recorded as two mono files, and a crude starting
balance. What it leaves to the agent: every unknown, listed together so the user
is asked once.
"""

from __future__ import annotations

import math
import os
from collections import Counter
from pathlib import Path

import numpy as np

from . import audio, dsp, identify, loudness, session as S
from .identify import INSTRUMENTS, GROUPS, Identification
from .knowledge import StartingPoints
from .render.engine import SourceCache, assemble_clips


def _title(stem: str) -> str:
    """'kick_in_01' -> 'Kick In 01', '06_ElecGtr1' -> '06 Elec Gtr 1', 'Bass DI' stays 'Bass DI' (short all-caps tokens are acronyms)."""
    import re
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", stem)
    words = [w for w in re.split(r"[\s_\-.]+", spaced.strip()) if w]
    out = []
    for w in words:
        if w.isdigit() or (w.isupper() and len(w) <= 4):
            out.append(w)
        else:
            out.append(w[:1].upper() + w[1:].lower())
    return " ".join(out)


def _pair_key(stem: str) -> str | None:
    """Strip a trailing L/R token so 'Gtr 1 L' and 'Gtr 1 R' share a key."""
    import re

    toks = identify.name_tokens(stem)[0]
    if len(toks) >= 2 and toks[-1] in ("l", "r", "left", "right"):
        return " ".join(toks[:-1])
    return None


def analyse_folder(stems_dir: Path, *, recursive: bool = False, progress=None) -> dict:
    """Probe, identify and measure every audio file. Returns a report dict and per-file data."""
    files = audio.find_audio_files(stems_dir, recursive=recursive)
    if not files:
        raise audio.AudioError(f"no audio files found in {stems_dir} (looked for {', '.join(audio.AUDIO_EXTENSIONS)})")
    items = []
    for i, f in enumerate(files):
        if progress:
            progress(f"inspect {f.name}", i, len(files))
        info = audio.probe(f)
        x, sr = audio.load(f)  # native rate: loudness and features are rate-independent
        ident, feats = identify.identify(f.stem, x, sr)
        lr = loudness.measure(x, sr)
        items.append({
            "path": f, "info": info, "ident": ident, "features": feats, "lufs": lr.integrated_lufs,
            "peak_db": float(20 * math.log10(max(float(np.max(np.abs(x))) if x.size else 0.0, 1e-12))),
            "channels": int(x.shape[0]),
        })
    identify.settle_folder([(it["path"].stem, it["ident"]) for it in items], [it["features"] for it in items])
    return {"files": items}


def choose_sample_rate(items: list[dict]) -> tuple[int, list[str]]:
    rates = Counter(it["info"]["sample_rate"] for it in items)
    # Most common rate; ties go to the higher rate so nothing is upsampled needlessly.
    best = max(rates.items(), key=lambda kv: (kv[1], kv[0]))[0]
    notes = []
    odd = sorted(r for r in rates if r != best)
    if odd:
        notes.append(
            f"sample rates disagree: {best} Hz is the majority; {', '.join(f'{r} Hz ({rates[r]} file{'' if rates[r] == 1 else 's'})' for r in odd)} will be resampled to {best} Hz")
    return int(best), notes


def build_session(stems_dir: str | os.PathLike, session_path: str | os.PathLike, *, name: str | None = None, tempo: float | None = None,
                  genre: str | None = None, notes=(), target_daw: str | None = None, reference: str | None = None,
                  recursive: bool = False, pair_stereo: bool = True, crude: bool = True, rules: dict | None = None,
                  progress=None) -> tuple[dict, dict]:
    """Create and save session.json. Returns (session, report)."""
    stems_dir = Path(stems_dir).resolve()
    session_path = Path(session_path).resolve()
    base_dir = session_path.parent
    base_dir.mkdir(parents=True, exist_ok=True)
    analysis = analyse_folder(stems_dir, recursive=recursive, progress=progress)
    items = analysis["files"]
    sr, rate_notes = choose_sample_rate(items)   # not to be confused with the user's `notes` argument
    sp = StartingPoints(rules)
    name = name or stems_dir.name
    session = S.new_session(name, sr, tempo=tempo, genre=genre, notes=list(notes), target_daw=target_daw)
    if reference:
        session["reference"] = {"path": S.portable_path(reference, base_dir)}
    session["notes"] = list(notes)

    report: dict = {
        "session": str(session_path), "stems_dir": str(stems_dir), "sample_rate": sr, "notes": list(rate_notes),
        "tracks": [], "questions": [], "stereo_pairs": [], "warnings": [], "sample_rates": {},
    }
    report["sample_rates"] = dict(Counter(it["info"]["sample_rate"] for it in items))

    taken: set[str] = set()
    used = [False] * len(items)

    def add_source(it: dict, sid: str) -> dict:
        info = it["info"]
        src = {"path": S.portable_path(it["path"], base_dir), "sample_rate": info["sample_rate"], "channels": info["channels"],
               "frames": info["frames"], "duration_s": info["duration_s"], "subtype": info["subtype"]}
        session["sources"][sid] = src
        return src

    def add_track(track_id: str, display: str, ident: Identification, source_id: str, duration_s: float,
                  channels: int, lufs: float | None, evidence: list[str], files: list[str]):
        inst = ident.instrument if ident.instrument in INSTRUMENTS else "unknown"
        group = INSTRUMENTS[inst].group if inst in INSTRUMENTS else "other"
        track = {
            "id": track_id, "name": display, "instrument": inst, "group": group, "bus": "master",
            "clips": [{"source": source_id, "source_start": 0.0, "length": duration_s, "position": 0.0,
                       "fade_in": 0.0, "fade_out": 0.0, "gain_db": 0.0, "name": display}],
            "inserts": [], "gain_db": 0.0, "pan": 0.0, "polarity": False, "delay_ms": 0.0,
            "sends": [], "evidence": evidence, "qualifiers": list(ident.qualifiers), "index": ident.index,
        }
        entry = {"id": track_id, "name": display, "instrument": inst, "group": group, "confidence": ident.confidence,
                 "evidence": evidence, "files": files, "channels": channels,
                 "duration_s": round(duration_s, 3), "lufs": round(lufs, 2) if lufs is not None and math.isfinite(lufs) else None,
                 "qualifiers": ident.qualifiers, "index": ident.index}
        if inst == "unknown" or ident.confidence in ("none", "low"):
            hints = [e for e in evidence if e.startswith(("most", "bright", "broadband", "sustained"))]
            report["questions"].append({
                "track_id": track_id, "files": files,
                "ask": f"What instrument is on {', '.join(files)}? " + (f"The audio looks like it has {hints[0]}." if hints else "The name gives no hint."),
            })
        for n in ident.evidence:
            if n.startswith("named as"):
                report["warnings"].append(f"{display}: {n}")
        return track, entry

    # 1. Stereo pairs of mono files (Gtr 1 L / Gtr 1 R) become one stereo track.
    if pair_stereo:
        by_key: dict[str, list[int]] = {}
        for i, it in enumerate(items):
            k = _pair_key(it["path"].stem)
            if k and it["channels"] == 1:
                by_key.setdefault(k, []).append(i)
        for k, idxs in by_key.items():
            if len(idxs) != 2:
                continue
            a, b = (items[i] for i in idxs)
            sides = {q for it in (a, b) for q in it["ident"].qualifiers if q in ("L", "R")}
            if sides != {"L", "R"} or a["ident"].instrument != b["ident"].instrument:
                continue
            if abs(a["info"]["frames"] - b["info"]["frames"]) > max(2, int(0.001 * a["info"]["sample_rate"])):
                continue
            left, right = (a, b) if "L" in a["ident"].qualifiers else (b, a)
            sid = S.unique_slug(_pair_key(left["path"].stem) or left["path"].stem, taken)
            src = {"paths": [S.portable_path(left["path"], base_dir), S.portable_path(right["path"], base_dir)],
                   "channels": 2, "frames": max(left["info"]["frames"], right["info"]["frames"]),
                   "duration_s": round(max(left["info"]["frames"] / left["info"]["sample_rate"], right["info"]["frames"] / right["info"]["sample_rate"]), 4),
                   "sample_rate": sr}
            session["sources"][sid] = src
            used[idxs[0]] = used[idxs[1]] = True
            ident = left["ident"]
            track, entry = add_track(sid, _title(k) + " (L/R)", ident, sid, src["duration_s"], 2, None,
                                     list(ident.evidence) + ["stereo pair: two mono files with L/R names and equal length"],
                                     [left["path"].name, right["path"].name])
            pair_lufs = stem_lufs({**session, "tracks": [track]}, base_dir, track)     # both sides together, as they play
            entry["lufs"] = round(pair_lufs, 2) if pair_lufs is not None else None
            report["stereo_pairs"].append({"track_id": sid, "files": [left["path"].name, right["path"].name]})
            report["tracks"].append(entry)
            session["tracks"].append(track)

    # 2. Everything else, one track per file.
    for i, it in enumerate(items):
        if used[i]:
            continue
        info = it["info"]
        sid = S.unique_slug(it["path"].stem, taken)
        add_source(it, sid)
        track, entry = add_track(sid, _title(it["path"].stem), it["ident"], sid, info["duration_s"], min(2, info["channels"]),
                                 it["lufs"], list(it["ident"].evidence), [info["file"]])
        entry["features"] = it["features"]
        if info["lossy"]:
            report["warnings"].append(f"{info['file']}: lossy format ({info['format']}/{info['subtype']}); stems should be lossless WAV or AIFF")
        if info["channels"] > 2:
            report["warnings"].append(f"{info['file']}: {info['channels']} channels; only the first two are used")
        if info["sample_rate"] != sr:
            report["warnings"].append(f"{info['file']}: {info['sample_rate']} Hz, will be resampled to {sr} Hz")
        report["tracks"].append(entry)
        session["tracks"].append(track)

    # 3. Group buses for groups with more than one track, plus a reverb bus.
    groups = Counter(t["group"] for t in session["tracks"])
    for gid, count in groups.items():
        if count >= 2 and gid != "other":
            session["buses"].append({"id": gid, "name": GROUPS.get(gid, gid.title()), "kind": "group", "bus": "master",
                                     "inserts": [], "gain_db": 0.0, "pan": 0.0, "sends": []})
            for t in session["tracks"]:
                if t["group"] == gid:
                    t["bus"] = gid
    if session["tracks"]:
        inserts = []
        if crude:
            hp = sp.reverb_return_highpass()
            if hp:
                inserts.append({"type": "highpass", "freq_hz": hp[0], "order": hp[1], "reason": "starting point: high-pass the reverb return around 200 Hz (rules.yaml)"})
            inserts.append({"type": "reverb", "size": 0.6, "damping": 0.4, "mix": 1.0, "width": 1.0, "predelay_ms": 20.0,
                            "reason": "roughmix default: one medium room for everything; a plate or a shorter room per instrument is the agent's call"})
        session["buses"].append({"id": "reverb", "name": "Reverb", "kind": "fx", "bus": "master", "inserts": inserts, "gain_db": -6.0, "pan": 0.0,
                                 "sends": [], "note": "the shared reverb return" if crude else "empty until the agent adds a reverb insert and sends"})

    # 4. Crude starting balance from the rules' starting points.
    if crude:
        apply_crude_balance(session, sp, report)

    errors, warnings = S.validate_session(session, base_dir)
    if errors:
        raise S.SessionError([f"{i.path}: {i.message}" for i in errors], [f"{i.path}: {i.message}" for i in warnings])
    S.add_history(session, "init", f"session created from {len(session['tracks'])} stems in {stems_dir.name}")
    S.save_session(session, session_path)
    report["track_count"] = len(session["tracks"])
    report["bus_count"] = len(session["buses"])
    return session, report


CAPTURE_QUALIFIERS = ("in", "out", "top", "bottom", "di", "amp", "close", "far", "beater", "shell", "mid", "side",
                      "L", "R", "mono", "stereo", "mic1", "mic2", "mic3", "sub", "sample", "trig", "trigger")
SPREAD_WIDTH = 0.7      # two doubled parts sit at about 7 and 5 o'clock; several are spread between those


def capture_key(track: dict) -> tuple:
    """Tracks with the same key are captures of one instrument: two mics, a mic and a DI, L and R.

    Same instrument and same instrument number ('Gtr 1 Mic 1' and 'Gtr 1 Mic 2'), or the same instrument
    with no number but different mic words ('Bass DI' and 'Bass Amp'). Two tracks with nothing to tell them
    apart are two parts (a doubled guitar), not one instrument.
    """
    inst = str(track.get("instrument", "unknown"))
    if track.get("index") is not None:
        return inst, track["index"]
    if inst in ("overheads", "room"):
        return inst, "one"      # however many room or overhead tracks there are, they are one balance item
    return inst, "unnumbered"


def capture_groups(tracks: list[dict]) -> dict[tuple, list[dict]]:
    """Capture key -> the tracks that are captures of one instrument."""
    groups: dict[tuple, list[dict]] = {}
    for t in tracks:
        groups.setdefault(capture_key(t), []).append(t)
    out: dict[tuple, list[dict]] = {}
    for key, ts in groups.items():
        if key[1] != "unnumbered" or len(ts) < 2:
            out[key] = list(ts)
            continue
        sets = [tuple(sorted(q for q in (t.get("qualifiers") or []) if q in CAPTURE_QUALIFIERS)) for t in ts]
        # Unnumbered tracks are captures of one instrument only if mic words tell them apart ('Bass DI',
        # 'Bass Amp'); with no mic words, or the same mic words, they are different parts.
        captures = [t for t, q in zip(ts, sets) if q and sets.count(q) == 1]
        rest = [t for t, q in zip(ts, sets) if not q or sets.count(q) > 1]
        if len(captures) >= 2:
            out[key] = captures
        else:
            rest = captures + rest
        for i, t in enumerate(rest):
            out[(key[0], f"part{i}")] = [t]
    return out


def capture_size(session: dict, track: dict) -> int:
    """How many captures of this track's instrument the session holds (1 unless it is multi-miked)."""
    for ts in capture_groups(session["tracks"]).values():
        if any(t.get("id") == track.get("id") for t in ts):
            return len(ts)
    return 1


def stem_lufs(session: dict, base_dir: Path, track: dict) -> float | None:
    """Integrated loudness of a track as its clips play it, before inserts and fader; None when it is silent."""
    sr = int(session["sample_rate"])
    total = dsp.seconds_to_frames(S.project_length_s(session), sr)
    v = loudness.integrated_loudness(assemble_clips(track, session, SourceCache(session, base_dir, sr), total), sr)
    return v if math.isfinite(v) else None


def starting_target_lufs(session: dict, track: dict, sp: StartingPoints) -> tuple[float, int]:
    """(loudness this track starts at before pan, how many captures share its instrument's loudness)."""
    inst = track.get("instrument", "unknown")
    target = sp.base_lufs + sp.level_offset(inst)[0]
    if inst == "backing_vocals" and not any(t.get("instrument") == "lead_vocals" for t in session["tracks"]):
        target = sp.base_lufs  # no lead vocal: backing vocals carry the song
    n = capture_size(session, track)
    return target - 10.0 * math.log10(n), n


def apply_starting_point(session: dict, track: dict, sp: StartingPoints, lufs: float) -> float:
    """Put one track at its instrument's starting point: fader, high-pass, pan, reverb send.

    ``lufs`` is the stem's integrated loudness before the fader. Returns the fader gain in dB.
    An instrument's loudness is shared by its captures, so two mics each sit 3 dB under one mic's target.
    Replaces any earlier high-pass insert and reverb send, so it is safe to call again after a relabel.
    """
    inst = track["instrument"]
    target, n = starting_target_lufs(session, track, sp)
    track["gain_db"] = round(target - lufs, 1)
    track["gain_reason"] = f"starting point: {inst} stem at about {target:.0f} LUFS before the fader"
    if n > 1:
        track["gain_reason"] += f" ({n} captures of one instrument share its loudness)"
    track["inserts"] = [i for i in track.get("inserts", []) if i.get("type") != "highpass"]
    hp = sp.highpass(inst)
    if hp and hp[0] > 0:
        track["inserts"].insert(0, {"type": "highpass", "freq_hz": hp[0], "order": hp[1],
                                    "reason": f"starting point for {inst} ({sp.highpass_origin(inst)})"})
    pan = sp.pan(inst)
    if pan is not None:
        track["pan"] = pan
        track["pan_reason"] = f"starting point for {inst} ({sp.pan_origin(inst)})"
    track["sends"] = []
    send = sp.send(inst)
    if sp.has_send_rule(inst) and send is not None and any(b["id"] == "reverb" for b in session["buses"]):
        track["sends"] = [{"bus": "reverb", "gain_db": send, "reason": f"starting point send for {inst} (rules.yaml)"}]
    return track["gain_db"]


def apply_crude_balance(session: dict, sp: StartingPoints, report: dict | None = None) -> None:
    """Levels, high-passes and obvious pans from the starting points. Nothing else."""
    for t in session["tracks"]:
        entry = next((r for r in (report or {}).get("tracks", []) if r["id"] == t["id"]), None)
        lufs = entry.get("lufs") if entry else None
        if lufs is None or not math.isfinite(lufs):
            if report is not None:
                report["warnings"].append(f"{t['name']}: silent or too short to measure; gain left at 0 dB")
            continue
        apply_starting_point(session, t, sp, lufs)
    # Doubled guitars / BVs / keys go wide: two at about 7 and 5 o'clock, several spread evenly between
    # those positions. A single one stays put, and the mics of one instrument stay together (spreading them
    # would only make that instrument wide).
    for group_name in ("electric_guitar", "acoustic_guitar", "backing_vocals", "keys"):
        parts = list(capture_groups([t for t in session["tracks"] if t["instrument"] == group_name]).values())
        if len(parts) < 2 or len({t.get("pan") for ts in parts for t in ts}) > 1:
            continue
        width = SPREAD_WIDTH
        positions = [round(-width + 2 * width * i / (len(parts) - 1), 2) for i in range(len(parts))]
        reason = ("two {0}s: spread left and right (starting point)" if len(parts) == 2
                  else "{1} {0}s: spread across the stereo field (starting point)").format(group_name.replace("_", " "), len(parts))
        for ts, pan in zip(parts, positions):
            for t in ts:
                t["pan"], t["pan_reason"] = pan, reason
