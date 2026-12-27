"""The command line.

Every command prints exactly one JSON object on stdout and keeps everything
else on stderr, so an agent can pipe the output straight into a parser.
Exit code 0 means the command ran; 1 means it failed (the JSON then carries an
``error``); 2 is a usage error from argparse.
"""

from __future__ import annotations

import argparse
import dataclasses
import glob
import importlib
import importlib.metadata
import json
import math
import platform
import re
import shutil
import sys
from pathlib import Path

import numpy as np

from . import __version__, audio, effects, session as S

OK, FAILED = 0, 1


class CliError(Exception):
    def __init__(self, message: str, hint: str | None = None):
        super().__init__(message)
        self.message = message
        self.hint = hint


# ---------------------------------------------------------------------------
# Output helpers
# ---------------------------------------------------------------------------

def _clean(o):
    """A JSON-safe copy: numpy to Python, NaN/inf to None, dataclasses and Paths to plain values, private keys dropped."""
    if dataclasses.is_dataclass(o) and not isinstance(o, type):
        return _clean(dataclasses.asdict(o))
    if isinstance(o, dict):
        return {str(k): _clean(v) for k, v in o.items() if not str(k).startswith("_")}
    if isinstance(o, (list, tuple)):
        return [_clean(v) for v in o]
    if isinstance(o, np.ndarray):
        return _clean(o.tolist())
    if isinstance(o, (bool, np.bool_)):
        return bool(o)
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, (float, np.floating)):
        v = float(o)
        return v if math.isfinite(v) else None
    if isinstance(o, Path):
        return str(o)
    return o


def _verbose(args) -> bool:
    return bool(getattr(args, "verbose", False))


def _log(args, message: str) -> None:
    if _verbose(args):
        print(message, file=sys.stderr, flush=True)


def _warn(message: str) -> None:
    print(f"roughmix: warning: {message}", file=sys.stderr, flush=True)


def _progress(args):
    if not _verbose(args):
        return None

    def progress(message: str, i: int, n: int) -> None:
        print(f"[{i + 1}/{n}] {message}", file=sys.stderr, flush=True)

    return progress


def emit(result: dict, compact: bool = False) -> None:
    print(json.dumps(_clean(result), indent=None if compact else 2, ensure_ascii=False), flush=True)


# ---------------------------------------------------------------------------
# Session helpers
# ---------------------------------------------------------------------------

def session_file(path) -> Path:
    p = Path(path).expanduser()
    if p.is_dir():
        cand = p / "session.json"
        if cand.exists():
            return cand
        raise CliError(f"no session.json in {p}", "run `roughmix session init <stems folder>` first, or pass the session file")
    if not p.exists():
        raise CliError(f"session file not found: {p}")
    return p


def _load(path) -> tuple[dict, Path]:
    s, base = S.load_session(session_file(path))
    return s, Path(base)


def _track(session: dict, ref: str) -> dict:
    """Find a track by id, or by a case-insensitive, punctuation-insensitive name prefix."""
    t = S.track_by_id(session, ref)
    if t:
        return t
    want = S.slugify(ref, "")
    matches = [tr for tr in session["tracks"] if S.slugify(tr.get("name", ""), "").startswith(want) or tr["id"].startswith(want)]
    if len(matches) == 1:
        return matches[0]
    if not matches:
        raise CliError(f"no track matches '{ref}'", "tracks: " + ", ".join(tr["id"] for tr in session["tracks"]))
    raise CliError(f"'{ref}' matches several tracks: " + ", ".join(tr["id"] for tr in matches))


def _require_tracks(session: dict) -> None:
    if not session.get("tracks"):
        raise CliError("the session has no tracks")


# ---------------------------------------------------------------------------
# doctor
# ---------------------------------------------------------------------------

_DAW_APPS = [  # (name, glob under /Applications or program name on PATH)
    ("Logic Pro", "/Applications/Logic Pro.app"), ("Logic Pro X", "/Applications/Logic Pro X.app"),
    ("Pro Tools", "/Applications/Pro Tools.app"), ("REAPER", "/Applications/REAPER.app"),
    ("Bitwig Studio", "/Applications/Bitwig Studio.app"), ("Studio One", "/Applications/Studio One*.app"),
    ("Cubase", "/Applications/Cubase*.app"), ("Nuendo", "/Applications/Nuendo*.app"),
    ("Digital Performer", "/Applications/Digital Performer*.app"), ("Ableton Live", "/Applications/Ableton Live*.app"),
    ("GarageBand", "/Applications/GarageBand.app"),
]
# What each DAW imports natively. Logic and the DAWproject list were checked against the vendors' pages on
# 2026-12-23 (skills/mix-stems/references/export.md); the rest are from memory, so confirm before promising.
_DAW_IMPORTS = {"Logic Pro": "AAF (File > Import > AAF; needs Enable Complete Features)", "Logic Pro X": "AAF", "Pro Tools": "AAF",
                "REAPER": ".RPP", "Bitwig Studio": "DAWproject", "Studio One": "AAF, DAWproject", "Cubase": "AAF, DAWproject",
                "Nuendo": "AAF", "Digital Performer": "AAF", "Ableton Live": "none natively (use the WAVs)",
                "GarageBand": "none (use the WAVs)"}
_DEPS = (("numpy", "numpy"), ("scipy", "scipy"), ("soundfile", "soundfile"), ("pedalboard", "pedalboard"),
         ("librosa", "librosa"), ("aaf2", "pyaaf2"), ("yaml", "PyYAML"), ("matplotlib", "matplotlib"))


def _find_daws() -> list[dict]:
    found = []
    for name, pattern in _DAW_APPS:
        hits = glob.glob(pattern) if platform.system() == "Darwin" else []
        if hits or (name == "REAPER" and shutil.which("reaper")):
            found.append({"name": name, "imports": _DAW_IMPORTS.get(name, "")})
    return found


def cmd_doctor(args) -> dict:
    checks: list[dict] = []

    def check(name: str, ok: bool, detail: str, hint: str = "", severity: str = "error") -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": detail, "severity": severity if not ok else "info", "hint": hint if not ok else ""})

    check("python", sys.version_info >= (3, 12), f"{platform.python_version()} on {platform.system()} {platform.machine()}",
          "roughmix needs Python 3.12 or newer")
    versions = {}
    for mod, dist in _DEPS:
        try:
            importlib.import_module(mod)
            versions[dist] = importlib.metadata.version(dist)
            check(f"import {dist}", True, versions[dist])
        except Exception as e:  # noqa: BLE001
            check(f"import {dist}", False, f"{type(e).__name__}: {e}", f"run `uv sync` or `pip install {dist}`")
    # libsndfile and MP3 writing
    try:
        import soundfile as sf

        libsf = getattr(sf, "__libsndfile_version__", "unknown")
        mp3 = "MP3" in sf.available_formats()
        check("libsndfile mp3 writing", mp3, f"libsndfile {libsf}, MP3 writing {'available' if mp3 else 'missing'}",
              "mix.mp3 needs libsndfile 1.1 or newer; mix.wav still works")
    except Exception as e:  # noqa: BLE001
        check("libsndfile", False, str(e))
    # The knowledge base.
    rules_path = ""
    try:
        from . import knowledge

        rules = knowledge.load_rules(args.rules)
        rules_path = str(rules.get("_path", ""))
        sp = rules.get("starting_points") or {}
        n = len(rules.get("rules") or [])
        ids = [r.get("id") for r in rules.get("rules") or []]
        check("rules.yaml", n > 0 and len(ids) == len(set(ids)),
              f"{n} rules from {rules_path}; starting points: {', '.join(sorted(sp)) if isinstance(sp, dict) else 'none'}",
              "knowledge/rules.yaml is missing or malformed" if n == 0 else "duplicate rule ids in rules.yaml")
    except Exception as e:  # noqa: BLE001
        check("rules.yaml", False, f"{type(e).__name__}: {e}", "run from the repository, or reinstall the package")
    daws = _find_daws()
    problems = [c for c in checks if not c["ok"]]
    return {
        "ok": not problems,
        "version": __version__,
        "python": platform.python_version(),
        "platform": f"{platform.system()} {platform.release()} {platform.machine()}",
        "versions": versions,
        "checks": checks,
        "daws_found": daws,
        "summary": f"{len(checks) - len(problems)}/{len(checks)} checks passed" + (f"; problems: " + ", ".join(c["name"] for c in problems) if problems else ""),
    }


# ---------------------------------------------------------------------------
# inspect
# ---------------------------------------------------------------------------

def cmd_inspect(args) -> dict:
    from .analyze.inspect import inspect_file, inspect_folder

    target = Path(args.target).expanduser()
    verbose = _progress(args)
    if target.is_file():
        res, _, _ = inspect_file(target, spectrogram_to=(Path(args.plots) / (target.stem + "-spectrogram.png")) if args.plots else None)
        result = {"target": str(target), "file": res, "summary": {"problems": [p for p in _file_problems(res)]}}
    elif target.is_dir():
        result = inspect_folder(target, recursive=args.recursive, plots_dir=args.plots, progress=verbose, known=_session_labels(args.session))
        result["target"] = str(target)
        if args.session:
            _reconcile_starts(result, args.session)
    else:
        raise CliError(f"not a file or a folder: {target}")
    for p in result.get("summary", {}).get("problems", []):
        _warn(str(p.get("message", p)) if isinstance(p, dict) else str(p))
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(json.dumps(_clean(result), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        result["written"] = str(args.out)
    return result


def _session_labels(session_path: str | None) -> dict | None:
    """Resolved source path -> instrument, from a session, so `inspect` agrees with it after a relabel."""
    if not session_path:
        return None
    session, base = _load(session_path)
    known: dict[str, str] = {}
    for t in session.get("tracks", []):
        for c in t.get("clips", []):
            src = session.get("sources", {}).get(c.get("source"))
            if not src:
                continue
            for rel in (src.get("paths") or [src.get("path")]):
                if rel:
                    known[str((Path(base) / rel).resolve())] = t["instrument"]
    return known


def _reconcile_starts(result: dict, session_path: str) -> None:
    """With `inspect --session`: name the track a file belongs to, and do not call a start a problem the session already fixed."""
    session, base = _load(session_path)
    starts: dict[str, tuple[str, float, float]] = {}
    for t in session.get("tracks", []):
        for c in t.get("clips", []):
            src = session.get("sources", {}).get(c.get("source"))
            if not src:
                continue
            for rel in (src.get("paths") or [src.get("path")]):
                if rel:
                    starts[str((Path(base) / rel).resolve())] = (t["id"], float(c.get("position", 0.0)), float(t.get("advance_ms", 0.0) or 0.0))
    for r in result.get("files", []):
        known = starts.get(str(Path(r["path"]).resolve()))
        placed = None
        for fl in r.get("flags", []):
            if fl.get("code") not in ("start_found", "start_uncertain", "start_unknown"):
                continue
            if known:
                fl["message"] = fl["message"].replace("<track>", known[0])
                offset = fl.get("offset_ms")
                done = offset is not None and abs((known[1] * 1000.0 if offset >= 0 else -known[2]) - offset) < 20.0
                if done and fl["code"] == "start_found":
                    note = (r.get("start") or {}).get("note", "")
                    fl.update(level="info", code="start_placed", message=(
                        f"the session already starts {known[0]} at {known[1]:.3f} s. {note[:1].upper()}{note[1:]}"))
                    placed = fl
        for fl in r.get("flags", []):
            if fl.get("code") == "length_differs" and placed is not None:
                d = fl.get("length_diff_s", 0.0)
                fl["message"] = (f"{r['file']} is {abs(d):.3f} s {'shorter' if d < 0 else 'longer'} than the other stems ({r['duration_s']:.3f} s): "
                                 f"it was not bounced over the same range. The session starts it at {known[1]:.3f} s, where the rest of the song "
                                 "says it belongs; ask for a bounce over the whole range next time.")
    summary = result.get("summary") or {}
    all_flags = [{"file": r["file"], **fl} for r in result.get("files", []) for fl in r.get("flags", [])]
    summary["problems"] = [fl for fl in all_flags if fl["level"] in ("warn", "error")]


def _file_problems(res: dict) -> list[str]:
    return [f["message"] if isinstance(f, dict) and "message" in f else str(f) for f in res.get("flags", [])]


# ---------------------------------------------------------------------------
# phase
# ---------------------------------------------------------------------------

def cmd_phase(args) -> dict:
    from .analyze import phase

    session, base = _load(args.session)
    _require_tracks(session)
    pairs = None
    if args.pairs:
        pairs = []
        for item in args.pairs:
            a, b = item.split(":") if ":" in item else item.split(",")
            pairs.append((_track(session, a)["id"], _track(session, b)["id"]))
    report = phase.analyse_phase(session, base, pairs=pairs, group=args.group, all_pairs=args.all_pairs, max_lag_ms=args.max_lag_ms)
    applied = {}
    if args.apply_polarity:     # a flip changes no delay, so one measurement serves both edits
        applied["polarity_flipped"], applied["polarity_conflicts"] = phase.apply_polarity(session, report, only_confident=not args.force)
    if args.align_to:
        ref = _track(session, args.align_to)["id"]
        delays, skipped = phase.align_to(session, report["pairs"], ref)
        applied["aligned"] = delays
        applied["align_skipped"] = skipped
        applied["align_reference"] = ref
    if applied:
        S.save_session(session, session["__path__"])
    if applied.get("polarity_flipped") or applied.get("aligned"):     # report the kit as it now stands
        report = phase.analyse_phase(session, base, pairs=pairs, group=args.group, all_pairs=args.all_pairs, max_lag_ms=args.max_lag_ms)
    report["applied"] = applied
    out = Path(args.out) if args.out else Path(session["__path__"]).parent / "phase.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(_clean(report), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    report["written"] = str(out)
    return report


# ---------------------------------------------------------------------------
# slice
# ---------------------------------------------------------------------------

def cmd_slice(args) -> dict:
    from .edit.slice import slice_tracks

    session, base = _load(args.session)
    _require_tracks(session)
    ids = [_track(session, t)["id"] for t in args.tracks]
    quantize = None
    if args.quantize_grid:
        tempo = args.quantize_tempo or session.get("tempo")
        if not tempo:
            raise CliError("quantizing needs a tempo", "pass --quantize-tempo 120 or set the session tempo")
        quantize = {"tempo": float(tempo), "grid": args.quantize_grid, "strength": args.quantize_strength, "max_shift_ms": args.quantize_max_shift_ms}
    rep = slice_tracks(
        session, base, ids, mode=args.mode, instrument=args.instrument,
        trigger=_track(session, args.trigger)["id"] if args.trigger else None, pre_ms=args.pre_ms, hold_ms=args.hold_ms,
        fade_in_ms=args.fade_in_ms, fade_out_ms=args.fade_out_ms, fade_shape=args.fade_shape, sensitivity=args.sensitivity,
        min_gap_ms=args.min_gap_ms, threshold_db=args.threshold_db, min_len_ms=args.min_len_ms, pad_ms=args.pad_ms,
        merge_gap_ms=args.merge_gap_ms, group_cut=not args.no_group_cut, drop_lead=args.drop_lead, quantize=quantize,
        dry_run=args.dry_run, plots_dir=args.plots,
    )
    rep["tracks_requested"] = ids
    rep["session"] = str(session["__path__"])
    if not args.dry_run:
        counts = {tid: len(S.track_by_id(session, tid)["clips"]) for tid in ids}
        S.save_session(session, session["__path__"])  # slice_tracks already wrote the history entry
        rep["clips_per_track"] = counts
    for n in rep.get("notes", []):
        _log(args, f"slice: {n}")
    return rep


# ---------------------------------------------------------------------------
# render, check, export
# ---------------------------------------------------------------------------

def _out_dir(args, session: dict) -> Path:
    if getattr(args, "out", None):
        return Path(args.out).expanduser()
    return Path(session["__path__"]).parent


def cmd_render(args) -> dict:
    from .render import render_session, write_render_json

    session, base = _load(args.session)
    _require_tracks(session)
    out_dir = _out_dir(args, session)
    subtype = "PCM_24" if args.stems_bit == 24 else "FLOAT"
    res = render_session(session, base, out_dir, write_mp3=not args.no_mp3, stem_subtype=subtype, progress=_progress(args))
    write_render_json(res, out_dir / "render.json")
    result = {"session": str(session["__path__"]), "out_dir": str(out_dir), "mix": res.mix_path, "mp3": res.mp3_path,
              "stems_dir": res.stems_dir, "render": res.to_json(), "written": str(out_dir / "render.json")}
    for w in _validate_warnings(session, base):
        _warn(w)
    return result


def _validate_warnings(session: dict, base: Path) -> list[str]:
    errors, warnings = S.validate_session(session, base)
    return [f"{i.path}: {i.message}" + (f" ({i.hint})" if i.hint else "") for i in warnings]


def cmd_check(args) -> dict:
    from .check.check import check

    sp = session_file(args.session)
    out_dir = Path(args.out).expanduser() if args.out else sp.parent
    res = check(sp, out_dir=out_dir, plots_dir=args.plots or (None if args.no_plots else out_dir / "plots"),
                previous=args.previous, previous_session=args.previous_session, reference=args.reference,
                make_plots=not args.no_plots, progress=_progress(args))
    res["session"] = str(sp)
    for flag in res.get("flags", []) if isinstance(res.get("flags"), list) else []:
        if isinstance(flag, dict) and flag.get("level") in ("warn", "warning"):
            _warn(f"{flag.get('where', '')}: {flag.get('message', flag)}")
    return res


def cmd_export(args) -> dict:
    from .export import export_session

    sp = session_file(args.session)
    daws = [d.strip().lower() for d in args.daws.split(",") if d.strip()]
    versions = [v.strip().lower() for v in args.versions.split(",") if v.strip()]
    res = export_session(sp, Path(args.out).expanduser() if args.out else None, daws=daws, versions=versions, bit_depth=args.bit_depth,
                         progress=_progress(args))
    for v, d in res["versions"].items():
        for n in d["notes"]:
            _log(args, f"export {v}: {n}")
    return res


# ---------------------------------------------------------------------------
# rules
# ---------------------------------------------------------------------------

_RULE_FIELDS = ("id", "applies_to", "symptom", "measure", "action", "check", "avoid_when", "sources", "confidence", "derived")


def _word(text: str) -> str:
    """Lower-case, separators as spaces, and a crude singular so 'guitars' finds 'guitar'."""
    w = " ".join(str(text).lower().replace("_", " ").replace("-", " ").split())
    return w


def _singular(word: str) -> str:
    for suffix, replacement in (("ies", "y"), ("es", ""), ("s", "")):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            return word[: -len(suffix)] + replacement
    return word


def _words(text: str) -> list[str]:
    return [_singular(w) for w in re.split(r"[^a-z0-9]+", _word(text)) if w]


def cmd_rules(args) -> dict:
    """Look rules up without loading the whole knowledge base into a context window."""
    from . import knowledge

    rules = knowledge.load_rules(args.rules)
    words: list[str] = []
    for w in args.text:
        words.extend(_words(w))
    wanted_ids = {i.strip().lower() for i in (args.id or [])}
    applies = _words(args.applies_to) if args.applies_to else []
    all_matches: list[dict] = []
    any_matches: list[dict] = []
    for r in rules.get("rules") or []:
        if wanted_ids and str(r.get("id", "")).lower() not in wanted_ids:
            continue
        if applies and not set(applies) <= set(_words(r.get("applies_to", ""))):
            continue
        if args.confidence and r.get("confidence") != args.confidence:
            continue
        hay = set(_words(" ".join(str(r.get(k, "")) for k in _RULE_FIELDS if k != "sources")))
        if words:
            hits = sum(w in hay for w in words)
            if hits == len(words):
                all_matches.append({k: r.get(k) for k in _RULE_FIELDS})
            elif hits:
                any_matches.append({k: r.get(k) for k in _RULE_FIELDS})
            continue
        all_matches.append({k: r.get(k) for k in _RULE_FIELDS})
    # Rules with every word come first; only when there are none does any one word count.
    selected = all_matches or any_matches
    out = {"count": len(selected), "total": len(rules.get("rules") or []), "rules": selected[: args.limit], "rules_file": rules.get("_path")}
    if len(words) > 1 and not all_matches:
        out["match"] = "any word (no rule contains all of them)"
    if args.starting_points:
        sp = knowledge.StartingPoints(rules)
        instruments = [i.strip().lower().replace(" ", "_").replace("-", "_") for i in args.starting_points.split(",") if i.strip()]
        points = {}
        for inst in instruments:
            offset, origin = sp.level_offset(inst)
            points[inst] = {"level_offset_lu": offset, "level_offset_origin": origin, "reference_stem_lufs": sp.base_lufs, "target_stem_lufs": round(sp.base_lufs + offset, 1),
                            "highpass_hz": sp.highpass(inst), "highpass_origin": sp.highpass_origin(inst),
                            "pan": sp.pan(inst), "pan_origin": sp.pan_origin(inst), "send_db": sp.send(inst)}
        out["starting_points"] = points
        out["starting_points_formula"] = ("gain_db = target_stem_lufs - the stem's integrated loudness before the fader "
                                          "(inspect.json files[].level.integrated_lufs); `roughmix session set --track X --starting-point` does the measurement itself")
    return out


# ---------------------------------------------------------------------------
# report
# ---------------------------------------------------------------------------

def cmd_report(args) -> dict:
    from .report import build_report

    sp = session_file(args.session)
    text, sources = build_report(sp)
    out = Path(args.out).expanduser() if args.out else sp.parent / "report.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    return {"session": str(sp), "report": str(out), "lines": text.count("\n") + 1, "read": sources}


# ---------------------------------------------------------------------------
# session init / validate / set
# ---------------------------------------------------------------------------

def cmd_session_init(args) -> dict:
    from .session_init import build_session

    stems = Path(args.stems).expanduser()
    if not stems.is_dir():
        raise CliError(f"not a folder: {stems}")
    name = args.name or stems.name
    out_dir = Path(args.out).expanduser() if args.out else Path.cwd() / S.slugify(name, "mix")
    if out_dir.resolve() == stems.resolve() or stems.resolve() in out_dir.resolve().parents:
        raise CliError("the session folder must not be inside the stems folder", f"pass --out somewhere else than {out_dir}")
    out_dir.mkdir(parents=True, exist_ok=True)
    session_path = out_dir / "session.json"
    if session_path.exists() and not args.force:
        raise CliError(f"{session_path} already exists", "pass --force to rebuild it (the old session is overwritten)")
    session, rep = build_session(
        stems, session_path, name=name, tempo=args.tempo, genre=args.genre, notes=args.notes or (), target_daw=args.target_daw,
        reference=args.reference, recursive=args.recursive, crude=not args.no_crude_balance, progress=_progress(args),
    )
    rep["session"] = str(session_path)
    rep["out_dir"] = str(out_dir)
    for w in rep.get("warnings", []):
        _warn(str(w))
    for q in rep.get("questions", []):
        _log(args, f"question: {q}")
    return rep


def cmd_session_validate(args) -> dict:
    session, base = _load(args.session)
    errors, warnings = S.validate_session(session, base)
    return {
        "ok": not errors,
        "session": str(session["__path__"]),
        "errors": [dataclasses.asdict(i) for i in errors],
        "warnings": [dataclasses.asdict(i) for i in warnings],
        "tracks": len(session.get("tracks", [])),
        "duration_s": S.project_length_s(session),
        "sample_rate": session["sample_rate"],
    }


def _parse_json(text: str, what: str) -> dict:
    try:
        value = json.loads(text)
    except json.JSONDecodeError as e:
        raise CliError(f"{what} is not valid JSON: {e}", what + ' looks like: \'{"type": "highpass", "freq_hz": 80, "order": 2, "reason": "..."}\'') from e
    if not isinstance(value, dict):
        raise CliError(f"{what} must be a JSON object")
    return value


def cmd_session_set(args) -> dict:
    from . import knowledge
    from .identify import INSTRUMENTS
    from .session_init import apply_starting_point, stem_lufs

    session, base = _load(args.session)
    changed: list[str] = []
    targets = [_track(session, t) for t in args.track] if args.track else []
    if (args.gain_db is not None or args.pan is not None or args.mute or args.unmute or args.polarity is not None
            or args.delay_ms is not None or args.advance_ms is not None or args.shift_ms is not None or args.insert or args.remove_insert or args.send or args.highpass is not None
            or args.solo is not None or args.instrument is not None or args.starting_point) and not targets:
        raise CliError("track options need --track", "example: roughmix session set session.json --track snare --gain-db -3")
    for t in targets:
        tid = t["id"]
        if args.instrument is not None:
            inst = str(args.instrument).strip().lower().replace(" ", "_").replace("-", "_")
            if inst not in INSTRUMENTS and inst != "unknown":
                raise CliError(f"unknown instrument '{args.instrument}'", "known: " + ", ".join([*INSTRUMENTS, "unknown"]))
            old = t.get("instrument", "unknown")
            old_group = INSTRUMENTS[old].group if old in INSTRUMENTS else "other"
            t["instrument"] = inst
            t["evidence"] = [f"labelled as {inst} with `session set --instrument`" + (f": {args.reason}" if args.reason else " (from the command line)")]
            # The group follows the instrument unless it was set by hand, and the track feeds that group's bus.
            if (t.get("group") or old_group) == old_group:
                t["group"] = INSTRUMENTS[inst].group if inst in INSTRUMENTS else "other"
                if S.track_bus(t) in (old_group, S.MASTER):
                    t["bus"] = t["group"] if S.bus_by_id(session, t["group"]) else S.MASTER
            changed.append(f"{tid}: instrument {old} -> {inst}" + ("" if args.starting_point else " (fader and high-pass kept: --starting-point re-applies them)"))
        if args.starting_point:
            inst = t.get("instrument", "unknown")
            if inst not in INSTRUMENTS:
                raise CliError(f"{tid} has no known instrument, so it has no starting point", "add --instrument")
            lufs = stem_lufs(session, base, t)
            if lufs is None:
                raise CliError(f"{tid}: the stem is silent or too short to measure, so its starting point cannot be applied",
                               "set --gain-db and --highpass by hand")
            before_gain, before_pan = t.get("gain_db", 0.0), t.get("pan", 0.0)
            apply_starting_point(session, t, knowledge.StartingPoints(knowledge.load_rules()), lufs)
            hp = next((f"{i['freq_hz']:g} Hz" for i in t["inserts"] if i.get("type") == "highpass"), "none")
            changed.append(f"{tid}: {inst} starting point applied (gain {before_gain:+.1f} -> {t['gain_db']:+.1f} dB, "
                           f"pan {before_pan:+.2f} -> {t['pan']:+.2f}, high-pass {hp}, send {[x['gain_db'] for x in t['sends']] or 'none'})")
        if args.gain_db is not None:
            before = t.get("gain_db", 0.0)
            t["gain_db"] = round(before + args.gain_db, 2) if args.relative else float(args.gain_db)
            t["gain_reason"] = args.reason or f"set from the command line ({args.gain_db:+.2f} dB{' relative' if args.relative else ''})"
            changed.append(f"{tid}: gain {before:+.2f} -> {t['gain_db']:+.2f} dB")
        if args.pan is not None:
            t["pan"] = max(-1.0, min(1.0, float(args.pan)))
            t["pan_reason"] = args.reason or f"set from the command line (pan {t['pan']:+.2f})"
            changed.append(f"{tid}: pan {t['pan']:+.2f}")
        if args.mute:
            t["mute"] = True
            changed.append(f"{tid}: muted")
        if args.unmute:
            t["mute"] = False
            changed.append(f"{tid}: unmuted")
        if args.solo is not None:
            t["solo"] = args.solo
            changed.append(f"{tid}: solo {'on' if args.solo else 'off'}")
        if args.polarity is not None:
            t["polarity"] = args.polarity
            t["reason"] = args.reason or "polarity set from the command line"
            changed.append(f"{tid}: polarity {'inverted' if args.polarity else 'normal'}")
        if args.delay_ms is not None:
            t["delay_ms"] = float(args.delay_ms)
            t["reason"] = args.reason or "delay set from the command line"
            changed.append(f"{tid}: delay {args.delay_ms:+.3f} ms")
        if args.advance_ms is not None:
            changed.append(f"{tid}: " + S.advance_track(session, t, float(args.advance_ms), args.reason))
        if args.shift_ms is not None:
            changed.append(f"{tid}: " + S.shift_track(session, t, float(args.shift_ms), args.reason))
        for spec in args.insert or []:
            ins = _parse_json(spec, "--insert")
            ins.setdefault("reason", args.reason or "set from the command line")
            problems = [f"{message} ({hint})" for level, message, hint in effects.validate_insert(ins) if level == "error"]
            if problems:
                raise CliError("--insert: " + "; ".join(problems))
            t.setdefault("inserts", []).append(ins)
            changed.append(f"{tid}: insert {effects.describe_insert(ins, session.get('tempo'))}")
        for kind in args.remove_insert or []:
            before = len(t.get("inserts", []))
            t["inserts"] = [i for i in t.get("inserts", []) if i.get("type") != kind]
            if len(t["inserts"]) != before:
                changed.append(f"{tid}: removed {kind}")
        if args.highpass is not None:
            t["inserts"] = [i for i in t.get("inserts", []) if i.get("type") != "highpass"]
            if args.highpass > 0:
                ins = {"type": "highpass", "freq_hz": float(args.highpass), "order": 2, "reason": args.reason or "set from the command line"}
                t.setdefault("inserts", []).insert(0, ins)
                changed.append(f"{tid}: high-pass {args.highpass:g} Hz (12 dB/oct)")
            else:
                changed.append(f"{tid}: high-pass removed")
        for spec in args.send or []:
            bus, _, gain = spec.partition("=")
            b = S.bus_by_id(session, bus) or next((x for x in session.get("buses", []) if S.slugify(x.get("name", ""), "") == S.slugify(bus, "")), None)
            if b is None:
                raise CliError(f"no bus matches '{bus}'", "buses: " + ", ".join(x["id"] for x in session.get("buses", [])))
            t.setdefault("sends", [])
            t["sends"] = [s for s in t["sends"] if s.get("bus") != b["id"]]
            if gain.strip().lower() not in ("", "off", "none", "remove"):
                t["sends"].append({"bus": b["id"], "gain_db": float(gain), "reason": args.reason or "set from the command line"})
                changed.append(f"{tid}: send to {b['id']} {float(gain):+.1f} dB")
            else:
                changed.append(f"{tid}: send to {b['id']} removed")
    for spec in args.bus_gain or []:
        name, _, gain = spec.partition("=")
        b = next((x for x in session.get("buses", []) if x["id"] == name or S.slugify(x.get("name", ""), "") == S.slugify(name, "")), None)
        if b is None:
            raise CliError(f"no bus matches '{name}'", "buses: " + ", ".join(x["id"] for x in session.get("buses", [])))
        b["gain_db"] = float(gain)
        changed.append(f"bus {b['id']}: fader {float(gain):+.1f} dB")
    if args.tempo is not None:
        session["tempo"] = float(args.tempo)
        changed.append(f"tempo {args.tempo:g} bpm")
    if args.genre is not None:
        session["genre"] = str(args.genre).strip() or None
        changed.append(f"genre {session['genre'] or 'cleared'}")
    if args.target_lufs is not None:
        session.setdefault("render", {})["target_lufs"] = None if args.target_lufs == 0 else float(args.target_lufs)
        changed.append(f"target loudness {args.target_lufs:g} LUFS" if args.target_lufs else "loudness normalisation off")
    if args.notes:
        notes = session.setdefault("notes", [])
        for n in args.notes:
            (notes.append(n) if isinstance(notes, list) else None)
        changed.append(f"notes: {len(args.notes)} added")
    if args.master_gain_db is not None:
        session.setdefault("master", {})["gain_db"] = float(args.master_gain_db)
        changed.append(f"master gain {args.master_gain_db:+.2f} dB")
    errors, warnings = S.validate_session(session, base)
    if errors:
        raise CliError("the edit would make the session invalid: " + "; ".join(f"{i.path}: {i.message}" for i in errors))
    if changed:
        S.add_history(session, "set", "; ".join(changed))
        S.save_session(session, session["__path__"])
    return {"ok": True, "session": str(session["__path__"]), "changed": changed,
            "warnings": [f"{i.path}: {i.message}" for i in warnings], "next": "roughmix render %s" % session["__path__"]}


# ---------------------------------------------------------------------------
# Parser
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="roughmix", description="Turn a folder of raw stems into a rough mix and a DAW session. Every command prints JSON.")
    p.add_argument("--version", action="version", version=f"roughmix {__version__}")
    sub = p.add_subparsers(dest="command", required=True)

    def common(sp, *, session=True, out=None):
        sp.add_argument("--compact", action="store_true", help="single-line JSON")
        sp.add_argument("--verbose", "-v", action="store_true", help="progress on stderr")
        if session:
            sp.add_argument("session", help="session.json, or the folder that holds it")
        if out:
            sp.add_argument("--out", help=out)

    d = sub.add_parser("doctor", help="check that everything this machine needs is installed and working")
    d.add_argument("--rules", help="use another rules.yaml")
    common(d, session=False)
    d.set_defaults(func=cmd_doctor)

    i = sub.add_parser("inspect", help="measure stems: levels, clipping, noise, hum, format problems, tempo")
    i.add_argument("target", help="a stems folder or one audio file")
    i.add_argument("--recursive", action="store_true", help="include subfolders")
    i.add_argument("--plots", help="folder for PNG plots (spectrograms, levels)")
    i.add_argument("--out", help="also write the JSON here (default: nothing)")
    i.add_argument("--session", help="the song folder or session.json: use its instrument labels, so the summary agrees after a relabel")
    common(i, session=False)
    i.set_defaults(func=cmd_inspect)

    ph = sub.add_parser("phase", help="check that the kit mics agree in time and polarity")
    ph.add_argument("--group", help="only this group (for example drums)")
    ph.add_argument("--pairs", nargs="*", help="pairs to measure: kick:snare-top ...")
    ph.add_argument("--all-pairs", action="store_true")
    ph.add_argument("--max-lag-ms", type=float, default=25.0)
    ph.add_argument("--apply-polarity", action="store_true", help="flip the polarity of mics that are confidently inverted")
    ph.add_argument("--force", action="store_true", help="with --apply-polarity: also flip low-confidence cases")
    ph.add_argument("--align-to", help="delay every related mic so it lines up with this track")
    ph.add_argument("--out", help="where to write phase.json (default: next to the session)")
    common(ph)
    ph.set_defaults(func=cmd_phase)

    sl = sub.add_parser("slice", help="cut tracks into clips around the hits (kit mics are cut together)")
    sl.add_argument("--tracks", nargs="+", required=True, help="track ids or names")
    sl.add_argument("--mode", choices=("onsets", "silence"), default="onsets")
    sl.add_argument("--instrument", default="auto")
    sl.add_argument("--trigger", help="take the hit times from this track instead of each track's own")
    sl.add_argument("--pre-ms", type=float, default=5.0)
    sl.add_argument("--hold-ms", type=float, help="keep this long after each hit instead of the detected length (gates the track)")
    sl.add_argument("--fade-in-ms", type=float, default=2.0)
    sl.add_argument("--fade-out-ms", type=float, default=15.0)
    sl.add_argument("--fade-shape", choices=tuple(dsp_shapes()), default="linear")
    sl.add_argument("--sensitivity", type=float, default=1.0, help=">1 finds more hits, <1 fewer")
    sl.add_argument("--min-gap-ms", type=float)
    sl.add_argument("--threshold-db", type=float, default=-55.0, help="silence mode: below this is silence")
    sl.add_argument("--min-len-ms", type=float, default=60.0)
    sl.add_argument("--pad-ms", type=float, default=40.0)
    sl.add_argument("--merge-gap-ms", type=float, default=150.0)
    sl.add_argument("--no-group-cut", action="store_true", help="cut each track on its own hits instead of together")
    sl.add_argument("--drop-lead", action="store_true")
    sl.add_argument("--quantize-grid", help="move each hit to this grid (1/4, 1/8, 1/16 ...)")
    sl.add_argument("--quantize-tempo", type=float)
    sl.add_argument("--quantize-strength", type=float, default=1.0)
    sl.add_argument("--quantize-max-shift-ms", type=float, default=40.0)
    sl.add_argument("--dry-run", action="store_true", help="report what would be cut, change nothing")
    sl.add_argument("--plots", help="folder for hit-detection plots")
    common(sl)
    sl.set_defaults(func=cmd_slice)

    r = sub.add_parser("render", help="mix.wav, mix.mp3 and stems_processed/ from the session")
    r.add_argument("--no-mp3", action="store_true")
    r.add_argument("--stems-bit", type=int, choices=(24, 32), default=32)
    common(r, out="output folder (default: next to the session)")
    r.set_defaults(func=cmd_render)

    c = sub.add_parser("check", help="measure the mix and compare it with the previous mix or a reference")
    c.add_argument("--previous", help="an earlier mix.wav to compare with")
    c.add_argument("--previous-session", help="the session that produced it (for stem-level comparisons)")
    c.add_argument("--reference", help="a commercial track to compare the balance with")
    c.add_argument("--no-plots", action="store_true")
    c.add_argument("--plots", help="folder for plots (default: <out>/plots)")
    common(c, out="output folder (default: next to the session)")
    c.set_defaults(func=cmd_check)

    e = sub.add_parser("export", help="AAF, DAWproject and REAPER sessions plus aligned WAVs")
    e.add_argument("--daws", default="aaf,dawproject,reaper")
    e.add_argument("--versions", default="processed,edited")
    e.add_argument("--bit-depth", type=int, choices=(24, 32), default=24)
    common(e, out="output folder (default: <session folder>/daw)")
    e.set_defaults(func=cmd_export)

    ru = sub.add_parser("rules", help="look up mixing rules and starting points (knowledge/rules.yaml)")
    ru.add_argument("text", nargs="*", help="words that must appear in id, applies_to, symptom, measure or action (if no rule has all of them, any is used and `match` says so)")
    ru.add_argument("--applies-to", help="instrument or group as written in the rules: drums, vocals, bass, electric_guitar")
    ru.add_argument("--id", action="append", help="rule id (repeatable)")
    ru.add_argument("--confidence", choices=("high", "medium", "low"))
    ru.add_argument("--limit", type=int, default=40)
    ru.add_argument("--starting-points", help="engine starting points for these instruments: kick,bass,lead_vocals")
    ru.add_argument("--rules", help="use another rules.yaml")
    common(ru, session=False)
    ru.set_defaults(func=cmd_rules)

    rp = sub.add_parser("report", help="report.md: what was done, why, and what still needs a human")
    rp.add_argument("--out", help="where to write it (default: report.md next to the session)")
    common(rp)
    rp.set_defaults(func=cmd_report)

    s = sub.add_parser("session", help="create, validate and edit session.json")
    ss = s.add_subparsers(dest="session_command", required=True)
    si = ss.add_parser("init", help="identify the stems and write a first session.json")
    si.add_argument("stems", help="the folder of raw stems (never modified)")
    si.add_argument("--out", help="folder for the session (default: ./<song name>)")
    si.add_argument("--name")
    si.add_argument("--tempo", type=float)
    si.add_argument("--genre")
    si.add_argument("--notes", action="append")
    si.add_argument("--target-daw", choices=S.TARGET_DAWS)
    si.add_argument("--reference", help="a reference track for the balance")
    si.add_argument("--recursive", action="store_true")
    si.add_argument("--no-crude-balance", action="store_true", help="leave every fader at 0 dB")
    si.add_argument("--force", action="store_true", help="overwrite an existing session.json")
    common(si, session=False)
    si.set_defaults(func=cmd_session_init)

    sv = ss.add_parser("validate", help="list errors and warnings")
    common(sv)
    sv.set_defaults(func=cmd_session_validate)

    st = ss.add_parser("set", help="change faders, pan, mute, polarity, inserts and sends")
    st.add_argument("--track", action="append", default=[], help="track id or name (repeatable)")
    st.add_argument("--instrument", help="what the track really is: kick, snare_top, bass, lead_vocals, electric_guitar, keys, ...")
    st.add_argument("--starting-point", action="store_true", help="measure the stem and apply its instrument's fader, high-pass, pan and send")
    st.add_argument("--reason", help="why: written next to every change this command makes, for the report")
    st.add_argument("--gain-db", type=float, help="fader in dB (relative with --relative)")
    st.add_argument("--relative", action="store_true", help="--gain-db is a change, not a value")
    st.add_argument("--pan", type=float, help="-1 hard left .. 0 centre .. 1 hard right")
    st.add_argument("--mute", action="store_true")
    st.add_argument("--unmute", action="store_true")
    st.add_argument("--solo", type=_on_off, help="on|off")
    st.add_argument("--polarity", type=_on_off, help="on = inverted")
    st.add_argument("--delay-ms", type=float, help="delay the track by this much (alignment)")
    st.add_argument("--advance-ms", type=float,
                    help="play the track this much earlier: uses up its delay first, then skips the start of its clips "
                         "(a triggered sub or sample layer that arrives late)")
    st.add_argument("--shift-ms", type=float,
                    help="move the track this many ms later on the timeline (earlier with a negative number): for a file that does not start where the other stems do")
    st.add_argument("--highpass", type=float, help="high-pass at this Hz (0 removes it)")
    st.add_argument("--insert", action="append", help='add an insert as JSON: \'{"type": "compressor", "threshold_db": -20, "ratio": 3, "reason": "..."}\'')
    st.add_argument("--remove-insert", action="append", help="remove inserts of this type")
    st.add_argument("--send", action="append", help="bus=gain_db (for example reverb=-12); bus=off removes it")
    st.add_argument("--bus-gain", action="append", help="bus fader in dB: reverb=-10")
    st.add_argument("--tempo", type=float)
    st.add_argument("--genre", help="genre for the report; changes no starting point")
    st.add_argument("--target-lufs", type=float, help="loudness target; 0 turns normalisation off")
    st.add_argument("--master-gain-db", type=float)
    st.add_argument("--notes", action="append")
    common(st)
    st.set_defaults(func=cmd_session_set)
    return p


def dsp_shapes():
    from . import dsp

    return dsp.FADE_SHAPES


def _on_off(text: str) -> bool:
    t = text.strip().lower()
    if t in ("on", "true", "1", "yes"):
        return True
    if t in ("off", "false", "0", "no"):
        return False
    raise argparse.ArgumentTypeError("use on or off")


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        result = args.func(args)
    except CliError as e:
        emit({"ok": False, "error": {"type": "usage", "message": e.message, "hint": e.hint}})
        return FAILED
    except S.SessionError as e:
        emit({"ok": False, "error": {"type": "session", "message": str(e), "errors": list(e.errors), "warnings": list(e.warnings)}})
        return FAILED
    except KeyboardInterrupt:
        emit({"ok": False, "error": {"type": "interrupted", "message": "interrupted"}})
        return FAILED
    except Exception as e:  # noqa: BLE001 - one place, one shape
        emit({"ok": False, "error": {"type": type(e).__name__, "message": str(e)}})
        if _verbose(args):
            import traceback

            traceback.print_exc()
        return FAILED
    result.setdefault("ok", True)
    emit(result, compact=args.compact)
    return OK
