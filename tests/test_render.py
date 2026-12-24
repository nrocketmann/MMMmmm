"""Acceptance checks for the render engine, straight from the plan."""

from __future__ import annotations

import hashlib
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from roughmix import audio, dsp, session as S
from roughmix.render import RenderError, render_session

import synth


def _sha(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


@pytest.fixture(scope="module")
def plain(tmp_path_factory):
    root = tmp_path_factory.mktemp("plain")
    stems = synth.make_kit(root / "stems")
    session, base = synth.plain_session(stems, root / "proj")
    return session, base, stems


def test_render_equals_the_plain_sum_of_the_stems(plain):
    """No effects, no faders: the mix must be the plain sum, sample for sample (below -90 dBFS)."""
    session, base, stems = plain
    res = render_session(session, base, base / "out", return_audio=True)
    expected = np.zeros((2, int(synth.DUR * synth.SR)), dtype=np.float64)
    for f in audio.find_audio_files(stems):
        x, _ = audio.load(f, synth.SR)
        expected += dsp.to_stereo(x).astype(np.float64)
    n = min(res.mix.shape[1], expected.shape[1])
    worst = float(np.abs(res.mix[:, :n].astype(np.float64) - expected[:, :n]).max())
    assert 20 * np.log10(worst + 1e-30) < -90.0
    assert res.mix.shape[1] == expected.shape[1], "no tail when nothing has a tail"


def test_render_is_deterministic(plain):
    session, base, _ = plain
    out = base
    a = render_session(session, base, out / "d1", return_audio=True)
    b = render_session(session, base, out / "d2", return_audio=True)
    assert np.array_equal(a.mix, b.mix)
    assert _sha(a.mix_path) == _sha(b.mix_path), "mix.wav is byte-identical"
    assert _sha(a.mp3_path) == _sha(b.mp3_path), "mix.mp3 is byte-identical"


def test_defaults_hit_the_target_loudness_and_never_exceed_the_ceiling(plain):
    session, base, _ = plain
    session["render"]["target_lufs"] = -16.0
    session["master"]["limiter"]["enabled"] = True
    res = render_session(session, base, base / "norm")
    assert res.master.lufs == pytest.approx(-16.0, abs=0.3)
    assert res.master.true_peak_dbtp <= -1.0
    assert res.master.clipped_samples == 0
    info = audio.probe(res.mix_path)
    assert info["subtype"] == "FLOAT" and info["bit_depth"] == 32
    assert Path(res.mp3_path).exists() and Path(res.mp3_path).stat().st_size > 10_000
    y, sr = sf.read(res.mp3_path, dtype="float32", always_2d=True)
    assert sr == synth.SR and y.shape[1] == 2


def test_sources_are_never_modified(plain):
    session, base, stems = plain
    files = audio.find_audio_files(stems)
    before = {f.name: (_sha(f), f.stat().st_mtime_ns, f.stat().st_size) for f in files}
    render_session(session, base, base / "s1")
    session["render"]["target_lufs"] = -16.0
    session["master"]["limiter"]["enabled"] = True
    render_session(session, base, base / "s2")
    after = {f.name: (_sha(f), f.stat().st_mtime_ns, f.stat().st_size) for f in files}
    assert before == after
    assert sorted(p.name for p in stems.iterdir()) == sorted(f.name for f in files), "nothing is written into the stems folder"


def test_stems_processed_are_post_effects_pre_fader(tmp_path):
    stems = synth.make_kit(tmp_path / "stems")
    session, base = synth.plain_session(stems, tmp_path / "proj")
    bass = S.track_by_id(session, "bass-di")
    bass["inserts"] = [{"type": "gain", "gain_db": 6.0, "reason": "louder"}]
    bass["gain_db"] = -20.0
    session["render"]["stem_subtype"] = "PCM_24"
    res = render_session(session, base, tmp_path / "out")
    assert len(list((tmp_path / "out" / "stems_processed").glob("*.wav"))) == len(session["tracks"])
    assert audio.probe(tmp_path / "out" / "stems_processed" / "bass-di.wav")["subtype"] == "PCM_24"
    stem, _ = audio.load(tmp_path / "out" / next(t for t in res.tracks if t.id == "bass-di").stem)
    raw, _ = audio.load(stems / "Bass DI.wav")
    assert dsp.rms_db(stem) == pytest.approx(dsp.rms_db(raw) + 6.0, abs=0.05), "the stem carries the insert, not the fader"


def test_mute_and_solo(tmp_path):
    stems = synth.make_kit(tmp_path / "stems")
    session, base = synth.plain_session(stems, tmp_path / "proj")
    by = {t["id"]: t for t in session["tracks"]}
    by["ac-gtr"]["mute"] = True
    res = render_session(session, base, tmp_path / "muted", return_audio=True, write_mp3=False)
    assert next(t for t in res.tracks if t.id == "ac-gtr").muted is True
    for tid in ("kick-in", "kick-out", "snare-top", "snare-bottom", "bass-di", "lead-vox"):
        by[tid]["mute"] = True
    only_gtr_folder = tmp_path / "only"
    by["ac-gtr"]["mute"] = False
    for t in session["tracks"]:
        t["mute"] = t["id"] != "ac-gtr"
    res = render_session(session, base, only_gtr_folder, return_audio=True, write_mp3=False)
    gtr, _ = audio.load(stems / "Ac Gtr.wav")
    diff = float(np.abs(res.mix[:, : gtr.shape[1]] - gtr).max())
    assert 20 * np.log10(diff + 1e-30) < -90.0, "only the un-muted track is in the mix"
    for t in session["tracks"]:
        t["mute"] = False
    for t in session["tracks"]:
        t["solo"] = t["id"] == "bass-di"
    solo = render_session(session, base, tmp_path / "solo", return_audio=True, write_mp3=False)
    bass, _ = audio.load(stems / "Bass DI.wav")
    diff = float(np.abs(solo.mix[:, : bass.shape[1]] - dsp.to_stereo(bass)).max())
    assert 20 * np.log10(diff + 1e-30) < -90.0, "solo leaves the bass alone in the mix"


def test_buses_sends_and_tail(tmp_path):
    stems = synth.make_kit(tmp_path / "stems")
    session, base = synth.plain_session(stems, tmp_path / "proj")
    by = {t["id"]: t for t in session["tracks"]}
    by["lead-vox"]["sends"] = [{"bus": "reverb", "gain_db": 0.0, "reason": "space"}]
    session["buses"] = [
        {"id": "reverb", "name": "Reverb", "kind": "fx", "bus": "master", "inserts": [{"type": "reverb", "size": 0.7, "damping": 0.5, "mix": 1.0, "reason": "space"}],
         "gain_db": 0.0, "pan": 0.0},
        {"id": "drums", "name": "Drums", "kind": "group", "bus": "master", "inserts": [], "gain_db": -6.0, "pan": 0.0},
    ]
    for k in ("kick-in", "kick-out", "snare-top", "snare-bottom"):
        by[k]["bus"] = "drums"
    res = render_session(session, base, tmp_path / "out", return_audio=True, write_mp3=False)
    assert res.duration_s == pytest.approx(synth.DUR + 1.0, abs=1e-3), "a reverb adds the tail"
    assert next(b for b in res.buses if b.id == "reverb").lufs_in_mix is not None
    kick = next(t for t in res.tracks if t.id == "kick-in")
    # A centred mono track reaches the bus unchanged (+3 LU is just mono measured again as two channels);
    # the -6 dB lives on the bus, so it is not in the track numbers.
    assert kick.lufs_in_mix == pytest.approx(kick.lufs_post_fader + 3.0, abs=0.05)
    assert next(b for b in res.buses if b.id == "drums").gain_db == -6.0
    # A send defined after the track that uses it still arrives: tracks render first, buses in dependency order.
    session["buses"].reverse()
    res2 = render_session(session, base, tmp_path / "out2", return_audio=True, write_mp3=False)
    # Same audio; only the order in which float32 adds the two buses to the master changes.
    assert float(np.abs(res.mix - res2.mix).max()) <= 2 * np.finfo(np.float32).eps * float(np.abs(res.mix).max())
    # Without the tail effect the length is the body only.
    session["buses"][1]["inserts"] = []
    res3 = render_session(session, base, tmp_path / "out3", return_audio=True, write_mp3=False)
    assert res3.duration_s == pytest.approx(synth.DUR, abs=1e-3)


def test_sources_at_different_rates_are_resampled_only_then(tmp_path):
    stems = synth.make_kit(tmp_path / "stems")
    n = int(synth.DUR * 44100)
    t = np.arange(n) / 44100
    other = (0.2 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)
    sf.write(str(stems / "Extra 44k.wav"), other, 44100, subtype="PCM_24")
    session, base = synth.plain_session(stems, tmp_path / "proj")
    assert session["sample_rate"] == synth.SR or session["sample_rate"] in (44100, 48000)
    res = render_session(session, base, tmp_path / "out", return_audio=True, write_mp3=False)
    extra = S.slugify("Extra 44k")
    assert any(t.id == extra for t in res.tracks)
    assert res.mix.shape[1] == int(round(res.duration_s * res.sample_rate))
    # Same-rate sources are used as they are: a 48 kHz file in a 48 kHz session is bit-identical in the stem.
    session2, base2 = synth.plain_session(synth.make_kit(tmp_path / "stems2"), tmp_path / "proj2")
    r = render_session(session2, base2, tmp_path / "out2")
    stem, _ = audio.load(tmp_path / "out2" / next(t for t in r.tracks if t.id == "bass-di").stem)
    raw, _ = audio.load(tmp_path / "stems2" / "Bass DI.wav")
    assert np.array_equal(stem[0], raw[0])


def test_empty_session_is_an_error_not_a_crash(tmp_path):
    stems = synth.make_kit(tmp_path / "stems")
    session, base = synth.plain_session(stems, tmp_path / "proj")
    for t in session["tracks"]:
        t["mute"] = True
    with pytest.raises(RenderError):
        render_session(session, base, tmp_path / "out")


def test_wav_never_clips_even_with_a_hot_mix(plain):
    session, base, _ = plain
    session["render"]["target_lufs"] = -8.0      # an unreasonable target: the limiter still keeps the ceiling
    session["master"]["limiter"]["enabled"] = True
    res = render_session(session, base, base / "hot")
    assert res.master.true_peak_dbtp <= -1.0
    assert res.master.clipped_samples == 0
    assert res.master.limiter is not None and res.master.limiter.get("gain_reduction_max_db", 0) > 0
