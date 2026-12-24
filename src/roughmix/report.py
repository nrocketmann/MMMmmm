"""report.md: what was done to the stems, why, and what still needs a human.

The report is assembled from whatever exists next to session.json:

    session.json      tracks, effects with their reasons, the edit history
    inspect.json      recording problems (``roughmix inspect ... --out``)
    phase.json        polarity and timing between the mics (``roughmix phase``)
    render.json       the mix's loudness and peaks (``roughmix render``)
    check.json        what ``check`` found, and any comparison (``roughmix check``)
    daw/export.json   what the DAW sessions do and do not carry (``roughmix export``)

Nothing here judges by ear: every line is a measurement or a decision the
session records, so the reader can tell which is which.
"""

from __future__ import annotations

import datetime as _dt
import json
from pathlib import Path

from . import __version__, effects, knowledge, session as S

SIDE_FILES = ("inspect.json", "phase.json", "render.json", "check.json", "daw/export.json")


def _read(path: Path) -> dict | None:
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
    return None


def _db(v, digits: int = 1, signed: bool = True) -> str:
    if v is None:
        return "-"
    return f"{v:+.{digits}f} dB" if signed else f"{v:.{digits}f} dB"


def _pan(v) -> str:
    v = float(v or 0.0)
    if abs(v) < 0.01:
        return "centre"
    side = "right" if v > 0 else "left"
    return f"{side} {abs(v) * 100:.0f}%"


def _fmt_time(seconds: float) -> str:
    m, s = divmod(float(seconds), 60)
    return f"{int(m)}:{s:05.2f}"


def build_report(session_path, out_dir: Path | None = None) -> tuple[str, list[str]]:
    """Return (markdown, list of the side files that were read)."""
    sp = Path(session_path)
    session, base = S.load_session(sp)
    folder = out_dir or sp.parent
    data = {name: _read(folder / name) for name in SIDE_FILES}
    read = [name for name, d in data.items() if d is not None]
    inspect, phase, render, check, export = (data[n] for n in SIDE_FILES)
    tracks = session.get("tracks", [])
    buses = session.get("buses", [])
    master = session.get("master", {})
    L: list[str] = []
    sr = int(session.get("sample_rate", 48000))
    duration = S.project_length_s(session)

    L.append(f"# Rough mix report: {session.get('name', sp.stem)}")
    L.append("")
    L.append(f"_Generated {_dt.datetime.now().strftime('%Y-%m-%d %H:%M')} by roughmix {__version__}. "
             "A rough mix is a diagnostic, not a delivery: it exists so a songwriter can hear the "
             "arrangement and the problems before paying an engineer for the real mix._")
    L.append("")
    meta = [f"{duration:.1f} s long", f"{sr} Hz"]
    if session.get("tempo"):
        meta.append(f"{float(session['tempo']):g} bpm")
    if session.get("genre"):
        meta.append(str(session["genre"]))
    if session.get("target_daw"):
        meta.append(f"target DAW: {session['target_daw']}")
    L.append(", ".join(meta) + "." + (f" {len(tracks)} tracks." if tracks else ""))
    for n in session.get("notes") or []:
        L.append(f"- note: {n}")
    L.append("")

    # --- the mix -----------------------------------------------------------
    L.append("## The mix")
    L.append("")
    mr = (render or {}).get("master") if render else None
    if mr:
        lim = mr.get("limiter") or {}
        L.append(f"- **mix.wav**: {mr.get('lufs')} LUFS integrated, {_db(mr.get('true_peak_dbtp'), 1, False).replace(' dB', '')} dBTP true peak, "
                 f"loudness range {mr.get('loudness_range_lu')} LU.")
        target = (session.get("render") or {}).get("target_lufs")
        L.append(f"- Normalised by {_db(mr.get('normalize_gain_db'), 1)} to reach the {target} LUFS target"
                 + (" (loudness matching is only for comparing versions; it is not a mastering level)." if target is not None else "."))
        if lim:
            gr = lim.get("gain_reduction_max_db") or 0.0
            L.append(f"- Master limiter (ceiling {float((master.get('limiter') or {}).get('ceiling_dbtp', -1.0)):g} dBTP): "
                     + ("did not have to work." if gr < 0.05 else f"worked, up to {gr:.1f} dB of gain reduction. That much limiting is a sign the mix is hot; "
                                                                 "an engineer would rather have headroom."))
        if (mr.get("true_peak_before_limiter_dbtp") or -99) > 0:
            L.append(f"- Without the limiter the mix would peak at {mr['true_peak_before_limiter_dbtp']:+.1f} dBTP. The DAW session has no limiter: "
                     "add one on the master, or pull the master fader down, before bouncing from the DAW.")
    else:
        L.append("- Not rendered yet: run `roughmix render`.")
    L.append("")

    # --- tracks ------------------------------------------------------------
    L.append("## Tracks")
    L.append("")
    L.append("| Track | Instrument | Fader | Pan | Processing and why | Sends |")
    L.append("|---|---|---|---|---|---|")
    for t in tracks:
        bits = []
        if t.get("polarity"):
            bits.append("polarity inverted (phase check)")
        if t.get("delay_ms"):
            bits.append(f"delayed {float(t['delay_ms']):+.2f} ms (alignment)")
        if t.get("advance_ms"):
            bits.append(f"advanced {float(t['advance_ms']):.2f} ms (its clips start that far into the source; alignment)")
        for ins in t.get("inserts", []):
            if ins.get("enabled", True):
                bits.append(f"{effects.describe_insert(ins, session.get('tempo'))}" + (f": {ins['reason']}" if ins.get("reason") else ""))
        if not bits:
            bits.append("nothing")
        sends = ", ".join(f"{(S.bus_by_id(session, s['bus']) or {}).get('name', s['bus'])} {_db(s.get('gain_db'))}" for s in t.get("sends", [])) or "-"
        if len(t.get("clips", [])) > 1:
            bits.append(f"cut into {len(t['clips'])} clips")
        name = t.get("name", t["id"]) + (" (muted)" if t.get("mute") else "") + (" (soloed)" if t.get("solo") else "")
        L.append(f"| {name} | {str(t.get('instrument', '')).replace('_', ' ')} | {_db(t.get('gain_db'))} | {_pan(t.get('pan'))} | {'; '.join(bits)} | {sends} |")
    for b in buses:
        bits = [f"{effects.describe_insert(i, session.get('tempo'))}" + (f": {i['reason']}" if i.get("reason") else "") for i in b.get("inserts", []) if i.get("enabled", True)]
        kind = "FX bus (return)" if b.get("kind") == "fx" else "Group bus"
        L.append(f"| _{b.get('name', b['id'])}_ | {kind} | {_db(b.get('gain_db'))} | {_pan(b.get('pan'))} | {'; '.join(bits) or 'nothing'} | - |")
    mbits = [effects.describe_insert(i, session.get("tempo")) for i in master.get("inserts", []) if i.get("enabled", True)]
    L.append(f"| _Master_ | master | {_db(master.get('gain_db'))} | centre | {'; '.join(mbits) or 'nothing'} | - |")
    L.append("")
    if any(t.get("gain_reason") or t.get("pan_reason") for t in tracks):
        L.append("<details><summary>Fader and pan reasons</summary>")
        L.append("")
        for t in tracks:
            why = "; ".join(x for x in (t.get("gain_reason"), t.get("pan_reason")) if x)
            if why:
                L.append(f"- **{t.get('name', t['id'])}**: {why}")
        L.append("")
        L.append("</details>")
        L.append("")

    # --- history -----------------------------------------------------------
    L.append("## What was done, in order")
    L.append("")
    history = session.get("history") or []
    if history:
        for i, h in enumerate(history, 1):
            L.append(f"{i}. **{h.get('command', 'edit')}** ({str(h.get('at', ''))[:16].replace('T', ' ')} UTC): {h.get('summary', '')}")
    else:
        L.append("Nothing has been recorded yet.")
    L.append("")
    L.append("Original stems were never modified; every edit lives in session.json and can be undone there.")
    L.append("")

    # --- recording problems ------------------------------------------------
    L.append("## Recording problems found in the stems")
    L.append("")
    if inspect:
        problems = (inspect.get("summary") or {}).get("problems") or []
        per_file = {f.get("file"): f for f in inspect.get("files", [])}
        if problems:
            for p in sorted(problems, key=lambda p: {"error": 0, "warn": 1}.get(p.get("level"), 2)):
                f = per_file.get(p.get("file"), {})
                where = _where(p, f, sr)
                L.append(f"- **{p.get('file')}** ({p.get('level')}): {p.get('message')}" + (f" Where: {where}." if where else ""))
        else:
            L.append("None found by measurement.")
        questions = (inspect.get("summary") or {}).get("questions") or []
        # A question about a file whose track has since been identified (by name or by the agent) is answered.
        answered = {Path(p).name for t in tracks if t.get("instrument") not in (None, "", "unknown")
                    for src in [session.get("sources", {}).get(c.get("source")) for c in t.get("clips") or []] if src
                    for p in (src.get("paths") or [src.get("path", "")])}
        for q in questions:
            if isinstance(q, dict) and q.get("file") in answered:
                continue
            L.append(f"- question for the owner: {q.get('ask') if isinstance(q, dict) else q}")
    else:
        L.append("Not inspected, or the result was not saved: run `roughmix inspect <stems> --out <session folder>/inspect.json`.")
    L.append("")

    # --- phase -------------------------------------------------------------
    L.append("## Phase and timing between the microphones")
    L.append("")
    if phase:
        pairs = phase.get("pairs") or []
        if pairs:
            L.append("| Pair | Before | Now | Delay | Confidence |")
            L.append("|---|---|---|---|---|")
            for p in pairs:
                before = (p.get("raw") or {}).get("verdict", p.get("verdict")).replace("_", " ")
                L.append(f"| {p.get('a_name')} / {p.get('b_name')} | {before} | {str(p.get('verdict')).replace('_', ' ')} | "
                         f"{float(p.get('delay_ms') or 0):+.2f} ms | {p.get('confidence')} |")
            L.append("")
        else:
            L.append("No related pairs of microphones to compare.")
        for p in phase.get("overhead_positions") or []:
            L.append(f"- {p.get('track')}: sits {p.get('pan_hint')} in the overheads (transfer gain L {p.get('gain_left'):.2f}, R {p.get('gain_right'):.2f}).")
        applied = phase.get("applied") or {}
        if applied.get("polarity_flipped"):
            L.append(f"- Polarity inverted on: {', '.join(applied['polarity_flipped'])}.")
        if applied.get("aligned"):
            L.append(f"- Aligned to {applied.get('align_reference')}: {', '.join(str(a) for a in applied['aligned'])}.")
        if phase.get("summary"):
            for s_ in phase["summary"]:
                L.append(f"- {s_}")
    else:
        L.append("Not measured, or the result was not saved: run `roughmix phase <session>`.")
    L.append("")

    # --- check -------------------------------------------------------------
    L.append("## What `check` says about this mix")
    L.append("")
    if check:
        flags = check.get("flags") or []
        if flags:
            for fl in flags:
                if fl.get("level") == "info":
                    L.append(f"- _{fl.get('message')}_")
                else:
                    L.append(f"- **{str(fl.get('level')).upper()}**: {fl.get('message')}" + (f" ({fl.get('where')})" if fl.get("where") else ""))
            L.append("")
            L.append("_Measured on the mix, not judged by ear: every item above is something to listen for, not a verdict._")
        else:
            L.append("No flags: nothing in the measurements stands out.")
        comp = check.get("comparison") or {}
        for key, label in (("previous", "the previous mix"), ("reference", "the reference")):
            c = comp.get(key)
            if not c:
                continue
            L.append(f"Compared with **{label}**, both loudness-matched:")
            for d in (c.get("largest_differences") or [])[:6]:
                L.append(f"- {d.get('band_hz'):g} Hz: {d.get('delta_db'):+.1f} dB ({d.get('meaning', '')})")
            w = c.get("stereo_width_db") or {}
            if w:
                L.append(f"- Stereo width: this mix {w.get(c.get('a'), 0):+.1f} dB, {label} {w.get(c.get('b'), 0):+.1f} dB.")
            L.append("")
    else:
        L.append("Not checked, or the result was not saved: run `roughmix check <session>`.")
    L.append("")

    # --- uncertainty -------------------------------------------------------
    L.append("## What is uncertain")
    L.append("")
    unsure = []
    for t in tracks:
        ev = t.get("evidence") or []
        by_name = any(str(e).startswith("name") for e in ev)
        if any(str(e).startswith("labelled") for e in ev):
            unsure.append(f"**{t.get('name', t['id'])}** was labelled as {str(t.get('instrument')).replace('_', ' ')} by the agent, not from its file name or "
                          f"its sound ({'; '.join(map(str, ev))}). Confirm it; the fader and high-pass starting points depend on it.")
        elif t.get("instrument") in (None, "", "unknown"):
            unsure.append(f"**{t.get('name', t['id'])}** could not be identified: treated as `{t.get('instrument')}`. Evidence: {'; '.join(map(str, ev)) or 'none'}.")
        elif not by_name:
            unsure.append(f"**{t.get('name', t['id'])}** was identified as {str(t.get('instrument')).replace('_', ' ')} from its sound, not its name "
                          f"({'; '.join(map(str, ev))}). Fader, high-pass and pan starting points depend on this.")
    if unsure:
        L += [f"- {u}" for u in unsure]
    try:
        rules = knowledge.load_rules()
        sp_ = rules.get("starting_points") or {}
        items: list[dict] = []
        for v in sp_.values():
            items += [x for x in v if isinstance(x, dict)] if isinstance(v, list) else ([v] if isinstance(v, dict) else [])
        derived = [x for x in items if x.get("derived")]
        n = len(rules.get("rules") or [])
        L.append(f"- {n} mixing rules from knowledge/rules.yaml were available to the agent; {len(derived)} of {len(items)} starting points "
                 f"are roughmix's own (marked derived in the file), not published advice.")
    except Exception:  # noqa: BLE001
        L.append("- knowledge/rules.yaml could not be read, so the agent worked without the rule book.")
    L.append("- Balance starting points are where a mix *starts*. Whether the vocal is loud enough, the kick too big or the guitars too wide is a decision made by listening.")
    if not any(h.get("command") in ("set", "slice", "phase") for h in history):
        L.append("- No follow-up edits were recorded after the first pass, so this is the automatic balance.")
    L.append("")

    # --- DAW session -------------------------------------------------------
    L.append("## The DAW session")
    L.append("")
    if export:
        for version, d in (export.get("versions") or {}).items():
            files = d.get("files") or {}
            xt = d.get("tracks") or []
            returns = sum(1 for x in xt if x.get("kind") == "fx")
            what = f"{len(xt)} aligned WAVs ({len(xt) - returns} tracks" + (f" and {returns} effect return{'s' if returns != 1 else ''}, its wet signal rendered in)" if returns else ")")
            L.append(f"- **{version}**: " + ", ".join(Path(p).name for p in files.values()) + f" plus {what}; master fader {_db(d.get('master_gain_db'), 2)}.")
        notes = []
        for d in (export.get("versions") or {}).values():
            notes += [n for n in d.get("notes") or [] if n not in notes]
        if notes:
            L.append("")
            L.append("Not in the DAW session (only in mix.wav):")
            L += [f"- {n}" for n in notes]
        L.append("")
        L.append("- Fades, pan and volume in AAF files follow the Avid/OTIO conventions but have not yet been confirmed in Logic Pro on this machine; "
                 "if regions look shifted, use the DAWproject or REAPER file, or import the WAVs.")
    else:
        L.append("Not exported yet: run `roughmix export <session>` for AAF, DAWproject and REAPER sessions.")
    L.append("")

    # --- next steps --------------------------------------------------------
    L.append("## What needs a human")
    L.append("")
    L.append("1. **Listen** to mix.wav where you know the song best: the start of the vocal, the loudest chorus, the ending.")
    L.append("2. Decide what is wrong in plain words (\"snare too loud\", \"vocals buried in the chorus\", \"guitars too wide\"). Each one is one line:")
    L.append("   `roughmix session set <session> --track snare --gain-db -2 --relative` then `roughmix render <session>`.")
    L.append("3. Send the engineer the `daw/processed` folder, `report.md` and your notes. The `edited` version has no effects, for an engineer who wants to start from the cut.")
    L.append("")
    L.append("## Source files read for this report")
    L.append("")
    L.append(", ".join(["session.json"] + read) if read else "session.json only")
    L.append("")
    return "\n".join(L), read


def _where(problem: dict, file_entry: dict, sr: int) -> str:
    """A timestamp for a problem, when the measurements hold one."""
    code = problem.get("code")
    if code == "clipped" and file_entry.get("clipping", {}).get("runs_s"):
        runs = file_entry["clipping"]["runs_s"]
        times = ", ".join(_fmt_time(r["at_s"]) for r in runs[:5])
        return f"{times}" + (f" and {len(runs) - 5} more" if len(runs) > 5 else "")
    if code in ("noisy", "bleed") and file_entry.get("silence"):
        return f"between notes and in the lead-in; first sound at {_fmt_time(file_entry['silence'].get('leading_silence_s', 0) or 0)}"
    if code == "recorded_low":
        return f"peak {_db(file_entry.get('level', {}).get('peak_dbfs'))} throughout"
    if code == "hum":
        hz = file_entry.get("hum", {}).get("hum_hz")
        return f"{hz:g} Hz and its harmonics, throughout" if hz else "throughout"
    if code == "dc_offset":
        return "throughout"
    if code == "mostly_silent" and file_entry.get("silence"):
        return f"{file_entry['silence'].get('silent_fraction', 0) * 100:.0f}% of the file is silent"
    return ""
