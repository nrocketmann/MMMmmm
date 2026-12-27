"""Bugs a code review found that the rest of the suite had missed.

Most of them hid because a test used a session without the feature (no inserts, no bus effect,
no earlier edit) or passed an extra option that masked the failure.
"""

import contextlib
import io
import json
import zipfile
from xml.etree import ElementTree as ET

import numpy as np
import pytest

import synth
from roughmix import audio, dsp, effects, identify, session as S
from roughmix.analyze import inspect as ins, phase
from roughmix.cli import main
from roughmix.edit.slice import slice_tracks
from roughmix.export import export_session
from roughmix.export.aaf import read_back
from roughmix.render import render_session
from rpp_reader import read as read_rpp
from test_export import replay

SR = 48000


def cli(*args, ok=True):
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
        code = main([str(a) for a in args])
    d = json.loads(out.getvalue())
    assert (code == 0) is ok, d
    return d


@pytest.fixture
def song(tmp_path):
    cli("session", "init", synth.make_kit(tmp_path / "stems"), "--out", tmp_path / "song", "--tempo", "120")
    return tmp_path / "song"


def edit(song, change):
    session, _ = S.load_session(song / "session.json")
    change(session)
    S.save_session(session, song / "session.json")


def track(song, tid):
    return S.track_by_id(S.load_session(song / "session.json")[0], tid)


# --- render ------------------------------------------------------------------

def test_a_track_insert_is_applied_once(tmp_path):
    session, base = synth.plain_session(synth.make_kit(tmp_path / "stems"), tmp_path / "proj")
    S.track_by_id(session, "bass-di")["inserts"] = [{"type": "gain", "gain_db": -6.0, "reason": "test"}]
    t = next(t for t in render_session(session, base, tmp_path / "o", write_mp3=False).tracks if t.id == "bass-di")
    assert t.lufs_processed == pytest.approx(t.lufs_raw - 6.0, abs=0.05)
    assert t.lufs_post_fader == pytest.approx(t.lufs_processed, abs=0.05), "the fader is at 0 dB, so nothing may change after the inserts"


def test_the_default_session_exports_what_the_mix_plays(song):
    """High-passes, group buses, sends and the reverb return together: what every real song has."""
    edit(song, lambda s: s["master"]["limiter"].update(enabled=False))
    session, base = S.load_session(song / "session.json")
    engine = render_session(session, base, song / "engine", return_audio=True, write_mp3=False)
    mix, _ = replay(export_session(song / "session.json", daws=["reaper"]), "processed")
    n = min(mix.shape[1], engine.mix.shape[1])
    assert dsp.rms_db(mix[:, :n] - engine.mix[:, :n]) < dsp.rms_db(engine.mix) - 60.0   # faders are rounded to 0.01 dB


def test_a_stem_too_hot_for_the_wav_gets_its_level_back_on_the_fader(song):
    cli("session", "set", song, "--track", "lead-vox", "--gain-db", "-20", "--insert", '{"type": "gain", "gain_db": 18, "reason": "hot"}')
    t = next(t for t in export_session(song / "session.json", daws=["reaper"])["versions"]["processed"]["tracks"] if t["id"] == "lead-vox")
    x, _ = audio.load(song / "daw" / "processed" / t["file"])
    session, base = S.load_session(song / "session.json")
    engine = next(r for r in render_session(session, base, song / "engine", write_mp3=False).tracks if r.id == "lead-vox")
    assert dsp.peak_db(x) <= 0.0 < engine.peak_db_processed
    assert dsp.peak_db(x) + t["gain_db"] == pytest.approx(engine.peak_db_processed - 20.0, abs=0.02)


def test_gain_automation_rides_on_the_fader(tmp_path):
    """The points used to replace ``gain_db``, so ``--gain-db`` did nothing on an automated track."""
    session, base = synth.plain_session(synth.make_kit(tmp_path / "stems"), tmp_path / "proj")
    session["buses"] = [{"id": "vox", "name": "Vox", "kind": "group", "bus": "master", "inserts": [], "gain_db": -2.0, "pan": 0.0}]
    S.track_by_id(session, "lead-vox").update(gain_db=-8.0, bus="vox", automation={"gain_db": [[0.5, -3.0], [2.0, 3.0]]})
    path = tmp_path / "proj" / "session.json"
    S.save_session(session, path)

    def rendered(change=lambda s: None):
        s, _ = S.load_session(path)
        for t in s["tracks"]:
            t["mute"] = t["id"] != "lead-vox"
        change(s)
        return render_session(s, base, tmp_path / "o", return_audio=True, write_mp3=False).mix

    stem = dsp.to_stereo(audio.load(tmp_path / "stems" / "Lead Vox.wav")[0])
    db = np.interp(np.arange(stem.shape[1]) / SR, [0.5, 2.0], [-3.0, 3.0])
    before = rendered()
    assert np.abs(before - stem * 10 ** ((db - 8.0 - 2.0) / 20)).max() < 1e-6, "clip + automation + fader + group fader"
    on_the_bus = rendered(lambda s: S.bus_by_id(s, "vox").update(automation={"gain_db": [[0.0, 1.5]]}))
    assert np.abs(on_the_bus - before * 10 ** (1.5 / 20)).max() < 1e-6, "a bus adds its automation to its fader too"

    cli("session", "set", tmp_path / "proj", "--track", "lead-vox", "--gain-db", "2", "--relative")
    assert np.abs(rendered() - before * 10 ** (2 / 20)).max() < 1e-6, "--gain-db moves an automated track"

    # A DAW's volume automation replaces its fader, so every format's points carry the sum: -8 + 2 = -6 dB under them.
    v = (summary := export_session(path))["versions"]["processed"]
    t = next(t for t in v["tracks"] if t["id"] == "lead-vox")
    assert t["gain_db"] == -6.0 and t["gain_automation"] == [[0.5, -9.0], [2.0, -3.0]]
    lin = [10 ** (-9 / 20), 10 ** (-3 / 20)]
    rpp = next(x for x in read_rpp(v["files"]["reaper"])["tracks"] if x["name"] == t["name"])
    assert rpp["volume"] == 1.0 and [p[1] for p in rpp["envelopes"]["VOLENV2"]] == pytest.approx(lin, abs=1e-5)
    with zipfile.ZipFile(v["files"]["dawproject"]) as z:
        points = ET.fromstring(z.read("project.xml")).findall(".//RealPoint")
    assert [float(p.get("value")) for p in points] == pytest.approx(lin, abs=1e-5)
    slot = next(s for s in read_back(v["files"]["aaf"]) if s["name"] == t["name"])
    assert slot["gain"] == pytest.approx([x * 10 ** (-2 / 20) for x in (lin[0], *lin, lin[1])], abs=1e-5), "and the group fader in the AAF"
    session, _ = S.load_session(path)
    engine = render_session(session, base, tmp_path / "engine", return_audio=True, write_mp3=False).mix
    mix, _ = replay(summary, "processed")
    assert dsp.peak_db(mix[:, : engine.shape[1]] - engine) < -90.0


def test_reverb_insert_keeps_its_dry_signal_in_place_and_at_level():
    x = synth_noise()
    dry = effects.make_reverb(0.5, 0.5, 0.0, 1.0, 20.0, SR)(x)
    assert np.allclose(dry, dsp.to_stereo(x), atol=1e-5)


def synth_noise(seconds=1.0):
    return (0.1 * np.random.default_rng(1).standard_normal(int(SR * seconds))).astype(np.float32)[None, :]


def test_true_peak_sees_the_samples_around_a_chunk_boundary():
    x = np.zeros((1, (1 << 19) + 100), dtype=np.float32)
    x[0, (1 << 19) - 50] = 0.5     # the last chunk is shorter than the overlap
    assert dsp.true_peak(x, SR)[0] > -6.5


# --- session set ---------------------------------------------------------------

def test_the_bus_fader_needs_no_track(song):
    cli("session", "set", song, "--bus-gain", "reverb=-10")
    assert S.bus_by_id(S.load_session(song / "session.json")[0], "reverb")["gain_db"] == -10.0


def test_a_starting_point_lands_where_init_put_it(song):
    """Mono stems used to come out 3 dB lower, because the two commands measured differently."""
    for tid in ("bass-di", "lead-vox", "ac-gtr"):
        before = track(song, tid)["gain_db"]
        cli("session", "set", song, "--track", tid, "--gain-db", "3")
        cli("session", "set", song, "--track", tid, "--starting-point")
        assert track(song, tid)["gain_db"] == pytest.approx(before, abs=0.11), tid


def test_a_pair_of_mono_files_is_balanced_as_one_stereo_track(tmp_path):
    x = synth_noise(4.0)
    (tmp_path / "stems").mkdir()
    for side in "LR":
        audio.write_wav(tmp_path / "stems" / f"Organ {side}.wav", x, SR, "PCM_24")
    d = cli("session", "init", tmp_path / "stems", "--out", tmp_path / "song")
    from roughmix import loudness
    assert d["tracks"][0]["lufs"] == pytest.approx(loudness.integrated_loudness(np.vstack([x, x]), SR), abs=0.05)


def test_a_relabelled_track_moves_to_its_new_group_bus(song):
    assert track(song, "bass-di")["bus"] == "master"      # the only bass, so there is no bass bus
    cli("session", "set", song, "--track", "bass-di", "--instrument", "tom")
    assert track(song, "bass-di")["bus"] == "drums"
    cli("session", "set", song, "--track", "bass-di", "--instrument", "bass")
    assert track(song, "bass-di")["bus"] == "master"


def test_a_delay_keeps_the_reason_it_was_given(song):
    cli("session", "set", song, "--track", "snare-top", "--delay-ms", "0", "--reason", "the user prefers the kit as recorded")
    assert track(song, "snare-top")["reason"] == "the user prefers the kit as recorded"


# --- check and report ------------------------------------------------------------

def test_check_compares_with_the_mix_it_is_about_to_overwrite(song):
    cli("check", song, "--no-plots")
    cli("session", "set", song, "--track", "bass-di", "--gain-db", "-12", "--relative")
    d = cli("check", song, "--no-plots", "--previous", song / "mix.wav")
    biggest = d["comparison"]["previous"]["largest_differences"][0]
    assert biggest["band_hz"] == 80.0 and biggest["delta_db"] < -2.0, "the bass came down, so the mix it is compared with is the old one"
    width = d["comparison"]["previous"]["stereo_width_db"]["current"]
    cli("report", song)
    assert f"this mix {width:+.1f} dB" in (song / "report.md").read_text()
    d = cli("check", song, "--no-plots", "--previous", song / "mix.wav")
    assert "same_as_previous" in [f["code"] for f in d["flags"]]
    assert d["flag_summary"]["warn"] == sum(f["level"] == "warn" for f in d["flags"]) >= 1


def test_the_first_balance_is_on_its_own_starting_point(song):
    """Two mics share one instrument's loudness; check used to report each as 3 dB too quiet."""
    d = cli("check", song, "--no-plots")
    init = {t["id"]: t["gain_db"] for t in d["balance"]["tracks"]}
    deltas = {t["id"]: t["delta_from_starting_point_db"] for t in d["balance"]["tracks"]}
    assert init and all(abs(deltas[i]) < 1.5 for i in ("kick-in", "kick-out", "snare-top", "snare-bottom")), deltas


# --- phase -----------------------------------------------------------------------

def phase_session(tmp_path):
    from roughmix.session_init import build_session
    build_session(synth.make_phase_kit(tmp_path / "stems"), tmp_path / "session.json", crude=False)
    return S.load_session(tmp_path / "session.json")


def test_applying_polarity_again_changes_nothing(tmp_path):
    session, base = phase_session(tmp_path)
    assert phase.apply_polarity(session, phase.analyse_phase(session, base))[0] == ["snare-bottom"]
    assert phase.apply_polarity(session, phase.analyse_phase(session, base))[0] == []
    assert S.track_by_id(session, "snare-bottom")["polarity"] is True


def test_polarity_leaves_alone_what_it_did_not_measure(tmp_path):
    session, base = phase_session(tmp_path)
    kick = S.track_by_id(session, "kick-in")
    kick["polarity"] = True
    report = phase.analyse_phase(session, base, pairs=[("snare-top", "snare-bottom")])
    phase.apply_polarity(session, report)
    assert kick["polarity"] is True


def test_force_also_flips_low_confidence_pairs(tmp_path):
    session, base = phase_session(tmp_path)
    report = phase.analyse_phase(session, base, pairs=[("snare-top", "snare-bottom")])
    report["pairs"][0]["confidence"] = "low"
    assert phase.apply_polarity(session, report)[0] == []
    assert phase.apply_polarity(session, report, only_confident=False)[0] == ["snare-bottom"]


def test_the_phase_report_describes_the_kit_after_the_edits(tmp_path):
    phase_session(tmp_path)
    d = cli("phase", tmp_path, "--apply-polarity", "--align-to", "oh")
    assert d["applied"]["aligned"]
    for p in d["pairs"]:
        other = {p["a"], p["b"]} - {"oh"}
        if "oh" in (p["a"], p["b"]) and other <= set(d["applied"]["aligned"]):
            assert abs(p["delay_ms"]) < 0.05, p["note"]


# --- slice -----------------------------------------------------------------------

def test_slicing_keeps_an_earlier_advance(song):
    session, base = S.load_session(song / "session.json")
    snare = S.track_by_id(session, "snare-top")
    S.advance_track(session, snare, 5.0)
    slice_tracks(session, base, ["snare-top"], instrument="snare")
    assert all(c["source_start"] - c["position"] == pytest.approx(0.005, abs=1e-5) for c in snare["clips"])


def test_quantising_a_gated_track_moves_the_audio(song):
    session, base = S.load_session(song / "session.json")
    kick = S.track_by_id(session, "kick-in")
    rep = slice_tracks(session, base, ["kick-in"], instrument="kick", hold_ms=100, quantize={"tempo": 118.0, "grid": "1/8", "max_shift_ms": 60})
    hits = rep["hits"]["times_s"]
    step = 60.0 / 118.0 / 2
    moved = [c for c in kick["clips"] if abs(c["position"] - c["source_start"]) > 1e-4]
    assert moved
    for c in moved:
        hit = min(hits, key=lambda t: abs(t - 0.005 - c["source_start"]))
        landed = hit + c["position"] - c["source_start"]
        assert landed / step == pytest.approx(round(landed / step), abs=0.01)
    ends = [(a["position"] + a["length"], b["position"]) for a, b in zip(kick["clips"], kick["clips"][1:])]
    assert all(end <= start + 1e-5 for end, start in ends), "clips must not overlap"


def test_slice_takes_a_trigger_by_name_and_writes_plots(song, tmp_path):
    d = cli("slice", song, "--tracks", "kick-out", "--trigger", "Kick In", "--dry-run", "--plots", tmp_path / "plots")
    assert d["hits"]["count"] == 12 and d["plots"]


# --- inspect and identify -----------------------------------------------------------

def _tone(f0, seconds=8):
    t = np.arange(SR * seconds) / SR
    return t, sum(np.sin(2 * np.pi * f0 * k * t) / k for k in range(1, 6))


@pytest.mark.parametrize("f0", [46.25, 49.0, 51.91, 58.27, 61.74])
def test_a_bass_note_is_not_mains_hum(f0):
    t, note = _tone(f0)
    x = 0.15 * note * (0.15 + 0.85 * np.exp(-3 * (t % 1.0))) * (t % 2.0 < 1.7)
    assert ins._hum(x.astype(np.float32)[None], SR)["hum_hz"] is None


@pytest.mark.parametrize("mains", [50.0, 60.0])
def test_real_hum_is_still_found_under_a_bass_note(mains):
    t, note = _tone(41.2)
    x = 0.15 * note * np.exp(-3 * (t % 1.0)) + 0.01 * _tone(mains)[1] + 1e-4 * np.random.default_rng(0).standard_normal(t.size)
    assert ins._hum(x.astype(np.float32)[None], SR)["hum_hz"] == mains


def test_every_guess_is_an_instrument_roughmix_knows():
    f = dict(low_frac=0, high_frac=.3, onsets_per_s=0, mid_frac=0, high_mid_frac=0, crest_factor_db=15, centroid_hz=8000)
    assert identify.guess_from_features(f).instrument in identify.INSTRUMENTS


# --- export ------------------------------------------------------------------------

def test_export_with_a_group_effect_nested_groups_and_clashing_names(song):
    def change(s):
        drums = S.bus_by_id(s, "drums")
        drums.update(gain_db=-2.0, bus="band", inserts=[{"type": "compressor", "threshold_db": -20, "ratio": 2, "reason": "glue"}])
        s["buses"].insert(0, {"id": "band", "name": "Band", "kind": "group", "bus": "master", "inserts": [], "gain_db": -3.0, "pan": 0.0, "sends": []})
        S.track_by_id(s, "kick-in").update(name="Drums", gain_db=-1.5, automation={"gain_db": [[0, -4], [6, -4]], "pan": [[0, -1], [6, 1]]})
        S.track_by_id(s, "kick-out").update(name="Drums")
        s["render"]["target_lufs"] = -35.0
    edit(song, change)
    v = export_session(song / "session.json")["versions"]["processed"]
    names = [t["name"] for t in v["tracks"]] + [g["name"] for g in v["groups"]]
    assert len(names) == len(set(names)) and {"Drums", "Drums 2", "Drums Bus", "Band"} <= set(names)
    assert {t["id"]: t["group"] for t in v["tracks"]}["kick-in"] == "Drums Bus"
    assert any(n.startswith("Group-bus effects are in mix.wav") for n in v["notes"])
    assert any(n.startswith("Pan automation is in mix.wav") for n in v["notes"])
    slot = next(s for s in read_back(v["files"]["aaf"]) if s["name"] == "Drums")
    assert slot["gain"] == pytest.approx([10 ** ((-1.5 - 4 - 2 - 3) / 20)] * len(slot["gain"]), abs=1e-4), "automation carries the track's fader and both group faders"


def test_a_muted_group_is_muted_in_the_daw(song):
    edit(song, lambda s: S.bus_by_id(s, "drums").update(mute=True))
    v = export_session(song / "session.json", daws=["reaper"])["versions"]["processed"]
    assert {t["id"] for t in v["tracks"] if t["mute"]} == {"kick-in", "kick-out", "snare-top", "snare-bottom"}


# --- a Logic export ------------------------------------------------------------------

def test_a_logic_export_is_named_and_started_right(tmp_path):
    """Logic adds the project's name to every file and trims the silence at the end, so no two lengths agree."""
    kit = synth.make_kit(tmp_path / "kit")
    (tmp_path / "stems").mkdir()
    for i, f in enumerate(sorted(kit.iterdir())):
        x, sr = audio.load(f)
        audio.write_wav(tmp_path / "stems" / f"{f.stem}mysong{'_1' if i == 2 else ''}.wav", x[:, : x.shape[1] - 4800 * i], sr, "PCM_24")
    d = cli("session", "init", tmp_path / "stems", "--out", tmp_path / "song")
    assert {t["instrument"] for t in d["tracks"]} >= {"kick", "snare_top", "bass", "lead_vocals"}
    assert not any("mysong" in t["id"] for t in d["tracks"])
    assert not d.get("placed") and not any("start?" in q["ask"] for q in d["questions"])
    assert any("trimmed" in n for n in d["notes"])
    s = cli("inspect", tmp_path / "stems", "--session", tmp_path / "song")["summary"]
    assert not any(p["code"] == "length_differs" for p in s["problems"])


def test_a_shared_ending_that_names_an_instrument_stays():
    guitars = ["rhythm guitar", "lead guitar", "acoustic guitar", "slide guitar"]
    assert identify.without_shared_ending(guitars) == guitars
    assert identify.without_shared_ending(["Kick", "Snare", "Bass", "Vox"]) == ["Kick", "Snare", "Bass", "Vox"]


def test_the_lag_map_covers_a_search_longer_than_both_files():
    from roughmix.analyze.placement import lag_correlation
    a, b = np.random.default_rng(0).standard_normal((2, 4097))
    assert lag_correlation(a, np.tile(b, 3)[:10497], -2048, 8448).size == 10497
