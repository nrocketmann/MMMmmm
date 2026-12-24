"""AAF files via pyaaf2, the format Logic Pro and Pro Tools open.

Structure follows what Avid itself writes and what the OpenTimelineIO AAF
adapter (the best-tested open-source reader/writer) expects::

    CompositionMob slot -> OperationGroup "Audio Gain"  (Level, linear ratio, track fader)
                        -> OperationGroup "Audio Pan"   (Pan, 0..1 normalised)
                        -> Sequence [Filler | SourceClip | Transition]

A clip's fade is a Transition with the ``Audio Dissolve`` operation: a ``Level``
value ramping 0 -> 1 that belongs to the *incoming* side, so the other side
fades by 1 - Level. The transition borrows its time from its neighbours:
``CutPoint`` frames from the end of the component before it and the rest from
the start of the one after. A fade-out is ``CutPoint = length`` placed *after*
the clip; a fade-in is ``CutPoint = 0`` placed *before* it.

Media stays external: one 24-bit WAV per track in ``audio/`` next to the AAF,
referenced by an absolute ``file://`` URL.

Every definition is registered with the AUIDs from the AAF SDK's
``AAFMetaDictionary.h`` (Supplement), not pyaaf2's placeholders, because
importers look definitions up by AUID.
"""

from __future__ import annotations

import datetime
import uuid
from pathlib import Path

import aaf2
from aaf2 import components
from aaf2.misc import LinearInterp
from aaf2.rational import AAFRational

from .. import __version__
from .model import XModel, XTrack

# --- AAF SDK meta dictionary (Supplement) -----------------------------------
OP_AUDIO_DISSOLVE = "0c3bea41-fc05-11d2-8a29-0050040ef7d2"
OP_MONO_AUDIO_PAN = "9d2ea893-0968-11d3-8a38-0050040ef7d2"
OP_MONO_AUDIO_GAIN = "9d2ea894-0968-11d3-8a38-0050040ef7d2"
PARAM_LEVEL = "e4962320-2267-11d3-8a4c-0050040ef7d2"
PARAM_PAN = "e4962322-2267-11d3-8a4c-0050040ef7d2"
LINEAR_INTERP = "5b6c85a4-0ede-11d3-80a9-006008143e6f"
DATADEF_SOUND = "01030202-0200-0000-060e-2b3404010101"


def _lin(db: float) -> float:
    return round(10.0 ** (db / 20.0), 6)


def _mob_id(name: str) -> aaf2.mobid.MobID:
    # Deterministic: the same session exports byte-identically.
    m = aaf2.mobid.MobID.new()
    m.material = uuid.uuid5(uuid.NAMESPACE_URL, "roughmix/mob/" + name)
    return m


def _definitions(f) -> dict:
    """Register the operation, parameter and interpolation definitions with their official AUIDs."""
    d = f.dictionary
    sound = d.lookup_datadef("sound")
    rational = d.lookup_typedef("Rational")
    out = {}

    def param(auid: str, name: str):
        p = f.create.ParameterDef(aaf2.auid.AUID(auid), name, name, rational)
        d.register_def(p)
        return p

    def interp(auid: str, name: str):
        i = f.create.InterpolationDef(aaf2.auid.AUID(auid), name, name)
        d.register_def(i)
        return i

    def op(auid: str, name: str, inputs: int, params: list, category: str = "OperationCategory_Effect"):
        o = f.create.OperationDef(aaf2.auid.AUID(auid), name)
        d.register_def(o)
        o.media_kind = "sound"
        o["DataDefinition"].value = sound
        o["NumberInputs"].value = inputs
        o["IsTimeWarp"].value = False
        o["Bypass"].value = 1
        o["OperationCategory"].value = category
        o["ParametersDefined"].extend(params)
        o["Description"].value = name
        return o

    out["level"] = param(PARAM_LEVEL, "Level")
    out["pan"] = param(PARAM_PAN, "Pan")
    out["linear"] = interp(LINEAR_INTERP, "LinearInterp")
    out["dissolve"] = op(OP_AUDIO_DISSOLVE, "Audio Dissolve", 2, [out["level"]])
    out["gain"] = op(OP_MONO_AUDIO_GAIN, "Audio Gain", 1, [out["level"]])
    out["pan_op"] = op(OP_MONO_AUDIO_PAN, "Audio Pan", 1, [out["pan"]])
    out["sound"] = sound
    return out


_FIXED_TIME = datetime.datetime(2026, 1, 1, 0, 0, 0)  # so the same session exports byte-identically


def _identify(f) -> None:
    """Name the writer in the file's identification block instead of pyaaf2's placeholders."""
    ident = f.header["IdentificationList"].value[0]
    ident["ProductName"].value = "roughmix"
    ident["CompanyName"].value = "roughmix"
    ident["ProductVersionString"].value = __version__
    ident["Date"].value = _FIXED_TIME
    ident["GenerationAUID"].value = aaf2.auid.AUID(uuid.uuid5(uuid.NAMESPACE_URL, "roughmix/aaf-generation"))
    f.header["LastModified"].value = _FIXED_TIME


def _stamp(mob) -> None:
    """pyaaf2 stamps every mob with the current time; fixed instead."""
    mob["CreationTime"].value = _FIXED_TIME
    mob["LastModified"].value = _FIXED_TIME


def _varying(f, defs, kind: str, points: list[tuple[AAFRational, AAFRational]], edit_hint: str | None = None):
    vv = f.create.VaryingValue()
    vv.parameterdef = defs[kind]
    vv.interpolationdef = defs["linear"]
    for time, value in points:
        cp = f.create.ControlPoint()
        cp.time = time
        cp.value = value
        cp["ControlPointSource"].value = 2
        if edit_hint:
            cp["EditHint"].value = edit_hint
        vv.pointlist.append(cp)
    return vv


def _fade(f, defs, length: int, cut_point: int):
    """An Audio Dissolve transition of ``length`` samples; Level ramps 0 -> 1 for the incoming side."""
    og = f.create.OperationGroup(defs["dissolve"], length)
    og["DataDefinition"].value = defs["sound"]
    og.parameters.append(_varying(f, defs, "level", [(AAFRational(0, 1), AAFRational(0, 1)), (AAFRational(1, 1), AAFRational(1, 1))], "Proportional"))
    tr = f.create.Transition("sound", length)
    tr["OperationGroup"].value = og
    tr["CutPoint"].value = cut_point
    tr["DataDefinition"].value = defs["sound"]
    return tr


def _media(f, defs, model: XModel, track: XTrack, wav: Path, bits: int) -> tuple:
    """tape mob -> file mob (PCM descriptor, locators) -> master mob. Returns (master mob, slot id)."""
    sr, frames, ch = model.sample_rate, track.frames, max(1, track.channels)
    rate = AAFRational(sr, 1)
    bytes_per_sample = bits // 8

    tape = f.create.SourceMob()
    tape.name = f"{track.name}.Tape"
    tape.mob_id = _mob_id(f"{model.version}/{track.id}/tape")
    _stamp(tape)
    tape.descriptor = f.create.ImportDescriptor()
    tape_slot = tape.create_empty_slot(sr, media_kind="sound")
    tape_slot.segment.length = frames
    f.content.mobs.append(tape)

    filemob = f.create.SourceMob()
    filemob.name = track.name
    filemob.mob_id = _mob_id(f"{model.version}/{track.id}/file")
    _stamp(filemob)
    desc = f.create.PCMDescriptor()
    desc["SampleRate"].value = rate
    desc["AudioSamplingRate"].value = rate
    desc["Length"].value = frames
    desc["Channels"].value = ch
    desc["QuantizationBits"].value = bits
    desc["BlockAlign"].value = ch * bytes_per_sample
    desc["AverageBPS"].value = sr * ch * bytes_per_sample
    desc["ContainerFormat"].value = f.dictionary.lookup_containerdef("AAF")
    url = f.create.NetworkLocator()
    url["URLString"].value = wav.resolve().as_uri()
    desc["Locator"].append(url)
    filemob.descriptor = desc
    file_slot = filemob.create_timeline_slot(sr)
    link = filemob.create_source_clip(slot_id=file_slot.slot_id, length=frames, media_kind="sound")
    link.mob = tape
    link.slot = tape_slot
    link.slot_id = tape_slot.slot_id
    file_slot.segment = link
    f.content.mobs.append(filemob)

    master = f.create.MasterMob()
    master.name = track.name
    master.mob_id = _mob_id(f"{model.version}/{track.id}/master")
    _stamp(master)
    mslot = master.create_timeline_slot(sr)
    mclip = master.create_source_clip(slot_id=mslot.slot_id, length=frames, media_kind="sound")
    mclip.mob = filemob
    mclip.slot = file_slot
    mclip.slot_id = file_slot.slot_id
    mslot.segment = mclip
    f.content.mobs.append(master)
    return master, mslot


def _sequence(f, defs, track: XTrack, master, mslot, sr: int):
    """The [Filler | Transition | SourceClip] list for one track and its length in frames.

    Transition rule (what the Avid sample and the OpenTimelineIO reader agree
    on): a transition of ``L`` frames with ``CutPoint`` ``c`` takes ``c`` frames
    from the start of the component after it and ``L - c`` from the end of the
    one before. So a fade-in of ``F`` is a Filler that is ``F`` frames longer
    than the real gap followed by ``Transition(F, 0)``; a fade-out of ``F`` is
    ``Transition(F, F)`` followed by a component carrying ``F`` extra frames at
    its head (a Filler when the next thing is another clip).
    """
    fr = lambda seconds: int(round(seconds * sr))  # noqa: E731
    seq = f.create.Sequence("sound")
    seq.components.value = []
    comps = []
    pos = 0    # timeline frame where this clip starts
    owed = 0   # frames the next component must offer to the fade-out before it
    trimmed = 0

    def filler(n: int):
        g = f.create.Filler("sound")
        g.length = n
        return g

    for c in sorted(track.clips, key=lambda c: c.start):
        if c.length <= 0:
            continue
        s, e = fr(c.start), fr(c.start + c.length)
        src = s
        if s < pos:  # AAF slots cannot overlap; the later clip wins where they meet
            src += pos - s
            trimmed += pos - s
            s = pos
        if e <= s:
            continue
        n = e - s
        fi = min(fr(c.fade_in), n)
        fo = min(fr(c.fade_out), n - fi)
        lead = (s - pos) + owed + fi
        if lead > 0:
            comps.append(filler(lead))
        if fi:
            comps.append(_fade(f, defs, fi, 0))
        clip = f.create.SourceClip()
        clip.media_kind = "sound"
        clip.start = src
        clip.length = n
        clip.mob = master
        clip.slot = mslot
        clip.slot_id = mslot.slot_id
        comps.append(clip)
        if fo:
            comps.append(_fade(f, defs, fo, fo))
        pos = e
        owed = fo
    if owed:  # the trailing Filler the last fade-out consumes, as Avid writes it
        comps.append(filler(owed))
    for c in comps:
        seq.components.append(c)
    total = max(pos, 1)
    seq.length = total
    return seq, total, trimmed


def write_aaf(model: XModel, path: Path, version_dir: Path, *, bits: int = 24) -> list[str]:
    """Write ``model`` as an AAF whose media are the WAVs under ``version_dir``."""
    path = Path(path)
    notes: list[str] = []
    sr = model.sample_rate
    group_named = {g.name: g for g in model.groups}
    folded = [f"{g.name} ({g.gain_db:+.2f} dB)" for g in model.groups if g.gain_db or g.pan]
    if folded:
        notes.append(f"AAF has no group buses: the bus faders of {', '.join(folded)} are folded into their tracks' faders.")
    with aaf2.open(str(path), "w") as f:
        _identify(f)
        defs = _definitions(f)
        comp = f.create.CompositionMob()
        comp.name = model.name
        comp.mob_id = _mob_id(f"{model.version}/composition")
        _stamp(comp)
        comp.usage = "Usage_TopLevel"
        f.content.mobs.append(comp)
        slot_number = 0
        for t in model.tracks:
            slot_number += 1
            wav = Path(version_dir) / t.file
            master, mslot = _media(f, defs, model, t, wav, bits)
            # Group buses do not exist in AAF: the gain and pan of every enclosing one are folded into the members.
            group_db, pan = 0.0, t.pan
            g = group_named.get(t.group)
            while g:
                group_db, pan = group_db + g.gain_db, pan + g.pan
                g = group_named.get(g.parent)
            pan = max(-1.0, min(1.0, pan))
            seq, total, trimmed = _sequence(f, defs, t, master, mslot, sr)
            if trimmed:
                notes.append(f"'{t.name}': overlapping clips were trimmed by {trimmed / sr * 1000:.0f} ms in the AAF (an AAF track cannot hold overlapping regions).")

            # Track-level pan, then gain, each wrapping the sequence.
            def constant(kind: str, value: float):
                return [(AAFRational(0, total), AAFRational(value)), (AAFRational(total - 1, total), AAFRational(value))]

            pan_og = f.create.OperationGroup(defs["pan_op"], total)
            pan_og["DataDefinition"].value = defs["sound"]
            pan_og.parameters.append(_varying(f, defs, "pan", constant("pan", (pan + 1.0) / 2.0)))
            pan_og.segments.append(seq)

            gain_og = f.create.OperationGroup(defs["gain"], total)
            gain_og["DataDefinition"].value = defs["sound"]
            if t.gain_automation:
                pts = [(AAFRational(min(fr_t, total - 1), total), AAFRational(_lin(db + group_db))) for fr_t, db in
                       ((int(round(tt * sr)), db) for tt, db in t.gain_automation)]
                if pts[0][0] > 0:
                    pts.insert(0, (AAFRational(0, total), pts[0][1]))
                if pts[-1][0] < AAFRational(total - 1, total):
                    pts.append((AAFRational(total - 1, total), pts[-1][1]))
            else:
                pts = constant("level", _lin(t.gain_db + group_db))
            gain_og.parameters.append(_varying(f, defs, "level", pts))
            gain_og.segments.append(pan_og)

            slot = comp.create_timeline_slot(sr, slot_id=slot_number)
            slot.name = t.name
            slot.segment = gain_og
            if t.mute:
                # Mute has no slot-level flag in AAF: a muted track is a silent slot.
                slot.segment = f.create.Filler("sound")
                slot.segment.length = total
                slot.name = f"{t.name} (muted)"
    return notes


def read_back(path: Path) -> list[dict]:
    """What an AAF reader sees: one entry per sound slot, clips on the timeline in frames.

    Applies the transition rule from ``_sequence``: a transition of ``L`` frames
    with ``CutPoint`` ``c`` fades the clip before it out over ``c`` frames and
    the clip after it in over ``L - c`` frames, taking those frames from the
    neighbours. Used by the tests to prove the export says what was meant.
    """
    out = []
    with aaf2.open(str(path), "r") as f:
        for comp in f.content.toplevel():
            for slot in comp.slots:
                if (slot.media_kind or "").lower() != "sound":
                    continue
                node = slot.segment
                gain = pan = None
                while isinstance(node, components.OperationGroup):
                    op = node.operation.name if node.operation else ""
                    for p in list(node.parameters):
                        if not hasattr(p, "pointlist") or not len(p.pointlist):
                            continue
                        vals = [float(cp.value) for cp in list(p.pointlist)]
                        if op == "Audio Gain":
                            gain = vals
                        elif op == "Audio Pan":
                            pan = vals
                    if not len(node.segments):
                        break
                    node = node.segments[0]
                items: list[dict] = []
                if isinstance(node, components.Sequence):
                    for c in list(node.components):
                        if isinstance(c, components.Filler):
                            items.append({"kind": "gap", "length": int(c.length), "source_start": 0})
                        elif isinstance(c, components.SourceClip):
                            items.append({"kind": "clip", "length": int(c.length), "source_start": int(c.start), "name": slot.name,
                                          "fade_in": 0, "fade_out": 0})
                        elif isinstance(c, components.Transition):
                            items.append({"kind": "transition", "length": int(c.length), "cut": int(c.cutpoint)})
                for i, it in enumerate(items):
                    if it["kind"] != "transition":
                        continue
                    n, c = it["length"], it["cut"]
                    before, after = (items[i - 1] if i > 0 else None), (items[i + 1] if i + 1 < len(items) else None)
                    if before is not None and before["kind"] != "transition":
                        before["length"] -= n - c
                        before["fade_out"] = before.get("fade_out", 0) + c
                    if after is not None and after["kind"] != "transition":
                        after["length"] -= c
                        after["source_start"] += c
                        after["fade_in"] = after.get("fade_in", 0) + (n - c)
                clips = []
                pos = 0
                for it in items:
                    if it["kind"] == "transition":
                        continue
                    if it["kind"] == "clip":
                        clips.append({"start": pos, "length": max(it["length"], 0), "source_start": it["source_start"], "name": it["name"],
                                      "fade_in": it["fade_in"], "fade_out": it["fade_out"]})
                    pos += max(it["length"], 0)
                out.append({"name": slot.name, "gain": gain, "pan": pan, "clips": clips, "length": pos})
    return out
