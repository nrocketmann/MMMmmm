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

import os
from collections import Counter
from pathlib import Path

import numpy as np

from .. import audio, dsp

SR, HOP = 22050, 256          # attacks: one value per 11.6 ms
PITCH_HOP = 1102              # pitch: one value per 50 ms
PITCH_FMIN, PITCH_OCTAVES = 32.7, 5
LENGTH_TOLERANCE_S = 0.01     # stems of one bounce are the same length to the sample; this allows a conversion
MIN_OVERLAP = 0.5             # a placement keeps at least half of the file over the others
MIN_DURATION_S = 4.0          # less than this has too few attacks and chords to place
RIVAL_SEPARATION_S = 1.0      # a rival is the best match at least this far from the best one
Z_TRUSTED = 5.0               # the best match stands this many standard deviations above the rest of the map
RIVAL_RATIO = 1.4             # ... and is this many times the best rival
Z_ALONE = 8.0                 # for a track judged on its attacks alone
AGREE_MS = 100.0              # attacks and pitch are looking at the same place within this
START_CHECK_S = 30.0          # a file of the right length is checked this far either side of 0
START_CHECK_MIN_MS = 200.0    # a match closer to 0 than this counts as "at 0"


def common_length(durations: list[float]) -> tuple[float | None, list[float]]:
    """The length most files share, and for each file how much longer than that it is."""
    if not durations:
        return None, []
    counts = Counter(round(float(d), 3) for d in durations)
    common = max(counts.items(), key=lambda kv: (kv[1], kv[0]))[0]
    return common, [round(float(d) - common, 4) for d in durations]


def lag_correlation(a: np.ndarray, b: np.ndarray, lo: int, hi: int) -> np.ndarray:
    """Correlation of ``a`` against ``b`` at every lag of frames from ``lo`` to ``hi``.

    Lag k pairs a[t] with b[t + k], so a file that belongs k frames after the start of the
    others has its peak at k. Each lag is normalised over the part that overlaps, so a
    short overlap does not read as a good match.
    """
    a = np.asarray(a, dtype=np.float64)
    b = np.asarray(b, dtype=np.float64)
    a -= a.mean()
    b -= b.mean()
    n = 1
    while n < len(a) + len(b):
        n *= 2
    xc = np.fft.irfft(np.conj(np.fft.rfft(a, n)) * np.fft.rfft(b, n), n)
    xc = np.concatenate([xc[-(n // 2):], xc[: n // 2]])       # index j holds lag j - n // 2
    lags = np.arange(lo, hi + 1)
    xc = xc[lags + n // 2]
    power = np.concatenate([[0.0], np.cumsum(b ** 2)])
    over = power[np.clip(lags + len(a), 0, len(b))] - power[np.clip(lags, 0, len(b))]
    return xc / np.sqrt(float(np.sum(a ** 2)) * over + 1e-12)


def best_lag(r: np.ndarray, lo: int, frames_per_s: float) -> dict:
    """The best lag of a correlation map, how far it stands above the map, and the best rival.

    The lag is refined between frames with a parabola through the peak. ``z`` is the peak's
    distance from the map's median in standard deviations of the map. The rival is the best
    value at least ``RIVAL_SEPARATION_S`` away: on repetitive material it is a bar out and
    nearly as high, and then the placement is one of two.
    """
    r = np.asarray(r, dtype=np.float64)
    if r.size < 3:
        return {"offset_ms": None, "correlation": 0.0, "z": 0.0, "rival_offset_ms": None, "rival_correlation": 0.0}
    i = int(np.argmax(r))
    delta = 0.0
    if 0 < i < r.size - 1:
        y0, y1, y2 = r[i - 1], r[i], r[i + 1]
        den = y0 - 2 * y1 + y2
        if den < 0:
            delta = float(np.clip(0.5 * (y0 - y2) / den, -0.5, 0.5))
    far = np.abs(np.arange(r.size) - i) >= int(round(RIVAL_SEPARATION_S * frames_per_s))
    j = int(np.argmax(np.where(far, r, -np.inf)))
    sd = float(np.std(r))
    return {
        "offset_ms": round((lo + i + delta) * 1000.0 / frames_per_s, 1),
        "correlation": round(float(r[i]), 4),
        "z": round((float(r[i]) - float(np.median(r))) / (sd + 1e-12), 2) if sd > 0 else 0.0,
        "rival_offset_ms": round((lo + j) * 1000.0 / frames_per_s, 1),
        "rival_correlation": round(float(r[j]), 4),
    }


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


def where(ms: float) -> str:
    """A placement in words: relative to where the other stems start."""
    if ms is None:
        return "nowhere in particular"
    if abs(ms) < 1.0:
        return "where the other stems start"
    return f"{ms / 1000:.3f} s later than the other stems" if ms > 0 else \
        f"{-ms / 1000:.3f} s earlier than the other stems (its first {-ms / 1000:.3f} s would lie before them and is missing)"


def judge(attacks: dict, pitch: dict | None, lo_ms: float, hi_ms: float) -> tuple[str, float | None, str]:
    """(confidence, offset in ms or None, why) for one file's measures."""
    a = attacks["offset_ms"]
    if a is None:
        return "unknown", None, "too little audio to place it"
    if abs(a - lo_ms) < 2 * 1000.0 * HOP / SR or abs(hi_ms - a) < 2 * 1000.0 * HOP / SR:
        return "low", None, (f"its best match ({where(a)}) is at the edge of the search: the file may run on beyond the others, "
                             "or not belong to this song at all")
    strong_a, strong_p = _strong(attacks, Z_TRUSTED), (pitch is not None and _strong(pitch, Z_TRUSTED))
    if pitch is None:
        if _strong(attacks, Z_ALONE):
            return "high", a, f"its attacks match the rest of the song with its start {where(a)} ({attacks['correlation']:.2f}; drums have no pitch to cross-check)"
        if strong_a:
            return "medium", a, f"its attacks match the rest of the song with its start {where(a)} ({attacks['correlation']:.2f}); with no pitch to cross-check, that is not certain"
        return "low", a, f"its attacks match the rest of the song only weakly wherever it is put (best {attacks['correlation']:.2f} {where(a)})"
    p = pitch["offset_ms"]
    if p is None:
        return "low", None, "too little audio to place it"
    if abs(a - p) <= AGREE_MS and strong_a and strong_p:
        return "high", a, (f"its attacks and its pitch both match the rest of the song with its start {where(a)} "
                           f"(attacks {attacks['correlation']:.2f}, pitch {pitch['correlation']:.2f})")
    if abs(a - p) <= AGREE_MS and (strong_a or strong_p):
        which = "attacks" if strong_a else "pitch"
        return "medium", a, (f"its {which} match the rest of the song with its start {where(a)}; "
                             f"the other measure is too weak to confirm it")
    return "low", a, (f"its attacks match the rest of the song best {where(a)} and its pitch {where(p)}: "
                      "they disagree, so neither is trusted")


def measure(track: np.ndarray, reference: np.ndarray, *, pitched: bool = True) -> dict:
    """Place one 22.05 kHz mono signal against the mono mix of the rest."""
    fps = SR / HOP
    t_len, r_len = track.size / SR, reference.size / SR
    if min(t_len, r_len) < MIN_DURATION_S:
        return {"confidence": "unknown", "offset_ms": None, "note": f"under {MIN_DURATION_S:g} s of audio to place it by"}
    keep = MIN_OVERLAP * min(t_len, r_len)
    lo_s, hi_s = -(t_len - keep), r_len - keep
    lo, hi = int(round(lo_s * fps)), int(round(hi_s * fps))
    out: dict = {"searched_s": [round(lo_s, 2), round(hi_s, 2)], "attacks": best_lag(lag_correlation(_attacks(track), _attacks(reference), lo, hi), lo, fps)}
    if pitched:
        c, g = _chroma(track), _chroma(reference)
        pfps = SR / PITCH_HOP
        plo, phi = int(round(lo_s * pfps)), int(round(hi_s * pfps))
        per_class = [lag_correlation(c[d], g[d], plo, phi) for d in range(c.shape[0])]
        out["pitch"] = best_lag(np.mean(per_class, axis=0), plo, pfps)
    confidence, offset_ms, note = judge(out["attacks"], out.get("pitch") if pitched else None, lo_s * 1000.0, hi_s * 1000.0)
    out.update(confidence=confidence, offset_ms=offset_ms, note=note)
    return out


def find_placement(track_path, reference_paths, *, pitched: bool = True) -> dict:
    """Where ``track_path`` starts, from its audio against the mix of ``reference_paths`` (all at 0)."""
    track = _mono22(track_path)
    others = [_mono22(p) for p in reference_paths]
    n = max(track.size, *(o.size for o in others))
    reference = np.zeros(n, dtype=np.float64)
    for o in others:
        reference[: o.size] += o
    reference /= max(len(others), 1)
    return measure(track, reference, pitched=pitched)


def check_starts(envelopes: list[tuple[str, np.ndarray]]) -> dict[str, dict]:
    """Whether each file of equal length sits where the others do, from their onset envelopes.

    ``envelopes`` are (name, onset strength) as `inspect` measures them, all starting at the
    same point. For each file the map runs ``START_CHECK_S`` either side of 0 against the sum of
    all the others; a file in place peaks at 0. Only meant to catch a file that was moved
    whole: a match elsewhere has to beat the one at 0 clearly to be worth a flag.
    """
    fps = SR / HOP
    if len(envelopes) < 2:
        return {}
    n = max(len(e) for _, e in envelopes)
    padded = [(name, np.pad(np.asarray(e, dtype=np.float64), (0, n - len(e)))) for name, e in envelopes]
    total = sum(e for _, e in padded)
    out: dict[str, dict] = {}
    for name, e in padded:
        rest = total - e
        if e.std() < 1e-9 or rest.std() < 1e-9:
            continue
        reach = int(round(START_CHECK_S * fps))
        reach = min(reach, n // 2 - 1)
        if reach < int(round(START_CHECK_MIN_MS / 1000.0 * fps)) + 2:
            continue
        r = lag_correlation(e, rest, -reach, reach)
        i0 = reach
        away = np.abs(np.arange(r.size) - i0) >= int(round(START_CHECK_MIN_MS / 1000.0 * fps))
        j = int(np.argmax(np.where(away, r, -np.inf)))
        sd = float(np.std(r))
        out[name] = {
            "correlation": round(float(r[i0]), 4),
            "elsewhere_offset_ms": round((j - reach) * 1000.0 / fps, 1),
            "elsewhere_correlation": round(float(r[j]), 4),
            "z": round((float(r[j]) - float(np.median(r))) / (sd + 1e-12), 2) if sd > 0 else 0.0,
        }
    return out


def moved_whole(found: dict) -> bool:
    """Whether `check_starts` found a file of the right length sounding as if it were moved."""
    return (found["elsewhere_correlation"] > 0 and found["z"] >= Z_TRUSTED
            and found["elsewhere_correlation"] >= 1.2 * max(found["correlation"], 0.0))


def analyse_folder(entries: list[dict]) -> dict[str, dict]:
    """Place the files of a folder.

    ``entries`` are dicts with ``name``, ``path``, ``duration_s``, ``pitched`` and ``envelope``
    (onset strength or None). Returns per name what was found, only where there is something to
    say. A file of another length than the others is always searched. A file of the right length
    is searched too when its attacks sound better elsewhere than at 0: it may have been moved
    inside its range. The rest of a full-length file is the other full-length files, so a
    misplaced odd file does not pull the answer.
    """
    common, diffs = common_length([e["duration_s"] for e in entries])
    if common is None:
        return {}
    full = [(e, d) for e, d in zip(entries, diffs) if abs(d) <= LENGTH_TOLERANCE_S]
    odd = [(e, d) for e, d in zip(entries, diffs) if abs(d) > LENGTH_TOLERANCE_S]

    def search(e: dict, d: float) -> dict:
        mates = [f["path"] for f, _ in (full if len(full) >= (2 if (e, d) in full else 1) else entries) if f["path"] != e["path"]]
        found = (find_placement(e["path"], mates, pitched=e["pitched"]) if mates
                 else {"confidence": "unknown", "offset_ms": None, "note": "nothing to place it against"})
        found["length_diff_s"] = d
        return found

    out: dict[str, dict] = {e["name"]: search(e, d) for e, d in odd}
    checks = check_starts([(e["name"], e["envelope"]) for e, _ in full if e["envelope"] is not None])
    for e, d in full:
        found = checks.get(e["name"])
        if found and moved_whole(found):
            out[e["name"]] = search(e, d)
    return out
