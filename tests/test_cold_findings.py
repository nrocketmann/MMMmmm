"""Regression tests for what the first cold test found.

A fresh agent, given nothing but the documentation and a real ten-track session,
produced a mix and a list of things that were wrong. Each test here is named for
one of them, so the same mistake cannot come back unnoticed.
"""

from __future__ import annotations

from pathlib import Path

import json

import numpy as np
import pytest
from scipy import signal

import synth

from roughmix import audio, dsp, effects, identify, loudness, session as S
from roughmix.render import render_session

SR = 48000


# ---------------------------------------------------------------------------
# File names
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("name, instrument", [
    ("05_ElecGtr1", "electric_guitar"), ("06_ElecGtr2", "electric_guitar"), ("08_LeadVox", "lead_vocals"),
    ("09_LeadVoxDT", "backing_vocals"), ("10_BackingVox", "backing_vocals"), ("07_Hammond", "organ"),
    ("KickIn", "kick"), ("SnareTop", "snare_top"), ("SnareBottom", "snare_bottom"), ("BassDI", "bass"),
    ("AcGtr", "acoustic_guitar"), ("HiHat", "hats"), ("LEADVOX", "lead_vocals"), ("KICK IN", "kick"),
    ("HammondB3", "organ"), ("B3", "organ"), ("Gtr1L", "electric_guitar"), ("lead vox", "lead_vocals"),
])
def test_glued_and_camel_case_stem_names_are_recognised(name, instrument):
    """Half of the practice session came back `unknown` because its names ran together ('ElecGtr1', 'LeadVox')."""
    assert identify.identify_from_name(name).instrument == instrument


def test_name_details_survive_glued_names():
    assert identify.identify_from_name("Gtr1L").qualifiers == ["L"] and identify.identify_from_name("Gtr1L").index == 1
    assert identify.identify_from_name("KickIn").qualifiers == ["in"]
    assert identify.identify_from_name("Mystery Thing").instrument == "unknown"
    assert identify.identify_from_name("LeadVoxDT").evidence[1].startswith("name contains 'dt'")


def test_a_vocal_double_is_a_backing_part_not_a_second_lead():
    assert identify.identify_from_name("LeadVoxDT").instrument == "backing_vocals"
    assert identify.identify_from_name("Vox Dbl").instrument == "backing_vocals"
    assert identify.identify_from_name("LeadVox").instrument == "lead_vocals"


@pytest.mark.parametrize("name, instrument, qualifiers, index", [
    ("03_SnareUp", "snare_top", ["top"], None), ("04_SnareDown", "snare_bottom", ["bottom"], None),
    ("Snare Top", "snare_top", ["top"], None), ("Under Snare", "snare_bottom", ["bottom"], None),
    ("09_ElecGtr1Mic1", "electric_guitar", ["mic1"], 1), ("10_ElecGtr1Mic2", "electric_guitar", ["mic2"], 1),
    ("05_LeadVox", "lead_vocals", [], None), ("06_ElecGtr1", "electric_guitar", [], 1), ("Tom 1", "tom", [], 1),
    ("Bass DI", "bass", ["di"], None), ("Bass Amp", "bass", ["amp"], None), ("KickIn", "kick", ["in"], None),
    ("Kick (Sub)(4)", "kick", ["sub"], 4), ("Kick (In)(4)", "kick", ["in"], 4),
])
def test_mic_words_and_instrument_numbers(name, instrument, qualifiers, index):
    """A 22-track session: '03_SnareUp' came back as a snare numbered 3, 'Gtr1 Mic2' as guitar 2, 'Bass DI' with no mic word."""
    r = identify.identify_from_name(name)
    assert (r.instrument, r.qualifiers, r.index) == (instrument, qualifiers, index)


# ---------------------------------------------------------------------------
# Audio: units
# ---------------------------------------------------------------------------

def _click_session(tmp_path: Path) -> tuple[dict, Path, np.ndarray]:
    """One track: a 20 ms decaying burst starting at 100 ms, so an onset time is exact."""
    stems = tmp_path / "stems"
    stems.mkdir()
    n = int(0.5 * SR)
    x = np.zeros((1, n), dtype=np.float32)
    on, ln = int(0.100 * SR), int(0.020 * SR)
    x[0, on:on + ln] = 0.5 * np.exp(-np.arange(ln) / (0.004 * SR)) * np.sin(2 * np.pi * 1000 * np.arange(ln) / SR)
    audio.write_wav(stems / "Click.wav", x, SR, "PCM_24")
    info = audio.probe(stems / "Click.wav")
    sess = S.new_session("click", SR)
    sess["sources"]["click"] = {"path": S.portable_path(stems / "Click.wav", tmp_path), "sample_rate": SR, "channels": 1,
                                "frames": info["frames"], "duration_s": info["duration_s"], "subtype": info["subtype"]}
    sess["tracks"].append({"id": "click", "name": "Click", "instrument": "percussion", "group": "drums", "bus": "master",
                           "clips": [{"source": "click", "source_start": 0.0, "length": info["duration_s"], "position": 0.0,
                                      "fade_in": 0.0, "fade_out": 0.0}], "inserts": [], "gain_db": 0.0, "pan": 0.0})
    sess["render"]["target_lufs"] = None
    sess["master"]["limiter"]["enabled"] = False
    p = tmp_path / "session.json"
    S.save_session(sess, p)
    session, base = S.load_session(p)
    return session, base, x


def _onset(x: np.ndarray, thr: float = 0.02) -> int:
    return int(np.argmax(np.abs(x).max(axis=0) > thr))


def _rendered_track(res, out_dir: Path, tid: str) -> np.ndarray:
    tr = next(t for t in res.tracks if t.id == tid)
    assert tr.stem, "render with write_stems=True"
    y, _ = audio.load(Path(out_dir) / tr.stem, SR)
    return y


def test_alignment_delay_is_milliseconds_in_the_render(tmp_path):
    """`--align-to` wrote 2.739 ms and the render delayed the snare by 2.739 seconds."""
    session, base, raw = _click_session(tmp_path)
    session["tracks"][0]["delay_ms"] = 2.5
    res = render_session(session, base, tmp_path / "out", write_stems=True, write_mp3=False)
    shifted = _onset(_rendered_track(res, tmp_path / "out", "click")) - _onset(raw)
    assert shifted == pytest.approx(round(0.0025 * SR), abs=1), f"the click moved {shifted / SR * 1000:.3f} ms, not 2.5 ms"
    assert res.duration_s == pytest.approx(0.5, abs=1e-3), "a 2.5 ms delay does not add a tail"


def test_the_delay_align_insert_is_milliseconds_too(tmp_path):
    session, base, raw = _click_session(tmp_path)
    session["tracks"][0]["inserts"] = [{"type": "delay_align", "time_ms": 2.5, "reason": "line up with the overheads"}]
    res = render_session(session, base, tmp_path / "out", write_stems=True, write_mp3=False)
    assert _onset(_rendered_track(res, tmp_path / "out", "click")) - _onset(raw) == pytest.approx(round(0.0025 * SR), abs=1)


def test_reverb_pre_delay_is_milliseconds_and_the_return_is_audible(tmp_path):
    """`session init` sets a 20 ms pre-delay; it became 20 seconds and the return rendered as digital silence."""
    session, base, raw = _click_session(tmp_path)
    session["tracks"][0]["sends"] = [{"bus": "reverb", "gain_db": 0.0, "reason": "space"}]
    session["buses"] = [{"id": "reverb", "name": "Reverb", "kind": "fx", "bus": "master", "gain_db": 0.0, "pan": 0.0,
                         "inserts": [{"type": "reverb", "size": 0.6, "damping": 0.4, "mix": 1.0, "width": 1.0, "predelay_ms": 20.0, "reason": "space"}]}]
    res = render_session(session, base, tmp_path / "out", write_stems=True, write_mp3=False, return_audio=True)
    bus = next(b for b in res.buses if b.id == "reverb")
    wet, _ = audio.load(Path(tmp_path / "out") / bus.stem, SR)
    assert dsp.peak_db(wet) > -40.0, f"the return is silent or nearly so ({dsp.peak_db(wet):.1f} dBFS)"
    assert bus.lufs_in_mix is not None and bus.lufs_in_mix > -60.0
    wet_onset = _onset(wet, 0.001) - _onset(raw)
    assert 18.0 <= wet_onset / SR * 1000 <= 80.0, "the wet signal starts after the pre-delay, not seconds later"
    # The mix carries the tail: energy where the dry track is already silent.
    mix = res.mix
    assert float(np.abs(mix[:, int(0.3 * SR):int(0.45 * SR)]).max()) > 1e-4
    # The pre-delay itself moves the wet signal by exactly its value in milliseconds.
    def wet_start(pre_ms: float) -> int:
        y = effects.make_reverb(0.6, 0.4, 1.0, 1.0, pre_ms, SR)(np.repeat(raw, 2, axis=0))
        return _onset(y, 0.1 * float(np.abs(y).max()))
    assert (wet_start(20.0) - wet_start(0.0)) / SR * 1000 == pytest.approx(20.0, abs=0.5)


def test_the_init_default_reverb_produces_a_return(tmp_path):
    """The exact insert `session init` writes, on a real send."""
    session, base, _ = _click_session(tmp_path)
    session["buses"] = [{"id": "reverb", "name": "Reverb", "kind": "fx", "bus": "master", "gain_db": -6.0, "pan": 0.0, "sends": [],
                         "inserts": [{"type": "highpass", "freq_hz": 200.0, "order": 2, "reason": "mud"},
                                     {"type": "reverb", "size": 0.6, "damping": 0.4, "mix": 1.0, "width": 1.0, "predelay_ms": 20.0, "reason": "space"}]}]
    session["tracks"][0]["sends"] = [{"bus": "reverb", "gain_db": -12.0, "reason": "space"}]
    res = render_session(session, base, tmp_path / "out", write_stems=True, write_mp3=False)
    bus = next(b for b in res.buses if b.id == "reverb")
    wet, _ = audio.load(Path(tmp_path / "out") / bus.stem, SR)
    assert dsp.peak_db(wet) > -50.0


# ---------------------------------------------------------------------------
# Audio: what the numbers mean
# ---------------------------------------------------------------------------

def test_compressor_gain_reduction_excludes_makeup_gain():
    """The reading was net of makeup, so 'set makeup to the average gain reduction' could never converge."""
    sr = 48000
    n = int(2.0 * sr)
    x = (0.25 * np.sin(2 * np.pi * 220 * np.arange(n) / sr) * (1.0 + 0.8 * (np.arange(n) // (sr // 2) % 2))).astype(np.float32)[None, :]
    base = {"type": "compressor", "threshold_db": -24, "ratio": 4, "attack_ms": 5, "release_ms": 60}
    out = []
    for makeup in (0.0, 6.0):
        stats: list = []
        effects.apply_inserts(x.copy(), [{**base, "makeup_db": makeup, "reason": "x"}], sr, None, stats)
        out.append(stats[-1])
    assert out[0]["gain_reduction_max_db"] > 3.0, "the compressor must be working for this test to mean anything"
    assert out[0]["gain_reduction_max_db"] == pytest.approx(out[1]["gain_reduction_max_db"], abs=0.05)
    assert out[0]["gain_reduction_mean_db"] == pytest.approx(out[1]["gain_reduction_mean_db"], abs=0.05)
    assert out[1]["level_change_db"] - out[0]["level_change_db"] == pytest.approx(6.0, abs=0.05)


# ---------------------------------------------------------------------------
# Phase: a snare's head and its wires
# ---------------------------------------------------------------------------

def _snare_mics(inverted: bool = False, sr: int = SR) -> tuple[np.ndarray, np.ndarray]:
    """Top and bottom mics of one snare, with the pattern a real one measured: the low thump reaches both
    alike, and the bottom's 125 and 250 Hz content is the wires answering a little later."""
    n = int(2.0 * sr)
    rng = np.random.default_rng(5)
    bands = {}
    for f in (63, 125, 250):
        x = np.zeros(n)
        for k in range(8):
            i, ln = int(k * 0.25 * sr), int(0.12 * sr)
            tt = np.arange(ln) / sr
            sos = signal.butter(2, [f * 0.88 / (sr / 2), f * 1.12 / (sr / 2)], btype="bandpass", output="sos")
            x[i:i + ln] += signal.sosfilt(sos, rng.normal(0, 1.0, ln + 2000))[2000:] * np.exp(-tt * 40)
        bands[f] = x

    def shifted(x, ms):
        return np.concatenate([np.zeros(int(sr * ms / 1000)), x])[:n]

    top = bands[63] + bands[125] + bands[250]
    bottom = 0.8 * bands[63] - shifted(bands[125], 2.0) - shifted(bands[250], 1.5)
    return top.astype(np.float32), (-bottom if inverted else bottom).astype(np.float32)


def _snare_session(tmp_path: Path, inverted: bool):
    from roughmix.session_init import build_session
    top, bottom = _snare_mics(inverted)
    oh = np.concatenate([np.zeros(int(SR * 0.004)), top])[:top.size]
    stems = tmp_path / "stems"
    stems.mkdir()
    for name, x in (("Snare Top", top), ("Snare Bottom", bottom), ("OH", oh)):
        audio.write_wav(stems / f"{name}.wav", x[None, :], SR, "PCM_24")
    build_session(stems, tmp_path / "s.json", crude=False)
    return S.load_session(tmp_path / "s.json")


def test_a_snare_bottom_in_polarity_is_not_mistaken_for_an_inverted_one(tmp_path):
    """`phase --apply-polarity` inverted the snare bottom of a real 22-track session. Top and bottom correlated
    negatively 2 ms apart, but at zero they agreed in every low band (+0.56, +0.79, +0.67), and the flip took
    the low-frequency sum from 1.4 times the parts down to 0.6."""
    from roughmix.analyze import phase
    top, bottom = _snare_mics()
    m = phase.measure_pair(top, bottom, SR)
    assert m["correlation_at_best_delay"] < -0.5 and m["correlation_at_zero"] > 0.25, "the misleading reading is reproduced"
    assert m["verdict"] == "delay" and m["polarity_ambiguous"] and m["lag_artefact"] and m["actions"] == []
    low = signal.butter(4, 250 / (SR / 2), btype="low", output="sos")

    def lf(x):
        return float(np.mean(signal.sosfilt(low, x.astype(np.float64)) ** 2))

    assert lf(top + bottom) > lf(top) + lf(bottom) > lf(top - bottom), "as recorded the lows add; flipped, they cancel"
    # In a session, with an overhead 4 ms away: nothing is flipped and nothing is left in doubt.
    session, base = _snare_session(tmp_path, inverted=False)
    changed, conflicts = phase.apply_polarity(session, phase.analyse_phase(session, base))
    assert changed == [] and conflicts == []
    # And the pair's delay, being an artefact, is not used to align anything.
    report = phase.analyse_phase(session, base)
    applied, skipped = phase.align_to(session, report["pairs"], "snare-top")
    assert applied == [] and any("not an arrival offset" in s for s in skipped)


def _late_layer_session(tmp_path: Path, late_ms: float = 7.336):
    """A kick mic and a triggered sub tone that answers it ``late_ms`` later: one click each."""
    from roughmix.session_init import build_session
    stems = tmp_path / "stems"
    stems.mkdir()
    n = int(0.5 * SR)
    def click(at_ms):
        x = np.zeros((1, n), dtype=np.float32)
        on, ln = int(at_ms * SR / 1000.0), int(0.020 * SR)
        x[0, on:on + ln] = 0.5 * np.exp(-np.arange(ln) / (0.004 * SR)) * np.sin(2 * np.pi * 1000 * np.arange(ln) / SR)
        return x
    audio.write_wav(stems / "Kick In.wav", click(100.0), SR, "PCM_24")
    audio.write_wav(stems / "Kick Sub.wav", click(100.0 + late_ms), SR, "PCM_24")
    build_session(stems, tmp_path / "s.json", crude=False)
    return S.load_session(tmp_path / "s.json")


def test_a_triggered_sub_layer_is_advanced_onto_the_kick(tmp_path):
    """A real session had a triggered 53 Hz sub tone arriving a constant 7.3 ms after the kick mic. `--align-to`
    can only delay, the fresh agent left the pair 7.3 ms apart ("uncorrelated, so no cancellation"), and the low
    end of the kick summed to 0.98x the two tracks; aligned it sums to 1.42x."""
    from roughmix.analyze import phase
    from roughmix.session_init import build_session
    session, base = _late_layer_session(tmp_path)
    by = {t["id"]: t for t in session["tracks"]}
    assert by["kick-sub"]["qualifiers"] == ["sub"] and by["kick-in"]["qualifiers"] == ["in"]
    report = phase.analyse_phase(session, base)
    pair = next(p for p in report["pairs"] if {p["a"], p["b"]} == {"kick-in", "kick-sub"})
    assert pair["verdict"] == "delay" and pair["delay_ms"] == pytest.approx(7.336, abs=0.05)
    advice = [a for a in pair["actions"] if a["action"] == "advance"]
    assert advice and advice[0]["track"] == "kick-sub" and "advance-ms 7.33" in advice[0]["note"]
    applied, skipped = phase.align_to(session, report["pairs"], "kick-in")
    assert applied == [] and any("--advance-ms 7.33" in s for s in skipped)
    # the edit itself: the click of the sub lands where the kick's does
    before = _onset(_rendered_track(render_session(session, base, out_dir=tmp_path / "r0", write_stems=True, return_audio=True), tmp_path / "r0", "kick-sub"))
    assert S.advance_track(session, by["kick-sub"], 7.336, "triggered sub tone: its latency, measured with `phase`") .startswith("advanced 7.336 ms")
    assert by["kick-sub"]["clips"][0]["source_start"] == pytest.approx(0.007336) and by["kick-sub"]["reason"].startswith("triggered sub tone")
    assert by["kick-sub"]["advance_ms"] == 7.336
    res = render_session(session, base, out_dir=tmp_path / "r1", write_stems=True, return_audio=True)
    assert _onset(_rendered_track(res, tmp_path / "r1", "kick-in")) == _onset(_rendered_track(res, tmp_path / "r1", "kick-sub"))
    # after it, the pair reads aligned
    pair = next(p for p in phase.analyse_phase(session, base)["pairs"] if {p["a"], p["b"]} == {"kick-in", "kick-sub"})
    assert pair["verdict"] == "aligned" and pair["delay_ms"] == pytest.approx(0.0, abs=0.05)
    # an existing delay is given back before anything is skipped, and too large a move is refused
    by["kick-sub"]["delay_ms"] = 3.0
    assert "3.000 ms of it from its delay" in S.advance_track(session, by["kick-sub"], 5.0) and by["kick-sub"]["delay_ms"] == 0.0
    with pytest.raises(S.SessionError):
        S.advance_track(session, by["kick-sub"], 900.0)


def test_a_triggered_sub_layer_shares_the_kick_s_loudness(capsys, tmp_path):
    stems = _tone_folder(tmp_path, ["Kick In", "Kick Sub", "Lead Vox"])
    proj = tmp_path / "song"
    d, code = _run(capsys, "session", "init", str(stems), "--out", str(proj), "--compact")
    assert code == 0, d
    by = {t["id"]: t for t in json.loads((proj / "session.json").read_text())["tracks"]}
    assert "2 captures of one instrument share its loudness" in by["kick-sub"]["gain_reason"] and "captures" not in by["lead-vox"]["gain_reason"]


def test_a_limiter_keeps_a_mono_track_mono(tmp_path):
    """A fresh agent put a limiter on the bass and read that the stem had got 2.97 dB louder with no makeup gain.
    The insert had turned the mono track into a stereo pair, which the loudness meter sums."""
    rng = np.random.default_rng(1)
    n = SR * 4
    env = np.repeat(rng.uniform(0.05, 1.0, 80), n // 80)
    x = (rng.normal(0, 1, n) * env).astype(np.float32)[None, :] * 0.5
    stats = []
    y = effects.apply_inserts(x, [{"type": "limiter", "ceiling_dbtp": -3.0, "release_ms": 100.0, "reason": "peaks"}], SR, 120.0, stats)
    assert y.shape == x.shape and float(20 * np.log10(np.abs(y).max())) <= -2.99
    assert loudness.integrated_loudness(y, SR) - loudness.integrated_loudness(x, SR) == pytest.approx(stats[0]["level_change_db"], abs=0.3)
    assert loudness.integrated_loudness(y, SR) < loudness.integrated_loudness(x, SR), "a limiter only takes level away"
    st = np.stack([x[0], x[0] * 0.5])      # a real stereo track keeps two channels
    assert effects.apply_inserts(st, [{"type": "limiter", "ceiling_dbtp": -3.0, "reason": "peaks"}], SR).shape == st.shape


def test_an_oh_file_is_overheads_without_a_stale_hi_hat_warning(capsys, tmp_path):
    """A Logic export named `OH(4)` came back labelled overheads and, in the same answer, 'named as hi-hat but only 8%
    of its energy is where a hat's should be'; `inspect` counted it as a hat."""
    stems = tmp_path / "stems"
    stems.mkdir()
    rng = np.random.default_rng(4)
    n = SR * 3
    dark = rng.normal(0, 0.2, (2, n)).astype(np.float32)      # a stereo overhead pair: mostly low and mid, little top
    from scipy import signal as _s
    dark = _s.sosfilt(_s.butter(4, 3000 / (SR / 2), btype="low", output="sos"), dark, axis=1).astype(np.float32)
    audio.write_wav(stems / "OH(4).wav", dark, SR, "PCM_24")
    audio.write_wav(stems / "Kick In.wav", dark[:1, :] * 0.5, SR, "PCM_24")
    proj = tmp_path / "song"
    d, code = _run(capsys, "session", "init", str(stems), "--out", str(proj), "--compact")
    assert code == 0 and {t["id"]: t["instrument"] for t in d["tracks"]}["oh-4"] == "overheads"
    assert not any("hi-hat" in w for w in d.get("warnings", [])), d.get("warnings")
    d, code = _run(capsys, "inspect", str(stems), "--out", str(proj / "inspect.json"), "--compact")
    assert code == 0 and d["summary"]["instruments"] == {"overheads": 1, "kick": 1}
    assert not any("hi-hat" in p["message"] for p in d["summary"]["problems"])
    session = json.loads((proj / "session.json").read_text())
    session["tracks"][0]["instrument"] = "tom"
    (proj / "session.json").write_text(json.dumps(session))
    d, code = _run(capsys, "inspect", str(stems), "--session", str(proj), "--compact")
    first = next(t for t in session["tracks"] if t["id"] == "oh-4")
    assert code == 0 and d["summary"]["instruments"].get("tom" if first["instrument"] == "tom" else "overheads") == 1


def test_advance_ms_from_the_command_line(capsys, tmp_path):
    from roughmix.session_init import build_session
    session, base = _late_layer_session(tmp_path)
    sp = tmp_path / "s.json"
    d, code = _run(capsys, "session", "set", str(sp), "--track", "kick-sub", "--advance-ms", "7.336", "--reason", "the sub tone is triggered and late", "--compact")
    assert code == 0 and "advanced 7.336 ms" in d["changed"][0], d
    t = S.track_by_id(S.load_session(sp)[0], "kick-sub")
    assert t["reason"] == "the sub tone is triggered and late" and t["clips"][0]["source_start"] == pytest.approx(0.007336)
    d, code = _run(capsys, "session", "set", str(sp), "--track", "kick-sub", "--advance-ms", "900", "--compact")
    assert code == 1 and "cannot advance" in d["error"]["message"]


@pytest.mark.parametrize("name, instrument, qualifiers", [
    ("Kick (Sub)", "kick", ["sub"]), ("Kick Sub", "kick", ["sub"]), ("Sub Kick", "kick", ["sub"]), ("Kick Trig", "kick", ["trig"]),
    ("Snare Sample", "snare", ["sample"]), ("Kick (In)", "kick", ["in"]), ("Sub Bass", "bass", []), ("Sub", "bass", []),
])
def test_triggered_layers_are_marked_on_drums_only(name, instrument, qualifiers):
    r = identify.identify_from_name(name)
    assert (r.instrument, r.qualifiers) == (instrument, qualifiers)


def test_a_snare_bottom_that_is_inverted_is_still_flipped(tmp_path):
    """The same mics with the bottom really inverted: the positive correlation 2 ms apart must not hide it."""
    from roughmix.analyze import phase
    top, bottom = _snare_mics(inverted=True)
    m = phase.measure_pair(top, bottom, SR)
    assert m["verdict"] == "delay+polarity" and m["lag_artefact"] and m["actions"] == [{"action": "polarity", "note": "flip the polarity of one of the two mics"}]
    session, base = _snare_session(tmp_path, inverted=True)
    changed, _ = phase.apply_polarity(session, phase.analyse_phase(session, base))
    assert changed == ["snare-bottom"]


# ---------------------------------------------------------------------------
# Command line
# ---------------------------------------------------------------------------

def _run(capsys, *argv):
    from roughmix.cli import main
    code = main(list(argv))
    out = capsys.readouterr()
    return json.loads(out.out), code


@pytest.fixture(scope="module")
def kit(tmp_path_factory):
    root = tmp_path_factory.mktemp("cold")
    return root, synth.make_kit(root / "stems")


def test_rules_lookup_understands_quoted_words_underscores_and_repeated_ids(capsys):
    """Every query the cold agent tried came back empty or short."""
    d, code = _run(capsys, "rules", "guitars pan", "--compact")
    assert code == 0 and d["count"] >= 3 and d["rules"][0]["id"] == "static-balance-before-processing"
    d, code = _run(capsys, "rules", "snare bleed gate", "--compact")
    assert d["count"] == 4 and "match" not in d
    d, code = _run(capsys, "rules", "--applies-to", "electric_guitar", "--compact")
    assert code == 0 and d["count"] >= 4 and "overdriven-guitar-harshness" in {r["id"] for r in d["rules"]}
    d, code = _run(capsys, "rules", "--id", "balance-vocal-on-top", "--id", "duck-midrange-under-vocal", "--compact")
    assert {r["id"] for r in d["rules"]} == {"balance-vocal-on-top", "duck-midrange-under-vocal"}
    d, code = _run(capsys, "rules", "--starting-points", "lead_vocals", "--limit", "0", "--compact")
    pt = d["starting_points"]["lead_vocals"]
    assert pt["reference_stem_lufs"] == -20.0 and pt["target_stem_lufs"] == -20.0 and "gain_db" in d["starting_points_formula"]


def test_init_keeps_the_users_notes(capsys, tmp_path):
    """`session init --notes "vocals up front"` was silently dropped."""
    stems = synth.make_kit(tmp_path / "stems")
    d, code = _run(capsys, "session", "init", str(stems), "--out", str(tmp_path / "song"), "--notes", "vocals up front", "--compact")
    assert code == 0
    assert json.loads((tmp_path / "song" / "session.json").read_text())["notes"] == ["vocals up front"]


def test_glued_stem_names_identify_at_init(capsys, tmp_path):
    """The practice session's names, end to end through `session init`."""
    stems = tmp_path / "stems"
    stems.mkdir()
    import soundfile as sf
    for name in ("01_Kick", "05_ElecGtr1", "08_LeadVox", "09_LeadVoxDT", "10_BackingVox"):
        sf.write(str(stems / f"{name}.wav"), np.zeros((22050, 1), dtype=np.float32), 44100, subtype="PCM_24")
    # give each a little sound so the loudness can be measured
    for f in sorted(stems.glob("*.wav")):
        x, sr = sf.read(str(f), dtype="float32", always_2d=True)
        x[:] = (0.2 * np.sin(2 * np.pi * 440 * np.arange(x.shape[0]) / sr))[:, None]
        sf.write(str(f), x, sr, subtype="PCM_24")
    d, code = _run(capsys, "session", "init", str(stems), "--out", str(tmp_path / "song"), "--compact")
    assert code == 0
    got = {t["name"]: t["instrument"] for t in d["tracks"]}
    assert got == {"01 Kick": "kick", "05 Elec Gtr1": "electric_guitar", "08 Lead Vox": "lead_vocals",
                   "09 Lead Vox DT": "backing_vocals", "10 Backing Vox": "backing_vocals"}
    assert d["questions"] == [], "nothing left to ask about"


def test_a_relabel_can_apply_the_starting_point_and_says_what_it_did(capsys, kit):
    """The agent had to infer the reference level and compute five faders by hand."""
    from roughmix import session as S
    root, stems = kit
    proj = root / "relabel"
    _run(capsys, "session", "init", str(stems), "--out", str(proj), "--compact")
    sp = proj / "session.json"
    before = json.loads(sp.read_text())
    track = next(t for t in before["tracks"] if t["id"] == "ac-gtr")
    d, code = _run(capsys, "session", "set", str(sp), "--track", "ac-gtr", "--instrument", "lead_vocals", "--starting-point",
                   "--reason", "the file is the second lead vocal, says the user", "--compact")
    assert code == 0, d
    after = next(t for t in json.loads(sp.read_text())["tracks"] if t["id"] == "ac-gtr")
    assert after["instrument"] == "lead_vocals" and after["group"] == "vocals"
    assert after["gain_reason"].startswith("starting point: lead_vocals stem at about -20 LUFS")
    assert after["evidence"][0].startswith("labelled as lead_vocals") and "second lead vocal" in after["evidence"][0]
    assert any(i["type"] == "highpass" and i["freq_hz"] == 90.0 for i in after["inserts"])
    assert after["sends"] == [{"bus": "reverb", "gain_db": -12.0, "reason": "starting point send for lead_vocals (rules.yaml)"}]
    assert any("starting point applied" in c for c in d["changed"])
    assert after["gain_db"] != pytest.approx(track["gain_db"]), "a vocal sits higher than an acoustic guitar"


def test_set_records_why_it_changed_a_fader(capsys, kit):
    """The report kept saying 'starting point: unknown stem' after the agent had set the fader by hand."""
    root, stems = kit
    proj = root / "reason"
    _run(capsys, "session", "init", str(stems), "--out", str(proj), "--compact")
    sp = proj / "session.json"
    d, code = _run(capsys, "session", "set", str(sp), "--track", "snare-top", "--gain-db", "-3", "--relative",
                   "--pan", "0.2", "--reason", "snare too loud and left of centre, says the user", "--compact")
    assert code == 0 and len(d["changed"]) == 2
    t = next(t for t in json.loads(sp.read_text())["tracks"] if t["id"] == "snare-top")
    assert t["gain_reason"] == "snare too loud and left of centre, says the user" and t["pan_reason"] == t["gain_reason"]


# ---------------------------------------------------------------------------
# Starting balance: one instrument, several captures
# ---------------------------------------------------------------------------

def _tone_folder(root: Path, names: list[str], sr: int = 44100) -> Path:
    """One short mono WAV per name, each at its own frequency, so every stem can be measured."""
    stems = root / "stems"
    stems.mkdir()
    t = np.arange(sr) / sr
    for i, name in enumerate(names):
        x = (0.3 * np.sin(2 * np.pi * (110 + 40 * i) * t) * np.hanning(sr)).astype(np.float32)
        audio.write_wav(stems / f"{name}.wav", x[None, :], sr, "PCM_24")
    return stems


def _stem_lufs(path: Path) -> float:
    x, sr = audio.load(Path(path))
    return loudness.integrated_loudness(x, sr)


def test_captures_of_one_instrument_share_its_loudness(capsys, tmp_path):
    """Two kick mics, a DI and an amp, and a guitar with two mics each took the whole instrument's level,
    so the drums were the loudest group and eight guitar mics were four times one guitar."""
    from roughmix import knowledge
    names = ["Kick In", "Kick Out", "Bass DI", "Bass Amp", "Gtr 1 Mic 1", "Gtr 1 Mic 2", "Gtr 2", "Lead Vox"]
    stems = _tone_folder(tmp_path, names)
    proj = tmp_path / "song"
    d, code = _run(capsys, "session", "init", str(stems), "--out", str(proj), "--compact")
    assert code == 0, d
    session = json.loads((proj / "session.json").read_text())
    tracks = {t["id"]: t for t in session["tracks"]}
    sp = knowledge.StartingPoints(knowledge.load_rules())

    def landed(tid: str) -> float:      # loudness after the fader and the high-pass
        t = tracks[tid]
        source = session["sources"][t["clips"][0]["source"]]
        x, sr = audio.load(proj / source["path"])
        y = effects.apply_inserts(x, t["inserts"], sr, 120.0, []) * dsp.db_to_lin(t["gain_db"])
        return loudness.integrated_loudness(y, sr)

    kick_target = sp.base_lufs + sp.level_offset("kick")[0]
    assert landed("kick-in") == pytest.approx(kick_target - 3.0, abs=0.3) and landed("kick-out") == pytest.approx(kick_target - 3.0, abs=0.3)
    assert "2 captures of one instrument share its loudness" in tracks["kick-in"]["gain_reason"]
    assert landed("bass-di") == pytest.approx(sp.base_lufs + sp.level_offset("bass")[0] - 3.0, abs=0.3)
    assert landed("bass-amp") == pytest.approx(sp.base_lufs + sp.level_offset("bass")[0] - 3.0, abs=0.3)
    gtr = sp.base_lufs + sp.level_offset("electric_guitar")[0]
    assert landed("gtr-1-mic-1") == pytest.approx(gtr - 3.0, abs=0.3) and landed("gtr-1-mic-2") == pytest.approx(gtr - 3.0, abs=0.3)
    assert landed("gtr-2") == pytest.approx(gtr, abs=0.3) and "captures" not in tracks["gtr-2"]["gain_reason"]
    assert landed("lead-vox") == pytest.approx(sp.base_lufs, abs=0.3)
    # Both kick mics together are one kick at the kick's level.
    x_in, sr = audio.load(stems / "Kick In.wav")
    x_out, _ = audio.load(stems / "Kick Out.wav")
    y = x_in * dsp.db_to_lin(tracks["kick-in"]["gain_db"]) + x_out * dsp.db_to_lin(tracks["kick-out"]["gain_db"])
    assert loudness.integrated_loudness(y, sr) == pytest.approx(kick_target, abs=0.5)


def test_two_mics_of_one_guitar_are_not_spread_like_a_double(capsys, tmp_path):
    from roughmix import knowledge
    start = knowledge.StartingPoints(knowledge.load_rules()).pan("electric_guitar") or 0.0
    for names, spread in ((["Gtr 1 Mic 1", "Gtr 1 Mic 2", "Lead Vox"], False), (["Gtr 1", "Gtr 2", "Lead Vox"], True)):
        root = tmp_path / names[0].replace(" ", "-")
        root.mkdir()
        stems = _tone_folder(root, names)
        proj = root / "song"
        d, code = _run(capsys, "session", "init", str(stems), "--out", str(proj), "--compact")
        assert code == 0, d
        pans = sorted(t["pan"] for t in json.loads((proj / "session.json").read_text())["tracks"] if t["instrument"] == "electric_guitar")
        assert pans == ([-0.7, 0.7] if spread else [start, start]), names


def test_several_doubled_parts_are_spread_and_their_mics_stay_together(capsys, tmp_path):
    """Four guitars with two mics each and five backing vocals all sat in the centre: against the engineer's
    mix of the same song the rough mix was 7 to 13 dB narrower in every band."""
    names = [f"Gtr {g} Mic {m}" for g in (1, 2, 3, 4) for m in (1, 2)] + [f"BV{i}" for i in range(1, 6)] + ["Lead Vox"]
    stems = _tone_folder(tmp_path, names)
    proj = tmp_path / "song"
    d, code = _run(capsys, "session", "init", str(stems), "--out", str(proj), "--compact")
    assert code == 0, d
    tracks = json.loads((proj / "session.json").read_text())["tracks"]
    by = {t["id"]: t for t in tracks}
    guitars = [by[f"gtr-{g}-mic-1"]["pan"] for g in (1, 2, 3, 4)]
    assert guitars == [-0.7, -0.23, 0.23, 0.7]
    assert all(by[f"gtr-{g}-mic-2"]["pan"] == by[f"gtr-{g}-mic-1"]["pan"] for g in (1, 2, 3, 4)), "a guitar's two mics stay together"
    assert [by[f"bv{i}"]["pan"] for i in range(1, 6)] == [-0.7, -0.35, 0.0, 0.35, 0.7]
    assert by["lead-vox"]["pan"] == 0.0 and by["gtr-1-mic-1"]["pan_reason"] == "4 electric guitars: spread across the stereo field (starting point)"


def test_the_published_mix_comparison_finds_the_excerpt():
    """The published mix of a practice song is the whole song and the stems are an excerpt: the comparison
    script has to find where the excerpt sits before it compares band groups."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("compare_published", Path(__file__).resolve().parents[1] / "scripts" / "compare_published.py")
    cp = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cp)
    rng = np.random.default_rng(9)
    sr = int(cp.SR)
    excerpt = np.zeros((1, int(6.0 * sr)), dtype=np.float32)          # hits at jittered times: nothing repeats
    for t in rng.uniform(0.1, 5.8, 40):
        i = int(t * sr)
        excerpt[0, i:i + 400] += rng.normal(0, 0.5, 400) * np.exp(-np.arange(400) / 60)
    before = rng.normal(0, 0.05, (1, int(31.37 * sr))).astype(np.float32)
    full = np.concatenate([before, excerpt * 0.3, rng.normal(0, 0.05, (1, int(20 * sr))).astype(np.float32)], axis=1)
    offset, r, rivals = cp.find_offset(excerpt, full)
    assert offset == pytest.approx(31.37, abs=0.03) and r > 0.5
    assert all(c < r - 0.2 for _, c in rivals), "a jittered pattern has no near rival"


def test_a_relabelled_capture_keeps_its_share(capsys, kit):
    root, stems = kit
    proj = root / "share"
    _run(capsys, "session", "init", str(stems), "--out", str(proj), "--compact")
    sp = proj / "session.json"
    d, code = _run(capsys, "session", "set", str(sp), "--track", "kick-out", "--instrument", "kick", "--starting-point",
                   "--reason", "it is the kick's outside mic", "--compact")
    assert code == 0, d
    t = next(t for t in json.loads(sp.read_text())["tracks"] if t["id"] == "kick-out")
    assert "2 captures of one instrument share its loudness" in t["gain_reason"]


def test_check_flags_a_return_that_renders_silence(tmp_path):
    """The reverb return was digital zero and `check` said nothing."""
    from roughmix.check.check import check as run_check
    session, base, _ = _click_session(tmp_path)
    session["tracks"][0]["sends"] = [{"bus": "reverb", "gain_db": -12.0, "reason": "space"}]
    session["buses"] = [{"id": "reverb", "name": "Reverb", "kind": "fx", "bus": "master", "gain_db": 0.0, "pan": 0.0,
                         "inserts": [{"type": "gate", "threshold_db": -1, "ratio": 100, "reason": "never opens"}]}]
    p = tmp_path / "session.json"
    S.save_session(session, p)
    flags = [f for f in run_check(p, make_plots=False)["flags"] if f["code"] == "silent_return"]
    assert flags and flags[0]["level"] == "error" and "Reverb" in flags[0]["message"] and flags[0]["senders"] == ["Click"]
    session["buses"][0]["inserts"] = [{"type": "reverb", "size": 0.6, "damping": 0.4, "mix": 1.0, "width": 1.0, "predelay_ms": 20.0, "reason": "space"}]
    S.save_session(session, p)
    assert not [f for f in run_check(p, make_plots=False)["flags"] if f["code"] == "silent_return"]


def test_report_does_not_call_an_agent_label_a_guess_from_sound(capsys, kit):
    """The report said a track relabelled by the agent was 'identified from its sound', and kept asking the answered question."""
    root, stems = kit
    proj = root / "report"
    _run(capsys, "session", "init", str(stems), "--out", str(proj), "--compact")
    sp = proj / "session.json"
    _run(capsys, "inspect", str(stems), "--out", str(proj / "inspect.json"), "--compact")
    _run(capsys, "session", "set", str(sp), "--track", "ac-gtr", "--instrument", "acoustic_guitar", "--starting-point", "--reason", "it is the acoustic guitar", "--compact")
    _run(capsys, "render", str(sp), "--compact")
    _run(capsys, "check", str(sp), "--no-plots", "--compact")
    d, code = _run(capsys, "report", str(sp), "--compact")
    assert code == 0
    text = (proj / "report.md").read_text()
    assert "was labelled as acoustic guitar by the agent" in text and "from its sound, not its name" not in text.split("Ac Gtr")[1][:300]
