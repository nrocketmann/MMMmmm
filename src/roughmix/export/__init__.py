"""DAW session export: ``export_session`` turns a session.json into DAW files.

Output layout under the output folder::

    daw/
      processed/            effects rendered in, fades and sends baked, fader/pan/automation live
        <song>.aaf          Logic Pro, Pro Tools, Media Composer
        <song>.dawproject   Bitwig Studio, Studio One, Cubase
        <song>.RPP          REAPER
        audio/*.wav         one aligned 24-bit WAV per track (all start at 0:00), plus one per FX return
        README.txt          what is and is not in the session
      edited/               the cut, no effects, no sends; fades are live DAW fades
        ...
    export.json

The WAVs are the fallback that must always work: if no session file opens,
importing every file in ``audio/`` at 0:00 gives the same tracks.
"""

from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path

from .. import __version__, session as S
from .aaf import write_aaf
from .dawproject import write_dawproject
from .model import VERSIONS, XModel, build_models
from .reaper import write_rpp

DAWS = ("aaf", "dawproject", "reaper")
_DAW_FILE = {"aaf": ".aaf", "dawproject": ".dawproject", "reaper": ".RPP"}
_DAW_OPEN_WITH = {
    "aaf": "Logic Pro, Pro Tools, Media Composer",
    "dawproject": "Bitwig Studio, Studio One, Cubase",
    "reaper": "REAPER",
}


class ExportError(Exception):
    pass


def _readme(model: XModel, path: Path, slug: str, daws: list[str]) -> None:
    L = [f"roughmix {__version__} - {model.name} - {model.version} session", ""]
    L.append("Open one of: " + ", ".join(f"{slug}{_DAW_FILE[d]} ({_DAW_OPEN_WITH[d]})" for d in daws))
    L.append("")
    L.append("If none of them opens, import every file in audio/ at 0:00. They all start at the same point.")
    L.append("")
    L.append(f"Sample rate {model.sample_rate} Hz. Master fader {model.master_gain_db:+.2f} dB.")
    if model.limiter:
        L.append(f"mix.wav went through a master limiter. The session has none, so its master peaks at about "
                 f"{model.peak_dbtp_in_daw:+.2f} dBTP: add a limiter or pull the fader down before bouncing.")
    L.append("")
    L.append("Tracks:")
    for t in model.tracks:
        bits = [f"{len(t.clips)} clip" if len(t.clips) == 1 else f"{len(t.clips)} clips"]
        if t.group:
            bits.append(f"group {t.group}")
        if t.mute:
            bits.append("muted")
        if t.kind == "fx":
            bits.append("FX return")
        for s in t.baked_sends:
            bits.append(f"send to {s.target} {s.gain_db:+.1f} dB, rendered into the return's audio" + (" (pre-fader)" if s.pre else ""))
        rendered = model.inserts_rendered.get(t.id)
        if rendered:
            bits.append("in the audio: " + "; ".join(rendered))
        L.append(f"  {t.name:<28} {t.gain_db:+6.2f} dB  pan {t.pan:+.2f}  ({', '.join(bits)})")
    L.append("")
    if model.notes:
        L.append("Not in the session (only in mix.wav):")
        for n in model.notes:
            L.append(f"  - {n}")
    path.write_text("\n".join(L) + "\n", encoding="utf-8")


def export_session(session_path, out_dir=None, *, daws=DAWS, versions=VERSIONS, bit_depth: int = 24, progress=None) -> dict:
    """Export a session to DAW files. Returns a JSON-serialisable summary."""
    session_path = Path(session_path)
    session, base_dir = S.load_session(session_path)
    daws = [d for d in (daws or DAWS) if d in DAWS]
    if not daws:
        raise ExportError("no supported DAW format requested; choose from aaf, dawproject, reaper")
    versions = [v for v in (versions or VERSIONS) if v in VERSIONS]
    if not versions:
        raise ExportError("no export version requested; choose processed, edited or both")
    if bit_depth not in (24, 32):
        raise ExportError("bit_depth must be 24 (PCM, safest for every DAW) or 32 (float)")
    out_dir = Path(out_dir) if out_dir else session_path.parent / "daw"
    out_dir.mkdir(parents=True, exist_ok=True)
    slug = S.slugify(session.get("name") or session_path.stem, "mix")
    models, render = build_models(session, base_dir, out_dir, bit_depth=bit_depth, progress=progress)

    summary: dict = {
        "session": str(session_path),
        "out_dir": str(out_dir),
        "sample_rate": int(session["sample_rate"]),
        "bit_depth": bit_depth,
        "daws": daws,
        "versions": {},
        "files": [],
    }
    for version in versions:
        m = models[version]
        vdir = out_dir / version
        files = {}
        notes: list[str] = []
        for d in daws:
            if progress:
                progress(f"export {version} {d}", 0, 1)
            p = vdir / f"{slug}{_DAW_FILE[d]}"
            if d == "aaf":
                notes += write_aaf(m, p, vdir, bits=bit_depth)
            elif d == "dawproject":
                notes += write_dawproject(m, p, vdir)
            else:
                notes += write_rpp(m, p)
            files[d] = str(p)
            summary["files"].append({"path": str(p), "bytes": p.stat().st_size})
        readme = vdir / "README.txt"
        _readme(m, readme, slug, daws)
        summary["files"].append({"path": str(readme), "bytes": readme.stat().st_size})
        for t in m.tracks:
            fp = vdir / t.file
            summary["files"].append({"path": str(fp), "bytes": fp.stat().st_size})
        summary["versions"][version] = {
            "files": files,
            "tracks": [
                {"id": t.id, "name": t.name, "kind": t.kind, "file": t.file, "channels": t.channels, "frames": t.frames,
                 "clips": len(t.clips), "clips_detail": [{"start": round(c.start, 6), "length": round(c.length, 6), "source_start": round(c.source_start, 6),
                                                          "fade_in": round(c.fade_in, 6), "fade_out": round(c.fade_out, 6), "name": c.name} for c in t.clips],
                 "gain_db": t.gain_db, "pan": t.pan, "mute": t.mute, "group": t.group,
                 "gain_automation": [list(p) for p in t.gain_automation], "pan_automation": [list(p) for p in t.pan_automation],
                 "sends_baked": [asdict(s) for s in t.baked_sends],
                 "automation_points": len(t.gain_automation),
                 "inserts_rendered": m.inserts_rendered.get(t.id, [])}
                for t in m.tracks
            ],
            "groups": [{"name": g.name, "tracks": g.track_ids, "gain_db": g.gain_db, "pan": g.pan} for g in m.groups],
            "master_gain_db": m.master_gain_db,
            "peak_dbtp_in_daw": m.peak_dbtp_in_daw,
            "notes": list(m.notes) + notes,
        }
    summary["render"] = {"duration_s": render.duration_s, "lufs": render.master.lufs, "true_peak_dbtp": render.master.true_peak_dbtp}
    (out_dir / "export.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary
