"""`roughmix phase`: correlation, delay and polarity between mics that share a source.

Two mics on one drum, a DI and an amp, a close mic and the overheads: all hear
the same sound at slightly different times and with possibly opposite polarity.
When summed, the differences comb-filter the sound. For each pair this reports
the zero-lag correlation, the delay at which correlation peaks (sub-sample), the
sign there, per-band correlation, whether the answer is stable over time, and
what to do about it.

Sign convention: ``delay_ms`` is how much later track B arrives than track A.
"""

from __future__ import annotations

import math
import re
from itertools import combinations
from pathlib import Path

import numpy as np
from scipy import signal

from .. import dsp, session as S
from ..render.engine import SourceCache, assemble_clips

BANDS_HZ = (63.0, 125.0, 250.0, 500.0, 1000.0, 2000.0, 4000.0, 8000.0)
SECONDARY_QUALIFIERS = ("bottom", "out", "far", "amp", "di", "beater", "shell")


# ---------------------------------------------------------------------------
# Measurement
# ---------------------------------------------------------------------------

def _windows(a: np.ndarray, b: np.ndarray, sr: int, win_ms: float = 60.0, floor_db: float = -22.5):
    """Windows where both tracks are loud, as (A, B, start_times)."""
    w = max(2, int(sr * win_ms / 1000.0) // 2 * 2)
    hop = w // 2
    n = min(a.size, b.size)
    a, b = a[:n], b[:n]
    if n < w:
        return a[np.newaxis, :], b[np.newaxis, :], np.zeros(1)
    starts = np.arange(0, n - w + 1, hop)
    sq_a = np.concatenate([[0.0], np.cumsum(a.astype(np.float64) ** 2)])
    sq_b = np.concatenate([[0.0], np.cumsum(b.astype(np.float64) ** 2)])
    ea = (sq_a[starts + w] - sq_a[starts]) / w
    eb = (sq_b[starts + w] - sq_b[starts]) / w
    floor = 10.0 ** (floor_db / 10.0)     # ea and eb are powers
    keep = (ea > ea.max() * floor) & (eb > eb.max() * floor)
    if keep.sum() < 4:  # hardly any overlap; fall back to the louder half of each
        keep = (ea > np.median(ea)) & (eb > np.median(eb))
    starts = starts[keep]
    idx = starts[:, None] + np.arange(w)[None, :]
    return a[idx], b[idx], starts / sr


def _pearson(a: np.ndarray, b: np.ndarray) -> float:
    a = a.astype(np.float64).ravel()
    b = b.astype(np.float64).ravel()
    a -= a.mean()
    b -= b.mean()
    den = math.sqrt(float(a @ a) * float(b @ b))
    return float(a @ b) / den if den > 0 else 0.0


def _spectrum(A: np.ndarray) -> tuple[np.ndarray, int]:
    w = A.shape[1]
    n = 1
    while n < 2 * w:
        n *= 2
    return np.fft.rfft(A, n=n, axis=1), n


def _lagged(A: np.ndarray, B: np.ndarray, max_lag: int, FA=None, FB=None, n=None) -> tuple[np.ndarray, np.ndarray]:
    """Mean cross-correlation of A against B for lags -max_lag..max_lag.

    C[d] = sum_t A[t] * B[t + d]; if B is A delayed by d_b, C peaks at d = +d_b.
    """
    if FA is None:
        FA, n = _spectrum(A)
        FB, _ = _spectrum(B)
    cc = np.fft.irfft(np.conj(FA) * FB, n=n, axis=1).mean(axis=0)
    lags = np.arange(-max_lag, max_lag + 1)     # ascending, so a peak's neighbours are next to it for the sub-sample fit
    return cc[lags], lags


def _normalize(cc: np.ndarray, A: np.ndarray, B: np.ndarray) -> np.ndarray:
    energy = math.sqrt(float(np.mean(np.sum(A.astype(np.float64) ** 2, axis=1)) * np.mean(np.sum(B.astype(np.float64) ** 2, axis=1))))
    return cc / energy if energy > 0 else np.zeros_like(cc)


def _parabolic(cc: np.ndarray, i: int) -> tuple[float, float]:
    """Sub-sample refinement of a peak at index i: (offset in samples, refined value)."""
    if 0 < i < cc.size - 1:
        y0, y1, y2 = cc[i - 1], cc[i], cc[i + 1]
        denom = y0 - 2 * y1 + y2
        off = 0.5 * (y0 - y2) / denom if abs(denom) > 1e-12 else 0.0
        off = float(np.clip(off, -1.0, 1.0))
        return off, float(y1 - 0.25 * (y0 - y2) * off)
    return 0.0, float(cc[i])


def measure_pair(a: np.ndarray, b: np.ndarray, sr: int, max_lag_ms: float = 25.0) -> dict:
    """All the phase facts about one pair of mono signals."""
    A, B, _ = _windows(a, b, sr)
    max_lag = int(sr * max_lag_ms / 1000.0)
    FA, n = _spectrum(A)
    FB, _ = _spectrum(B)
    raw_cc, lags = _lagged(A, B, max_lag, FA, FB, n)
    cc = _normalize(raw_cc, A, B)
    i = int(np.argmax(np.abs(cc)))
    off, refined = _parabolic(np.abs(cc), i)
    delay_samples = float(lags[i]) + off
    delay_ms = delay_samples / sr * 1000.0
    r_best = math.copysign(abs(refined), math.copysign(1.0, cc[i]))
    r0 = _pearson(A, B)
    # How much of A shows up in B at that delay: a scale factor, used for position in the overheads.
    d_int = int(round(delay_samples))
    w = A.shape[1]
    num = 0.0
    if 0 <= d_int < w:
        num = float(np.sum(A[:, : w - d_int].astype(np.float64) * B[:, d_int:].astype(np.float64)))
    elif d_int < 0 and -d_int < w:
        num = float(np.sum(A[:, -d_int:].astype(np.float64) * B[:, : w + d_int].astype(np.float64)))
    den = float(np.sum(A.astype(np.float64) ** 2))
    transfer_gain = num / den if den > 0 else 0.0

    # Stability over time: sign and lag of the correlation at its best delay, per chunk.
    chunks = np.array_split(np.arange(A.shape[0]), 4) if A.shape[0] >= 8 else [np.arange(A.shape[0])]
    chunk_r, chunk_delays = [], []
    for ch in chunks:
        if ch.size == 0:
            continue
        c_raw, lg = _lagged(A[ch], B[ch], max_lag)
        c = _normalize(c_raw, A[ch], B[ch])
        j = int(np.argmax(np.abs(c)))
        chunk_r.append(float(c[j]))
        chunk_delays.append(float(lg[j]) / sr * 1000.0)
    same_sign = len(set(np.sign(chunk_r))) == 1
    spread = float(np.ptp(chunk_delays)) if chunk_delays else 0.0
    stable_delay = spread < max(0.5, abs(delay_ms) * 0.25)

    band_corr = {}
    band_corr_at_delay = {}
    nyq = sr / 2.0
    w = A.shape[1]
    for fc in BANDS_HZ:
        lo, hi = fc / math.sqrt(2), min(fc * math.sqrt(2), nyq * 0.98)
        sos = signal.butter(4, [lo / nyq, hi / nyq], btype="bandpass", output="sos")
        ab, bb = signal.sosfilt(sos, A, axis=1), signal.sosfilt(sos, B, axis=1)
        has_energy = float(np.mean(ab ** 2)) > 0 and float(np.mean(bb ** 2)) > 0
        band_corr[f"{fc:g}"] = round(_pearson(ab, bb), 3) if has_energy else None
        # The same band with B shifted back by the measured delay: what the sign looks like once aligned.
        if has_energy and 0 < d_int < w:
            band_corr_at_delay[f"{fc:g}"] = round(_pearson(ab[:, : w - d_int], bb[:, d_int:]), 3)
        elif has_energy and d_int < 0 and -d_int < w:
            band_corr_at_delay[f"{fc:g}"] = round(_pearson(ab[:, -d_int:], bb[:, : w + d_int]), 3)
        else:
            band_corr_at_delay[f"{fc:g}"] = band_corr[f"{fc:g}"]

    strong_zero = [v for v in band_corr.values() if v is not None and abs(v) >= 0.3]
    strong_lag = [v for v in band_corr_at_delay.values() if v is not None and abs(v) >= 0.3]
    consistent_zero = bool(strong_zero) and (all(v > 0 for v in strong_zero) or all(v < 0 for v in strong_zero))
    consistent_lag = bool(strong_lag) and (all(v > 0 for v in strong_lag) or all(v < 0 for v in strong_lag))

    magnitude = abs(r_best)
    verdict, note, actions = "unrelated", "the two tracks barely correlate at any delay; they may not share much signal", []
    ambiguous = artefact = False
    if magnitude >= 0.12 or abs(r0) >= 0.12:
        verdict, note = "aligned", "no useful delay offset and the same polarity"
        if abs(delay_ms) >= 0.15 and magnitude > abs(r0) + 0.08:
            verdict = "delay"
            note = f"B arrives {delay_ms:+.2f} ms after A; correlation is {magnitude:.2f} at that delay but {abs(r0):.2f} at zero"
        opposite = r_best < -0.12
        if abs(r0) >= 0.25 and opposite != (r0 < 0) and consistent_zero and not consistent_lag:
            # Zero and the best lag disagree, and only at zero do the bands agree with each other. The lag is an
            # artefact: it stands the strongest band on its half-period, which reads as a polarity flip (a snare's
            # head and its wires answer at different times). Polarity is judged at zero, where the mics coincide.
            artefact = True
            opposite = r0 < 0
        if opposite:
            verdict = "delay+polarity" if verdict == "delay" else "polarity"
            note += ("; " if verdict == "delay+polarity" else "")
            note += ("opposite at zero and in step only {:.2f} ms apart: one mic hears the opposite polarity".format(abs(delay_ms))
                     if artefact else "one mic hears the opposite polarity")
            actions.append({"action": "polarity", "note": "flip the polarity of one of the two mics"})
        elif artefact:
            ambiguous = True
            note += (f"; opposite only {abs(delay_ms):.2f} ms apart while the bands agree at zero: the mics are in the same polarity"
                     " and hear different parts of the instrument")
        if verdict == "delay" and not artefact:   # an artefact lag is not an arrival offset
            actions.append({"action": "delay", "value_ms": round(abs(delay_ms), 3),
                            "note": f"delay the earlier track by {abs(delay_ms):.2f} ms so it lines up with the later one"})
    confidence = "high" if (magnitude >= 0.5 and same_sign and stable_delay) else "medium" if magnitude >= 0.25 else "low"
    comb_hz = round(1000.0 / (2.0 * abs(delay_ms)), 1) if abs(delay_ms) >= 0.01 else None
    return {
        "correlation_at_zero": round(r0, 3),
        "correlation_at_best_delay": round(r_best, 3),
        "delay_ms": round(delay_ms, 3),
        "delay_samples": round(delay_samples, 2),
        "verdict": verdict,
        "confidence": confidence,
        "stable_over_time": {"same_sign": same_sign, "delay_spread_ms": round(spread, 3)},
        "correlation_by_band": band_corr,
        "correlation_by_band_at_delay": band_corr_at_delay,
        "polarity_ambiguous": ambiguous,
        "lag_artefact": artefact,
        "first_comb_notch_hz": comb_hz,
        "active_windows": int(A.shape[0]),
        "chunk_correlations": [round(v, 3) for v in chunk_r],
        "transfer_gain_b_from_a": round(transfer_gain, 4),
        "level_a_dbfs": round(dsp.rms_db(A), 2),
        "level_b_dbfs": round(dsp.rms_db(B), 2),
        "note": note,
        "actions": actions,
    }


# ---------------------------------------------------------------------------
# Loading
# ---------------------------------------------------------------------------

def _shift(x: np.ndarray, samples: int) -> np.ndarray:
    if samples == 0:
        return x
    y = np.zeros_like(x)
    if samples > 0:
        y[samples:] = x[: x.size - samples]
    else:
        y[: y.size + samples] = x[-samples:]
    return y


def load_tracks(session: dict, base_dir: Path, tracks: list[dict], sr: int, total: int) -> tuple[dict[str, np.ndarray], dict[str, np.ndarray]]:
    """Mono fold-downs of each track: raw, and as the session currently treats it (polarity, delay)."""
    cache = SourceCache(session, base_dir, sr)
    raw: dict[str, np.ndarray] = {}
    eff: dict[str, np.ndarray] = {}
    for t in tracks:
        x = dsp.to_mono(assemble_clips(t, session, cache, total))
        cache.clear()
        raw[t["id"]] = x
        y = _shift(x, dsp.seconds_to_frames(float(t.get("delay_ms", 0.0) or 0.0) / 1000.0, sr))
        eff[t["id"]] = -y if t.get("polarity") else y
    return raw, eff


# ---------------------------------------------------------------------------
# Pair selection
# ---------------------------------------------------------------------------

def _base(t: dict) -> str:
    return str(t.get("instrument", "")).split("_")[0]


def _is_triggered_layer(t: dict) -> bool:
    """A sub tone or sample triggered by a drum rather than a mic on it: named 'Kick Sub', 'Snare Sample', 'Kick Trig'."""
    return str(t.get("instrument", "")).split("_")[0] in ("kick", "snare", "tom") and bool(
        {"sub", "sample", "trig", "trigger"} & set(t.get("qualifiers") or []))


def related_pairs(tracks: list[dict]) -> list[tuple[dict, dict]]:
    """Pairs that plausibly share a source: same instrument, or close mic vs overheads/room."""
    pairs: list[tuple[dict, dict]] = []
    by_base: dict[str, list[dict]] = {}
    for t in tracks:
        by_base.setdefault(_base(t), []).append(t)
    for ts in by_base.values():
        pairs.extend(combinations(ts, 2))
    for r in tracks:
        if r.get("instrument") not in ("overheads", "room"):
            continue
        for t in tracks:
            if t is not r and t.get("instrument") not in ("overheads", "room") and (t, r) not in pairs and (r, t) not in pairs:
                pairs.append((t, r))
    return pairs


def _secondary(ta: dict, tb: dict, m: dict) -> dict:
    """Which of the pair is the less important mic: bottom/out/amp and so on, else the quieter one."""
    def score(t: dict) -> int:
        words = {w.lower() for w in re.findall(r"[A-Za-z]+", str(t.get("name", "")))}
        return sum(q in words for q in SECONDARY_QUALIFIERS)
    sa, sb = score(ta), score(tb)
    if sa == sb and str(ta.get("instrument", "")).endswith("_bottom") != str(tb.get("instrument", "")).endswith("_bottom"):
        return tb if str(ta.get("instrument", "")).endswith("_bottom") else ta
    if sa == sb and (ta.get("instrument") in ("overheads", "room")) != (tb.get("instrument") in ("overheads", "room")):
        return tb if ta.get("instrument") in ("overheads", "room") else ta
    if sa != sb:
        return ta if sa > sb else tb
    return ta if m["level_a_dbfs"] < m["level_b_dbfs"] else tb


# ---------------------------------------------------------------------------
# Analysis
# ---------------------------------------------------------------------------

def analyse_phase(session: dict, base_dir: Path, *, pairs: list[tuple[str, str]] | None = None, group: str | None = None,
                  all_pairs: bool = False, max_lag_ms: float = 25.0) -> dict:
    tracks = session["tracks"]
    if pairs:
        chosen = []
        for a, b in pairs:
            ta, tb = S.track_by_id(session, a), S.track_by_id(session, b)
            if not ta or not tb:
                raise S.SessionError([f"phase: unknown track in pair {a}:{b}"])
            chosen.append((ta, tb))
    else:
        members = [t for t in tracks if group is None or t.get("group") == group]
        if not members:
            raise S.SessionError([f"phase: no tracks in group {group!r}"])
        chosen = list(combinations(members, 2)) if all_pairs else related_pairs(members)
    if not chosen:
        raise S.SessionError(["phase: no related pairs found; name them with --pairs a:b"])
    sr = int(session["sample_rate"])
    total = dsp.seconds_to_frames(S.project_length_s(session), sr)
    needed = sorted({t["id"] for p in chosen for t in p})
    members = [S.track_by_id(session, i) for i in needed]
    raw, eff = load_tracks(session, base_dir, members, sr, total)

    results = []
    for ta, tb in chosen:
        a, b = ta["id"], tb["id"]
        m_raw = measure_pair(raw[a], raw[b], sr, max_lag_ms)
        m_eff = measure_pair(eff[a], eff[b], sr, max_lag_ms)
        res = {"a": a, "a_name": ta.get("name", a), "b": b, "b_name": tb.get("name", b)}
        res.update({k: v for k, v in m_eff.items() if k not in ("note", "actions")})
        res["session"] = {
            "a_polarity": bool(ta.get("polarity")), "b_polarity": bool(tb.get("polarity")),
            "a_delay_ms": float(ta.get("delay_ms", 0.0) or 0.0), "b_delay_ms": float(tb.get("delay_ms", 0.0) or 0.0),
        }
        res["raw"] = {k: m_raw[k] for k in ("correlation_at_zero", "correlation_at_best_delay", "delay_ms", "verdict", "confidence")}
        res["note"] = m_eff["note"]
        res["actions"] = []
        # Advice is about the mix as it stands.
        if res["verdict"] in ("polarity", "delay+polarity"):
            if res["session"]["a_polarity"] != res["session"]["b_polarity"]:
                wrong = tb if res["session"]["b_polarity"] else ta
                res["actions"].append({"action": "polarity", "track": wrong["id"],
                                       "note": f"{wrong.get('name', wrong['id'])} is polarity-flipped in the session but the pair is still out of phase: undo that flip and flip the other mic"})
            else:
                target = _secondary(ta, tb, m_raw)
                res["actions"].append({"action": "polarity", "track": target["id"], "note": f"flip the polarity of {target.get('name', target['id'])}"})
        if not res["lag_artefact"] and abs(res["delay_ms"]) >= 0.3 and abs(res["correlation_at_best_delay"]) > abs(res["correlation_at_zero"]) + 0.08:
            earlier = ta["id"] if res["delay_ms"] > 0 else tb["id"]
            later = tb if res["delay_ms"] > 0 else ta      # the track that arrives second
            if _is_triggered_layer(later):
                # A triggered sub or sample layer has latency: it is the one that moves, onto the acoustic mic.
                res["actions"].append({"action": "advance", "track": later["id"], "value_ms": abs(res["delay_ms"]),
                                       "note": f"{later['id']} is a triggered layer and arrives {abs(res['delay_ms']):.2f} ms late: "
                                               f"advance it with `session set --track {later['id']} --advance-ms {abs(res['delay_ms']):.3f}`"})
            else:
                res["actions"].append({"action": "delay", "earlier": earlier, "later": later["id"],
                                       "value_ms": abs(res["delay_ms"]), "note": f"to line them up, delay {earlier} by {abs(res['delay_ms']):.2f} ms"})
        results.append(res)

    # Where each close mic sits in the overheads' image.
    positions = []
    for o in tracks:
        if o.get("instrument") != "overheads" or not o.get("clips") or o["id"] not in needed:
            continue
        data = assemble_clips(o, session, SourceCache(session, base_dir, sr), total)
        if data.shape[0] < 2:
            continue
        left, right = data[0], data[1]
        for t in members:
            if t is o or t.get("instrument") == "overheads":
                continue
            c = raw[t["id"]]
            n = min(c.size, left.size, right.size)
            ml = measure_pair(c[:n], left[:n], sr, 8.0)
            mr = measure_pair(c[:n], right[:n], sr, 8.0)
            gl, gr = abs(ml["transfer_gain_b_from_a"]), abs(mr["transfer_gain_b_from_a"])
            if gl + gr < 1e-4:
                continue
            itd_ms = mr["delay_ms"] - ml["delay_ms"]  # right later than left means the source is on the left
            positions.append({
                "track": t["id"], "track_name": t.get("name", t["id"]), "overheads": o["id"],
                "pan_hint": round((gr - gl) / (gr + gl), 3),  # -1 = far left, +1 = far right
                "itd_pan_hint": round(float(np.clip(-itd_ms / 0.7, -1.0, 1.0)), 3),
                "gain_left": round(gl, 4), "gain_right": round(gr, 4), "right_minus_left_arrival_ms": round(itd_ms, 3),
                "current_pan": round(float(t.get("pan", 0.0) or 0.0), 3),
            })
    problems = [r for r in results if r["verdict"] not in ("aligned", "unrelated")]
    return {
        "sample_rate": sr,
        "pairs": results,
        "overhead_positions": positions,
        "problem_count": len(problems),
        "summary": [
            f"{r['a_name']} vs {r['b_name']}: {r['verdict']}"
            + (f" (B {r['delay_ms']:+.2f} ms after A)" if r["verdict"].startswith("delay") else "")
            + (f", correlation {r['correlation_at_best_delay']:+.2f}" if r["verdict"] != "unrelated" else "")
            + f", {r['confidence']}"
            for r in results
        ],
    }


def _is_primary(t: dict) -> bool:
    """The mic you would not choose to flip: overheads/room, or a close mic without a secondary qualifier."""
    if t.get("instrument") in ("overheads", "room"):
        return True
    if str(t.get("instrument", "")).endswith("_bottom"):
        return False
    words = {w.lower() for w in re.findall(r"[A-Za-z]+", str(t.get("name", "")))}
    return not (set(SECONDARY_QUALIFIERS) & words)


def _edge_weight(r: dict) -> tuple[int, float]:
    """(tier, correlation): a reading taken where the mics coincide is worth more than one taken at a distance."""
    r0, rb = r["correlation_at_zero"], r["correlation_at_best_delay"]
    coincident = r.get("lag_artefact") or (abs(r0) >= 0.25 and (r0 < 0) == (rb < 0))
    return (2 if coincident else 1), abs(rb)


def solve_polarity(session: dict, report: dict, *, include_low: bool = False) -> tuple[dict[str, bool], list[str]]:
    """One polarity per track that satisfies the most reliable measurements first.

    Every pair that is not low-confidence (``include_low`` adds those) says its two
    mics are in the same or in opposite polarity, as the session plays them now; the
    polarities already set are taken into account, so solving again after applying
    changes nothing. Tracks no pair speaks for are left out. The pairs are accepted in order of reliability: a reading
    taken where the mics coincide (zero lag, or a lag shown to be an artefact)
    before one taken at a distance, then by correlation. A pair that contradicts
    what is already accepted is reported as a conflict and ignored. Within each
    connected group the whole solution is flipped if that leaves fewer primary
    mics (overheads, top/in mics) inverted.
    Returns (track_id -> polarity, conflicts).
    """
    now = {t["id"]: bool(t.get("polarity")) for t in session["tracks"]}
    edges = []
    for r in report["pairs"]:
        if (r["confidence"] == "low" and not include_low) or r["verdict"] == "unrelated":
            continue
        opposite = r["verdict"] in ("polarity", "delay+polarity")
        edges.append((*_edge_weight(r), r["a"], r["b"], opposite ^ now[r["a"]] ^ now[r["b"]]))
    edges.sort(key=lambda e: (-e[0], -e[1], e[2], e[3]))

    parent: dict[str, str] = {t["id"]: t["id"] for t in session["tracks"]}
    rank: dict[str, int] = {t["id"]: 0 for t in session["tracks"]}
    parity: dict[str, bool] = {t["id"]: False for t in session["tracks"]}   # own polarity XOR parent's
    conflicts: list[str] = []

    def find(x: str) -> tuple[str, bool]:
        """(root, polarity of x relative to the root)."""
        path, rel = [], False
        while parent[x] != x:
            path.append(x)
            rel ^= parity[x]
            x = parent[x]
        acc = False
        for node in reversed(path):
            acc ^= parity[node]
            parent[node], parity[node] = x, acc
        return x, rel

    for _, _, a, b, opposite in edges:
        ra, pa = find(a)
        rb, pb = find(b)
        if ra == rb:
            if (pa ^ pb) != opposite:
                conflicts.append(f"{a} and {b} disagree with the rest of their group; measurements may be unreliable")
            continue
        if rank[ra] < rank[rb]:
            ra, rb, pa, pb = rb, ra, pb, pa
        parent[ra], parity[ra] = rb, pa ^ pb ^ opposite
        if rank[ra] == rank[rb]:
            rank[rb] += 1

    solved = {i: find(i)[1] for e in edges for i in (e[2], e[3])}
    members: dict[str, list[str]] = {}
    for i in solved:
        members.setdefault(find(i)[0], []).append(i)
    for comp in members.values():
        primaries = [t for t in (S.track_by_id(session, i) for i in comp) if t is not None and _is_primary(t)]
        if primaries and sum(solved[t["id"]] for t in primaries) * 2 > len(primaries):
            for i in comp:
                solved[i] = not solved[i]
    return solved, sorted(set(conflicts))


def apply_polarity(session: dict, report: dict, *, only_confident: bool = True) -> tuple[list[str], list[str]]:
    """Set each track's polarity from the solved assignment. Returns (changed, conflicts)."""
    solved, conflicts = solve_polarity(session, report, include_low=not only_confident)
    changed = []
    for t in session["tracks"]:
        want = solved.get(t["id"], bool(t.get("polarity")))
        if want != bool(t.get("polarity")):
            t["polarity"] = want
            against = sorted({r["b"] if r["a"] == t["id"] else r["a"] for r in report["pairs"] if t["id"] in (r["a"], r["b"]) and r["verdict"] in ("polarity", "delay+polarity")})
            t["reason"] = (f"polarity flipped after `phase`: out of phase with {', '.join(against)}" if want
                           else f"polarity restored after `phase`: the flip was wrong against {', '.join(against)}")
            changed.append(t["id"])
    if changed:
        S.add_history(session, "phase", f"polarity changed on {', '.join(changed)}")
    return changed, conflicts


def align_to(session: dict, report_pairs: list[dict], reference_id: str) -> tuple[list[str], list[str]]:
    """Delay every track that arrives before the reference so it lines up with it.

    With ``delay_ms`` a track can only be made later, so the reference should be
    the latest-arriving mic (normally the overheads or the room). A track that
    arrives after the reference is reported with the ``--advance-ms`` command
    that would move it, and not changed here.
    """
    applied, skipped = [], []
    for r in report_pairs:
        if r["confidence"] == "low":
            continue
        if r["a"] == reference_id:
            other, earlier_by = r["b"], -r["delay_ms"]   # B after A by d  =>  B is earlier than the reference by -d
        elif r["b"] == reference_id:
            other, earlier_by = r["a"], r["delay_ms"]    # B (reference) after A by d  =>  A is earlier by d
        else:
            continue
        if r.get("lag_artefact"):
            skipped.append(f"{other}: its offset against {reference_id} is not an arrival offset, so it was left alone")
            continue
        t = S.track_by_id(session, other)
        if t is None:
            continue
        if earlier_by >= 0.05:
            t["delay_ms"] = round(float(t.get("delay_ms", 0.0) or 0.0) + earlier_by, 3)
            t["reason"] = f"aligned to {reference_id}: delayed {t['delay_ms']:.2f} ms after `phase`"
            applied.append(other)
        else:
            skipped.append(f"{other} arrives {-earlier_by:.2f} ms after {reference_id}; to line it up, advance it: "
                           f"`session set --track {other} --advance-ms {-earlier_by:.3f}`")
    if applied:
        S.add_history(session, "phase", f"aligned {', '.join(applied)} to {reference_id}")
    return applied, skipped
