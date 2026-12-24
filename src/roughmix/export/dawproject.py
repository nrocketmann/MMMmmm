"""DAWproject files (.dawproject): a zip of project.xml, metadata.xml and the audio.

DAWproject (bitwig/dawproject, Apache-2.0) is an open exchange format read by
Bitwig Studio, Studio One, Cubase and others (not Logic Pro). The XML is
written by hand against the published ``Project.xsd``; the tests validate every
file this module writes against that schema.
"""

from __future__ import annotations

import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

from .. import __version__
from .model import XGroup, XModel, XTrack

_ZIP_TIME = (2026, 1, 1, 0, 0, 0)  # fixed, so the same session exports byte-identically


def _lin(db: float) -> float:
    return round(10.0 ** (db / 20.0), 6)


def _f(v: float) -> str:
    return f"{v:.6f}"


def build_xml(model: XModel) -> bytes:
    ids = iter(range(1, 1_000_000))

    def nid() -> str:
        return f"id{next(ids)}"

    def real(parent: ET.Element, tag: str, *, unit: str, value: float, lo: float, hi: float, **attrs) -> str:
        pid = nid()
        ET.SubElement(parent, tag, {"max": _f(hi), "min": _f(lo), "unit": unit, "value": _f(value), "id": pid, "name": tag, **attrs})
        return pid

    def boolean(parent: ET.Element, tag: str, value: bool) -> None:
        ET.SubElement(parent, tag, {"value": "true" if value else "false", "id": nid(), "name": tag})

    root = ET.Element("Project", version="1.0")
    ET.SubElement(root, "Application", name="roughmix", version=__version__)
    if model.tempo:
        transport = ET.SubElement(root, "Transport")
        real(transport, "Tempo", unit="bpm", value=model.tempo, lo=20, hi=666)
        ET.SubElement(transport, "TimeSignature", {"denominator": str(model.time_signature[1]), "numerator": str(model.time_signature[0]), "id": nid()})
    structure = ET.SubElement(root, "Structure")
    master_id = nid()
    channel_id = {obj.name: nid() for obj in model.tracks + model.groups}
    track_id: dict[str, str] = {}
    volume_id: dict[str, str] = {}

    def make_channel(parent: ET.Element, name: str, *, role: str, destination: str, gain_db: float, pan: float, mute: bool,
                     first_point_db: float | None = None) -> None:
        ch = ET.SubElement(parent, "Channel", {"audioChannels": "2", "destination": destination, "role": role, "solo": "false", "id": channel_id[name]})
        boolean(ch, "Mute", mute)
        real(ch, "Pan", unit="normalized", value=(pan + 1.0) / 2.0, lo=0, hi=1)
        # With automation the envelope holds the absolute gain; the static value is the first point.
        lin = _lin(first_point_db if first_point_db is not None else gain_db)
        volume_id[name] = real(ch, "Volume", unit="linear", value=lin, lo=0, hi=max(2.0, lin))

    def make_track(t: XTrack, parent: ET.Element, destination: str) -> None:
        track_id[t.name] = nid()
        el = ET.SubElement(parent, "Track", {"contentType": "audio", "loaded": "true", "id": track_id[t.name], "name": t.name})
        make_channel(el, t.name, role="effect" if t.kind == "fx" else "regular", destination=destination, gain_db=t.gain_db, pan=t.pan, mute=t.mute,
                     first_point_db=t.gain_automation[0][1] if t.gain_automation else None)

    def make_group(g: XGroup, parent: ET.Element, destination: str) -> None:
        el = ET.SubElement(parent, "Track", {"contentType": "audio tracks", "loaded": "true", "id": nid(), "name": g.name})
        make_channel(el, g.name, role="submix", destination=destination, gain_db=g.gain_db, pan=g.pan, mute=False)
        members = [t for t in model.tracks if t.group == g.name] + [k for k in model.groups if k.parent == g.name]
        for m in members:
            if isinstance(m, XTrack):
                make_track(m, el, channel_id[g.name])
            else:
                make_group(m, el, channel_id[g.name])

    # Session order, with a group's tree emitted at its first member. The master track closes the structure.
    emitted: set[str] = set()
    parent_of = {g.name: g.parent for g in model.groups}
    for t in model.tracks:
        top = t.group
        while parent_of.get(top):
            top = parent_of[top]
        if top and top not in emitted:
            emitted.add(top)
            make_group(next(g for g in model.groups if g.name == top), structure, master_id)
        elif not top:
            make_track(t, structure, master_id)
    master = ET.SubElement(structure, "Track", {"contentType": "audio notes", "loaded": "true", "id": nid(), "name": "Master"})
    mch = ET.SubElement(master, "Channel", {"audioChannels": "2", "role": "master", "solo": "false", "id": master_id})
    boolean(mch, "Mute", False)
    real(mch, "Pan", unit="normalized", value=0.5, lo=0, hi=1)
    mlin = _lin(model.master_gain_db)
    real(mch, "Volume", unit="linear", value=mlin, lo=0, hi=max(2.0, mlin))

    # Arrangement: one lane per track (groups have none), everything in seconds.
    arrangement = ET.SubElement(root, "Arrangement", {"id": nid()})
    lanes = ET.SubElement(arrangement, "Lanes", {"timeUnit": "seconds", "id": nid()})
    for t in model.tracks:
        tl = ET.SubElement(lanes, "Lanes", {"track": track_id[t.name], "id": nid()})  # the lane's track is the Track, not its Channel
        clips = ET.SubElement(tl, "Clips", {"id": nid()})
        for c in t.clips:
            if c.length <= 0:
                continue
            clip = ET.SubElement(clips, "Clip", {
                "time": _f(c.start), "duration": _f(c.length), "contentTimeUnit": "seconds",
                "playStart": _f(c.source_start), "playStop": _f(c.source_start + c.length),
                "fadeTimeUnit": "seconds", "fadeInTime": _f(c.fade_in), "fadeOutTime": _f(c.fade_out),
                "name": c.name,
            })
            audio_el = ET.SubElement(clip, "Audio", {"channels": str(max(1, t.channels)), "sampleRate": str(model.sample_rate),
                                                     "duration": _f(t.frames / model.sample_rate), "id": nid()})
            ET.SubElement(audio_el, "File", {"path": t.file})
        if t.gain_automation:
            pts = ET.SubElement(tl, "Points", {"timeUnit": "seconds", "unit": "linear", "id": nid()})
            ET.SubElement(pts, "Target", {"parameter": volume_id[t.name]})
            for time_s, db in t.gain_automation:
                ET.SubElement(pts, "RealPoint", {"time": _f(time_s), "value": _f(_lin(db)), "interpolation": "linear"})
    ET.SubElement(root, "Scenes")
    return ET.tostring(root, encoding="UTF-8", xml_declaration=True)


def build_metadata(model: XModel) -> bytes:
    root = ET.Element("MetaData")
    ET.SubElement(root, "Title").text = model.name
    ET.SubElement(root, "Comment").text = f"roughmix {__version__} {model.version} export"
    return ET.tostring(root, encoding="UTF-8", xml_declaration=True)


def write_dawproject(model: XModel, path: Path, version_dir: Path) -> list[str]:
    """Write ``model`` and its audio folder (under ``version_dir``) into one .dawproject file."""
    path = Path(path)
    with zipfile.ZipFile(path, "w") as z:
        for name, data in (("project.xml", build_xml(model)), ("metadata.xml", build_metadata(model))):
            info = zipfile.ZipInfo(name, date_time=_ZIP_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(info, data)
        for t in model.tracks:
            info = zipfile.ZipInfo(t.file, date_time=_ZIP_TIME)
            info.compress_type = zipfile.ZIP_STORED  # WAVs barely compress; storing them keeps the export fast
            z.writestr(info, (Path(version_dir) / t.file).read_bytes())
    return []
