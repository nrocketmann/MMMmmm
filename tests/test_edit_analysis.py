"""Slicing, phase, inspection, identification, sessions and loudness: the analysis half."""

from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from roughmix import audio, dsp, effects, identify, loudness, session as S
from roughmix.render import render_session
from roughmix.analyze import inspect as ins
from roughmix.analyze import phase
from roughmix.edit.slice import find_hits, slice_tracks
from roughmix.session_init import apply_crude_balance, build_session, capture_size

import synth


def _dbfs(x) -> float:
    return float(20 * np.log10(float(np.abs(x).max()) + 1e-30))


# ---------------------------------------------------------------------------
# slice
# ---------------------------------------------------------------------------

def test_hits_are_found_where_they_are(tmp_path):
    stems = synth.make_kit(tmp_path / "stems")
    for name, instrument, expected in (("Kick In.wav", "kick", 12), ("Snare Top.wav", "snare", 12), ("Lead Vox.wav", "auto", 6)):
        x, sr = audio.load(stems / name, synth.SR)
        hits = find_hits(dsp.to_mono(x), sr, instrument=instrument)
        assert hits.times_s.size == expected, (name, hits.notes)
        assert hits.times_s[0] == pytest.approx(0.0 if instrument == "kick" else (0.25 if instrument == "snare" else 0.0), abs=0.02)


def test_kit_mics_are_cut_as_a_group_and_the_audio_survives_outside_the_fades(tmp_path):
    stems = synth.make_kit(tmp_path / "stems")
    session, base = synth.plain_session(stems, tmp_path / "proj")
    before = render_session(session, base, tmp_path / "b", return_audio=True, write_mp3=False)
    rep = slice_tracks(session, base, ["kick-in", "kick-out"], instrument="kick")
    a, b = (S.track_by_id(session, t)["clips"] for t in ("kick-in", "kick-out"))
    assert len(a) == 12 and rep["hits"]["count"] == 12
    assert [(c["position"], c["length"]) for c in a] == [(c["position"], c["length"]) for c in b], "every kit mic gets the same cut points"
    assert not any(c.get("quantize") or "quantized" in json.dumps(rep) for c in a), "timing is not corrected unless asked"
    assert rep["hits"]["times_s"][3] == pytest.approx(1.5, abs=0.03), "hits stay where they were played (the detector reports the start of the attack)"
    after = render_session(session, base, tmp_path / "a", return_audio=True, write_mp3=False)
    diff = np.abs(before.mix - after.mix).max(axis=0)
    mask = np.ones(diff.shape, dtype=bool)
    for c in a:
        p0 = int(c["position"] * synth.SR)
        p1 = min(int((c["position"] + c["length"]) * synth.SR), mask.size)
        mask[p0:p0 + int(0.0025 * synth.SR)] = False   # fade-in
        mask[p1 - int(0.0155 * synth.SR):p1] = False    # fade-out
    assert 20 * np.log10(float(diff[mask].max()) + 1e-30) < -90.0, "slicing changes nothing outside the fades"


def test_dry_run_changes_nothing(tmp_path):
    stems = synth.make_kit(tmp_path / "stems")
    session, base = synth.plain_session(stems, tmp_path / "proj")
    snapshot = json.dumps(session, sort_keys=True, default=str)
    rep = slice_tracks(session, base, ["kick-in"], instrument="kick", dry_run=True)
    assert rep["dry_run"] is True and rep["hits"]["count"] == 12
    assert json.dumps(session, sort_keys=True, default=str) == snapshot
    assert not session["history"]


def test_silence_mode_strips_the_gaps_and_hold_mode_gates(tmp_path):
    stems = synth.make_kit(tmp_path / "stems")
    session, base = synth.plain_session(stems, tmp_path / "proj")
    vox = S.track_by_id(session, "lead-vox")
    rep = slice_tracks(session, base, ["lead-vox"], mode="silence", threshold_db=-60, group_cut=False)
    assert len(vox["clips"]) == 6, rep["notes"]
    assert all(c["length"] < 0.9 for c in vox["clips"])
    assert len(S.track_by_id(session, "kick-in")["clips"]) == 1, "other tracks are untouched"
    kick = S.track_by_id(session, "kick-in")
    kick["clips"] = [{"source": kick["clips"][0]["source"], "source_start": 0.0, "length": synth.DUR, "position": 0.0, "fade_in": 0.0, "fade_out": 0.0}]
    rep = slice_tracks(session, base, ["kick-in"], instrument="kick", hold_ms=350, fade_out_ms=20)
    assert len(kick["clips"]) == 12
    assert all(abs(c["length"] - 0.35) < 0.006 for c in kick["clips"]), "each hit is kept for the hold time, then gated"
    assert "history" in session and session["history"][-1]["command"] == "slice"


def test_quantize_moves_hits_only_when_asked(tmp_path):
    stems = synth.make_kit(tmp_path / "stems")
    session, base = synth.plain_session(stems, tmp_path / "proj")
    kick = S.track_by_id(session, "kick-in")
    kick["clips"] = [{"source": kick["clips"][0]["source"], "source_start": 0.0, "length": synth.DUR, "position": 0.0, "fade_in": 0.0, "fade_out": 0.0}]
    slice_tracks(session, base, ["kick-in"], instrument="kick", quantize={"tempo": 120.0, "grid": "1/8", "strength": 1.0, "max_shift_ms": 40})
    plain = [round(c["position"], 4) for c in kick["clips"]]
    kick["clips"] = [{"source": kick["clips"][0]["source"], "source_start": 0.0, "length": synth.DUR, "position": 0.0, "fade_in": 0.0, "fade_out": 0.0}]
    unquantized = slice_tracks(session, base, ["kick-in"], instrument="kick")
    assert [round(c["position"], 4) for c in kick["clips"]] == plain, "hits already on the grid do not move"


# ---------------------------------------------------------------------------
# phase
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def phase_kit(tmp_path_factory):
    root = tmp_path_factory.mktemp("phase")
    stems = synth.make_phase_kit(root / "stems")
    session_init = build_session(stems, root / "session.json", crude=False)[1]
    session, base = S.load_session(root / "session.json")
    return session, base, session_init


def test_delays_and_polarity_are_measured_exactly(phase_kit):
    session, base, _ = phase_kit
    report = phase.analyse_phase(session, base)
    pairs = {(p["a"], p["b"]): p for p in report["pairs"]}
    assert pairs[("kick-in", "oh")]["verdict"] == "delay" and pairs[("kick-in", "oh")]["delay_ms"] == pytest.approx(4.0, abs=0.02)
    assert pairs[("snare-top", "oh")]["delay_ms"] == pytest.approx(3.6, abs=0.02)
    assert pairs[("snare-bottom", "oh")]["verdict"] == "delay+polarity"
    assert pairs[("snare-bottom", "oh")]["correlation_at_best_delay"] < -0.9, "the bottom mic is heard inverted"
    assert pairs[("kick-in", "kick-out")]["verdict"] == "aligned"
    assert all(p["confidence"] == "high" for p in report["pairs"])


def test_polarity_is_fixed_only_where_it_is_wrong_and_never_on_the_overheads(phase_kit):
    session, base, _ = phase_kit
    report = phase.analyse_phase(session, base)
    changed, conflicts = phase.apply_polarity(session, report)
    assert changed == ["snare-bottom"] and conflicts == []
    assert S.track_by_id(session, "oh").get("polarity", False) is False
    assert session["history"][-1]["command"] == "phase"
    after = phase.analyse_phase(session, base)
    assert {(p["a"], p["b"]): p["verdict"] for p in after["pairs"]}[("snare-bottom", "snare-top")] == "delay"


def test_align_to_delays_the_early_mics_by_the_measured_amount(phase_kit):
    session, base, _ = phase_kit
    session["tracks"] = [dict(t) for t in session["tracks"]]
    report = phase.analyse_phase(session, base)
    applied, skipped = phase.align_to(session, report["pairs"], "oh")
    assert sorted(applied) == ["kick-in", "kick-out", "snare-bottom", "snare-top"] and skipped == []
    delays = {t["id"]: t.get("delay_ms", 0.0) for t in session["tracks"]}
    assert delays["kick-in"] == pytest.approx(4.0, abs=0.02)
    assert delays["snare-top"] == pytest.approx(3.6, abs=0.02)
    assert delays["snare-bottom"] == pytest.approx(0.4, abs=0.02)
    assert delays["oh"] == 0.0
    after = phase.analyse_phase(session, base)
    assert all(p["verdict"] == "aligned" for p in after["pairs"])


def test_unrelated_tracks_are_not_accidentally_aligned(tmp_path):
    stems = synth.make_phase_kit(tmp_path / "stems")
    rng = np.random.default_rng(3)
    n = int(synth.DUR * synth.SR)
    sf.write(str(stems / "Perc.wav"), rng.normal(0, 0.2, n).astype(np.float32), synth.SR, subtype="PCM_24")
    build_session(stems, tmp_path / "s.json", crude=False)
    session, base = S.load_session(tmp_path / "s.json")
    report = phase.analyse_phase(session, base)
    assert not any({p["a"], p["b"]} == {"perc", "oh"} and p["confidence"] == "high" for p in report["pairs"])


# ---------------------------------------------------------------------------
# inspect
# ---------------------------------------------------------------------------

def _tone(seconds: float, freq: float, amp: float, sr: int = synth.SR) -> np.ndarray:
    t = np.arange(int(seconds * sr)) / sr
    return (amp * np.sin(2 * np.pi * freq * t)).astype(np.float32)


def test_inspect_finds_clipping_hum_dc_lossy_and_low_level(tmp_path):
    d = tmp_path / "stems"
    d.mkdir()
    t = np.arange(synth.SR * 2) / synth.SR
    sf.write(str(d / "Kick In.wav"), np.clip(1.5 * np.sin(2 * np.pi * 60 * t), -1, 1).astype(np.float32), synth.SR, subtype="PCM_24")
    hum = _tone(2, 220, 0.2) + sum(_tone(2, 50 * k, 0.05 / k) for k in range(1, 6))
    sf.write(str(d / "Bass DI.wav"), (hum + 0.2).astype(np.float32), synth.SR, subtype="FLOAT")   # hum + DC offset
    sf.write(str(d / "Snare Top.wav"), _tone(2, 1000, 0.03), synth.SR, subtype="PCM_24")          # recorded very low
    try:
        sf.write(str(d / "Lead Vox.wav"), _tone(2, 300, 0.3), 44100, format="OGG", subtype="VORBIS")   # lossy, other rate
    except Exception:
        sf.write(str(d / "Lead Vox.wav"), _tone(2, 300, 0.3), 44100, subtype="PCM_16")
    sf.write(str(d / "Gtr L.wav"), _tone(2, 330, 0.3), synth.SR, subtype="PCM_24")
    sf.write(str(d / "Gtr R.wav"), _tone(2, 331, 0.3), synth.SR, subtype="PCM_24")
    report = ins.inspect_folder(d)
    files = {f["file"]: f for f in report["files"]}
    codes = {name: {fl["code"] for fl in f["flags"]} for name, f in files.items()}
    assert "clipped" in codes["Kick In.wav"] and files["Kick In.wav"]["clipping"]["runs_s"], "clipping is located in time"
    assert "hum" in codes["Bass DI.wav"] and files["Bass DI.wav"]["hum"]["hum_hz"] == pytest.approx(50, abs=1)
    assert "dc_offset" in codes["Bass DI.wav"]
    assert "recorded_low" in codes["Snare Top.wav"]
    assert "lossy" in codes["Lead Vox.wav"]
    assert report["summary"]["sample_rates"] in ({"48000": 5, "44100": 1}, {"48000": 5, "44100": 1})
    levels = [p["level"] for p in report["summary"]["problems"]]
    assert "error" in levels or "warn" in levels
    assert set(report["summary"]["instruments"]) <= set(identify.INSTRUMENTS)


def test_inspect_estimates_tempo_and_flags_name_audio_mismatch(tmp_path):
    stems = synth.make_kit(tmp_path / "stems")
    sf.write(str(stems / "Strings.wav"), _tone(synth.DUR, 440, 0.3), synth.SR, subtype="PCM_24")
    sf.write(str(stems / "Kick 99.wav"), _tone(synth.DUR, 1000, 0.3), synth.SR, subtype="PCM_24")  # no low end: not a kick
    report = ins.inspect_folder(stems)
    assert report["summary"]["tempo_estimate_bpm"] == pytest.approx(120.0, abs=1.0)
    codes = {f["file"]: {fl["code"] for fl in f["flags"]} for f in report["files"]}
    assert "name_audio_mismatch" in codes["Kick 99.wav"]
    assert "name_audio_mismatch" not in codes["Strings.wav"]


def test_inspect_never_writes_into_the_folder(tmp_path):
    stems = synth.make_kit(tmp_path / "stems")
    before = sorted(p.name for p in stems.iterdir())
    ins.inspect_folder(stems, plots_dir=tmp_path / "plots")
    assert sorted(p.name for p in stems.iterdir()) == before
    assert list((tmp_path / "plots").glob("*.png")), "plots go where asked"


# ---------------------------------------------------------------------------
# identification and session creation
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("name,instrument", [
    ("Kick In", "kick"), ("Kick Out 2", "kick"), ("Snare Top", "snare_top"), ("Snare Bottom", "snare_bottom"),
    ("Overhead R", "overheads"), ("Bass DI", "bass"), ("Lead Vox", "lead_vocals"), ("BV 1", "backing_vocals"),
    ("Ac Gtr", "acoustic_guitar"), ("Gtr 1", "electric_guitar"), ("Rhodes", "keys"), ("Piano", "piano"), ("Hat", "hats"),
    ("Hi-Hat", "hats"), ("Ride", "ride"), ("Crash", "crash"), ("Tom 1", "tom"), ("Room", "room"), ("Perc", "percussion"),
    ("Strings", "strings"), ("Trumpet", "brass"), ("FX Riser", "fx"), ("Banjo", "plucked"), ("Hammond", "organ"),
])
def test_stem_names_map_to_instruments(name, instrument):
    ident = identify.identify_from_name(name)
    assert ident.instrument == instrument, (name, ident.instrument, ident.evidence)


def test_oh_alone_is_ambiguous_and_resolved_by_the_folder():
    assert identify.identify_from_name("OH L").instrument in ("overheads", "hats"), "'OH' can mean overheads or open hat"
    pairs = [("OH L", identify.identify_from_name("OH L")), ("OH R", identify.identify_from_name("OH R")), ("Hat", identify.identify_from_name("Hat"))]
    identify.resolve_overhead_conflict(pairs)
    assert pairs[0][1].instrument == "overheads" and pairs[1][1].instrument == "overheads", "an L/R pair is overheads"
    assert pairs[2][1].instrument == "hats"


def test_unknown_names_are_honest():
    ident = identify.identify_from_name("Mystery Thing")
    assert ident.instrument == "unknown" and ident.confidence in ("low", "none")


def test_build_session_pairs_stereo_groups_and_never_touches_the_stems(tmp_path):
    stems = synth.make_kit(tmp_path / "stems")
    before = {p.name: p.stat().st_mtime_ns for p in stems.iterdir()}
    session, rep = build_session(stems, tmp_path / "proj" / "session.json", tempo=120.0)
    assert sorted(p.name for p in stems.iterdir()) == sorted(before)
    by_name = {t["name"]: t for t in session["tracks"]}
    assert "Ac Gtr" in by_name and by_name["Ac Gtr"]["instrument"] == "acoustic_guitar"
    assert {t["group"] for t in session["tracks"]} >= {"drums", "bass", "vocals", "guitars"}
    assert all(not Path(src["path"]).is_absolute() for src in session["sources"].values()), "source paths are relative to the session"
    assert all((Path(tmp_path / "proj") / src["path"]).resolve().exists() for src in session["sources"].values()), "and they resolve"
    buses = {b["id"]: b for b in session["buses"]}
    assert buses["drums"]["kind"] == "group" and buses["reverb"]["kind"] == "fx"
    assert rep["track_count"] == len(session["tracks"]) == 7 and rep["bus_count"] == 2
    assert session["tempo"] == 120.0


def test_stereo_pair_of_mono_files_becomes_one_track(tmp_path):
    stems = synth.make_phase_kit(tmp_path / "stems")
    session, rep = build_session(stems, tmp_path / "s.json", crude=False)
    oh = next(t for t in session["tracks"] if t["instrument"] == "overheads")
    assert oh["name"] == "Oh (L/R)"
    paths = session["sources"][oh["clips"][0]["source"]]["paths"]
    assert [S.resolve_path(p, tmp_path).name for p in paths] == ["OH L.wav", "OH R.wav"] and not Path(paths[0]).is_absolute()
    assert sum(1 for t in session["tracks"] if "oh" in t["id"]) == 1
    assert rep["stereo_pairs"]


def test_crude_balance_lands_each_stem_on_its_starting_point(tmp_path):
    from roughmix import knowledge

    stems = synth.make_kit(tmp_path / "stems")
    build_session(stems, tmp_path / "s.json", crude=True)
    session, base = S.load_session(tmp_path / "s.json")
    sp = knowledge.StartingPoints(knowledge.load_rules())
    for t in session["tracks"]:
        offset, _ = sp.level_offset(t["instrument"])
        # The kit's kick is multi-miked: its two captures each sit under one mic's target.
        want = sp.base_lufs + offset - 10 * math.log10(capture_size(session, t))
        assert t["gain_reason"], t["name"]
        src = session["sources"][t["clips"][0]["source"]]
        x, sr = audio.load(Path(base) / (src.get("paths") or [src["path"]])[0], synth.SR)
        y = effects.apply_inserts(x, t.get("inserts", []), sr, 120.0, []) * dsp.db_to_lin(t["gain_db"])
        assert loudness.integrated_loudness(y, sr) == pytest.approx(want, abs=0.3), t["name"]


# ---------------------------------------------------------------------------
# session validation
# ---------------------------------------------------------------------------

def test_session_tolerates_comments_and_trailing_commas(tmp_path):
    text = '''
{
  "schema_version": 1, "name": "x", "sample_rate": 48000, "pan_law": "0db", "tempo": null,
  "time_signature": [4, 4], "genre": null, "notes": [], "target_daw": null, "reference": null,
  "sources": {"a": {"path": "a.wav", "sample_rate": 48000, "channels": 1, "frames": 4800, "duration_s": 0.1, "subtype": "PCM_24"}},
  "tracks": [{"id": "a", "name": "A", "instrument": "kick", "group": "drums", "bus": "master",
              "clips": [{"source": "a", "source_start": 0.0, "length": 0.1, "position": 0.0, "fade_in": 0.0, "fade_out": 0.0, "name": "A"}],
              "inserts": [], "gain_db": 0.0, "pan": 0.0}],
  "buses": [], "master": {"inserts": [], "gain_db": 0.0, "limiter": {"enabled": true}},
  "render": {"target_lufs": -16}, "history": [],
}
'''
    (tmp_path / "a.wav").write_bytes(b"RIFF")
    p = tmp_path / "session.json"
    p.write_text(text)
    session, base = S.load_session(p)
    assert session["tracks"][0]["id"] == "a" and Path(base) == tmp_path


def test_validation_reports_errors_with_paths_and_hints(tmp_path):
    stems = synth.make_kit(tmp_path / "stems")
    session, base = synth.plain_session(stems, tmp_path / "proj")
    t = S.track_by_id(session, "bass-di")
    t["clips"][0]["source"] = "missing-source"
    t["inserts"] = [{"type": "reverb", "size": 5.0}, {"type": "unobtainium"}]
    t["bus"] = "nowhere"
    session["sources"]["ghost"] = {"path": "ghost.wav", "sample_rate": 48000, "channels": 1, "frames": 10, "duration_s": 0.001, "subtype": "PCM_24"}
    errors, warnings = S.validate_session(session, base)
    paths = " ".join(f"{i.path}: {i.message} {i.hint}" for i in errors)
    assert "missing-source" in paths and "nowhere" in paths and "unobtainium" in paths and "ghost.wav" in paths
    assert all(i.path for i in errors), "every error says where"
    assert any(i.hint for i in errors), "and most say what to do"


def test_bus_order_puts_dependents_after_their_feeds():
    session = {"tracks": [{"id": "t", "bus": "b2", "sends": [{"bus": "fx"}]}],
               "buses": [{"id": "master2", "kind": "group", "bus": "master"}, {"id": "fx", "kind": "fx", "bus": "b1"},
                         {"id": "b2", "kind": "group", "bus": "b1"}, {"id": "b1", "kind": "group", "bus": "master"}]}
    order = [b["id"] for b in S.bus_order(session)]
    assert order.index("b1") > order.index("b2") and order.index("b1") > order.index("fx")
    assert order[-1] == "b1"


# ---------------------------------------------------------------------------
# loudness
# ---------------------------------------------------------------------------

def test_loudness_matches_the_standard_and_pyloudnorm():
    import pyloudnorm as pyln

    sr = 48000
    t = np.arange(sr * 10) / sr
    cal = (10 ** (-18 / 20) * np.sin(2 * np.pi * 997.0 * t)).astype(np.float32)[None, :]
    assert loudness.integrated_loudness(cal, sr) == pytest.approx(-21.01, abs=0.05)
    assert loudness.integrated_loudness(np.repeat(cal, 2, axis=0), sr) == pytest.approx(-18.0, abs=0.05)
    assert abs(pyln.Meter(sr).integrated_loudness(cal.T.astype(np.float64)) - loudness.integrated_loudness(cal, sr)) < 0.1
    rng = np.random.default_rng(5)
    noise = (0.1 * rng.normal(0, 1, (2, sr * 20))).astype(np.float32)
    assert abs(pyln.Meter(sr).integrated_loudness(noise.T.astype(np.float64)) - loudness.integrated_loudness(noise, sr)) < 0.1
    quiet = noise.copy()
    quiet[:, sr * 10:] *= 0.001   # a very quiet second half is below the relative gate
    assert loudness.integrated_loudness(quiet, sr) == pytest.approx(loudness.integrated_loudness(noise, sr), abs=0.3)
    rep = loudness.measure(noise, sr)
    assert rep.loudness_range_lu is not None and np.isfinite(rep.loudness_range_lu)


def test_silence_is_not_a_measurement():
    sr = 48000
    x = np.zeros((2, sr), dtype=np.float32)
    assert not np.isfinite(loudness.integrated_loudness(x, sr))
