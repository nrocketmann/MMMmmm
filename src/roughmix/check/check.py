"""`roughmix check`: render, measure, flag, compare.

It answers: how loud, how dynamic, how wide, does it
stay intact in mono, does any element disappear, is the balance near the rules'
starting points, and (against a previous version or a reference, always at
equal loudness) what changed and by how much. Every flag names the measurement
behind it so the report can say why something was changed.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
from scipy import signal

from .. import audio, dsp, loudness, session as S
from ..knowledge import StartingPoints, load_rules
from ..render import RenderResult, render_session, write_render_json
from ..session_init import starting_target_lufs
from ..analyze import plots

OCTAVE = np.asarray(dsp.OCTAVE_BANDS_HZ)
THIRD = np.asarray(dsp.THIRD_OCTAVE_BANDS_HZ)


# ---------------------------------------------------------------------------
# Stereo measurement
# ---------------------------------------------------------------------------

def _band_power(psd: np.ndarray, f: np.ndarray, edges) -> np.ndarray:
    df = f[1] - f[0]
    cum = np.concatenate([[0.0], np.cumsum(psd * df)])
    f_lo = np.concatenate([[0.0], f])
    out = np.zeros(len(edges))
    for i, (lo, hi) in enumerate(edges):
        a = max(0, min(np.searchsorted(f_lo, lo, side="right") - 1, len(cum) - 1))
        b = max(a, min(np.searchsorted(f_lo, hi, side="right") - 1, len(cum) - 1))
        out[i] = cum[b] - cum[a]
    return out


def stereo_metrics(st: np.ndarray, sr: int, bands=OCTAVE) -> dict:
    """Per-band and overall correlation, mono fold-down loss and width for a stereo signal."""
    L, R = st[0].astype(np.float64), st[1].astype(np.float64)
    edges = dsp.band_edges(list(bands))
    nper = int(min(L.size, max(2048, sr // 4)))
    f, pl = signal.welch(L, fs=sr, nperseg=nper)
    _, pr = signal.welch(R, fs=sr, nperseg=nper)
    _, pm = signal.welch(0.5 * (L + R), fs=sr, nperseg=nper)
    _, ps = signal.welch(0.5 * (L - R), fs=sr, nperseg=nper)
    PL, PR, PM, PS = _band_power(pl, f, edges), _band_power(pr, f, edges), _band_power(pm, f, edges), _band_power(ps, f, edges)
    with np.errstate(divide="ignore", invalid="ignore"):
        mono_loss = 10.0 * np.log10(np.maximum(PM, 1e-30) / np.maximum(0.5 * (PL + PR), 1e-30))
        width = 10.0 * np.log10(np.maximum(PS, 1e-30) / np.maximum(PM, 1e-30))
    corr = {}
    nyq = sr / 2.0
    for i, fc in enumerate(bands):
        lo, hi = edges[i]
        hi = min(hi, nyq * 0.98)
        if lo >= hi:  # No usable bandwidth, e.g. the 16 kHz octave at 22.05 kHz.
            corr[f"{fc:g}"] = None
            continue
        sos = signal.butter(4, [lo / nyq, hi / nyq], btype="bandpass", output="sos")
        a, b = signal.sosfilt(sos, L), signal.sosfilt(sos, R)
        corr[f"{fc:g}"] = round(float(np.corrcoef(a, b)[0, 1]), 3) if a.std() > 0 and b.std() > 0 else None
    overall = float(np.corrcoef(L, R)[0, 1]) if L.std() > 0 and R.std() > 0 else 0.0
    return {
        "bands_hz": [float(b) for b in bands],
        "correlation_by_band": corr,
        "correlation_overall": round(overall, 3),
        "mono_loss_db_by_band": [round(float(v), 2) for v in mono_loss],
        "mono_loss_db_worst": round(float(mono_loss.min()), 2),
        "width_db_by_band": [round(float(v), 2) for v in width],
        "width_db_overall": round(float(10.0 * np.log10(max(float(np.sum(PS)), 1e-30) / max(float(np.sum(PM)), 1e-30))), 2),
        "channel_balance_db": round(float(10.0 * np.log10(max(float(np.sum(PR)), 1e-30) / max(float(np.sum(PL)), 1e-30))), 2),
    }


def correlation_over_time(st: np.ndarray, sr: int, win_s: float = 1.0) -> tuple[np.ndarray, np.ndarray]:
    L, R = st[0].astype(np.float64), st[1].astype(np.float64)
    w = int(win_s * sr)
    if L.size < w:
        return np.zeros(1), np.array([float(np.corrcoef(L, R)[0, 1]) if L.std() > 0 and R.std() > 0 else 0.0])
    n = L.size // w
    t = (np.arange(n) + 0.5) * w / sr
    c = np.array([float(np.corrcoef(L[i * w:(i + 1) * w], R[i * w:(i + 1) * w])[0, 1]) if L[i * w:(i + 1) * w].std() > 0 and R[i * w:(i + 1) * w].std() > 0 else 0.0 for i in range(n)])
    return t, c


# ---------------------------------------------------------------------------
# Spectrum
# ---------------------------------------------------------------------------

def third_octave_db(st: np.ndarray, sr: int) -> np.ndarray:
    return dsp.band_levels_db(st, sr, THIRD)


def energy_shares(bands_db: np.ndarray, bands_hz=THIRD) -> dict:
    p = 10.0 ** (np.asarray(bands_db) / 10.0)
    total = float(p.sum()) or 1.0
    hz = np.asarray(bands_hz)
    share = lambda lo, hi: float(p[(hz >= lo) & (hz <= hi)].sum() / total)  # noqa: E731
    return {"sub_20_60": round(share(20, 60), 3), "bass_60_250": round(share(63, 250), 3), "lowmid_250_800": round(share(315, 800), 3),
            "mid_800_2500": round(share(1000, 2500), 3), "highmid_2500_6300": round(share(3150, 6300), 3), "high_6300_20000": round(share(8000, 20000), 3)}


# ---------------------------------------------------------------------------
# Flags
# ---------------------------------------------------------------------------

class Flags:
    def __init__(self) -> None:
        self.items: list[dict] = []

    def add(self, level: str, code: str, message: str, rule: str | None = None, **data) -> None:
        d = {"level": level, "code": code, "message": message}
        if rule:
            d["rule"] = rule
        d.update(data)
        self.items.append(d)


def _track_flags(flags: Flags, res: RenderResult, targets: dict[str, float]) -> None:
    audible = [t for t in res.tracks if not t.muted]
    if not audible:
        flags.add("error", "nothing_audible", "every track is muted or empty")
        return
    by_lufs = sorted([t for t in audible if t.lufs_in_mix is not None], key=lambda t: -t.lufs_in_mix)
    for t in audible:
        if t.lufs_in_mix is None:
            flags.add("warn", "silent_track", f"{t.name} renders as silence although it is not muted (empty clips, a gate that never opens, or a mute elsewhere).", track=t.id)
    # Distance from the starting point, measured after the fader (before pan): the
    # frame `session init` balances in.
    for t in audible:
        if t.lufs_post_fader is None:
            continue
        target = targets[t.id]
        delta = t.lufs_post_fader - target
        if abs(delta) > 4.0:
            word = "louder" if delta > 0 else "quieter"
            flags.add("info", "balance_off_starting_point",
                      f"{t.name} sits {abs(delta):.1f} dB {word} than the starting point for {t.instrument.replace('_', ' ')}s "
                      f"({t.lufs_post_fader:.1f} LUFS after the fader vs about {target:.0f}). Fine if intended: say why in the report.",
                      track=t.id, delta_db=round(delta, 2))
    # Dynamics that changed the level: a compressor or gate without makeup moves the balance.
    for t in res.tracks + res.buses:
        for i in t.inserts:
            ch = i.get("level_change_db", 0.0) or 0.0
            if i.get("type") in ("compressor", "gate", "expander") and abs(ch) > 1.0:
                flags.add("info", "dynamics_changed_level",
                          f"{t.name}: {i['description']} also changed the level by {ch:+.1f} dB. Add makeup gain so the loudness stays put, "
                          "then judge the dynamics on their own.", track=t.id)
    leads = [t for t in audible if t.instrument == "lead_vocals" and t.lufs_in_mix is not None]
    if leads and by_lufs:
        rank = sorted(audible, key=lambda t: -(t.lufs_in_mix if t.lufs_in_mix is not None else -999.0))
        pos = min(rank.index(l) for l in leads)
        if pos >= 3:
            flags.add("warn", "vocal_buried", f"the lead vocal is only the {pos + 1}th loudest element; in most songs it sits in the top three. "
                      f"Louder: {', '.join(t.name for t in rank[:pos])}.", rule="balance-vocal-on-top")
    inserts_without_reason = [(t.name, i) for t in res.tracks + res.buses for i in t.inserts if not i.get("reason")]
    if inserts_without_reason:
        flags.add("warn", "effect_without_reason", f"{len(inserts_without_reason)} effect(s) have no stated reason: "
                  + "; ".join(f"{n}: {i['description']}" for n, i in inserts_without_reason[:6]) + ". Every effect needs a reason in the report, or should be removed.")


def _return_flags(flags: Flags, session: dict, res: RenderResult) -> None:
    """An FX return that receives sends must produce sound; silence means a broken insert (a pre-delay, a gate that never opens)."""
    audible = {t.id for t in res.tracks if not t.muted}
    fed: dict[str, list[str]] = {}
    for t in session.get("tracks", []):
        if t.get("id") in audible:
            for s in t.get("sends", []) or []:
                if isinstance(s, dict):
                    fed.setdefault(s.get("bus"), []).append(t.get("name") or t.get("id"))
    for b in res.buses:
        senders = fed.get(b.id) or []
        if b.kind == "fx" and senders and (b.lufs_in_mix is None or b.lufs_in_mix < -70.0):
            flags.add("error", "silent_return",
                      f"the {b.name} return receives sends from {', '.join(senders[:4])}{' and others' if len(senders) > 4 else ''} but renders silence. "
                      "Check the return's inserts (a pre-delay, a gate that never opens) and its fader.", bus=b.id, senders=senders)


def _master_flags(flags: Flags, session: dict, res: RenderResult, tp: float, clipped: int, stereo: dict) -> None:
    m = res.master
    ceiling = float((session.get("master", {}).get("limiter") or {}).get("ceiling_dbtp", -1.0))
    if clipped:
        flags.add("error", "clipping", f"{clipped} samples at or above full scale in the mix.")
    if tp > ceiling + 0.05:
        flags.add("error", "true_peak_over_ceiling", f"true peak {tp:.2f} dBTP is above the {ceiling:.1f} dBTP ceiling.", true_peak_dbtp=tp)
    target = session.get("render", {}).get("target_lufs")
    if target is not None and m.lufs is not None and abs(m.lufs - float(target)) > 1.0:
        flags.add("warn", "lufs_off_target", f"mix measures {m.lufs:.1f} LUFS, target {float(target):.1f}.", lufs=m.lufs, target=float(target))
    lim = m.limiter or {}
    gr_max = lim.get("gain_reduction_max_db", 0.0) or 0.0
    gr_mean = lim.get("gain_reduction_mean_db", 0.0) or 0.0
    if gr_max > 6.0 or gr_mean > 2.0:
        flags.add("warn", "limiter_working_hard", f"the master limiter is reducing up to {gr_max:.1f} dB (about {gr_mean:.1f} dB on average while working). "
                  "Lower the target loudness, or fix the balance/dynamics that make peaks stick out.", gain_reduction_max_db=gr_max,
                  gain_reduction_mean_db=gr_mean, rule="master-limiter-headroom")
    if abs(m.final_trim_db or 0.0) > 0.5:
        flags.add("info", "final_trim", f"the mix was trimmed {m.final_trim_db:.1f} dB after limiting to hold the true-peak ceiling.")
    worst = stereo["mono_loss_db_worst"]
    if worst <= -6.0:
        bands = [f"{b:g} Hz" for b, v in zip(stereo["bands_hz"], stereo["mono_loss_db_by_band"]) if v <= -6.0]
        flags.add("warn", "mono_loss", f"folding to mono loses {abs(worst):.1f} dB in the {', '.join(bands)} band(s); wide material there will partly vanish on a phone speaker.",
                  mono_loss_db=worst, rule="mono-compatibility")
    elif worst <= -3.0:
        flags.add("info", "mono_loss", f"folding to mono loses up to {abs(worst):.1f} dB in the worst band.", mono_loss_db=worst, rule="mono-compatibility")
    if stereo["correlation_overall"] < 0.1:
        flags.add("warn", "out_of_phase", f"left and right correlate at only {stereo['correlation_overall']:+.2f}; a lot of the mix cancels in mono.",
                  rule="mono-compatibility")
    if abs(stereo["channel_balance_db"]) > 1.5:
        flags.add("warn", "channel_imbalance", f"right is {stereo['channel_balance_db']:+.1f} dB versus left; check panning and stereo pairs.",
                  rule="balance-centred-low-end")
    lra = m.loudness_range_lu
    # Loudness range needs a whole song: an excerpt of a few bars measures low whatever the dynamics are like.
    if lra is not None and lra < 3.0 and res.duration_s >= 60.0:
        flags.add("info", "very_flat_dynamics", f"Loudness range is {lra:.1f} LU. Check whether the intended contrast between sections comes through.", loudness_range_lu=lra)


# ---------------------------------------------------------------------------
# Comparison
# ---------------------------------------------------------------------------

def _load_any(path: str | os.PathLike, sr: int) -> np.ndarray:
    x, _ = audio.load(path, target_sample_rate=sr)
    return dsp.to_stereo(x)


def compare_mixes(a: np.ndarray, b: np.ndarray, sr: int, label_a: str, label_b: str, *, same_content: bool) -> dict:
    """Compare B against A after loudness matching. Positive deltas mean A is louder/wider.

    ``same_content`` (a previous version, or a pro mix of the same multitracks)
    also gets a time-aligned difference; a different song only gets level-invariant features.
    """
    n = min(a.shape[1], b.shape[1])
    a, b = a[:, :n], b[:, :n]
    la, lb = loudness.integrated_loudness(a, sr), loudness.integrated_loudness(b, sr)
    gain = (la - lb) if math.isfinite(la) and math.isfinite(lb) else 0.0
    b = (b * dsp.db_to_lin(gain)).astype(np.float32)
    sa, sb = stereo_metrics(a, sr), stereo_metrics(b, sr)
    ta, tb = third_octave_db(a, sr), third_octave_db(b, sr)
    ca, cb = dsp.crest_factor_db(a), dsp.crest_factor_db(b)
    lra_a, lra_b = loudness.loudness_range(a, sr), loudness.loudness_range(b, sr)
    audible_band = (ta > -110.0) | (tb > -110.0)  # a band silent on both sides is not a difference
    band_delta = np.where(audible_band, np.clip(ta - tb, -40.0, 40.0), 0.0)

    def gmean(lo, hi):
        sel = (THIRD >= lo) & (THIRD <= hi) & audible_band
        return float(band_delta[sel].mean()) if sel.any() else 0.0

    order = [int(i) for i in np.argsort(-np.abs(band_delta)) if audible_band[i]]
    largest = [{"band_hz": float(THIRD[i]), "delta_db": round(float(band_delta[i]), 2),
                "meaning": f"{label_a} is {'louder' if band_delta[i] > 0 else 'quieter'} than {label_b} by {abs(float(band_delta[i])):.1f} dB around {THIRD[i]:g} Hz"}
               for i in order[:3]]
    groups = {
        "sub (20-60 Hz)": gmean(20, 60),
        "bass (63-250 Hz)": gmean(63, 250),
        "low mids (315-800 Hz)": gmean(315, 800),
        "mids (1-2.5 kHz)": gmean(1000, 2500),
        "high mids (3.15-6.3 kHz)": gmean(3150, 6300),
        "highs (8-20 kHz)": gmean(8000, 20000),
    }
    out = {
        "a": label_a, "b": label_b, "loudness_match_gain_db": round(-gain, 2),
        "lufs": {label_a: round(la, 2) if math.isfinite(la) else None, label_b: round(lb, 2) if math.isfinite(lb) else None},
        "loudness_range_lu": {label_a: round(lra_a, 2) if math.isfinite(lra_a) else None, label_b: round(lra_b, 2) if math.isfinite(lra_b) else None},
        "crest_factor_db": {label_a: round(ca, 2), label_b: round(cb, 2)},
        "stereo_width_db": {label_a: sa["width_db_overall"], label_b: sb["width_db_overall"]},
        "mono_loss_db_worst": {label_a: sa["mono_loss_db_worst"], label_b: sb["mono_loss_db_worst"]},
        "band_delta_db_a_minus_b": [round(float(v), 2) for v in band_delta],
        "bands_hz": [float(v) for v in THIRD],
        "band_group_delta_db": {k: round(v, 2) for k, v in groups.items()},
        "width_delta_db_by_band": [round(float(x - y), 2) for x, y in zip(sa["width_db_by_band"], sb["width_db_by_band"])],
        "largest_differences": largest,
    }
    # Where in time do they differ most? (short-term loudness curves)
    _, sta = loudness.short_term(a, sr)
    _, stb = loudness.short_term(b, sr)
    m = min(sta.size, stb.size)
    if m > 2:
        d = sta[:m] - stb[:m]
        d = np.where(np.isfinite(d), d, 0.0)
        out["short_term_difference_db"] = {"mean": round(float(d.mean()), 2), "max": round(float(d.max()), 2), "min": round(float(d.min()), 2)}
        if abs(d.max()) >= 2.0 or abs(d.min()) >= 2.0:
            k = int(np.argmax(np.abs(d)))
            out["biggest_moment"] = {"time_s": int(k), "delta_db": round(float(d[k]), 2),
                                     "meaning": f"about {k} s in, {label_a} is {abs(float(d[k])):.1f} dB {'louder' if d[k] > 0 else 'quieter'} than {label_b} (short-term)"}
    if same_content:
        a32, b32 = a.astype(np.float32), b
        lra, lrb = loudness.integrated_loudness(a32, sr), loudness.integrated_loudness(b32, sr)
        lr = loudness.integrated_loudness(0.5 * (a32 + b32), sr)
        ld = loudness.integrated_loudness(0.5 * (a32 - b32), sr)
        out["time_aligned"] = {
            "difference_to_sum_db": round(ld - lr, 2) if math.isfinite(ld) and math.isfinite(lr) else None,
            "note": "how much of the two mixes cancels: below about -20 dB they are nearly the same mix, near 0 dB they are opposites",
        }
    return out


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def check(session_path: str | os.PathLike, *, out_dir: str | os.PathLike | None = None, plots_dir: str | os.PathLike | None = None,
          previous: str | os.PathLike | None = None, previous_session: str | os.PathLike | None = None,
          reference: str | os.PathLike | None = None, make_plots: bool = True, progress=None) -> dict:
    """Render the session and measure it. Writes check.json next to the session and returns it."""
    session_path = Path(session_path)
    session, base_dir = S.load_session(session_path)
    out_dir = Path(out_dir) if out_dir else session_path.parent
    plots_dir = Path(plots_dir) if plots_dir else out_dir / "plots"
    sp = StartingPoints(load_rules())
    targets = {t["id"]: starting_target_lufs(session, t, sp)[0] for t in session["tracks"]}
    flags = Flags()
    _, warnings = S.validate_session(session, base_dir)
    for w in warnings:
        flags.add("warn", "session", f"{w.path}: {w.message}" + (f" ({w.hint})" if w.hint else ""))

    # Read before rendering: `--previous song/mix.wav` names the file this render replaces.
    previous_mix = _load_any(previous, int(session["sample_rate"])) if previous else None
    res = render_session(session, base_dir, out_dir, write_mix=True, write_stems=True, return_audio=True, collect_bands=True, progress=progress)
    sr = res.sample_rate
    mix = res.mix
    st = dsp.to_stereo(mix)
    lr = loudness.measure(st, sr)
    tp_file = dsp.true_peak(_load_any(res.mix_path, sr), sr)[0]
    stereo = stereo_metrics(st, sr)
    thirds = third_octave_db(st, sr)
    shares = energy_shares(thirds)
    clipped = int((np.abs(st) >= 1.0).sum())
    ct, cc = correlation_over_time(st, sr)
    sil = dsp.silence_bounds(st, sr, -60.0)
    res.master.true_peak_dbtp = round(tp_file, 2)

    _track_flags(flags, res, targets)
    _return_flags(flags, session, res)
    _master_flags(flags, session, res, tp_file, clipped, stereo)
    if shares["sub_20_60"] > 0.12:
        flags.add("info", "heavy_sub", f"{shares['sub_20_60']:.0%} of the energy is below 60 Hz; small speakers will not reproduce it and it eats headroom. High-pass what does not need it.",
                  rule="eq-highpass-everything-that-does-not-need-bass")
    if sil["leading_silence_s"] > 0.5:
        flags.add("info", "leading_silence", f"the mix is silent for the first {sil['leading_silence_s']:.2f} s.")

    # Balance tables.
    audible = [t for t in res.tracks if not t.muted]
    loudest = max((t.lufs_in_mix for t in audible if t.lufs_in_mix is not None), default=None)
    balance_tracks = []
    for t in res.tracks:
        balance_tracks.append({
            "id": t.id, "name": t.name, "instrument": t.instrument, "group": t.group, "muted": t.muted,
            "gain_db": t.gain_db, "pan": t.pan, "clips": t.clips,
            "lufs_raw": t.lufs_raw, "lufs_processed": t.lufs_processed, "lufs_post_fader": t.lufs_post_fader, "lufs_in_mix": t.lufs_in_mix,
            "relative_to_loudest_db": round(t.lufs_in_mix - loudest, 2) if t.lufs_in_mix is not None and loudest is not None else None,
            "starting_point_lufs": round(targets[t.id], 1),
            "delta_from_starting_point_db": round(t.lufs_post_fader - targets[t.id], 2) if t.lufs_post_fader is not None else None,
            "insert_gain_reduction": [{k: v for k, v in i.items() if k in ("description", "gain_reduction_max_db", "gain_reduction_mean_db", "level_change_db")} for i in t.inserts if "gain_reduction_max_db" in i],
        })
    groups: dict[str, list] = {}
    for t in audible:
        if t.lufs_in_mix is not None:
            groups.setdefault(t.group, []).append(t.lufs_in_mix)
    group_lufs = {g: round(float(10.0 * np.log10(sum(10 ** (v / 10.0) for v in vs))), 2) for g, vs in groups.items()}
    gl = max(group_lufs.values()) if group_lufs else None
    balance_groups = [{"group": g, "lufs": v, "relative_to_loudest_db": round(v - gl, 2) if gl is not None else None} for g, v in sorted(group_lufs.items(), key=lambda kv: -kv[1])]

    # Per-track band levels: who owns which band? (loudest track per octave band)
    band_owner = []
    with_levels = [t for t in audible if t.band_levels_db]
    for bi, hz in enumerate(dsp.OCTAVE_BANDS_HZ):
        if with_levels:
            top = sorted(with_levels, key=lambda t: -t.band_levels_db[bi])[:3]
            band_owner.append({"band_hz": hz, "loudest": [{"name": t.name, "db": t.band_levels_db[bi]} for t in top]})

    result: dict = {
        "session": str(session_path),
        "mix_path": res.mix_path,
        "sample_rate": sr,
        "duration_s": res.duration_s,
        "render": {"seconds": res.render_seconds, "normalize_gain_db": res.master.normalize_gain_db, "final_trim_db": res.master.final_trim_db,
                   "lufs_before_normalize": res.master.lufs_before_normalize},
        "mix": {
            "integrated_lufs": lr.to_json()["integrated_lufs"], "target_lufs": session.get("render", {}).get("target_lufs"),
            "loudness_range_lu": lr.to_json()["loudness_range_lu"], "short_term_max_lufs": lr.to_json()["short_term_max_lufs"],
            "short_term_min_lufs": lr.to_json()["short_term_min_lufs"], "momentary_max_lufs": lr.to_json()["momentary_max_lufs"],
            "true_peak_dbtp": round(tp_file, 2), "sample_peak_dbfs": round(dsp.peak_db(st), 2), "clipped_samples": clipped,
            "crest_factor_db": round(dsp.crest_factor_db(st), 2), "dc_offset": [round(float(v), 6) for v in dsp.dc_offset(st)],
            "silence": sil,
            "limiter": {k: v for k, v in (res.master.limiter or {}).items() if k in ("description", "gain_reduction_max_db", "gain_reduction_mean_db", "level_change_db")},
        },
        "stereo": stereo,
        "spectrum": {"bands_hz": [float(v) for v in THIRD], "third_octave_db": [round(float(v), 2) for v in thirds],
                     "octave_bands_hz": [float(v) for v in OCTAVE], "octave_db": [round(float(v), 2) for v in dsp.band_levels_db(st, sr)],
                     "energy_shares": shares, "band_owners": band_owner},
        "balance": {"tracks": balance_tracks, "groups": balance_groups},
        "plots": [],
    }
    if make_plots:
        pd = Path(plots_dir) / "check"
        finite_st = np.where(np.isfinite(lr.short_term_lufs), lr.short_term_lufs, -70.0)
        result["plots"].append(plots.levels(pd / "loudness.png", {"mix short-term LUFS": (lr.short_term_times, finite_st)},
                                            title=f"Short-term loudness (integrated {result['mix']['integrated_lufs']} LUFS, target {result['mix']['target_lufs']})", floor_db=-60, highlight="mix short-term LUFS"))
        result["plots"].append(plots.spectrogram(pd / "spectrogram.png", st, sr, title="Mix"))
        result["plots"].append(plots.correlation(pd / "stereo.png", ct, {"L/R correlation": cc}))
        rows = {t.name: np.asarray(t.band_levels_db) for t in audible if t.band_levels_db}
        if rows:
            result["plots"].append(plots.band_levels(pd / "track_bands.png", rows, [float(v) for v in OCTAVE], title="Each track's level by octave band, as it sits in the mix (dB)"))
        names = [t.name for t in res.tracks if t.lufs_in_mix is not None]
        vals = [t.lufs_in_mix for t in res.tracks if t.lufs_in_mix is not None]
        if names:
            result["plots"].append(plots.bars(pd / "balance.png", names, vals, title="Loudness of each track as it sits in the mix (LUFS)"))

    comparison: dict = {}
    ref_path = reference or (session.get("reference") or {}).get("path")
    if previous_mix is not None:
        pb = previous_mix
        cmp = compare_mixes(st, pb, sr, "current", "previous", same_content=True)
        if np.array_equal(st, pb):
            flags.add("warn", "same_as_previous", f"this mix is identical to {previous}: nothing changed, or `render` had already overwritten it "
                      "(`check` renders by itself, so run it alone).")
        if previous_session:
            try:
                ps, _ = S.load_session(previous_session)
                pr = render_session(ps, Path(previous_session).parent, Path(previous_session).parent, write_mix=False, write_stems=False)
                old = {t.id: t for t in pr.tracks}
                changes = [{"name": t.name, "delta_db": round(t.lufs_in_mix - old[t.id].lufs_in_mix, 2)} for t in res.tracks
                           if t.id in old and t.lufs_in_mix is not None and old[t.id].lufs_in_mix is not None]
                cmp["track_changes"] = sorted(changes, key=lambda c: -abs(c["delta_db"]))
                cmp["pan_changes"] = [{"name": t.name, "from": old[t.id].pan, "to": t.pan} for t in res.tracks if t.id in old and old[t.id].pan != t.pan]
            except Exception as e:  # the previous session is a convenience; never fail the check on it
                cmp["track_changes_note"] = f"could not compare against the previous session: {e}"
        comparison["previous"] = cmp
        if make_plots:
            result["plots"].append(plots.difference(Path(plots_dir) / "check" / "diff_previous.png", st, pb, sr, "current", "previous"))
    if ref_path:
        rp = S.resolve_path(ref_path, base_dir) if not Path(ref_path).is_absolute() else Path(ref_path)
        if rp.is_file():
            rb = _load_any(rp, sr)
            comparison["reference"] = compare_mixes(st, rb, sr, "mix", f"reference ({rp.name})", same_content=False)
            if make_plots:
                pd = Path(plots_dir) / "check"
                result["plots"].append(plots.spectra(pd / "reference_spectra.png", {
                    "mix": (THIRD, np.maximum(thirds, -110)), "reference": (THIRD, np.maximum(third_octave_db(rb, sr), -110))},
                    title="Mix vs reference at equal loudness (third-octave)"))
                d = comparison["reference"]["band_delta_db_a_minus_b"]
                result["plots"].append(plots.band_delta(pd / "reference_delta.png", {"mix - reference": np.asarray(d)}, THIRD,
                                                        title="Mix minus reference by band (dB), loudness matched"))
        else:
            flags.add("warn", "reference_missing", f"reference file not found: {ref_path}")
    if comparison:
        result["comparison"] = comparison
    result["flags"] = flags.items
    result["flag_summary"] = {level: sum(f["level"] == level for f in flags.items) for level in ("error", "warn", "info")}
    result["ok"] = not any(f["level"] == "error" for f in flags.items)
    write_render_json(res, out_dir / "render.json")
    (out_dir / "check.json").write_text(json.dumps(result, indent=2, default=_json_default) + "\n", encoding="utf-8")
    return result


def _json_default(o):
    if hasattr(o, "item"):
        return o.item()
    if isinstance(o, Path):
        return str(o)
    return str(o)
