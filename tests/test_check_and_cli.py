"""``check`` (measuring the mix and comparing versions) and the command line."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from roughmix import audio, dsp, session as S
from roughmix.check.check import check, compare_mixes
from roughmix.cli import main
from roughmix.report import build_report

import synth


def _codes(res: dict) -> dict[str, dict]:
    return {f["code"]: f for f in res["flags"]}


def test_check_22050_hz_constant_tone(tmp_path):
    sr = 22050
    stems = tmp_path / "stems"
    stems.mkdir()
    # Constant level without compression. The 16 kHz octave lies above Nyquist.
    tone = 0.1 * np.sin(2 * np.pi * 440 * np.arange(sr) / sr)
    sf.write(stems / "Guitar.wav", np.tile(tone, 60), sr)
    project = tmp_path / "song"
    session, _ = synth.plain_session(stems, project)
    session["sample_rate"] = sr
    path = project / "session.json"
    S.save_session(session, path)
    result = check(path, out_dir=project, make_plots=False)
    assert sf.info(project / "mix.wav").samplerate == sr
    corr = result["stereo"]["correlation_by_band"]
    assert corr["16000"] is None
    assert corr["500"] == pytest.approx(1)
    assert "compressed" not in _codes(result)["very_flat_dynamics"]["message"]
    report, _ = build_report(path)
    assert "daw/processed" not in report
    assert "None LUFS" not in report


def test_compare_is_loudness_matched(tmp_path):
    sr = synth.SR
    rng = np.random.default_rng(2)
    a = (0.2 * rng.normal(0, 1, (2, sr * 8))).astype(np.float32)
    a[:, sr * 4:] *= 0.3
    b = a * dsp.db_to_lin(7.0)      # the same music, 7 dB louder
    comp = compare_mixes(a, b, sr, "now", "before", same_content=True)
    assert max(abs(d) for d in comp["band_delta_db_a_minus_b"]) < 0.2, "a pure level change shows no band difference"
    assert comp["loudness_match_gain_db"] == pytest.approx(7.0, abs=0.1)
    other = np.empty_like(a)         # a real change: the highs are filtered out
    other[:, 0] = a[:, 0]
    for i in range(1, a.shape[1]):
        other[:, i] = 0.97 * other[:, i - 1] + 0.03 * a[:, i]
    comp2 = compare_mixes(a, other, sr, "now", "dull", same_content=True)
    top = max(abs(d) for d, hz in zip(comp2["band_delta_db_a_minus_b"], comp2["bands_hz"]) if hz >= 4000)
    assert top > 3.0, "a duller mix shows up in the top octave"


def test_check_flags_a_buried_vocal_and_a_level_changing_compressor(tmp_path):
    stems = synth.make_kit(tmp_path / "stems")
    session, base = synth.plain_session(stems, tmp_path / "proj")
    by = {t["id"]: t for t in session["tracks"]}
    by["kick-in"]["gain_db"] = 0.0
    by["kick-out"]["gain_db"] = 0.0
    by["snare-top"]["gain_db"] = 6.0
    by["snare-bottom"]["gain_db"] = 6.0
    by["ac-gtr"]["gain_db"] = 6.0
    by["bass-di"]["gain_db"] = 4.0
    by["lead-vox"]["gain_db"] = -22.0
    by["lead-vox"]["instrument"] = "lead_vocals"
    session["render"]["target_lufs"] = -16.0
    session["master"]["limiter"]["enabled"] = True
    by["snare-top"]["inserts"] = [{"type": "compressor", "threshold_db": -50, "ratio": 8, "attack_ms": 1, "release_ms": 300, "makeup_db": -9, "reason": "smash"}]
    path = tmp_path / "proj" / "session.json"
    S.save_session(session, path)
    res = check(path, out_dir=tmp_path / "out", make_plots=False)
    codes = _codes(res)
    assert "vocal_buried" in codes
    assert "dynamics_changed_level" in codes and codes["dynamics_changed_level"].get("track") == "snare-top"
    assert (tmp_path / "out" / "check.json").exists() and (tmp_path / "out" / "render.json").exists()
    assert res["mix"]["integrated_lufs"] == pytest.approx(-16.0, abs=0.3)
    assert res["mix"]["true_peak_dbtp"] <= -1.0


def test_check_flags_out_of_phase_stereo_and_missing_reasons(tmp_path):
    stems = synth.make_kit(tmp_path / "stems")
    gtr, _ = audio.load(stems / "Ac Gtr.wav", synth.SR)
    gtr[1] = -gtr[0]  # right is the exact inverse of left
    sf.write(str(stems / "Ac Gtr.wav"), gtr.T, synth.SR, subtype="PCM_24")
    session, base = synth.plain_session(stems, tmp_path / "proj")
    for t in session["tracks"]:
        t["gain_db"] = -24.0 if t["id"] != "ac-gtr" else 0.0
    S.track_by_id(session, "bass-di")["inserts"] = [{"type": "lowpass", "freq_hz": 500}]
    path = tmp_path / "proj" / "session.json"
    S.save_session(session, path)
    res = check(path, out_dir=tmp_path / "out", make_plots=False)
    codes = _codes(res)
    assert "out_of_phase" in codes or "mono_loss" in codes
    assert "effect_without_reason" in codes


def test_check_compares_with_the_previous_mix(tmp_path):
    stems = synth.make_kit(tmp_path / "stems")
    session, base = synth.plain_session(stems, tmp_path / "proj")
    session["render"]["target_lufs"] = -16.0
    session["master"]["limiter"]["enabled"] = True
    path = tmp_path / "proj" / "session.json"
    S.save_session(session, path)
    first = check(path, out_dir=tmp_path / "first", make_plots=False)
    prev = first["mix_path"]
    S.track_by_id(session, "bass-di")["gain_db"] = -18.0
    S.save_session(session, path)
    second = check(path, out_dir=tmp_path / "second", previous=prev, make_plots=False)
    assert second["comparison"], "the comparison is part of the result"
    comp = second["comparison"]["previous"]
    assert comp["b"] == "previous"
    low = [d for d in comp["largest_differences"] if d.get("band_hz", 0) < 250]
    assert low and min(d["delta_db"] for d in low) < -0.5, "the bass loss shows in the low bands"


# ---------------------------------------------------------------------------
# Command line
# ---------------------------------------------------------------------------

def _run(capsys, *argv) -> tuple[dict, int]:
    code = main(list(argv))
    out = capsys.readouterr()
    try:
        data = json.loads(out.out)
    except json.JSONDecodeError:
        raise AssertionError(f"stdout was not one JSON object:\n{out.out[:500]}\nstderr: {out.err[:300]}")
    return data, code


@pytest.fixture(scope="module")
def cli_project(tmp_path_factory):
    root = tmp_path_factory.mktemp("cli")
    stems = synth.make_kit(root / "stems")
    return root, stems


def test_doctor_reports_json(cli_project):
    class A:
        verbose = False
        rules = None
    from roughmix.cli import cmd_doctor

    res = cmd_doctor(A())
    failed = [c for c in res["checks"] if not c["ok"]]
    assert res["ok"], failed
    assert {"python", "libsndfile mp3 writing", "rules.yaml"} <= {c["name"] for c in res["checks"]}
    assert "daws_found" in res


def test_every_command_prints_one_json_object(capsys, cli_project):
    root, stems = cli_project
    proj = root / "song"
    d, code = _run(capsys, "session", "init", str(stems), "--out", str(proj), "--tempo", "120")
    assert code == 0 and d["ok"] and Path(d["session"]).exists()
    assert d["track_count"] == 7
    session = proj / "session.json"
    d, code = _run(capsys, "inspect", str(stems))
    assert code == 0 and d["ok"] and len(d["files"]) == 7 and d["summary"]["tempo_estimate_bpm"] == pytest.approx(120, abs=1)
    d, code = _run(capsys, "session", "validate", str(session))
    assert code == 0 and d["ok"] and d["errors"] == []
    d, code = _run(capsys, "phase", str(session))
    assert code == 0 and d["ok"] and (proj / "phase.json").exists()
    d, code = _run(capsys, "slice", str(session), "--tracks", "kick-in", "kick-out", "--dry-run")
    assert code == 0 and d["ok"] and d["dry_run"] is True and d["hits"]["count"] == 12
    d, code = _run(capsys, "slice", str(session), "--tracks", "kick-in", "kick-out", "--instrument", "kick")
    assert code == 0 and d["ok"] and d["clips_per_track"] == {"kick-in": 12, "kick-out": 12}
    d, code = _run(capsys, "session", "set", str(session), "--track", "Snare Top", "--gain-db", "-2", "--relative", "--send", "reverb=-10")
    assert code == 0 and d["ok"] and len(d["changed"]) == 2
    d, code = _run(capsys, "render", str(session))
    assert code == 0 and d["ok"] and Path(d["mix"]).exists() and Path(d["mp3"]).exists()
    assert d["render"]["master"]["lufs"] == pytest.approx(-16.0, abs=0.3)
    d, code = _run(capsys, "check", str(session), "--no-plots")
    assert code == 0 and d["ok"] and "flags" in d
    d, code = _run(capsys, "export", str(session), "--daws", "reaper,dawproject")
    assert code == 0 and d["ok"] and set(d["daws"]) == {"reaper", "dawproject"} and (proj / "daw" / "export.json").exists()
    d, code = _run(capsys, "report", str(session))
    assert code == 0 and d["ok"] and (proj / "report.md").exists()
    text = (proj / "report.md").read_text()
    assert "## Tracks" in text and "## What needs a human" in text and "Snare Top" in text
    assert {"phase.json", "check.json", "daw/export.json"} <= set(d["read"]) <= {"inspect.json", "phase.json", "render.json", "check.json", "daw/export.json"}


def test_errors_are_json_with_exit_code_1(capsys, tmp_path):
    d, code = _run(capsys, "render", str(tmp_path / "nope.json"))
    assert code == 1 and d["ok"] is False and d["error"]["type"] == "usage" and "not found" in d["error"]["message"]
    session = {"schema_version": 1, "name": "x", "sample_rate": 48000, "pan_law": "0db", "tempo": None, "time_signature": [4, 4], "genre": None,
               "notes": [], "target_daw": None, "reference": None, "sources": {"a": {"path": "gone.wav", "sample_rate": 48000, "channels": 1, "frames": 10, "duration_s": 0.001, "subtype": "PCM_24"}},
               "tracks": [{"id": "a", "name": "A", "instrument": "kick", "group": "drums", "bus": "master", "clips": [{"source": "a", "source_start": 0.0, "length": 0.001, "position": 0.0, "fade_in": 0.0, "fade_out": 0.0}], "inserts": [], "gain_db": 0.0, "pan": 0.0}],
               "buses": [], "master": {"inserts": [], "gain_db": 0.0, "limiter": {"enabled": True}}, "render": {"target_lufs": -16}, "history": []}
    p = tmp_path / "session.json"
    p.write_text(json.dumps(session))
    d, code = _run(capsys, "render", str(p))
    assert code == 1 and d["ok"] is False and d["error"]["type"] == "session" and any("gone.wav" in e for e in d["error"]["errors"])


def test_compact_output_is_a_single_line(capsys, cli_project):
    root, stems = cli_project
    code = main(["inspect", str(stems / "Bass DI.wav"), "--compact"])
    out = capsys.readouterr().out
    assert code == 0 and out.count("\n") == 1 and json.loads(out)["ok"]


def test_set_validates_before_saving(capsys, tmp_path):
    root = tmp_path
    stems = synth.make_kit(root / "stems")
    code = main(["session", "init", str(stems), "--out", str(root / "song")])
    assert code == 0
    capsys.readouterr()
    session = root / "song" / "session.json"
    before = session.read_text()
    d, code = _run(capsys, "session", "set", str(session), "--track", "bass-di", "--insert", '{"type": "nonsense"}')
    assert code == 1 and d["ok"] is False
    assert session.read_text() == before, "a rejected edit changes nothing"


def test_set_relabels_a_track_sets_genre_and_bus_fader(capsys, tmp_path):
    root = tmp_path
    stems = synth.make_kit(root / "stems")
    code = main(["session", "init", str(stems), "--out", str(root / "song")])
    assert code == 0
    capsys.readouterr()
    session = root / "song" / "session.json"
    before = session.read_text()
    # An unknown instrument is refused and changes nothing.
    d, code = _run(capsys, "session", "set", str(session), "--track", "bass-di", "--instrument", "didgeridoo")
    assert code == 1 and d["ok"] is False and session.read_text() == before
    # A relabel moves the track's group with it, and does not touch fader or inserts.
    d, code = _run(capsys, "session", "set", str(session), "--track", "bass-di", "--instrument", "lead vocals", "--genre", "singer-songwriter", "--bus-gain", "reverb=-10")
    assert code == 0 and d["ok"] and len(d["changed"]) == 3
    s = json.loads(session.read_text())
    bass = next(t for t in s["tracks"] if t["id"] == "bass-di")
    assert bass["instrument"] == "lead_vocals" and bass["group"] == "vocals" and bass["bus"] == "master"
    old = next(t for t in json.loads(before)["tracks"] if t["id"] == "bass-di")
    assert bass["gain_db"] == old["gain_db"] and bass["inserts"] == old["inserts"]
    assert s["genre"] == "singer-songwriter"
    assert next(b for b in s["buses"] if b["id"] == "reverb")["gain_db"] == -10.0
    # A group set by hand is kept when the instrument changes.
    s["tracks"][[t["id"] for t in s["tracks"]].index("bass-di")]["group"] = "other"
    session.write_text(json.dumps(s))
    d, code = _run(capsys, "session", "set", str(session), "--track", "bass-di", "--instrument", "bass")
    assert code == 0
    bass = next(t for t in json.loads(session.read_text())["tracks"] if t["id"] == "bass-di")
    assert bass["instrument"] == "bass" and bass["group"] == "other"


def test_console_entry_point():
    out = subprocess.run([sys.executable, "-m", "roughmix", "--version"], capture_output=True, text=True)
    assert out.returncode == 0 and "roughmix" in out.stdout
