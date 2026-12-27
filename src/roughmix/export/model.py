"""The export model: one DAW-neutral description built from a session.

Two versions of every session exist:

* ``processed``: effects are rendered into the audio; clip fades are baked in
  (they happened before the effects, so a DAW could not reproduce them); the
  fader, pan and automation stay live. A send is rendered into its return
  track's audio and is never live: a live send to a return that already plays
  the rendered wet signal would add the dry signal on top of it.
* ``edited``: cleaned and sliced clips with no effects. The audio has no fades;
  the fades are written as DAW fades so an engineer can adjust them.

Both point every clip of a track at one full-length audio file that starts at
zero, so a sliced drum track is one track holding many clips, never one file or
track per hit.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from .. import audio, dsp, effects, session as S
from ..render.engine import RenderResult, _ancestors, _panned, audibility, fader_curve, fader_points, render_session

VERSIONS = ("processed", "edited")


@dataclass
class XClip:
    start: float          # timeline position, seconds
    length: float
    source_start: float   # offset into the track's audio file, seconds
    fade_in: float
    fade_out: float
    name: str


@dataclass
class XSend:
    """A send, rendered into its return track's audio and listed so that an engineer can rebuild it."""
    target: str           # FX track name
    gain_db: float
    pre: bool


@dataclass
class XTrack:
    id: str
    name: str
    kind: str             # "audio" or "fx"
    channels: int
    file: str             # relative path of the audio file, POSIX separators
    frames: int
    clips: list[XClip]
    gain_db: float
    pan: float            # -1 .. 1
    mute: bool
    group: str | None     # parent group name (folder / submix), or None
    gain_automation: list[tuple[float, float]] = field(default_factory=list)  # (time_s, dB), gain_db included: it replaces the fader
    pan_automation: list[tuple[float, float]] = field(default_factory=list)   # (time_s, -1..1)
    baked_sends: list[XSend] = field(default_factory=list)


@dataclass
class XGroup:
    id: str
    name: str
    track_ids: list[str]
    gain_db: float = 0.0
    pan: float = 0.0
    parent: str | None = None   # name of the enclosing group, when group buses are nested


@dataclass
class XModel:
    version: str
    name: str
    sample_rate: int
    tempo: float | None
    time_signature: tuple[int, int]
    duration_s: float
    tracks: list[XTrack]
    groups: list[XGroup]
    master_gain_db: float
    peak_dbtp_in_daw: float
    notes: list[str]
    limiter: dict | None
    inserts_rendered: dict[str, list[str]] = field(default_factory=dict)  # track id -> effect descriptions in the audio

    def track(self, track_id: str) -> XTrack | None:
        return next((t for t in self.tracks if t.id == track_id), None)


def _clips(track: dict, *, with_fades: bool) -> list[XClip]:
    out = []
    for c in sorted(track.get("clips", []), key=lambda c: float(c.get("position", 0.0))):
        pos = float(c.get("position", 0.0))
        length = float(c.get("length", 0.0))
        # Fades never add up to more than the clip: the fade-out gets what the fade-in leaves.
        fi = min(float(c.get("fade_in", 0.0) or 0.0), length) if with_fades else 0.0
        fo = min(float(c.get("fade_out", 0.0) or 0.0), max(length - fi, 0.0)) if with_fades else 0.0
        out.append(XClip(start=pos, length=length, source_start=pos, fade_in=fi, fade_out=fo,
                         name=str(c.get("name") or track.get("name") or track["id"])))
    return out


def build_models(session: dict, base_dir: Path, out_root: Path, *, bit_depth: int = 24, progress=None) -> tuple[dict[str, XModel], RenderResult]:
    """Render once, write the audio for both versions under out_root/<version>/audio, and build the models."""
    out_root = Path(out_root)
    sr = int(session["sample_rate"])
    subtype = "PCM_24" if bit_depth == 24 else "FLOAT"
    dirs = {v: out_root / v / "audio" for v in VERSIONS}
    for d in dirs.values():
        d.mkdir(parents=True, exist_ok=True)
    track_audio: dict[str, dict] = {}
    fx_audio: dict[str, dict] = {}
    edited_sum = np.zeros((2, 1), dtype=np.float32)
    law = session.get("pan_law", "0db")
    audible, _ = audibility(session)

    def fit(x: np.ndarray) -> tuple[np.ndarray, float]:
        """(audio scaled to fit integer PCM if needed, the dB its fader has to give back)"""
        scaled, gain_db = audio.wav_compatible(x, bit_depth)
        return scaled, round(-float(gain_db), 3)

    def on_track(track: dict, edited: np.ndarray, processed: np.ndarray, nofade: np.ndarray | None) -> None:
        nonlocal edited_sum
        tid = track["id"]
        if nofade is None:
            raise RuntimeError("export needs the no-fade render")
        g = fader_curve(track, nofade.shape[1], sr)
        if audible.get(tid, True):
            post = nofade * g
            contrib = _panned(post, track, nofade.shape[1], sr, law)
            n = max(contrib.shape[1], edited_sum.shape[1])
            if n > edited_sum.shape[1]:
                grown = np.zeros((2, n), dtype=np.float32)
                grown[:, : edited_sum.shape[1]] = edited_sum
                edited_sum = grown
            edited_sum[:, : contrib.shape[1]] += contrib
        fname = S.slugify(tid, "track") + ".wav"
        xp, gp = fit(processed)
        xe, ge = fit(nofade)
        audio.write_wav(dirs["processed"] / fname, xp, sr, subtype)
        audio.write_wav(dirs["edited"] / fname, xe, sr, subtype)
        track_audio[tid] = {"file": f"audio/{fname}", "frames": int(processed.shape[1]), "channels": int(processed.shape[0]),
                            "processed_gain_db": gp, "edited_gain_db": ge}

    def on_bus(bus: dict, processed: np.ndarray) -> None:
        if bus.get("kind") != "fx":
            return
        fname = "fx-" + S.slugify(bus["id"], "fx") + ".wav"
        x, gain_db = fit(processed)     # the return's fader stays live, like a track's
        audio.write_wav(dirs["processed"] / fname, x, sr, subtype)
        fx_audio[bus["id"]] = {"file": f"audio/{fname}", "frames": int(processed.shape[1]), "channels": int(processed.shape[0]), "gain_comp_db": gain_db}

    res = render_session(session, base_dir, out_root, write_mix=False, write_stems=False, write_mp3=False,
                         on_track=on_track, on_bus=on_bus, progress=progress)

    tempo = session.get("tempo")
    group_buses = [b for b in session.get("buses", []) if b.get("kind") == "group"]
    bus_effects = [(b.get("name", b["id"]), [effects.describe_insert(i, tempo) for i in b.get("inserts", []) if i.get("enabled", True)])
                   for b in group_buses if any(i.get("enabled", True) for i in b.get("inserts", []))]
    master_effects = [i.get("type") for i in session.get("master", {}).get("inserts", []) if i.get("enabled", True)]
    ts = session.get("time_signature") or [4, 4]

    # The writers find tracks and groups by name, so names are made unique here: a "Bass" track keeps its
    # name and the group bus around it becomes "Bass Bus".
    names: set[str] = set()

    def unique(entity: dict, suffix: str) -> str:
        base = entity.get("name") or entity["id"]
        name, n = base, 2
        while name in names:
            name, n = (f"{base} {suffix}" if n == 2 and suffix else f"{base} {n}"), n + 1
        names.add(name)
        return name

    track_name = {t["id"]: unique(t, "") for t in session["tracks"]}
    bus_name = {b["id"]: unique(b, "Bus") for b in session.get("buses", [])}

    def group_of(entity: dict) -> str | None:
        """The name of the group bus a track or bus feeds."""
        b = S.bus_by_id(session, S.track_bus(entity))
        return bus_name[b["id"]] if b and b.get("kind", "group") == "group" else None

    def muted(track: dict) -> bool:
        b = S.bus_by_id(session, S.track_bus(track))
        return not audible.get(track["id"], True) or any(x.get("mute") for x in ([b, *_ancestors(b, session)] if b else []))

    def tracks(processed_version: bool) -> list[XTrack]:
        out = []
        for t in session["tracks"]:
            info = track_audio[t["id"]]
            comp = info["processed_gain_db"] if processed_version else info["edited_gain_db"]
            auto = [(time_s, round(db + comp, 6)) for time_s, db in fader_points(t)]
            pauto = [(float(p[0]), float(p[1])) for p in ((t.get("automation") or {}).get("pan") or [])]
            # A send feeds a return that plays its rendered wet signal, so it is baked and listed, never live.
            sends = [XSend(target=bus_name[s["bus"]], gain_db=float(s.get("gain_db", 0.0) or 0.0), pre=s.get("tap", "post") == "pre")
                     for s in t.get("sends", []) if processed_version and s.get("bus") in fx_audio]
            out.append(XTrack(
                id=t["id"], name=track_name[t["id"]], kind="audio", channels=info["channels"], file=info["file"], frames=info["frames"],
                clips=_clips(t, with_fades=not processed_version), gain_db=round(float(t.get("gain_db", 0.0) or 0.0) + comp, 3),
                pan=float(t.get("pan", 0.0) or 0.0), mute=muted(t),
                group=group_of(t), gain_automation=auto, pan_automation=pauto, baked_sends=sends,
            ))
        if processed_version:
            for b in session.get("buses", []):
                if b.get("kind") == "fx" and b["id"] in fx_audio:
                    info = fx_audio[b["id"]]
                    out.append(XTrack(id="fx-" + b["id"], name=bus_name[b["id"]], kind="fx", channels=info["channels"], file=info["file"],
                                      frames=info["frames"], clips=[XClip(0.0, info["frames"] / sr, 0.0, 0.0, 0.0, "return")],
                                      gain_db=round(float(b.get("gain_db", 0.0) or 0.0) + info["gain_comp_db"], 3), pan=float(b.get("pan", 0.0) or 0.0),
                                      mute=False, group=group_of(b)))
        return out

    def groups(ts: list[XTrack]) -> list[XGroup]:
        out = []
        for b in group_buses:
            name = bus_name[b["id"]]
            ids = [t.id for t in ts if t.group == name]
            has_kids = any(group_of(k) == name for k in group_buses)
            if ids or has_kids:
                out.append(XGroup(id=b["id"], name=name, track_ids=ids, gain_db=float(b.get("gain_db", 0.0) or 0.0),
                                  pan=float(b.get("pan", 0.0) or 0.0), parent=group_of(b)))
        return out

    master_db = res.master.normalize_gain_db + float(session.get("master", {}).get("gain_db", 0.0) or 0.0) + (res.master.final_trim_db or 0.0)
    notes: list[str] = []
    if bus_effects:
        notes.append("Group-bus effects are in mix.wav but not in the session: " + "; ".join(f"{n} ({', '.join(types)})" for n, types in bus_effects) + ".")
    if master_effects:
        notes.append("Master-bus effects are in mix.wav but not in the session: " + ", ".join(master_effects) + ".")
    tp_before = res.master.true_peak_before_limiter_dbtp
    if res.master.limiter and tp_before is not None:
        notes.append(f"The master limiter is not in the session. The master fader carries the loudness gain ({master_db:+.2f} dB); "
                     f"without a limiter the mix peaks at about {tp_before:+.2f} dBTP. "
                     + ("Add a limiter on the master or pull the fader down before you bounce." if tp_before > -1.0 else "That is below the ceiling, so nothing clips."))
    pan_moves = [track_name[t["id"]] for t in session["tracks"] if (t.get("automation") or {}).get("pan")]
    if pan_moves:
        notes.append(f"Pan automation is in mix.wav but not in the session: {', '.join(pan_moves)}.")
    p_tracks = tracks(True)
    if any(t.baked_sends for t in p_tracks):
        notes.append("Sends are not live: each send is rendered into its return track's audio. To make them live, clear the "
                     "return track's audio, insert the effect listed on the return, and recreate the sends listed per track.")
    processed = XModel(
        version="processed", name=session.get("name") or "mix", sample_rate=sr, tempo=tempo, time_signature=(int(ts[0]), int(ts[1])),
        duration_s=res.duration_s, tracks=p_tracks, groups=groups(p_tracks), master_gain_db=round(master_db, 3),
        peak_dbtp_in_daw=tp_before if tp_before is not None else round(master_db, 2),
        notes=notes, limiter=res.master.limiter,
        inserts_rendered={**{t["id"]: [effects.describe_insert(i, tempo) for i in t.get("inserts", []) if i.get("enabled", True)]
                             for t in session["tracks"] if t.get("inserts")},
                          **{"fx-" + b["id"]: [effects.describe_insert(i, tempo) for i in b.get("inserts", []) if i.get("enabled", True)]
                             for b in session["buses"] if b.get("kind") == "fx" and b["id"] in fx_audio}},
    )
    # Edited version: no effects, no sends, no returns. The master fader keeps the raw sum under -1 dBTP.
    tp_edited = float(dsp.true_peak(edited_sum, sr)[0]) if edited_sum.any() else -99.0
    edited_master = min(0.0, -1.0 - tp_edited)
    e_tracks = tracks(False)
    edited = XModel(
        version="edited", name=session.get("name") or "mix", sample_rate=sr, tempo=tempo, time_signature=(int(ts[0]), int(ts[1])),
        duration_s=res.duration_s, tracks=e_tracks, groups=groups(e_tracks), master_gain_db=round(edited_master, 3),
        peak_dbtp_in_daw=round(tp_edited + edited_master, 2),
        notes=["Edited only: no effects, no sends. Clip fades are live DAW fades. Polarity and alignment delays are applied.",
               f"The master fader is at {edited_master:+.2f} dB so the raw sum peaks at -1 dBTP; it is not the loudness of mix.wav."],
        limiter=None,
    )
    return {"processed": processed, "edited": edited}, res
