"""session.json: the single source of truth for a mix.

The file is plain JSON that an agent (or a person) can read and edit by hand, so
the session is kept as plain dicts with a strict validator rather than mapped
onto classes. Every command validates before it runs and reports problems with
JSON-pointer-style paths (``tracks[2].inserts[1].freq_hz``).

Layout (schema_version 1)::

    {
      "schema_version": 1, "name": "...", "sample_rate": 48000, "pan_law": "0db",
      "tempo": 120.0, "time_signature": [4, 4], "genre": null,
      "notes": ["vocals up front"], "target_daw": "logic", "reference": null,
      "sources":  {"src_id": {"path": "stems/Kick.wav", ...}},
      "tracks":   [{"id": "kick", "instrument": "kick", "group": "drums", "bus": "drums",
                    "clips": [{"source": "src_id", "source_start": 0.0, "length": 10.0,
                               "position": 0.0, "fade_in": 0.0, "fade_out": 0.0, "gain_db": 0.0}],
                    "inserts": [], "gain_db": -6.0, "pan": 0.0, "sends": []}],
      "buses":    [{"id": "drums", "kind": "group", "bus": "master", "inserts": [], ...},
                   {"id": "reverb", "kind": "fx", "bus": "master", "inserts": [...]}],
      "master":   {"inserts": [], "gain_db": 0.0, "limiter": {"ceiling_dbtp": -1.0, ...}},
      "render":   {"target_lufs": -16.0, "tail_seconds": 1.0, "mp3": true},
      "history":  [{"at": "...", "command": "slice", "summary": "..."}]
    }

Times are seconds. Nothing here points at output files; sources are referenced
by relative path so the whole output folder can be moved.
"""

from __future__ import annotations

import json
import math
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1
MASTER = "master"
TRACK_KINDS = ("group", "fx")
TAPS = ("pre", "post")
TARGET_DAWS = ("logic", "protools", "reaper", "dawproject", "wav")


class SessionError(Exception):
    def __init__(self, errors: list[str], warnings: list[str] | None = None):
        self.errors = errors
        self.warnings = warnings or []
        super().__init__("; ".join(errors) if errors else "session is invalid")


@dataclass
class Issue:
    level: str  # "error" | "warning"
    path: str
    message: str
    hint: str = ""


# ---------------------------------------------------------------------------
# Loading and saving
# ---------------------------------------------------------------------------

def _strip_jsonc(text: str) -> str:
    """Remove ``//`` comments and trailing commas that agents sometimes leave behind."""
    out_lines = []
    for line in text.splitlines():
        in_str = False
        cut = None
        i = 0
        while i < len(line):
            c = line[i]
            if c == '"' and line[i - 1] != "\\":
                in_str = not in_str
            elif not in_str and line.startswith("//", i):
                cut = i
                break
            i += 1
        out_lines.append(line if cut is None else line[:cut])
    text = "\n".join(out_lines)
    text = re.sub(r",(\s*[}\]])", r"\1", text)
    return text


def parse_session_text(text: str) -> dict:
    try:
        return json.loads(text)
    except json.JSONDecodeError as first:
        try:
            return json.loads(_strip_jsonc(text))
        except json.JSONDecodeError as second:
            raise SessionError([f"session.json is not valid JSON: line {second.lineno} column {second.colno}: {second.msg}"]) from first


def load_session(path: str | os.PathLike) -> tuple[dict, Path]:
    """Load and validate. Returns (session, base_dir). Sources are resolved against base_dir."""
    path = Path(path)
    if not path.is_file():
        raise SessionError([f"session file not found: {path}"])
    session = parse_session_text(path.read_text(encoding="utf-8"))
    base_dir = path.resolve().parent
    if not isinstance(session, dict):
        raise SessionError(["session.json must contain a JSON object"])
    errors, warnings = validate_session(session, base_dir)
    if errors:
        raise SessionError([f"{i.path}: {i.message}" + (f" ({i.hint})" if i.hint else "") for i in errors],
                           [f"{i.path}: {i.message}" for i in warnings])
    session.setdefault("__path__", str(path))
    return session, base_dir


def save_session(session: dict, path: str | os.PathLike) -> Path:
    """Write session.json without private keys, with a trailing newline and stable key order."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    clean = {k: v for k, v in session.items() if not k.startswith("__")}
    path.write_text(json.dumps(clean, indent=2, ensure_ascii=False, default=_json_default) + "\n", encoding="utf-8")
    session["__path__"] = str(path)
    return path


def _json_default(o):
    if isinstance(o, Path):
        return str(o)
    if hasattr(o, "item"):  # numpy scalars
        return o.item()
    return str(o)


def advance_track(session: dict, track: dict, ms: float, reason: str | None = None) -> str:
    """Play ``track`` ``ms`` milliseconds earlier. Returns a line for the history.

    A track can only be delayed with ``delay_ms``; to hear it earlier its clips have to
    start further into their source, which drops the first ``ms`` of each clip. Any delay
    already on the track is given back first, so nothing is dropped unless it has to be.
    Raises SessionError when a clip has less than ``ms`` of source to skip.
    """
    if ms <= 0:
        raise SessionError(["advance needs a positive number of milliseconds; to make a track later use delay_ms"])
    left = ms
    held = float(track.get("delay_ms", 0.0) or 0.0)
    if held > 0:
        used = min(held, left)
        track["delay_ms"] = round(held - used, 3)
        left -= used
    if left > 1e-9:
        seconds = left / 1000.0
        errors = []
        for i, c in enumerate(track.get("clips", [])):
            src = session.get("sources", {}).get(c.get("source"))
            available = float(c.get("length", 0.0))
            if src and src.get("duration_s") is not None:
                available = min(available, float(src["duration_s"]) - float(c.get("source_start", 0.0)))
            if seconds >= available:
                errors.append(f"clip {i} has only {available * 1000.0:.2f} ms to skip")
        if errors:
            raise SessionError([f"{track['id']}: cannot advance {left:.3f} ms: " + "; ".join(errors)],
                               ["advance less, or move the other captures of the instrument later instead"])
        for c in track.get("clips", []):
            c["source_start"] = round(float(c.get("source_start", 0.0)) + seconds, 6)
            c["length"] = round(float(c.get("length", 0.0)) - seconds, 6)
    track["advance_ms"] = round(float(track.get("advance_ms", 0.0) or 0.0) + ms, 3)   # for the report; the clips carry the edit
    if reason:
        track["reason"] = reason
    else:
        track["reason"] = f"advanced {ms:.3f} ms with `session set --advance-ms`: it arrived later than what it belongs with"
    return (f"advanced {ms:.3f} ms ({ms - left:.3f} ms of it from its delay, {left:.3f} ms skipped from the start of its clips)")


def shift_track(session: dict, track: dict, ms: float, reason: str | None = None) -> str:
    """Move ``track`` ``ms`` milliseconds later on the timeline (earlier, with a negative number).

    For a file that does not start where the others do: a stem bounced as a region, a take
    kept from another pass. Nothing is dropped and nothing is delayed; what changes is where
    each clip starts. A clip cannot start before 0: to make a track earlier than that its
    start has to go, which is ``advance_track``. Returns a line for the history.
    """
    if ms == 0:
        raise SessionError(["shift needs a number of milliseconds other than 0"])
    seconds = ms / 1000.0
    clips = track.get("clips", [])
    too_early = [f"clip {i} would start at {float(c.get('position', 0.0)) + seconds:.3f} s"
                 for i, c in enumerate(clips) if float(c.get("position", 0.0)) + seconds < 0]
    if too_early:
        raise SessionError([f"{track['id']}: cannot shift {ms:.3f} ms: " + "; ".join(too_early)],
                           [f"shift less, or drop the start of the clips instead with --advance-ms {-ms:.3f}"])
    for c in clips:
        c["position"] = round(float(c.get("position", 0.0)) + seconds, 6)
    track["shift_ms"] = round(float(track.get("shift_ms", 0.0) or 0.0) + ms, 3)      # for the report; the clips carry the edit
    if reason:
        track["reason"] = reason
    else:
        track["reason"] = f"moved {ms:+.3f} ms on the timeline with `session set --shift-ms`: its file does not start where the others do"
    first = min(float(c["position"]) for c in clips) if clips else 0.0
    return f"moved {ms:+.3f} ms on the timeline (its clips now start at {first:.3f} s)"


def add_history(session: dict, command: str, summary: str, **details) -> None:
    """Record an edit so report.md can say what was done, in order."""
    from datetime import datetime, timezone

    entry = {"at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "command": command, "summary": summary}
    entry.update(details)
    session.setdefault("history", []).append(entry)


# ---------------------------------------------------------------------------
# New session
# ---------------------------------------------------------------------------

def new_session(name: str, sample_rate: int, **meta) -> dict:
    s = {
        "schema_version": SCHEMA_VERSION,
        "name": name,
        "sample_rate": int(sample_rate),
        "pan_law": "0db",
        "tempo": None,
        "time_signature": [4, 4],
        "genre": None,
        "notes": [],
        "target_daw": None,
        "reference": None,
        "sources": {},
        "tracks": [],
        "buses": [],
        "master": {
            "inserts": [],
            "gain_db": 0.0,
            "limiter": {"ceiling_dbtp": -1.0, "release_ms": 60.0, "lookahead_ms": 5.0, "true_peak": True},
        },
        "render": {"target_lufs": -16.0, "tail_seconds": 1.0, "mp3": True, "stem_subtype": "FLOAT"},
        "history": [],
    }
    for k in ("tempo", "time_signature", "genre", "notes", "target_daw", "reference", "pan_law"):
        if k in meta and meta[k] is not None:
            s[k] = meta[k]
    return s


def slugify(text: str, fallback: str = "track") -> str:
    """A safe id/file-name fragment: lower-case letters, digits and dashes."""
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return s or fallback


def unique_slug(base: str, taken: set[str]) -> str:
    base = slugify(base)
    cand, i = base, 2
    while cand in taken:
        cand = f"{base}-{i}"
        i += 1
    taken.add(cand)
    return cand


def portable_path(path: str | os.PathLike, base_dir: str | os.PathLike) -> str:
    """A path relative to the session folder when that stays short (``stems/Kick.wav``,
    ``../stems/Kick.wav``), so the song folder can be moved; absolute otherwise."""
    p = Path(path).resolve()
    b = Path(base_dir).resolve()
    try:
        return p.relative_to(b).as_posix()
    except ValueError:
        pass
    try:
        rel = os.path.relpath(p, b)
    except ValueError:  # different drives on Windows
        return str(p)
    parts = Path(rel).parts
    if sum(1 for part in parts if part == "..") <= 3:
        return Path(rel).as_posix()
    return str(p)


def resolve_path(stored: str, base_dir: str | os.PathLike) -> Path:
    """Where a stored source path points. ``..`` is folded lexically, so it works before the folder exists."""
    p = Path(stored)
    if p.is_absolute():
        return p
    return Path(os.path.normpath(Path(base_dir) / p))


# ---------------------------------------------------------------------------
# Accessors
# ---------------------------------------------------------------------------

def track_by_id(session: dict, track_id: str) -> dict | None:
    return next((t for t in session.get("tracks", []) if t.get("id") == track_id), None)


def bus_by_id(session: dict, bus_id: str) -> dict | None:
    return next((b for b in session.get("buses", []) if b.get("id") == bus_id), None)


def track_bus(track: dict) -> str:
    return track.get("bus") or MASTER


def bus_order(session: dict) -> list[dict]:
    """Buses in render order: everything that feeds a bus (by routing *or* by send)
    comes before it. Siblings keep their definition order."""
    buses = [b for b in session.get("buses", []) if isinstance(b, dict) and b.get("id")]
    ids = {b["id"] for b in buses}
    deps: dict[str, set[str]] = {bid: set() for bid in ids}
    for b in buses:
        parent = b.get("bus") or MASTER
        if parent in ids and parent != b["id"]:
            deps[parent].add(b["id"])
        for s in b.get("sends", []) or []:
            if isinstance(s, dict) and s.get("bus") in ids and s["bus"] != b["id"]:
                deps[s["bus"]].add(b["id"])
    order: list[dict] = []
    done: set[str] = set()
    while len(order) < len(buses):
        progressed = False
        for b in buses:
            if b["id"] in done:
                continue
            if deps[b["id"]] <= done:
                order.append(b)
                done.add(b["id"])
                progressed = True
        if not progressed:
            stuck = sorted(b["id"] for b in buses if b["id"] not in done)
            raise SessionError([f"buses: routing or send loop among {stuck}"])
    return order


def solo_active(session: dict) -> bool:
    return any(t.get("solo") for t in session.get("tracks", [])) or any(b.get("solo") for b in session.get("buses", []))


def master_settings(session: dict) -> dict:
    return session.setdefault("master", {"inserts": [], "gain_db": 0.0})


def render_settings(session: dict) -> dict:
    r = session.setdefault("render", {})
    r.setdefault("target_lufs", -16.0)
    r.setdefault("tail_seconds", 1.0)
    r.setdefault("mp3", True)
    r.setdefault("stem_subtype", "FLOAT")
    return r


def project_length_s(session: dict) -> float:
    end = 0.0
    for t in session.get("tracks", []):
        for c in t.get("clips", []):
            end = max(end, float(c.get("position", 0.0)) + float(c.get("length", 0.0)))
    return end


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------

def _num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def validate_session(session: dict, base_dir: str | os.PathLike | None = None) -> tuple[list[Issue], list[Issue]]:
    """Return (errors, warnings). Errors stop a command; warnings are advice."""
    errors: list[Issue] = []
    warnings: list[Issue] = []

    def err(path, msg, hint=""):
        errors.append(Issue("error", path, msg, hint))

    def warn(path, msg, hint=""):
        warnings.append(Issue("warning", path, msg, hint))

    from . import effects
    from .dsp import PAN_LAWS

    ver = session.get("schema_version")
    if ver != SCHEMA_VERSION:
        err("schema_version", f"expected {SCHEMA_VERSION}, got {ver!r}")
    sr = session.get("sample_rate")
    if not isinstance(sr, int) or isinstance(sr, bool) or sr < 8000 or sr > 768000:
        err("sample_rate", "must be an integer sample rate such as 44100 or 48000", f"got {sr!r}")
    if session.get("pan_law", "0db") not in PAN_LAWS:
        err("pan_law", f"must be one of {PAN_LAWS}")
    tempo = session.get("tempo")
    if tempo is not None and (not _num(tempo) or not 20 <= tempo <= 300):
        err("tempo", "must be null or a BPM between 20 and 300")
    if session.get("target_daw") is not None and session.get("target_daw") not in TARGET_DAWS:
        err("target_daw", f"must be one of {TARGET_DAWS}")
    ref = session.get("reference")
    if ref is not None:
        if not isinstance(ref, dict) or not ref.get("path"):
            err("reference", "must be an object with a 'path'")
        elif base_dir is not None and not resolve_path(ref["path"], base_dir).is_file():
            warn("reference.path", f"reference file not found: {ref['path']}")

    # Sources
    sources = session.get("sources")
    if not isinstance(sources, dict):
        err("sources", "must be an object of id -> {path, ...}")
        sources = {}
    elif not sources and session.get("tracks"):
        warn("sources", "no sources defined")
    for sid, src in sources.items():
        p = f"sources.{sid}"
        if not isinstance(src, dict):
            err(p, "source must be an object")
            continue
        paths = src.get("paths") or ([src["path"]] if src.get("path") else [])
        if not paths:
            err(p, "needs a 'path' (or 'paths' for a stereo pair of mono files)")
            continue
        for j, sp in enumerate(paths):
            if not isinstance(sp, str):
                err(f"{p}.path", "must be a string")
            elif base_dir is not None and not resolve_path(sp, base_dir).is_file():
                err(f"{p}.path", f"file not found: {sp}", "stems must stay where they were when the session was created")

    # Tracks
    tracks = session.get("tracks")
    if not isinstance(tracks, list) or not tracks:
        err("tracks", "must be a non-empty list")
        tracks = tracks if isinstance(tracks, list) else []
    bus_ids = {b.get("id") for b in session.get("buses", []) if isinstance(b, dict)}
    tids: set[str] = set()
    for ti, t in enumerate(tracks):
        p = f"tracks[{ti}]"
        if not isinstance(t, dict):
            err(p, "track must be an object")
            continue
        tid = t.get("id")
        if not isinstance(tid, str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]*", tid or ""):
            err(f"{p}.id", "must be lower-case letters, digits and dashes")
        elif tid in tids:
            err(f"{p}.id", f"duplicate track id '{tid}'")
        tids.add(tid or f"track{ti}")
        if not t.get("name"):
            warn(f"{p}.name", "no name; the id will be used")
        inst = t.get("instrument", "unknown")
        if inst not in _known_instruments():
            warn(f"{p}.instrument", f"'{inst}' is not a known instrument; starting points will be skipped")
        tb = track_bus(t)
        if tb != MASTER and tb not in bus_ids:
            err(f"{p}.bus", f"bus '{tb}' is not defined")
        _validate_clips(t.get("clips"), sources, f"{p}.clips", err, warn)
        _validate_inserts(t.get("inserts", []), f"{p}.inserts", err, warn, effects)
        if not _num(t.get("gain_db", 0.0)):
            err(f"{p}.gain_db", "must be a number in dB")
        if not _num(t.get("pan", 0.0)) or not -1.0 <= t.get("pan", 0.0) <= 1.0:
            err(f"{p}.pan", "must be between -1 (left) and 1 (right)")
        if not _num(t.get("delay_ms", 0.0)):
            err(f"{p}.delay_ms", "must be a number in ms")
        _validate_sends(t.get("sends", []), bus_ids, f"{p}.sends", err, warn)
        _validate_automation(t.get("automation"), f"{p}.automation", err)
        if t.get("polarity") and t.get("delay_ms", 0.0) and not t.get("reason"):
            warn(f"{p}.reason", "phase changes should say why in 'reason'")

    # Buses
    buses = session.get("buses", [])
    if not isinstance(buses, list):
        err("buses", "must be a list")
        buses = []
    bids: set[str] = set()
    for bi, b in enumerate(buses):
        p = f"buses[{bi}]"
        if not isinstance(b, dict):
            err(p, "bus must be an object")
            continue
        bid = b.get("id")
        if not isinstance(bid, str) or not bid:
            err(f"{p}.id", "bus needs a string id")
        elif bid in bids or bid == MASTER:
            err(f"{p}.id", f"duplicate or reserved bus id '{bid}'")
        bids.add(bid or f"bus{bi}")
        if b.get("kind", "group") not in TRACK_KINDS:
            err(f"{p}.kind", f"must be one of {TRACK_KINDS}")
        parent = b.get("bus") or MASTER
        if parent != MASTER and parent not in bus_ids:
            err(f"{p}.bus", f"bus '{parent}' is not defined")
        _validate_inserts(b.get("inserts", []), f"{p}.inserts", err, warn, effects)
        if not _num(b.get("gain_db", 0.0)):
            err(f"{p}.gain_db", "must be a number in dB")
        if not _num(b.get("pan", 0.0)) or not -1.0 <= b.get("pan", 0.0) <= 1.0:
            err(f"{p}.pan", "must be between -1 and 1")
        _validate_sends(b.get("sends", []), bus_ids, f"{p}.sends", err, warn)
    if not errors:
        try:
            bus_order({"buses": [b for b in buses if isinstance(b, dict) and b.get("id")]})
        except SessionError as e:
            err("buses", e.errors[0])
    fx_ids = {b["id"] for b in buses if isinstance(b, dict) and b.get("kind") == "fx"}

    # Master / render
    m = session.get("master") or {}
    if not isinstance(m, dict):
        err("master", "must be an object")
    else:
        _validate_inserts(m.get("inserts", []), "master.inserts", err, warn, effects)
        if not _num(m.get("gain_db", 0.0)):
            err("master.gain_db", "must be a number in dB")
        lim = m.get("limiter")
        if lim is not None and not isinstance(lim, dict):
            err("master.limiter", "must be an object")
        elif lim and lim.get("enabled", True) and not _num(lim.get("ceiling_dbtp", -1.0)):
            err("master.limiter.ceiling_dbtp", "must be a number in dBTP")
    r = session.get("render") or {}
    if not isinstance(r, dict):
        err("render", "must be an object")
    else:
        tl = r.get("target_lufs", -16.0)
        if tl is not None and (not _num(tl) or not -40 <= tl <= -5):
            err("render.target_lufs", "must be null or between -40 and -5 LUFS")
        if not _num(r.get("tail_seconds", 1.0)) or r.get("tail_seconds", 1.0) < 0:
            err("render.tail_seconds", "must be >= 0")
    if fx_ids:
        unused = fx_ids - {s.get("bus") for t in tracks if isinstance(t, dict) for s in t.get("sends", [])}
        for u in sorted(unused):
            warn(f"buses", f"fx bus '{u}' receives no sends")
    return errors, warnings


def _known_instruments() -> set[str]:
    from .identify import INSTRUMENTS

    return set(INSTRUMENTS) | {"unknown"}


def _validate_clips(clips: Any, sources: dict, p: str, err, warn) -> None:
    if not isinstance(clips, list):
        err(p, "must be a list of clips")
        return
    if not clips:
        warn(p, "track has no clips and will be silent")
    for ci, c in enumerate(clips):
        cp = f"{p}[{ci}]"
        if not isinstance(c, dict):
            err(cp, "clip must be an object")
            continue
        if c.get("source") not in sources:
            err(f"{cp}.source", f"unknown source {c.get('source')!r}")
        for k in ("source_start", "length", "position"):
            if not _num(c.get(k)):
                err(f"{cp}.{k}", "must be a number of seconds")
        if _num(c.get("length")) and c["length"] <= 0:
            err(f"{cp}.length", "must be > 0")
        if _num(c.get("position")) and c["position"] < 0:
            err(f"{cp}.position", "must be >= 0")
        if _num(c.get("source_start")) and c["source_start"] < 0:
            err(f"{cp}.source_start", "must be >= 0")
        for k in ("fade_in", "fade_out"):
            v = c.get(k, 0.0)
            if not _num(v) or v < 0:
                err(f"{cp}.{k}", "must be >= 0 seconds")
        if _num(c.get("gain_db")) is False and c.get("gain_db", 0.0) != 0:
            err(f"{cp}.gain_db", "must be a number in dB")
        if c.get("fade_shape", "linear") not in ("linear", "equal_power", "smooth"):
            err(f"{cp}.fade_shape", "must be linear, equal_power or smooth")
        # Clips reaching past the end of the source are padded with silence.
        src = sources.get(c.get("source")) if isinstance(c.get("source"), str) else None
        if src and _num(c.get("source_start")) and _num(c.get("length")) and src.get("duration_s") is not None:
            if c["source_start"] + c["length"] > src["duration_s"] + 1e-3:
                warn(cp, f"clip reaches {c['source_start'] + c['length'] - src['duration_s']:.3f}s past the end of its source; the rest is silence")


def _validate_inserts(inserts: Any, p: str, err, warn, effects) -> None:
    if not isinstance(inserts, list):
        err(p, "must be a list of inserts")
        return
    for ii, ins in enumerate(inserts):
        ip = f"{p}[{ii}]"
        if not isinstance(ins, dict) or not isinstance(ins.get("type"), str):
            err(ip, "insert must be an object with a string 'type'")
            continue
        for level, msg, hint in effects.validate_insert(ins):
            (err if level == "error" else warn)(ip, msg, hint)
        if ins.get("enabled", True) and not ins.get("reason"):
            warn(f"{ip}.reason", f"{ins['type']} has no 'reason'; every effect needs a stated reason in the report")


def _validate_sends(sends: Any, bus_ids: set[str], p: str, err, warn) -> None:
    if not isinstance(sends, list):
        err(p, "must be a list of sends")
        return
    for si, s in enumerate(sends):
        sp = f"{p}[{si}]"
        if not isinstance(s, dict) or s.get("bus") not in bus_ids:
            err(sp, f"send needs a 'bus' that exists (got {s.get('bus') if isinstance(s, dict) else s!r})")
            continue
        if not _num(s.get("gain_db", 0.0)):
            err(f"{sp}.gain_db", "must be a number in dB")
        if s.get("tap", "post") not in TAPS:
            err(f"{sp}.tap", f"must be one of {TAPS}")
        if not s.get("reason"):
            warn(f"{sp}.reason", "send has no 'reason'")


def _validate_automation(auto: Any, p: str, err) -> None:
    if auto is None:
        return
    if not isinstance(auto, dict):
        err(p, "must be an object like {'gain_db': [[time, value], ...]}")
        return
    for key, points in auto.items():
        if key not in ("gain_db", "pan"):
            err(f"{p}.{key}", "only gain_db and pan automation are supported")
            continue
        if not isinstance(points, list):
            err(f"{p}.{key}", "must be a list of [time, value] pairs")
            continue
        last_t = -1.0
        for pt in points:
            if not (isinstance(pt, (list, tuple)) and len(pt) == 2 and _num(pt[0]) and _num(pt[1])):
                err(f"{p}.{key}", "each point must be [time_seconds, value]")
                break
            if pt[0] < last_t:
                err(f"{p}.{key}", "points must be sorted by time")
                break
            if key == "pan" and not -1.0 <= pt[1] <= 1.0:
                err(f"{p}.{key}", "pan values must be between -1 and 1")
                break
            last_t = pt[0]
