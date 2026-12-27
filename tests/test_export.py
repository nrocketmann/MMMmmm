"""The DAW export: what every session file must say, and whether playing the exported
audio the way the session files describe it reproduces mix.wav.

Independent readers do the checking: the official DAWproject XSD, REAPER's own
parser (through rppxml), and pyaaf2 for the AAF.
"""

from __future__ import annotations

import hashlib
import io
import json
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

import numpy as np
import pytest
import xmlschema
from roughmix import audio, dsp, session as S
from roughmix.export import DAWS, export_session
from roughmix.export.aaf import read_back
from roughmix.render import render_session

import synth
from rpp_reader import read as read_rpp

HERE = Path(__file__).parent
FIX = HERE / "fixtures" / "dawproject"


def _sha(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


@pytest.fixture(scope="module")
def tones(tmp_path_factory):
    """The plan's three-tone test: two clips with fades, hard left, hard right."""
    root = tmp_path_factory.mktemp("tones")
    session = synth.export_test_builder().build_session(root / "stems")
    path = root / "session.json"
    S.save_session(session, path)
    return path


@pytest.fixture(scope="module")
def tones_export(tones):
    out = tones.parent / "daw"
    summary = export_session(tones, out)
    return summary


def test_layout_both_versions_and_aligned_wavs(tones_export):
    s = tones_export
    assert s["daws"] == list(DAWS)
    assert set(s["versions"]) == {"processed", "edited"}
    for version in ("processed", "edited"):
        d = s["versions"][version]
        assert set(d["files"]) == set(DAWS)
        for name in ("Kick", "Snare", "Hat"):
            t = next(t for t in d["tracks"] if t["name"] == name)
            info = audio.probe(Path(s["out_dir"]) / version / t["file"])
            assert info["subtype"] == "PCM_24"
            assert info["sample_rate"] == 48000
            assert info["channels"] == 1
            assert info["frames"] == t["frames"]
        assert (Path(s["out_dir"]) / version / "README.txt").exists()


def test_dawproject_validates_against_the_official_schema(tones_export):
    schema = xmlschema.XMLSchema(str(FIX / "Project.xsd"))
    meta = xmlschema.XMLSchema(str(FIX / "MetaData.xsd"))
    for version in ("processed", "edited"):
        p = Path(tones_export["versions"][version]["files"]["dawproject"])
        with zipfile.ZipFile(p) as z:
            names = z.namelist()
            assert {"project.xml", "metadata.xml"} <= set(names)
            assert sum(n.startswith("audio/") for n in names) == 3
            assert not list(schema.iter_errors(io.BytesIO(z.read("project.xml")))), "project.xml must satisfy Project.xsd"
            assert not list(meta.iter_errors(io.BytesIO(z.read("metadata.xml")))), "metadata.xml must satisfy MetaData.xsd"
            root = ET.fromstring(z.read("project.xml"))
        tracks = [t for t in root.iter("Track") if t.get("contentType") == "audio"]
        assert [t.get("name") for t in tracks] == ["Kick", "Snare", "Hat"]
        by_name = {t.get("name"): t for t in tracks}
        vol = lambda name: float(by_name[name].find("Channel/Volume").get("value"))  # noqa: E731
        pan = lambda name: float(by_name[name].find("Channel/Pan").get("value"))  # noqa: E731
        assert vol("Kick") == pytest.approx(1.0, abs=1e-5)
        assert vol("Snare") == pytest.approx(10 ** (-12 / 20), abs=1e-5)
        assert vol("Hat") == pytest.approx(10 ** (-6 / 20), abs=1e-5)
        assert pan("Snare") == pytest.approx(0.0, abs=1e-6)      # hard left, normalised 0..1
        assert pan("Hat") == pytest.approx(1.0, abs=1e-6)        # hard right
        assert float(root.find("Structure/Track[@name='Master']/Channel/Volume").get("value")) == pytest.approx(
            10 ** (tones_export["versions"][version]["master_gain_db"] / 20), abs=1e-5)
        master = root.find("Structure/Track[@name='Master']/Channel")
        assert master.get("role") == "master"
        # Clips, in seconds, on the lane that points at the Kick channel.
        lane = root.find(f"Arrangement/Lanes/Lanes[@track='{by_name['Kick'].get('id')}']")  # lanes point at tracks
        assert lane is not None
        clips = lane.findall("Clips/Clip")
        assert [(float(c.get("time")), float(c.get("duration")), float(c.get("playStart"))) for c in clips] == [(0.5, 1.5, 0.5), (3.0, 1.5, 3.0)]
        fades = [(float(c.get("fadeInTime")), float(c.get("fadeOutTime"))) for c in clips]
        if version == "edited":
            assert fades == [(0.5, 1.0), (0.5, 1.0)]           # live DAW fades
        else:
            assert fades == [(0.0, 0.0)] * 2                   # baked into the audio
        assert clips[0].find("Audio/File").get("path") == tones_export["versions"][version]["tracks"][0]["file"]
        assert root.find("Transport/Tempo").get("value") == "120.000000"
        assert not root.findall(".//Send"), "the test session has no sends"


def test_aaf_says_what_was_meant(tones_export):
    for version in ("processed", "edited"):
        p = Path(tones_export["versions"][version]["files"]["aaf"])
        assert p.stat().st_size > 1000
        slots = {e["name"]: e for e in read_back(p)}
        assert set(slots) == {"Kick", "Snare", "Hat"}
        assert slots["Kick"]["gain"] == [1.0, 1.0]                  # linear ratio, constant
        assert slots["Snare"]["gain"] == pytest.approx([0.251189, 0.251189], abs=1e-5)   # -12 dB
        assert slots["Hat"]["pan"] == pytest.approx([1.0, 1.0], abs=1e-6)               # hard right, normalised
        assert slots["Snare"]["pan"] == pytest.approx([0.0, 0.0], abs=1e-6)             # hard left
        kick = slots["Kick"]["clips"]
        assert [(c["start"], c["length"], c["source_start"]) for c in kick] == [(24000, 72000, 24000), (144000, 72000, 144000)]
        hat = slots["Hat"]["clips"][0]
        assert (hat["start"], hat["length"]) == (48000, 144000)
        if version == "edited":
            assert [(c["fade_in"], c["fade_out"]) for c in kick] == [(24000, 48000), (24000, 48000)]
            assert hat["fade_in"] == 2400                                # 50 ms
        else:
            assert all(c["fade_in"] == 0 and c["fade_out"] == 0 for c in kick + [hat])
        assert slots["Snare"]["length"] == 240000
        assert slots["Kick"]["length"] == 216000                          # the track ends with its last clip


def test_aaf_uses_official_definitions_and_links_its_media(tones_export):
    import aaf2

    p = Path(tones_export["versions"]["processed"]["files"]["aaf"])
    with aaf2.open(str(p), "r") as f:
        d = f.dictionary
        expected = {
            "9d2ea894-0968-11d3-8a38-0050040ef7d2": ("Audio Gain", 1),
            "9d2ea893-0968-11d3-8a38-0050040ef7d2": ("Audio Pan", 1),
            "0c3bea41-fc05-11d2-8a29-0050040ef7d2": ("Audio Dissolve", 2),
        }
        AUID = aaf2.auid.AUID
        for auid, (name, inputs) in expected.items():
            op = d.lookup_operationdef(AUID(auid))
            assert op["Name"].value == name
            assert op["NumberInputs"].value == inputs
            assert str(op["DataDefinition"].value["Identification"].value) == "01030202-0200-0000-060e-2b3404010101"  # Sound
        assert d.lookup_parameterdef(AUID("e4962320-2267-11d3-8a4c-0050040ef7d2"))["Name"].value == "Level"
        assert d.lookup_parameterdef(AUID("e4962322-2267-11d3-8a4c-0050040ef7d2"))["Name"].value == "Pan"
        assert d.lookup_interperlationdef(AUID("5b6c85a4-0ede-11d3-80a9-006008143e6f"))["Name"].value == "LinearInterp"
        urls = []
        for mob in f.content.mobs:
            desc = getattr(mob, "descriptor", None)
            if desc is not None and type(desc).__name__ == "PCMDescriptor":
                assert desc["Channels"].value == 1 and desc["QuantizationBits"].value == 24
                assert int(desc["Length"].value) == 240000 or int(desc["Length"].value) in (216000, 192000)
                for loc in desc["Locator"].value:
                    urls.append(loc["URLString"].value)
        assert len(urls) == 3
        for u in urls:
            assert Path(u.replace("file://", "")).exists(), "the AAF must link media that exists"
        comp = list(f.content.toplevel())[0]
        assert comp.usage == "Usage_TopLevel"
        assert [s.name for s in comp.slots if (s.media_kind or "").lower() == "sound"] == ["Kick", "Snare", "Hat"]
        assert all(s.edit_rate == 48000 for s in comp.slots), "sample-accurate edit rate"


def test_reaper_file_reads_back_with_reapers_own_parser(tones_export):
    for version in ("processed", "edited"):
        p = Path(tones_export["versions"][version]["files"]["reaper"])
        r = read_rpp(p)
        assert [t["name"] for t in r["tracks"]] == ["Kick", "Snare", "Hat"]
        kick, snare, hat = r["tracks"]
        assert kick["volume"] == pytest.approx(1.0, abs=1e-5)
        assert snare["volume"] == pytest.approx(10 ** (-12 / 20), abs=1e-5)
        assert hat["volume"] == pytest.approx(10 ** (-6 / 20), abs=1e-5)
        assert snare["pan"] == pytest.approx(-1.0)
        assert hat["pan"] == pytest.approx(1.0)
        assert kick["pan"] == pytest.approx(0.0)
        assert [(i["position"], i["length"], i["soffs"]) for i in kick["items"]] == [(0.5, 1.5, 0.5), (3.0, 1.5, 3.0)]
        assert (hat["items"][0]["position"], hat["items"][0]["length"]) == (1.0, 3.0)
        assert all(i["file"].startswith("audio/") for t in r["tracks"] for i in t["items"])
        if version == "edited":
            assert [(i["fade_in"], i["fade_out"]) for i in kick["items"]] == [(0.5, 1.0), (0.5, 1.0)]
            assert hat["items"][0]["fade_in"] == pytest.approx(0.05)
        assert r["tempo"][:3] == [120.0, 4.0, 4.0]
        assert r["master_volume"] == pytest.approx(10 ** (tones_export["versions"][version]["master_gain_db"] / 20), abs=1e-5)


def replay(summary: dict, version: str) -> tuple[np.ndarray, int]:
    """Play the exported WAVs the way the session files describe: clips and fades, fader (or automation), pan, master."""
    d = summary["versions"][version]
    vdir = Path(summary["out_dir"]) / version
    sr = summary["sample_rate"]
    total = 0
    parts = []
    for t in d["tracks"]:
        if t["mute"]:
            continue
        x, _ = audio.load(vdir / t["file"], sr)
        x = x.astype(np.float64)
        if version == "edited":
            canvas = np.zeros_like(x)
            for c in t["clips_detail"]:
                s0, n = int(round(c["start"] * sr)), int(round(c["length"] * sr))
                # the linear fades a DAW applies to a region
                seg = dsp.apply_fades(x[:, s0:s0 + n], int(round(c["fade_in"] * sr)), int(round(c["fade_out"] * sr)))
                canvas[:, s0:s0 + n] += seg
            x = canvas
        group_db = next((grp["gain_db"] for grp in d["groups"] if grp["name"] == t["group"]), 0.0)  # folder / submix fader
        g = np.full(x.shape[1], 10 ** ((t["gain_db"] + group_db) / 20))
        if t["gain_automation"]:
            pts = t["gain_automation"]
            g = 10 ** ((np.interp(np.arange(x.shape[1]) / sr, [p[0] for p in pts], [p[1] for p in pts]) + group_db) / 20)
        x = x * g
        x = dsp.apply_pan(x.astype(np.float32), t["pan"], "0db").astype(np.float64)
        parts.append(x)
        total = max(total, x.shape[1])
    mix = np.zeros((2, total))
    for x in parts:
        mix[:, : x.shape[1]] += x
    return mix * 10 ** (d["master_gain_db"] / 20), sr


def test_playing_the_export_like_a_daw_reproduces_the_mix(tones, tones_export):
    """The acceptance check for exports: the files are worth nothing if a DAW playing them does not sound like mix.wav."""
    session, base = S.load_session(tones)
    engine = render_session(session, base, tones.parent / "engine", return_audio=True, write_mp3=False)
    for version in ("processed", "edited"):
        mix, sr = replay(tones_export, version)
        n = min(mix.shape[1], engine.mix.shape[1])
        worst = float(np.abs(mix[:, :n] - engine.mix[:, :n]).max())
        assert 20 * np.log10(worst + 1e-30) < -90.0, f"{version}: replay differs from mix.wav by {worst:.2e}"


def _kit_with_everything(tmp_path: Path) -> Path:
    stems = synth.make_kit(tmp_path / "stems")
    session, base = synth.plain_session(stems, tmp_path / "proj")
    by = {t["id"]: t for t in session["tracks"]}
    session["render"]["target_lufs"] = -35.0  # quiet, so the limiter never engages and the master gain is pure maths
    session["master"]["limiter"]["enabled"] = True
    by["kick-in"]["inserts"] = [{"type": "highpass", "freq_hz": 30, "order": 2, "reason": "sub rumble"}]
    by["kick-in"]["gain_db"] = -4.0
    by["kick-out"]["polarity"] = True
    by["bass-di"]["gain_db"] = -30.0
    by["lead-vox"]["gain_db"] = -8.0
    by["lead-vox"]["inserts"] = [{"type": "highpass", "freq_hz": 90, "order": 2, "reason": "rumble"},
                                 {"type": "compressor", "threshold_db": -20, "ratio": 3, "attack_ms": 10, "release_ms": 100, "makeup_db": 2, "reason": "control"}]
    by["lead-vox"]["sends"] = [{"bus": "reverb", "gain_db": -12, "reason": "space"}]
    by["ac-gtr"]["pan"] = -0.6
    by["ac-gtr"]["gain_db"] = -10.0
    session["buses"] = [
        {"id": "drums", "name": "Drums", "kind": "group", "bus": "master", "inserts": [], "gain_db": 0.0, "pan": 0.0},
        {"id": "reverb", "name": "Reverb", "kind": "fx", "bus": "master",
         "inserts": [{"type": "highpass", "freq_hz": 300, "reason": "mud"}, {"type": "reverb", "size": 0.7, "damping": 0.5, "mix": 1.0, "reason": "space"}],
         "gain_db": -6.0, "pan": 0.0},
    ]
    for k in ("kick-in", "kick-out", "snare-top", "snare-bottom"):
        by[k]["bus"] = "drums"
    path = tmp_path / "proj" / "session.json"
    S.save_session(session, path)
    return path


def test_kit_export_effects_sends_folders_and_reverb_return(tmp_path):
    path = _kit_with_everything(tmp_path)
    summary = export_session(path, path.parent / "daw")
    proc, ed = summary["versions"]["processed"], summary["versions"]["edited"]
    names_p = [t["name"] for t in proc["tracks"]]
    assert "Reverb" in names_p and "Reverb" not in [t["name"] for t in ed["tracks"]]
    assert [g["name"] for g in proc["groups"]] == ["Drums"]
    assert {g["name"] for g in ed["groups"]} == {"Drums"}
    vox = next(t for t in proc["tracks"] if t["name"] == "Lead Vox")
    assert vox["sends_baked"] == [{"target": "Reverb", "gain_db": -12.0, "pre": False}]
    # The return plays its rendered wet signal, so a live send would add the dry vocal on top of it.
    assert not any(t["sends_baked"] for t in ed["tracks"]), "edited version carries no sends"
    assert "Compressor" in " ".join(vox["inserts_rendered"])
    assert any(n.startswith("Sends are not live") for n in proc["notes"])
    assert any("limiter" in n for n in proc["notes"])
    assert any("Edited only" in n for n in ed["notes"])
    ret = next(t for t in proc["tracks"] if t["name"] == "Reverb")
    assert "Reverb" in " ".join(ret["inserts_rendered"]) and "High-pass" in " ".join(ret["inserts_rendered"])
    readme = Path(proc["files"]["reaper"]).with_name("README.txt").read_text()
    assert "rendered into the return's audio" in readme
    # REAPER: folder track; the return has an item and no AUXRECV anywhere (a live receive would double the dry signal).
    r = read_rpp(Path(proc["files"]["reaper"]))
    idx = {t["name"]: i for i, t in enumerate(r["tracks"])}
    assert r["tracks"][idx["Drums"]]["isbus"] == (1, 1)
    assert all(r["tracks"][i]["isbus"][0] in (0, 2) for i in range(idx["Drums"] + 1, idx["Drums"] + 5))
    assert r["tracks"][idx["Drums"] + 4]["isbus"] == (2, -1), "the last drum closes the folder"
    assert len(r["tracks"][idx["Reverb"]]["items"]) == 1
    assert not any(t["receives"] for t in r["tracks"])
    assert not any(t["receives"] for t in read_rpp(Path(ed["files"]["reaper"]))["tracks"])
    # DAWproject: group is a submix channel with nested tracks; the return channel has a clip and no Send points at it.
    with zipfile.ZipFile(proc["files"]["dawproject"]) as z:
        root = ET.fromstring(z.read("project.xml"))
    assert not list(xmlschema.XMLSchema(str(FIX / "Project.xsd")).iter_errors(io.BytesIO(zipfile.ZipFile(proc["files"]["dawproject"]).read("project.xml"))))
    drums = root.find("Structure/Track[@name='Drums']")
    assert drums.find("Channel").get("role") == "submix"
    assert [t.get("name") for t in drums.findall("Track")] == ["Kick In", "Kick Out", "Snare Bottom", "Snare Top"]  # folder order
    assert not root.findall(".//Send")
    assert root.find("Structure/Track[@name='Reverb']/Channel").get("role") == "effect"
    ret_track = root.find("Structure/Track[@name='Reverb']")
    lane = root.find(f"Arrangement/Lanes/Lanes[@track='{ret_track.get('id')}']")
    assert lane is not None and lane.find("Clips/Clip") is not None, "the return carries its rendered audio as one clip"
    # AAF: flat, the return is a plain track, the group fader (0 dB) changes nothing.
    slots = {e["name"]: e for e in read_back(Path(proc["files"]["aaf"]))}
    assert set(slots) == {"Kick In", "Kick Out", "Snare Top", "Snare Bottom", "Bass DI", "Lead Vox", "Ac Gtr", "Reverb"}
    assert slots["Lead Vox"]["gain"] == pytest.approx([10 ** (-8 / 20)] * 2, abs=1e-5)
    assert slots["Ac Gtr"]["pan"] == pytest.approx([(1 - 0.6) / 2] * 2, abs=1e-6)


def test_sliced_drums_stay_one_track_with_many_clips(tmp_path):
    from roughmix.edit.slice import slice_tracks

    path = _kit_with_everything(tmp_path)
    session, base = S.load_session(path)
    kick_in = S.track_by_id(session, "kick-in")
    rep = slice_tracks(session, base, ["kick-in", "kick-out"], instrument="kick")
    assert len(kick_in["clips"]) == 12 and rep["hits"]["count"] == 12
    cuts_a = [(c["position"], c["length"]) for c in kick_in["clips"]]
    cuts_b = [(c["position"], c["length"]) for c in S.track_by_id(session, "kick-out")["clips"]]
    assert cuts_a == cuts_b, "kit mics are cut as a group: identical cut points"
    S.save_session(session, path)
    summary = export_session(path, path.parent / "daw")
    for version in ("processed", "edited"):
        d = summary["versions"][version]
        kick = next(t for t in d["tracks"] if t["name"] == "Kick In")
        n_tracks = 8 if version == "processed" else 7  # the reverb return exists only with the effects
        assert len(d["tracks"]) == n_tracks and kick["clips"] == 12
        assert len(list((Path(summary["out_dir"]) / version / "audio").glob("*.wav"))) == n_tracks, "one file per track, not per hit"
        r = next(t for t in read_rpp(Path(d["files"]["reaper"]))["tracks"] if t["name"] == "Kick In")
        assert len(r["items"]) == 12
        if version == "edited":
            assert all(0 < c["fade_in"] <= 0.00201 and 0 < c["fade_out"] <= 0.01501 for c in kick["clips_detail"])
            assert r["items"][0]["fade_in"] == pytest.approx(0.002, abs=1e-6)
        else:
            assert all(c["fade_in"] == 0 and c["fade_out"] == 0 for c in kick["clips_detail"]), "processed clips carry no fades"
        aaf = next(e for e in read_back(Path(d["files"]["aaf"])) if e["name"] == "Kick In")
        assert len(aaf["clips"]) == 12
        with zipfile.ZipFile(d["files"]["dawproject"]) as z:
            root = ET.fromstring(z.read("project.xml"))
        kick_track = root.find("Structure/Track[@name='Drums']/Track[@name='Kick In']")
        lane = root.find(f"Arrangement/Lanes/Lanes[@track='{kick_track.get('id')}']")
        assert lane is not None and len(lane.findall("Clips/Clip")) == 12


def test_export_is_deterministic_and_never_touches_the_sources(tones):
    stems = sorted((tones.parent / "stems").glob("*.wav"))
    before = {p.name: _sha(p) for p in stems}
    mtime = {p.name: p.stat().st_mtime_ns for p in stems}
    out = tones.parent / "det"
    export_session(tones, out)
    first = {str(p.relative_to(out)): _sha(p) for p in out.rglob("*") if p.is_file() and p.name != "export.json"}
    export_session(tones, out)
    second = {str(p.relative_to(out)): _sha(p) for p in out.rglob("*") if p.is_file() and p.name != "export.json"}
    assert first == second, "exporting twice to the same place must give the same bytes"
    assert before == {p.name: _sha(p) for p in stems}
    assert mtime == {p.name: p.stat().st_mtime_ns for p in stems}
    assert not list((tones.parent / "stems").glob("*.json")), "nothing is written into the stems folder"


def test_mute_automation_and_group_fader_are_carried(tmp_path):
    stems = synth.make_kit(tmp_path / "stems")
    session, base = synth.plain_session(stems, tmp_path / "proj")
    by = {t["id"]: t for t in session["tracks"]}
    by["ac-gtr"]["mute"] = True
    by["bass-di"]["automation"] = {"gain_db": [[0.0, -20.0], [2.0, 0.0]]}
    session["buses"] = [{"id": "drums", "name": "Drums", "kind": "group", "bus": "master", "inserts": [], "gain_db": -3.0, "pan": 0.0}]
    for k in ("kick-in", "kick-out", "snare-top", "snare-bottom"):
        by[k]["bus"] = "drums"
    path = tmp_path / "proj" / "session.json"
    S.save_session(session, path)
    summary = export_session(path, path.parent / "daw")
    d = summary["versions"]["processed"]
    gtr = next(t for t in d["tracks"] if t["name"] == "Ac Gtr")
    assert gtr["mute"] is True
    bass = next(t for t in d["tracks"] if t["name"] == "Bass DI")
    assert bass["gain_automation"] == [[0.0, -20.0], [2.0, 0.0]]
    assert next(g for g in d["groups"] if g["name"] == "Drums")["gain_db"] == -3.0
    r = {t["name"]: t for t in read_rpp(Path(d["files"]["reaper"]))["tracks"]}
    assert r["Ac Gtr"]["mute"] == 1 and r["Drums"]["volume"] == pytest.approx(10 ** (-3 / 20), abs=1e-6)
    assert r["Bass DI"]["volume"] == pytest.approx(1.0), "with an envelope the fader is a trim at unity"
    assert r["Bass DI"]["envelopes"]["VOLENV2"] == [(0.0, pytest.approx(0.1, abs=1e-5)), (2.0, pytest.approx(1.0, abs=1e-5))]
    with zipfile.ZipFile(d["files"]["dawproject"]) as z:
        root = ET.fromstring(z.read("project.xml"))
    assert root.find("Structure/Track[@name='Ac Gtr']/Channel/Mute").get("value") == "true"
    assert len(root.findall(".//RealPoint")) == 2
    slots = {e["name"]: e for e in read_back(Path(d["files"]["aaf"]))}
    assert slots["Ac Gtr (muted)"]["clips"] == []
    assert slots["Bass DI"]["gain"] == pytest.approx([0.1, 1.0, 1.0], abs=1e-5)  # the last value is held to the end
    assert slots["Kick In"]["gain"] == pytest.approx([10 ** (-3 / 20)] * 2, abs=1e-5), "the group fader is folded into the AAF track"
    # And the replay still matches the engine.
    engine = render_session(session, base, tmp_path / "engine", return_audio=True, write_mp3=False)
    mix, sr = replay(summary, "processed")
    n = min(mix.shape[1], engine.mix.shape[1])
    assert 20 * np.log10(float(np.abs(mix[:, :n] - engine.mix[:, :n]).max()) + 1e-30) < -90.0


def test_loud_processed_audio_is_scaled_and_the_fader_compensates(tmp_path):
    stems = synth.make_kit(tmp_path / "stems")
    session, base = synth.plain_session(stems, tmp_path / "proj")
    bass = S.track_by_id(session, "bass-di")
    bass["inserts"] = [{"type": "gain", "gain_db": 12.0, "reason": "push into clipping territory"}]
    bass["gain_db"] = -30.0
    path = tmp_path / "proj" / "session.json"
    S.save_session(session, path)
    summary = export_session(path, path.parent / "daw", versions=("processed",))
    t = next(t for t in summary["versions"]["processed"]["tracks"] if t["name"] == "Bass DI")
    x, _ = audio.load(Path(summary["out_dir"]) / "processed" / t["file"])
    assert float(np.abs(x).max()) < 1.0, "24-bit files cannot hold more than full scale"
    peak_before = 0.4 * 10 ** (12 / 20)  # the bass note's peak after the +12 dB gain insert
    assert t["gain_db"] == pytest.approx(-30.0 - 20 * np.log10(0.999 / peak_before), abs=0.02), "the fader gives back what was scaled away"
