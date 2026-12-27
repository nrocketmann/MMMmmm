"""Where a file starts on the timeline, for stems that do not span the session.

Stems bounced from one session cover the same range, so they share one length. A file of
another length was made another way: bounced as a region, a take kept from another pass,
trimmed by hand. Where it starts is then unknown, and `session init` places every file at
0 like the rest, which plays it at the wrong point of the song.

`find_placement` searches every placement in which at least half of the file lies over the
rest of the folder, with two measures that fail in different ways:

- attacks: the onset strength of the file against that of the rest. Sharp, to a frame, but
  music repeats, so a beat or a bar out is often nearly as good.
- pitch: chroma against chroma. Chords change over the bars, so it tells one bar from the
  next, but slowly: a chord lasts longer than the precision wanted.

A placement is trusted when both agree. Drums and other unpitched tracks get the attacks
alone, against a higher bar. `check_starts` runs the attack measure on every file of a
folder from what `inspect` already measured, in case a file of the right length was moved
inside its range.
"""

from __future__ import annotations

from collections import Counter

import numpy as np

from .. import audio, dsp

SR, HOP = 22050, 256          # attacks: one value per 11.6 ms
PITCH_HOP = 1102              # pitch: one value per 50 ms
PITCH_FMIN, PITCH_OCTAVES = 32.7, 5
LENGTH_TOLERANCE_S = 0.01     # stems of one bounce are the same length to the sample; this allows a conversion
MIN_OVERLAP = 0.5             # a placement keeps at least half of the file over the others
MIN_DURATION_S = 4.0          # less than this has too few attacks and chords to place
RIVAL_SEPARATION_S = 1.0      # a rival is the best match at least this far from the best one
Z_TRUSTED = 4.0               # the best match stands this many standard deviations above the rest of the map
MAX_CANDIDATES = 8            # more nearly-equal attack matches than this and the attacks say nothing
RIVAL_RATIO = 1.4             # ... and is this many times the best rival
Z_ALONE = 8.0                 # for a track judged on its attacks alone
AGREE_MS = 100.0              # attacks and pitch are looking at the same place within this
AGREE_MAX_MS = 600.0          # ... and never further than this, however long the chords
START_CHECK_S = 30.0          # a file of the right length is checked this far either side of 0
IN_PLACE_MS = 50.0           # a found start closer than this to 0 is 0: a player's own timing moves a match that far
START_CHECK_MIN_MS = 200.0    # a file of the right length only counts as moved this far from 0
MOVED_RATIO = 1.5             # ... and the match elsewhere has to be this many times the one at 0


def common_length(durations: list[float]) -> tuple[float | None, list[float]]:
    """The length most files share, and for each file how much longer than that it is.

    None when fewer than half share one: an export that trims the silence at the end (Logic's
    default) gives every file its own length and one start, so a length says nothing there.
    """
    if not durations:
        return None, []
    counts = Counter(round(float(d), 3) for d in durations)
    common = max(counts.items(), key=lambda kv: (kv[1], kv[0]))[0]
    if 2 * counts[common] < len(durations):
        return None, [0.0] * len(durations)
    return common, [round(float(d) - common, 4) for d in durations]


def lag_correlation(a: np.ndarray, b: np.ndarray, lo: int, hi: int) -> np.ndarray:
    """Correlation of ``a`` against ``b`` at every lag of frames from ``lo`` to ``hi``.

    Lag k pairs a[t] with b[t + k], so a file that belongs k frames after the start of the
    others has its peak at k. Each lag is normalised over the part that overlaps, so a
    short overlap does not read as a good match.
    """
    a = np.asarray(a, dtype=np.float64)
    b = np.asarray(b, dtype=np.float64)
    a = a - a.mean()
    b = b - b.mean()
    n = 1
    while n < max(len(a) + len(b), 2 * (max(abs(lo), abs(hi)) + 1)):
        n *= 2
    xc = np.fft.irfft(np.conj(np.fft.rfft(a, n)) * np.fft.rfft(b, n), n)
    xc = np.concatenate([xc[-(n // 2):], xc[: n // 2]])       # index j holds lag j - n // 2
    lags = np.arange(lo, hi + 1)
    xc = xc[lags + n // 2]
    power = np.concatenate([[0.0], np.cumsum(b ** 2)])
    over = power[np.clip(lags + len(a), 0, len(b))] - power[np.clip(lags, 0, len(b))]
    return xc / np.sqrt(float(np.sum(a ** 2)) * over + 1e-12)


def _peak(r: np.ndarray, i: int, lo: int, frames_per_s: float, median: float, sd: float) -> dict:
    """One point of a correlation map: its lag (refined between frames with a parabola), its value, and how far
    it stands above the map (``z``)."""
    delta = 0.0
    if 0 < i < r.size - 1:
        y0, y1, y2 = r[i - 1], r[i], r[i + 1]
        den = y0 - 2 * y1 + y2
        if den < 0:
            delta = float(np.clip(0.5 * (y0 - y2) / den, -0.5, 0.5))
    return {"offset_ms": round((lo + i + delta) * 1000.0 / frames_per_s, 1), "correlation": round(float(r[i]), 4),
            "z": round((float(r[i]) - median) / (sd + 1e-12), 2) if sd > 0 else 0.0}


def best_lag(r: np.ndarray, lo: int, frames_per_s: float) -> dict:
    """The best lag of a correlation map, and the best rival: the best value at least ``RIVAL_SEPARATION_S`` away.

    On repetitive material the rival is a bar out and nearly as high, and then the attacks alone
    do not place the file.
    """
    empty = {"offset_ms": None, "correlation": 0.0, "z": 0.0, "half_width_ms": 0.0, "rival_offset_ms": None, "rival_correlation": 0.0}
    r = np.asarray(r, dtype=np.float64)
    if r.size < 3:
        return empty
    median, sd = float(np.median(r)), float(np.std(r))
    i = int(np.argmax(r))
    far = np.abs(np.arange(r.size) - i) >= int(round(RIVAL_SEPARATION_S * frames_per_s))
    j = int(np.argmax(np.where(far, r, -np.inf)))
    # How wide the peak is where it is half way down to the map: as far as this measure's best lag can be
    # trusted. A chord lasts longer than the precision wanted, so for pitch this is a few hundred milliseconds.
    half = median + 0.5 * (float(r[i]) - median)
    left, right = i, i
    while left > 0 and r[left - 1] >= half:
        left -= 1
    while right < r.size - 1 and r[right + 1] >= half:
        right += 1
    return {**_peak(r, i, lo, frames_per_s, median, sd), "half_width_ms": round((i - left + right - i) * 500.0 / frames_per_s, 1),
            "rival_offset_ms": round((lo + j) * 1000.0 / frames_per_s, 1), "rival_correlation": round(float(r[j]), 4)}


def candidates(r: np.ndarray, lo: int, frames_per_s: float) -> list[dict]:
    """The local maxima of a correlation map that are nearly as good as the best one, best first.

    Music sits on a grid, so attacks can line up a beat or a bar out as well as in place. These
    are the placements the attacks cannot tell apart; pitch is used to choose between them.
    """
    r = np.asarray(r, dtype=np.float64)
    if r.size < 3:
        return []
    median, sd = float(np.median(r)), float(np.std(r))
    tops = np.where((r[1:-1] >= r[:-2]) & (r[1:-1] > r[2:]))[0] + 1
    tops = tops[r[tops] >= float(r.max()) / RIVAL_RATIO]
    out = sorted((_peak(r, int(i), lo, frames_per_s, median, sd) for i in tops), key=lambda c: -c["correlation"])
    return out[:MAX_CANDIDATES]


def _mono22(path) -> np.ndarray:
    x, _ = audio.load(path, SR)
    return dsp.to_mono(x).astype(np.float64)


def _attacks(y: np.ndarray) -> np.ndarray:
    import librosa

    return np.asarray(librosa.onset.onset_strength(y=y, sr=SR, hop_length=HOP), dtype=np.float64)


def _chroma(y: np.ndarray) -> np.ndarray:
    import librosa

    return np.asarray(librosa.feature.chroma_cqt(y=y, sr=SR, hop_length=PITCH_HOP, fmin=PITCH_FMIN,
                                                 n_octaves=PITCH_OCTAVES, bins_per_octave=36), dtype=np.float64)


def _strong(m: dict, floor: float) -> bool:
    return m["correlation"] > 0 and m["z"] >= floor and m["correlation"] >= RIVAL_RATIO * max(m["rival_correlation"], 0.0)


def where(ms: float | None) -> str:
    """A placement in words: relative to where the other stems start."""
    if ms is None:
        return "nowhere in particular"
    if abs(ms) < 1.0:
        return "where the other stems start"
    if ms > 0:
        return f"{ms / 1000:.3f} s later than the other stems"
    return f"{-ms / 1000:.3f} s earlier than the other stems (its first {-ms / 1000:.3f} s would lie before them and is missing)"


def _spread(m: dict) -> float:
    """How far either side of its best lag a measure is about as sure: the half-width of its peak, at least a frame."""
    return max(float(m.get("half_width_ms") or 0.0), 1000.0 * HOP / SR)


def judge(attacks: dict, pitch: dict | None, lo_ms: float, hi_ms: float, attack_candidates: list[dict] | None = None) -> tuple[str, float | None, str, dict]:
    """(confidence, offset in ms or None, why, the attack figures at that offset) for one file's measures."""
    none = dict(attacks)
    a, p = attacks["offset_ms"], (pitch["offset_ms"] if pitch is not None else None)
    if a is None or (pitch is not None and p is None):
        return "unknown", None, "too little audio to place it", none
    if abs(a - lo_ms) < 2 * 1000.0 * HOP / SR or abs(hi_ms - a) < 2 * 1000.0 * HOP / SR:
        return "low", None, (f"its best match ({where(a)}) is at the edge of the search: the file may run on beyond the others, "
                             "or not belong to this song at all"), none
    strong_p = pitch is not None and _strong(pitch, Z_TRUSTED)
    agree = AGREE_MS if p is None else max(AGREE_MS, min(pitch.get("half_width_ms") or 0.0, AGREE_MAX_MS))
    if strong_p and abs(a - p) > agree and attack_candidates and len(attack_candidates) < MAX_CANDIDATES:
        # The attacks' own best may be a beat out. A candidate the attacks rate nearly as good, where the pitch
        # peaks too, is the one both measures want; a pitch match that is not trusted cannot choose.
        near = [c for c in attack_candidates if abs(c["offset_ms"] - p) <= agree]
        if near:
            attacks = {**attacks, **max(near, key=lambda c: c["correlation"])}
            a = attacks["offset_ms"]
    strong_a = _strong(attacks, Z_TRUSTED)
    same_place = p is None or abs(a - p) <= agree
    if pitch is None:
        if _strong(attacks, Z_ALONE):
            return "high", a, (f"its attacks match the rest of the song with its start {where(a)} "
                               f"({attacks['correlation']:.2f}, to about ±{_spread(attacks)} ms; drums have no pitch to cross-check)"), attacks
        if strong_a:
            return "medium", a, (f"its attacks match the rest of the song with its start {where(a)} ({attacks['correlation']:.2f}); "
                                 "with no pitch to cross-check, that is not certain"), attacks
        return "low", a, f"its attacks match the rest of the song only weakly wherever it is put (best {attacks['correlation']:.2f} {where(a)})", attacks
    if same_place and strong_a and strong_p:
        return "high", a, (f"its attacks and its pitch both match the rest of the song with its start {where(a)} "
                           f"(attacks {attacks['correlation']:.2f}, pitch {pitch['correlation']:.2f}; to about ±{_spread(attacks)} ms)"), attacks
    if same_place and _strong(attacks, Z_ALONE):
        return "high", a, (f"its attacks match the rest of the song with its start {where(a)}, far above any other placement "
                           f"({attacks['correlation']:.2f}), and its pitch peaks in the same place"), attacks
    if same_place and (strong_a or strong_p):
        which = "attacks" if strong_a else "pitch"
        return "medium", a, f"its {which} match the rest of the song with its start {where(a)}; the other measure is too weak to confirm it", attacks
    if strong_p and not (strong_a or _strong(attacks, Z_ALONE)) and (len(attack_candidates or []) >= MAX_CANDIDATES
                                                                        or attacks["correlation"] < 1.15 * max(attacks["rival_correlation"], 0.0)):
        return "medium", p, (f"its pitch matches the rest of the song with its start {where(p)} ({pitch['correlation']:.2f}); "
                             "its attacks fit the song about equally well at many offsets, so they neither confirm nor contradict it"), attacks
    if not same_place:
        return "low", a, (f"its attacks match the rest of the song best {where(a)} and its pitch {where(p)}: "
                          "they disagree, so neither is trusted"), attacks
    return "low", a, f"neither its attacks nor its pitch match the rest of the song with much confidence, wherever it is put (best {where(a)})", attacks


def measure(track: np.ndarray, reference: np.ndarray, *, pitched: bool = True, pitch_reference: np.ndarray | None = None) -> dict:
    """Place one 22.05 kHz mono signal against the mono mix of the rest.

    ``pitch_reference`` is the mix to compare pitch with when it should not be ``reference``:
    drums have no chords, so for a pitched file the other pitched files make the cleaner
    comparison.
    """
    fps = SR / HOP
    t_len, r_len = track.size / SR, reference.size / SR
    if min(t_len, r_len) < MIN_DURATION_S:
        return {"confidence": "unknown", "offset_ms": None, "note": f"under {MIN_DURATION_S:g} s of audio to place it by"}
    keep = MIN_OVERLAP * min(t_len, r_len)
    lo_s, hi_s = -(t_len - keep), r_len - keep
    lo, hi = int(round(lo_s * fps)), int(round(hi_s * fps))
    attack_map = lag_correlation(_attacks(track), _attacks(reference), lo, hi)
    out: dict = {"searched_s": [round(lo_s, 2), round(hi_s, 2)], "attacks": best_lag(attack_map, lo, fps),
                 "attack_candidates": candidates(attack_map, lo, fps)}
    if pitched:
        other = pitch_reference if pitch_reference is not None and pitch_reference.size else reference
        c, g = _chroma(track), _chroma(other)
        pfps = SR / PITCH_HOP
        plo, phi = int(round(lo_s * pfps)), int(round(hi_s * pfps))
        per_class = [lag_correlation(c[d], g[d], plo, phi) for d in range(c.shape[0])]
        out["pitch"] = best_lag(np.mean(per_class, axis=0), plo, pfps)
    confidence, offset_ms, note, attacks = judge(out["attacks"], out.get("pitch") if pitched else None, lo_s * 1000.0, hi_s * 1000.0,
                                                 out["attack_candidates"])
    if attacks["offset_ms"] != out["attacks"]["offset_ms"]:
        out["attacks_best"] = out.pop("attacks")        # the pitch chose a candidate the attacks rated nearly as good
    out["attacks"] = attacks
    out.update(confidence=confidence, offset_ms=offset_ms, note=note, precision_ms=round(_spread(attacks), 1))
    return out


def _mix(paths) -> np.ndarray:
    """The plain mix of some files, as 22.05 kHz mono."""
    others = [_mono22(p) for p in paths]
    mix = np.zeros(max(o.size for o in others), dtype=np.float64)
    for o in others:
        mix[: o.size] += o
    return mix / len(others)


def check_starts(envelopes: list[tuple[str, np.ndarray]]) -> dict[str, dict]:
    """Whether each file of equal length sits where the others do, from their onset envelopes.

    ``envelopes`` are (name, onset strength) as `inspect` measures them, all starting at the
    same point. For each file the map runs ``START_CHECK_S`` either side of 0 against the sum of
    all the others; a file in place peaks at 0. Only meant to catch a file that was moved
    whole: a match elsewhere has to beat the one at 0 clearly to be worth a second look. A
    steady pattern (a closed hat on eighths) matches the song at many offsets, 0 included,
    so it passes: where it never changes, a moved file cannot be told from one in place.
    """
    fps = SR / HOP
    if len(envelopes) < 2:
        return {}
    n = max(len(e) for _, e in envelopes)
    padded = [(name, np.pad(np.asarray(e, dtype=np.float64), (0, n - len(e)))) for name, e in envelopes]
    total = sum(e for _, e in padded)
    away_from = int(round(START_CHECK_MIN_MS / 1000.0 * fps))
    out: dict[str, dict] = {}
    for name, e in padded:
        rest = total - e
        if e.std() < 1e-9 or rest.std() < 1e-9:
            continue
        reach = min(int(round(START_CHECK_S * fps)), n // 2 - 1)
        if reach < away_from + 2:
            continue
        r = lag_correlation(e, rest, -reach, reach)
        away = np.abs(np.arange(r.size) - reach) >= away_from
        j = int(np.argmax(np.where(away, r, -np.inf)))
        sd = float(np.std(r))
        out[name] = {
            "correlation": round(float(r[reach]), 4),
            "elsewhere_offset_ms": round((j - reach) * 1000.0 / fps, 1),
            "elsewhere_correlation": round(float(r[j]), 4),
            "z": round((float(r[j]) - float(np.median(r))) / (sd + 1e-12), 2) if sd > 0 else 0.0,
        }
    return out


def moved_whole(found: dict) -> bool:
    """Whether `check_starts` found a file of the right length sounding as if it were moved."""
    return (found["elsewhere_correlation"] > 0 and found["z"] >= Z_TRUSTED
            and found["elsewhere_correlation"] >= MOVED_RATIO * max(found["correlation"], 0.0))


def analyse_folder(entries: list[dict]) -> list[dict | None]:
    """Place the files of a folder.

    ``entries`` are dicts with ``name``, ``path``, ``duration_s``, ``pitched`` and ``envelope``
    (onset strength or None). Returns one result per entry: what was found, or None where the
    file is of the common length and sits where the others do. A file of another length than the
    others is always searched. A file of the right length is searched too when its attacks sound
    better elsewhere than at 0 (it may have been moved inside its range) and reported only when
    both measures are sure of where it went (``full_length`` marks it). The rest of a full-length file is the other full-length files, so a
    misplaced odd file does not pull the answer.
    """
    common, diffs = common_length([e["duration_s"] for e in entries])
    if common is None:
        return [None] * len(entries)
    full = [(e, d) for e, d in zip(entries, diffs) if abs(d) <= LENGTH_TOLERANCE_S]
    odd = [(e, d) for e, d in zip(entries, diffs) if abs(d) > LENGTH_TOLERANCE_S]
    everything = [(e["path"], e["pitched"]) for e in entries]
    of_full = [(e["path"], e["pitched"]) for e, _ in full]

    def mixes(pool: list[tuple[str, bool]]) -> tuple[np.ndarray, np.ndarray | None]:
        tuned = [p for p, pitched in pool if pitched]
        return _mix([p for p, _ in pool]), (_mix(tuned) if tuned else None)

    rest_of_full = mixes(of_full) if len(full) >= 2 else None      # built once: every odd file is placed against it

    def search(e: dict, d: float) -> dict:
        is_full = abs(d) <= LENGTH_TOLERANCE_S
        if not is_full and of_full:
            reference, tuned = (mixes(of_full) if rest_of_full is None else rest_of_full)
        elif is_full and rest_of_full is not None:
            reference, tuned = mixes([x for x in of_full if x[0] != e["path"]])
        else:
            reference, tuned = mixes([x for x in everything if x[0] != e["path"]])
        found = measure(_mono22(e["path"]), reference, pitched=e["pitched"], pitch_reference=tuned)
        found["length_diff_s"] = d
        if found["offset_ms"] is not None and abs(found["offset_ms"]) < (START_CHECK_MIN_MS if is_full else IN_PLACE_MS):
            found["measured_offset_ms"] = found["offset_ms"]
            found["offset_ms"] = 0.0
            if found["confidence"] != "low":
                found["note"] = f"it starts where the other stems start (its best match is {found['measured_offset_ms']:+.0f} ms from theirs, within a player's timing)"
        return found

    out: dict[str, dict] = {}
    for e, d in odd:
        out[e["name"]] = search(e, d)
    checks = check_starts([(e["name"], e["envelope"]) for e, _ in full if e["envelope"] is not None])
    for e, d in full:
        found = checks.get(e["name"])
        if found and moved_whole(found):
            placed = search(e, d)
            if placed["confidence"] == "high" and placed["offset_ms"]:
                # A file of the right length is in place unless both measures are sure it is not: a sparse or
                # steady track (a kick, a closed hat) matches the song about equally well at many offsets, and
                # a question about every drum would be a question about nothing.
                placed["full_length"] = True
                out[e["name"]] = placed
    return [out.get(e["name"]) for e in entries]


def action_for(offset_ms: float | None) -> tuple[str, str]:
    """(what to do, the `session set` options that do it) for a file that starts ``offset_ms`` from the others.

    Later than the others: the clip starts there. Earlier: nothing can start before 0, so the
    first part of the file is dropped instead, the way `--advance-ms` does it.
    """
    if offset_ms is None:
        return "", ""
    if offset_ms >= 0:
        return f"start it at {offset_ms / 1000:.3f} s", f"--shift-ms {offset_ms:.1f}"
    return (f"drop its first {-offset_ms / 1000:.3f} s, so that what is left lines up with the others",
            f"--advance-ms {-offset_ms:.1f}")
