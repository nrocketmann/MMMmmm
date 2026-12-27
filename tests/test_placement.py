"""Stems that do not start where the others do.

A real session came with a bass stem 32 s shorter than the rest: it had been bounced as a
region, and both a fresh agent and the tool placed it at 0 like every other file, so the
bass played a whole section of the song early and nothing flagged it. These tests build a
small song whose parts are known, hand the folder over with a file cut, moved or shifted,
and check that the start is found, applied and reported.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from roughmix import audio, session as S
from roughmix.analyze import placement
from roughmix.analyze.inspect import inspect_folder
from roughmix.report import build_report
from roughmix.render import render_session
from roughmix.session_init import build_session

SR = 22050
BARS, BAR = 60, 1.0
CUT, MOVE, LEAD = 5.0, 3.0, 1.0      # seconds: where the cut file starts, how far the moved one was slid, how much the others lost


def _song(seed: int = 7) -> dict[str, np.ndarray]:
    """Four stems of a one-minute song in which no bar repeats: triads on a new root every bar, a strumming
    pattern, a drum pattern and a bass line drawn afresh each time, hits with a wobble. A pattern that
    never changes makes a bar out as good as the right answer, which is the case the confidence
    has to refuse, and music that keeps changing is what tells the two apart."""
    rng = np.random.default_rng(seed)
    n = int(BARS * BAR * SR)
    kick, snare, guitar, bass = (np.zeros(n) for _ in range(4))
    sixteenths, eighths = np.arange(16) / 16, np.arange(8) / 8

    def hit(x, at, length, make):
        i = max(0, int(round(at * SR)))
        ln = min(int(length * SR), n - i)
        if ln > 0:
            x[i: i + ln] += make(np.arange(ln) / SR)

    def tone(f, harmonics=(1.0, 0.5)):
        return lambda tt: sum(a * np.sin(2 * np.pi * f * k * tt) for k, a in enumerate(harmonics, 1)) \
            * np.minimum(tt / 0.004, 1.0) * (0.5 + 0.5 * np.exp(-tt * 6)) * 0.08

    for bar in range(BARS):
        root = int(rng.integers(12))
        chord = [root, (root + int(rng.choice([3, 4]))) % 12, (root + 7) % 12]
        # drums first: a new kick pattern every bar, the snare on the backbeats unless the bar is a fill
        kicks = np.sort(np.concatenate([[0.0], rng.choice(sixteenths[1:], size=int(rng.integers(1, 5)), replace=False)]))
        for at in kicks:
            hit(kick, bar + at + rng.uniform(0, 0.008), 0.25,
                lambda tt: np.sin(2 * np.pi * (50 + 60 * np.exp(-tt * 30)) * tt) * np.exp(-tt * 14) * 0.6
                + rng.standard_normal(tt.size) * np.exp(-tt * 300) * 0.5)      # thump and beater click, as a kick mic hears it
        for at in (0.25, 0.75) if rng.random() < 0.8 else rng.choice(sixteenths, 3, replace=False):
            hit(snare, bar + at + rng.uniform(-0.005, 0.005), 0.15, lambda tt: rng.standard_normal(tt.size) * np.exp(-tt * 35) * 0.3)
        # the guitar strums loosely on the eighths, with a wobble of 20 ms: more than a frame of the measure
        for at in np.concatenate([[0.0], rng.choice(eighths[1:], size=int(rng.integers(1, 4)), replace=False)]):
            for pc in chord:
                hit(guitar, bar + at + rng.uniform(-0.02, 0.02), 0.3, tone(220.0 * 2 ** (pc / 12)))
        # the bass locks to the kick (within 12 ms) and adds a pickup now and then
        times = np.sort(np.unique(np.concatenate([kicks, [rng.choice(sixteenths)] if rng.random() < 0.3 else []])))
        for k, at in enumerate(times):
            end = times[k + 1] if k + 1 < len(times) else 1.0
            hit(bass, bar + at + rng.uniform(0.002, 0.012), max(end - at, 0.15), tone(55.0 * 2 ** (root / 12)))
    return {"Kick.wav": kick, "Snare.wav": snare, "Guitar.wav": guitar, "Bass.wav": bass}


@pytest.fixture(scope="module")
def song():
    return _song()


def _folder(root, files: dict[str, np.ndarray]) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    for name, x in files.items():
        audio.write_wav(root / name, np.asarray(x, dtype=np.float32)[None, :], SR, "PCM_24")
    return root


def _cut(x: np.ndarray, start_s: float) -> np.ndarray:
    return x[int(round(start_s * SR)):]


@pytest.fixture(scope="module")
def folders(tmp_path_factory, song):
    """The song intact, with the bass bounced as a region from 5 s, with the bass slid 3 s inside its file,
    and with every stem but the bass starting 1 s into the song."""
    root = tmp_path_factory.mktemp("placement")
    return {
        "intact": _folder(root / "intact", song),
        "region": _folder(root / "region", {**song, "Bass.wav": _cut(song["Bass.wav"], CUT)}),
        "moved": _folder(root / "moved", {**song, "Bass.wav": np.roll(song["Bass.wav"], int(MOVE * SR))}),
        "earlier": _folder(root / "earlier", {k: (_cut(x, LEAD) if k != "Bass.wav" else x) for k, x in song.items()}),
    }


def _flag(res: dict, code: str) -> dict | None:
    return next((f for r in res["files"] for f in r["flags"] if f["code"] == code), None)


def _bass_flag(res: dict, code: str) -> dict | None:
    r = next(r for r in res["files"] if r["file"] == "Bass.wav")
    return next((f for f in r["flags"] if f["code"] == code), None)


def _start_flags(res: dict) -> list[dict]:
    return [f for r in res["files"] for f in r["flags"] if f["code"].startswith(("start_", "length_"))]


# ---------------------------------------------------------------------------
# Finding the start
# ---------------------------------------------------------------------------

def test_a_file_bounced_as_a_region_is_found_where_it_starts(folders):
    """The real case: 32 s missing from the front, nothing else wrong with the file."""
    res = inspect_folder(folders["region"])
    assert _bass_flag(res, "length_differs")["length_diff_s"] == pytest.approx(-CUT, abs=0.01)
    found = _bass_flag(res, "start_found")
    assert found and found["confidence"] == "high" and found["offset_ms"] == pytest.approx(CUT * 1000, abs=40), (
        json.dumps(next(r for r in res["files"] if r["file"] == "Bass.wav").get("start"), indent=1))
    assert "--shift-ms" in found["options"] and "<track>" in found["message"]
    assert found["level"] == "warn" and any(p["file"] == "Bass.wav" and p["code"] == "start_found" for p in res["summary"]["problems"])
    start = next(r for r in res["files"] if r["file"] == "Bass.wav")["start"]
    assert start["precision_ms"] < 60 and "±" in found["message"]            # and it says how sure it is


def test_stems_that_all_start_together_raise_nothing(folders):
    """Every other folder in the world: nothing to report."""
    res = inspect_folder(folders["intact"])
    assert not _start_flags(res) and not any("start" in r for r in res["files"])


def test_a_file_of_the_right_length_that_was_moved_is_caught(folders):
    """Length alone cannot see this one: the bass was slid inside its own file. The cheap look over every
    file has to notice that its attacks fit better elsewhere, and the full search then places it. It is a
    question, not an order: a track printed with a delay on purpose looks the same."""
    res = inspect_folder(folders["moved"])
    assert not _bass_flag(res, "length_differs")
    found = _bass_flag(res, "start_uncertain")
    assert found and found["confidence"] == "high" and found["offset_ms"] == pytest.approx(-MOVE * 1000, abs=40), (
        json.dumps(next(r for r in res["files"] if r["file"] == "Bass.wav").get("start"), indent=1))
    assert found["level"] == "question" and "printed with a delay on purpose" in found["message"]
    assert any("or was" in q["ask"] or "Does Bass.wav start" in q["ask"] for q in res["summary"]["questions"])


def test_a_file_that_starts_before_the_others_is_advanced_not_moved(folders):
    res = inspect_folder(folders["earlier"])
    r = next(r for r in res["files"] if r["file"] == "Bass.wav")
    assert r["start"]["confidence"] == "high" and r["start"]["offset_ms"] == pytest.approx(-LEAD * 1000, abs=40)
    found = _bass_flag(res, "start_found")
    assert found and "--advance-ms" in found["options"] and "drop its first" in found["message"]


def test_a_player_s_timing_is_not_a_moved_file(song, tmp_path):
    """A singer ahead of the beat reads as a start 30 ms early. That is within what a player does, and
    a file of the right length is left alone unless it was moved whole."""
    late = {**song, "Guitar.wav": np.roll(song["Guitar.wav"], int(0.03 * SR))}
    res = inspect_folder(_folder(tmp_path / "wobble", late))
    assert not [f for f in _start_flags(res) if f["code"].startswith("start_")]


def test_the_measures_refuse_what_they_cannot_separate():
    """Two measures that point at different places are a question, not a guess."""
    far = {"offset_ms": 40000.0, "correlation": 0.3, "z": 9.0, "half_width_ms": 100.0, "rival_offset_ms": 41750.0, "rival_correlation": 0.1}
    elsewhere = {**far, "offset_ms": 44000.0}
    assert placement.judge(far, elsewhere, -50000.0, 50000.0)[0] == "low"
    weak = {**far, "z": 1.5}
    assert placement.judge(weak, weak, -50000.0, 50000.0)[0] == "low"            # both weak, even where they agree
    at_edge = {**far, "offset_ms": 50000.0}
    assert placement.judge(at_edge, at_edge, -50000.0, 50000.0)[0] == "low"
    assert placement.judge({"offset_ms": None}, far, -50000.0, 50000.0)[0] == "unknown"
    assert placement.judge({**far, "z": 12.0}, None, -50000.0, 50000.0)[0] == "high"       # a drum, on its attacks alone
    assert placement.judge({**far, "z": 6.0}, None, -50000.0, 50000.0)[0] == "medium"
    # a trusted pitch match chooses between two attack matches the attacks cannot separate ...
    one_beat_out = {**far, "offset_ms": 37500.0, "correlation": 0.29}
    assert placement.judge(one_beat_out, far, -50000.0, 50000.0, [one_beat_out, {**far, "correlation": 0.28}])[:2] == ("high", 40000.0)
    # ... but an untrusted one leaves the attacks' own best alone
    assert placement.judge(one_beat_out, {**far, "z": 2.0}, -50000.0, 50000.0, [one_beat_out, far])[1] == 37500.0
    # a clear pitch match with attacks that fit about anywhere is worth a candidate, not a placement
    flat = [{**far, "correlation": 0.29 - 0.001 * i, "z": 1.3, "rival_correlation": 0.28, "offset_ms": 1000.0 * i} for i in range(8)]
    assert placement.judge(flat[0], far, -50000.0, 50000.0, flat)[0] == "medium"
    assert placement.action_for(-250.0) == ("drop its first 0.250 s, so that what is left lines up with the others", "--advance-ms 250.0")
    assert placement.action_for(1500.0)[1] == "--shift-ms 1500.0" and placement.action_for(None) == ("", "")
    assert placement.common_length([20.0, 20.0, 15.0, 20.0]) == (20.0, [0.0, 0.0, -5.0, 0.0]) and placement.common_length([]) == (None, [])
    assert placement.where(-1500.0).startswith("1.500 s earlier") and placement.where(0.0) == "where the other stems start"


def test_the_lag_map_reads_a_known_offset_and_is_normalised_over_the_overlap():
    rng = np.random.default_rng(3)
    ref = rng.standard_normal(4000)
    track = ref[700: 3700] * 0.5 + 0.01 * rng.standard_normal(3000)
    r = placement.lag_correlation(track, ref, -1000, 1000)
    assert int(np.argmax(r)) - 1000 == 700 and r.max() == pytest.approx(1.0, abs=0.01)
    assert np.std(r[: 600]) < 0.03                                              # away from the peak the map is noise around 0


# ---------------------------------------------------------------------------
# Applying it
# ---------------------------------------------------------------------------

def test_init_places_the_file_and_says_why(folders):
    session, report = build_session(folders["region"], folders["region"].parent / "s1.json", crude=False)
    bass = next(t for t in session["tracks"] if t["instrument"] == "bass")
    assert bass["clips"][0]["position"] == pytest.approx(CUT, abs=0.04) and bass["shift_ms"] == pytest.approx(CUT * 1000, abs=40)
    assert bass["placement"]["applied"] and bass["placement"]["confidence"] == "high" and bass["reason"].startswith("its file is")
    assert report["placed"][0]["track_id"] == bass["id"] and not any("start" in q.get("ask", "") for q in report["questions"])
    assert any(h["summary"].startswith(bass["id"]) and "its clip now starts at" in h["summary"] for h in session["history"])
    assert all(t["clips"][0]["position"] == 0.0 for t in session["tracks"] if t is not bass)    # the others stay put
    assert S.project_length_s(session) == pytest.approx(BARS * BAR, abs=0.05)


def test_init_advances_a_file_that_starts_before_the_others(folders):
    session, report = build_session(folders["earlier"], folders["earlier"].parent / "s2.json", crude=False)
    bass = next(t for t in session["tracks"] if t["instrument"] == "bass")
    assert bass["clips"][0]["source_start"] == pytest.approx(LEAD, abs=0.04) and bass["advance_ms"] == pytest.approx(LEAD * 1000, abs=40)
    assert bass["clips"][0]["position"] == 0.0 and bass["placement"]["applied"] and report["placed"]


def test_the_render_plays_the_placed_file_at_that_point(folders):
    """What the user hears: silence where the file has nothing, the first note of the region at 5 s."""
    out = folders["region"].parent / "render"
    session, _ = build_session(folders["region"], out / "session.json", crude=False)
    session["render"]["target_lufs"] = None
    session["master"]["limiter"]["enabled"] = False
    res = render_session(session, out, out, write_stems=True, write_mp3=False)
    y, sr = audio.load(out / next(t for t in res.tracks if t.id.startswith("bass")).stem)
    first = int(np.argmax(np.abs(y).max(axis=0) > 0.01)) / sr
    assert CUT - 0.05 <= first < CUT + 0.2, f"the bass first sounds at {first:.3f} s"
    assert S.project_length_s(session) == pytest.approx(BARS * BAR, abs=0.05)


def test_init_asks_about_a_moved_file_of_the_right_length_and_leaves_it(folders):
    """A full-length file is in place until the owner says otherwise: a track printed with a delay looks the same."""
    session, report = build_session(folders["moved"], folders["moved"].parent / "s3.json", crude=False)
    bass = next(t for t in session["tracks"] if t["instrument"] == "bass")
    assert bass["clips"][0]["position"] == 0.0 and bass["clips"][0]["source_start"] == 0.0 and not report.get("placed")
    assert bass["placement"]["confidence"] == "high" and not bass["placement"]["applied"]
    q = next(q for q in report["questions"] if q.get("track_id") == bass["id"])
    assert "or was its region moved" in q["ask"] and "--advance-ms" in q["ask"]


def test_init_asks_when_it_cannot_place_a_file(folders, monkeypatch):
    """Low confidence leaves the clip at 0, says so, and puts the question in the report: a guess could be worse."""
    real = placement.analyse_folder

    def unsure(entries):
        return [{**f, "confidence": "low", "offset_ms": 5000.0, "note": "its attacks match the rest best 5 s later and its pitch at 7 s: they disagree"}
                if f and f["confidence"] == "high" else f for f in real(entries)]
    monkeypatch.setattr(placement, "analyse_folder", unsure)
    session, report = build_session(folders["region"], folders["region"].parent / "s4.json", crude=False)
    bass = next(t for t in session["tracks"] if t["instrument"] == "bass")
    assert bass["clips"][0]["position"] == 0.0 and not bass["placement"]["applied"]
    q = next(q for q in report["questions"] if q.get("track_id") == bass["id"])
    assert "Where in the song does" in q["ask"] and "--shift-ms 5000.0" in q["ask"] and "not certain" in q["ask"]
    assert any(w.startswith(bass["name"]) and "left at 0" in w for w in report["warnings"])
    text, _ = build_report(folders["region"].parent / "s4.json")
    assert "left at 0, and its start is not known" in text


def test_shift_ms_moves_a_track_and_the_render_follows(folders, capsys):
    """By hand, for a file the measures could not place: the command exists, is cumulative, and refuses to
    start a clip before 0."""
    from roughmix.cli import main
    folder = folders["intact"]
    path = folder.parent / "s5.json"
    session, _ = build_session(folder, path, crude=False)
    bass = next(t for t in session["tracks"] if t["instrument"] == "bass")
    assert main(["session", "set", str(path), "--track", bass["id"], "--shift-ms", "1500", "--reason", "bounced from 1.5 s in"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert any("moved +1500.000 ms on the timeline" in c for c in out["changed"])
    session, base = S.load_session(path)
    bass = next(t for t in session["tracks"] if t["id"] == bass["id"])
    assert bass["clips"][0]["position"] == pytest.approx(1.5) and bass["shift_ms"] == 1500.0 and bass["reason"] == "bounced from 1.5 s in"
    S.shift_track(session, bass, 500.0, "and a little more")
    assert bass["clips"][0]["position"] == pytest.approx(2.0) and bass["shift_ms"] == 2000.0
    session["render"]["target_lufs"] = None
    session["master"]["limiter"]["enabled"] = False
    out_dir = folder.parent / "r5"
    res = render_session(session, base, out_dir, write_stems=True, write_mp3=False)
    y, _ = audio.load(out_dir / next(t for t in res.tracks if t.id == bass["id"]).stem)
    raw = audio.load(folder / "Bass.wav")[0]
    first = lambda a: int(np.argmax(np.abs(a).max(axis=0) > 0.01))   # noqa: E731
    assert (first(y) - first(raw)) / SR == pytest.approx(2.0, abs=1 / SR)
    assert S.project_length_s(session) == pytest.approx(BARS * BAR + 2.0, abs=0.01)      # the end of the file now runs past the others
    with pytest.raises(S.SessionError) as e:
        S.shift_track(session, bass, -2500.0)
    assert "--advance-ms 2500.000" in " ".join(e.value.warnings or [])
    assert main(["session", "set", str(path), "--track", bass["id"], "--shift-ms", "0"]) == 1
    assert "other than 0" in capsys.readouterr().out


def test_inspect_with_a_session_names_the_track_and_recognises_a_placed_file(folders, capsys):
    from roughmix.cli import main
    folder = folders["region"]
    path = folder.parent / "s6.json"
    build_session(folder, path, crude=False)
    out = folder.parent / "i6.json"
    assert main(["inspect", str(folder), "--session", str(path), "--out", str(out)]) == 0
    res = json.load(open(out))
    placed = _bass_flag(res, "start_placed")
    assert placed and placed["level"] == "info" and "the session already starts bass at 4.99" in placed["message"]
    assert not _bass_flag(res, "start_found") and _bass_flag(res, "length_differs")
    # without a session the flag leaves the track to be named
    assert main(["inspect", str(folder), "--out", str(folder.parent / "i7.json")]) == 0
    assert "<track>" in _bass_flag(json.load(open(folder.parent / "i7.json")), "start_found")["message"]


def test_the_report_tells_the_owner_where_the_track_starts(folders):
    from roughmix.report import build_report
    folder = folders["region"]
    path = folder.parent / "s8.json"
    session, _ = build_session(folder, path, crude=False)
    text, _ = build_report(path)
    bass = next(t for t in session["tracks"] if t["instrument"] == "bass")
    assert f"**starts at {bass['clips'][0]['position']:.3f} s, not 0**: its file is {CUT:.3f} s shorter" in text
    assert any(h["summary"].startswith(bass["id"]) and "its clip now starts at" in h["summary"] for h in session["history"])
