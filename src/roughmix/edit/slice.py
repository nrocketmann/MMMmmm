"""`roughmix slice`: find hits, then write clips with fades to the session.

Two modes:

* ``onsets`` (drums): detect hits on a trigger (the sum of the tracks being cut,
  or another track), then cut *every* selected track at the same points. Cutting
  mics of one kit separately breaks the phase between them, so the cut points
  are shared. With no ``hold_ms`` the regions tile the timeline: nothing is
  removed and a re-render matches the unsliced mix outside the fades. With
  ``hold_ms`` each region ends that long after its hit, which is slicing used as
  a gate: the spill between hits goes away, the natural ring stays.
* ``silence`` (any instrument): keep the parts above a threshold, drop the rest.
  ``group_cut`` unions the regions across the selected tracks so a tom mic stays
  open wherever the kit plays.

Timing is never moved unless ``quantize`` is asked for.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from .. import dsp, session as S
from ..analyze import phase as _phase
from ..analyze import plots
from ..effects import _note_beats

INSTRUMENT_BANDS_HZ = {
    "kick": (None, 150.0),
    "snare": (120.0, 10000.0),
    "tom": (60.0, 400.0),
    "hats": (5000.0, None),
    "ride": (4000.0, None),
    "crash": (3000.0, None),
    "percussion": (200.0, 12000.0),
    "auto": (None, None),
}
MIN_GAP_MS = {"kick": 90.0, "snare": 70.0, "tom": 80.0, "hats": 45.0, "ride": 45.0, "crash": 250.0, "percussion": 50.0, "auto": 60.0}


@dataclass
class HitList:
    times_s: np.ndarray
    strengths: np.ndarray
    envelope_rate: float
    trigger_peak_db: float = 0.0
    notes: list[str] = field(default_factory=list)

    def to_json(self) -> dict:
        span = float(self.times_s[-1] - self.times_s[0]) if self.times_s.size > 1 else 0.0
        return {
            "count": int(self.times_s.size),
            "per_second": round(float(self.times_s.size / span), 2) if span > 0 else 0.0,
            "times_s": [round(float(t), 4) for t in self.times_s[:2000]],
            "strengths": [round(float(s), 3) for s in self.strengths[:2000]],
            "first_hit_s": round(float(self.times_s[0]), 4) if self.times_s.size else None,
            "last_hit_s": round(float(self.times_s[-1]), 4) if self.times_s.size else None,
            "notes": self.notes,
        }


def _peak_env_db(y: np.ndarray, sr: int, win_ms: float = 8.0) -> np.ndarray:
    """Sliding maximum of |y| over a short window, in dB.

    A peak envelope rather than an RMS one: an 8 ms window is shorter than the
    period of anything above about 60 Hz... and for 40-60 Hz the ripple stays
    under 1.5 dB, where a 4 ms RMS window on a bass note ripples by 10 dB.
    """
    from scipy.ndimage import maximum_filter1d

    win = max(1, int(win_ms / 1000.0 * sr))
    env = maximum_filter1d(np.abs(y.astype(np.float64)), size=win, mode="nearest")
    return dsp.lin_to_db_array(env)


def _envelope_hits(env_db: np.ndarray, sr: int, *, rise_db: float, gap_s: float, rise_ms: float = 10.0) -> tuple[np.ndarray, np.ndarray]:
    """Hits from an envelope: a rise of rise_db within rise_ms, searched with scipy.

    Works where spectral flux does not (kick, bass, toms: narrow-band attacks that
    barely register across mel bands). Returns (times_s, rise in dB).
    """
    from scipy.signal import find_peaks

    k = max(1, int(rise_ms / 1000.0 * sr))
    rise = np.zeros_like(env_db)
    rise[k:] = env_db[k:] - env_db[:-k]
    floor = float(np.percentile(env_db, 10))
    peaks, _ = find_peaks(rise, height=rise_db, distance=max(1, int(gap_s * sr)))
    keep = [i for i in peaks if env_db[i] > floor + 12.0]
    if not keep:
        return np.zeros(0), np.zeros(0)
    peaks = np.asarray(keep, dtype=int)
    # The hit starts where the rise began: walk back to the foot of the ramp.
    starts = []
    for i in peaks:
        j = i
        limit = env_db[i] - rise_db
        while j > 0 and j > i - 4 * k and env_db[j - 1] > limit:
            j -= 1
        starts.append(j / sr)
    return np.asarray(starts), rise[peaks]


def find_hits(mono: np.ndarray, sr: int, *, instrument: str = "auto", sensitivity: float = 1.0,
              min_gap_ms: float | None = None, max_hits_per_s: float = 25.0) -> HitList:
    """Onset times on a mono trigger, backtracked to the start of each rise.

    Two detectors are unioned. An envelope detector catches a rise of at least
    6 dB in 10 ms (scaled by ``sensitivity``): kick, bass, toms. A spectral-flux
    detector (librosa, 64-sample hop) adds sharper hits, but a flux hit only
    counts if it is at least a quarter of a typical strong peak and the
    envelope actually rises by 3 dB within 20 ms, which keeps slow swells,
    vibrato and tremolo from registering as hits. ``instrument`` picks the band
    the trigger is filtered to first.
    """
    import librosa

    lo, hi = INSTRUMENT_BANDS_HZ.get(instrument, (None, None))
    y = dsp.bandpassed(mono, sr, lo, hi, order=4) if (lo or hi) else dsp.to_mono(mono)
    peak = dsp.peak(y)
    if peak <= 0:
        return HitList(np.zeros(0), np.zeros(0), sr / 64.0, -240.0, ["trigger is silent"])
    y = (y / peak).astype(np.float32)  # librosa's defaults assume +-1 audio
    pre = int(0.05 * sr)  # 50 ms of silence so a hit at t=0 registers as a rise
    yp = np.concatenate([np.zeros(pre, dtype=np.float32), y])
    gap = (min_gap_ms if min_gap_ms is not None else MIN_GAP_MS.get(instrument, 60.0)) / 1000.0
    sens = float(np.clip(sensitivity, 0.25, 2.0))
    notes: list[str] = []

    # 1. Envelope rise.
    env_db = _peak_env_db(yp, sr, 8.0)
    env_times, env_rise = _envelope_hits(env_db, sr, rise_db=6.0 + 6.0 * (1.0 - sens), gap_s=gap)
    confirm_db = _peak_env_db(yp, sr, 20.0)
    k20 = max(1, int(0.02 * sr))
    rise20 = np.zeros_like(confirm_db)
    rise20[k20:] = confirm_db[k20:] - confirm_db[:-k20]

    # 2. Spectral flux, confirmed by an envelope rise.
    hop = 64
    frame_rate = sr / hop
    oenv = librosa.onset.onset_strength(y=yp, sr=sr, hop_length=hop, lag=1, max_size=1)
    flux_times, flux_strength = np.zeros(0), np.zeros(0)
    if oenv.size >= 3:
        pos = oenv[oenv > 0]
        strong = float(np.percentile(pos, 98)) if pos.size else 0.0
        wait = max(1, int(round(gap * frame_rate)))
        cands = librosa.util.peak_pick(oenv, pre_max=1, post_max=1, pre_avg=max(1, int(0.05 * frame_rate)),
                                       post_avg=max(1, int(0.05 * frame_rate)), delta=max(1e-4, strong * 0.03), wait=wait)
        if cands.size:
            typical = float(np.percentile(oenv[cands], 90))
            cands = cands[oenv[cands] >= typical * 0.25 * (2.0 - sens)]
            confirmed = []
            for c in cands:
                i = int(c * hop)
                j = min(rise20.size, i + int(0.01 * sr))
                if j > i and float(rise20[i:j].max()) >= 3.0:
                    confirmed.append(c)
            if confirmed:
                cands = np.asarray(confirmed, dtype=int)
                frames = np.asarray(librosa.onset.onset_backtrack(cands, oenv))  # last local minimum before each peak
                flux_times = np.maximum(frames / frame_rate - pre / sr, 0.0)
                flux_strength = oenv[cands]

    # 3. Union: hits closer than the gap collapse into the earliest.
    all_t = np.concatenate([env_times - pre / sr, flux_times])
    all_s = np.concatenate([env_rise / max(1e-9, float(env_rise.max()) if env_rise.size else 1.0) if env_rise.size else np.zeros(0),
                            flux_strength / max(1e-9, strong) if flux_strength.size else np.zeros(0)])
    times: list[float] = []
    strengths: list[float] = []
    for i in np.argsort(all_t):
        t = max(0.0, float(all_t[i]))
        if all(abs(t - u) >= gap for u in times):
            times.append(t)
            strengths.append(float(all_s[i]))
    times_a = np.asarray(times)
    span = float(times_a[-1] - times_a[0]) if times_a.size > 1 else 0.0
    if times_a.size and span > 0 and times_a.size / span > max_hits_per_s:
        notes.append(f"{times_a.size} hits found, more than {max_hits_per_s:g}/s; the trigger is probably noisy (lower sensitivity or pick a cleaner trigger)")
    return HitList(times_a, np.asarray(strengths), frame_rate, dsp.lin_to_db(peak), notes)


def build_regions(times: np.ndarray, total_s: float, *, pre_ms: float, hold_ms: float | None, min_len_ms: float = 10.0) -> list[tuple[float, float]]:
    """(start, end) in seconds. Tiles the timeline; with hold_ms, ends each region after its hit."""
    pre = pre_ms / 1000.0
    if times.size == 0:
        return [(0.0, total_s)]
    regions: list[tuple[float, float]] = []
    for i, t in enumerate(times):
        start = max(0.0, t - pre)
        if hold_ms is None:
            end = max(times[i + 1] - pre, start + min_len_ms / 1000.0) if i + 1 < times.size else total_s
        else:
            end = min(total_s, t + hold_ms / 1000.0)
            if i + 1 < times.size:
                end = min(end, max(times[i + 1] - pre, start + min_len_ms / 1000.0))
        if end - start >= min_len_ms / 1000.0:
            regions.append((start, end))
    return regions


def silence_regions(mono: np.ndarray, sr: int, *, threshold_db: float, min_len_ms: float, pad_ms: float, merge_gap_ms: float,
                    total_s: float | None = None) -> list[tuple[float, float]]:
    """Regions where a 20 ms RMS envelope stays above threshold, padded and merged."""
    total = total_s if total_s is not None else mono.size / sr
    t, env = dsp.envelope_db(mono, sr, 20.0, 10.0)
    loud = env > threshold_db
    regions: list[tuple[float, float]] = []
    start = None
    for i, v in enumerate(loud):
        if v and start is None:
            start = float(t[i])
        elif not v and start is not None:
            regions.append((start, float(t[i]) + 0.02))
            start = None
    if start is not None:
        regions.append((start, float(t[-1]) + 0.02))
    merged: list[list[float]] = []
    for s, e in regions:
        if merged and s - merged[-1][1] <= merge_gap_ms / 1000.0:
            merged[-1][1] = e
        else:
            merged.append([s, e])
    pad = pad_ms / 1000.0
    out = []
    for s, e in merged:
        s2, e2 = max(0.0, s - pad), min(total, e + pad)
        if (e2 - s2) >= min_len_ms / 1000.0:
            out.append((s2, e2))
    return out if out else [(0.0, total)]


def union(regions_list: list[list[tuple[float, float]]], total_s: float) -> list[tuple[float, float]]:
    allr = sorted((s, e) for regs in regions_list for s, e in regs)
    out: list[list[float]] = []
    for s, e in allr:
        if out and s <= out[-1][1]:
            out[-1][1] = max(out[-1][1], e)
        else:
            out.append([s, e])
    return [(s, e) for s, e in out]


def grid_beats(grid: str) -> float:
    """'1/16' -> 0.25 beats; dotted '.' and triplet 't' suffixes allowed."""
    return _note_beats(grid) if "/" in grid else float(grid)


def quantize_shifts(times: np.ndarray, *, tempo: float, grid: str, strength: float, max_shift_ms: float) -> np.ndarray:
    """How far each hit would move toward the nearest grid line (seconds, + = later)."""
    step_s = grid_beats(grid) * 60.0 / tempo
    out = np.zeros(times.size)
    for i, t in enumerate(times):
        d = (round(t / step_s) * step_s - t) * strength
        out[i] = d if abs(d) <= max_shift_ms / 1000.0 else 0.0
    return out


def _clips_for(regions: list[tuple[float, float]], shifts: np.ndarray, old_clips: list[dict], sr: int, *, fade_in_ms: float,
               fade_out_ms: float, fade_shape: str, slide_inside: bool, label: str) -> list[dict]:
    """Clip dicts for the regions, which are in timeline seconds.

    ``old_clips`` say where in the source the timeline currently plays from: a track moved with
    ``--advance-ms`` (or cut before) keeps its timing. With a quantize shift the audio moves: in tile
    mode it slides inside fixed boundaries, in hold mode the whole region moves with its hit.
    """
    old = sorted(old_clips, key=lambda c: c["position"])

    def frames(seconds: float) -> float:
        return round(seconds * sr) / sr     # whole samples, so that every mic of a kit is cut at the same one

    placed = []
    for k, (s, e) in enumerate(regions):
        d = frames(float(shifts[k])) if k < shifts.size else 0.0
        s, e = frames(s), frames(e)
        was = next((c for c in reversed(old) if c["position"] <= (s + e) / 2.0), old[0])
        source = s + float(was["source_start"]) - float(was["position"])
        position = s
        if slide_inside:
            source -= d
        else:
            position += d
        lost = max(0.0, -position, -source)     # nothing plays before 0:00 or before the source starts
        placed.append({"position": position + lost, "source_start": source + lost, "length": e - s - lost, "gain_db": float(was.get("gain_db", 0.0) or 0.0)})
    for a, b in zip(placed, placed[1:]):        # a region moved later stops where the next one starts
        a["length"] = min(a["length"], b["position"] - a["position"])
    clips = []
    for c in placed:
        if c["length"] <= 0:
            continue
        clips.append({
            "source": old[0]["source"], "source_start": round(c["source_start"], 6), "length": round(c["length"], 6), "position": round(c["position"], 6),
            "fade_in": round(min(fade_in_ms / 1000.0, c["length"] / 2.0), 6), "fade_out": round(min(fade_out_ms / 1000.0, c["length"] / 2.0), 6),
            "fade_shape": fade_shape, "gain_db": c["gain_db"], "name": f"{label}{len(clips) + 1}",
        })
    return clips


def slice_tracks(session: dict, base_dir: Path, track_ids: list[str], *, mode: str = "onsets", instrument: str = "auto",
                 trigger: str | None = None, pre_ms: float = 5.0, hold_ms: float | None = None, fade_in_ms: float = 2.0,
                 fade_out_ms: float = 15.0, fade_shape: str = "linear", sensitivity: float = 1.0, min_gap_ms: float | None = None,
                 threshold_db: float = -55.0, min_len_ms: float = 60.0, pad_ms: float = 40.0, merge_gap_ms: float = 150.0,
                 group_cut: bool = True, drop_lead: bool = False, quantize: dict | None = None, dry_run: bool = False,
                 plots_dir: Path | None = None, time_range: tuple[float, float] | None = None) -> dict:
    """Detect and (unless dry_run) rewrite the clips of the selected tracks. Returns a JSON-ready report."""
    tracks = []
    for tid in track_ids:
        t = S.track_by_id(session, tid)
        if t is None:
            raise S.SessionError([f"slice: unknown track '{tid}'"])
        tracks.append(t)
    for t in tracks:
        sources = {c.get("source") for c in t.get("clips", [])}
        if len(sources) != 1:
            raise S.SessionError([f"slice: track '{t['id']}' uses {len(sources)} sources; slicing expects one source per track"])
    sr = int(session["sample_rate"])
    total = dsp.seconds_to_frames(S.project_length_s(session), sr)
    total_s = total / sr
    needed = list(tracks)
    if trigger:
        trigger_track = S.track_by_id(session, trigger)
        if trigger_track is None:
            raise S.SessionError([f"slice: unknown trigger track '{trigger}'"])
        if trigger_track not in needed:
            needed.append(trigger_track)
    raw, _ = _phase.load_tracks(session, base_dir, needed, sr, total)
    if trigger:
        trig = raw[trigger]
    else:
        trig = np.mean([raw[t["id"]] for t in tracks], axis=0)

    notes: list[str] = []
    if mode == "silence":
        per_track = {t["id"]: silence_regions(raw[t["id"]], sr, threshold_db=threshold_db, min_len_ms=min_len_ms, pad_ms=pad_ms,
                                              merge_gap_ms=merge_gap_ms, total_s=total_s) for t in tracks}
        if group_cut and len(tracks) > 1:
            regions_by_track = {t["id"]: union(list(per_track.values()), total_s) for t in tracks}
            notes.append(f"silence mode, group cut: {len(regions_by_track[tracks[0]['id']])} shared region(s) above {threshold_db:g} dBFS")
        else:
            regions_by_track = per_track
            notes.append("silence mode: " + ", ".join(f"{k}: {len(v)} region(s)" for k, v in per_track.items()))
        hits = HitList(np.zeros(0), np.zeros(0), sr / 64.0, dsp.lin_to_db(dsp.peak(trig)))
        shifts = np.zeros(0)
    else:
        hits = find_hits(trig, sr, instrument=instrument, sensitivity=sensitivity, min_gap_ms=min_gap_ms)
        regions = build_regions(hits.times_s, total_s, pre_ms=pre_ms, hold_ms=hold_ms)
        drop = 1 if (drop_lead and hits.times_s.size and regions and regions[0][0] > 0.005 and hold_ms is None) else 0
        if drop:
            regions = regions[drop:]
        shifts = np.zeros(max(0, len(regions)))
        if quantize and hits.times_s.size:
            tempo = float(quantize.get("tempo") or session.get("tempo") or 0.0)
            if not tempo:
                raise S.SessionError(["slice: quantize needs a tempo (session.tempo or --tempo)"])
            shifts = quantize_shifts(hits.times_s, tempo=tempo, grid=str(quantize.get("grid", "1/16")), strength=float(quantize.get("strength", 1.0)),
                                     max_shift_ms=float(quantize.get("max_shift_ms", 40.0)))[drop:]
            moved = int(np.count_nonzero(shifts))
            notes.append(f"quantize: {moved} of {hits.times_s.size} hits moved by up to {np.abs(shifts).max() * 1000 if moved else 0:.1f} ms (asked for)")
        regions_by_track = {t["id"]: regions for t in tracks}
        notes.extend(hits.notes)
        if hits.times_s.size:
            kept = sum(e - s for s, e in regions)
            notes.append(f"{hits.times_s.size} hits; regions cover {kept / total_s:.1%} of the timeline"
                         + (" (nothing removed between hits)" if hold_ms is None else f" (each hit kept for {hold_ms:g} ms)"))
        if hold_ms is None and not drop and not quantize:
            notes.append("regions tile the timeline: the render is unchanged outside the fades")

    report: dict = {
        "mode": mode, "instrument": instrument if mode == "onsets" else None, "trigger": trigger or "mean of selected tracks",
        "sample_rate": sr, "tracks": [t["id"] for t in tracks], "hits": hits.to_json(), "dry_run": dry_run, "notes": notes, "plots": [],
        "region_count": {tid: len(r) for tid, r in regions_by_track.items()},
        "regions": {tid: [[round(s, 4), round(e, 4)] for s, e in r[:500]] for tid, r in regions_by_track.items()},
    }
    if plots_dir:
        plots_dir = Path(plots_dir)
        markers = [float(x) for x in hits.times_s]
        label = ", ".join(t["id"] for t in tracks)
        report["plots"].append(plots.waveform(plots_dir / "slice_overview.png", trig[None, :], sr, title=f"Trigger for {label}: {hits.times_s.size} detected hits", markers_s=markers))
        if time_range or hits.times_s.size:
            lo, hi = time_range or (max(0.0, float(hits.times_s[0]) - 0.2), max(0.0, float(hits.times_s[0]) - 0.2) + 6.0)
            report["plots"].append(plots.waveform(plots_dir / "slice_zoom.png", trig[None, :], sr, title=f"Zoom {lo:.2f}-{hi:.2f} s, red lines = hits", markers_s=markers, window=(lo, hi)))
    if dry_run:
        return report
    for t in tracks:
        t["clips"] = _clips_for(regions_by_track[t["id"]], shifts, t["clips"], sr, fade_in_ms=fade_in_ms, fade_out_ms=fade_out_ms, fade_shape=fade_shape,
                                slide_inside=hold_ms is None and mode == "onsets", label=f"{t['id']} ")
    what = (f"{hits.times_s.size} hits, " + (f"each kept {hold_ms:g} ms" if hold_ms is not None else "nothing removed")) if mode == "onsets" else "silence stripped"
    S.add_history(session, "slice", f"{what} on {', '.join(t['id'] for t in tracks)}")
    return report
