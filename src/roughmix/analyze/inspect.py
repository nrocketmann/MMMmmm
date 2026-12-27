"""`roughmix inspect`: what is in each stem, and what is wrong with the recording.

The output is one JSON object per run. For every file it reports format, length,
silence, clipping, DC offset, noise floor, hum, loudness, spectrum, onsets,
tempo and the likely instrument, plus a list of flags. Over the folder it
places files that do not start where the others do (`analyze.placement`). Flags are the things a
mixing engineer would tell the artist about the recordings: clipped takes,
noisy tracks, hum, lossy files, mislabelled instruments.
"""

from __future__ import annotations

import os
from collections import Counter
from pathlib import Path

import numpy as np
from scipy import signal

from .. import audio, dsp, identify, loudness
from ..identify import INSTRUMENTS
from . import plots

HUM_FUNDAMENTALS_HZ = (50.0, 60.0)


def _settle_folder_names(results: list[dict]) -> None:
    """Decide over the folder what an ambiguous name means (as `session init` does), then re-judge the sound."""
    items = []
    for r, stem in zip(results, identify.without_shared_ending([Path(r["file"]).stem for r in results])):
        inst = r["instrument"]
        items.append((stem, identify.Identification(inst["id"], inst["confidence"], list(inst.get("evidence") or []),
                                                                   list(inst.get("qualifiers") or []))))
    identify.settle_folder(items, [r.get("_features") or {} for r in results])
    for r, (_, ident) in zip(results, items):
        inst = r["instrument"]
        if ident.instrument == inst["id"] and ident.evidence == inst.get("evidence"):
            continue
        inst.update(id=ident.instrument,
                    label=INSTRUMENTS[ident.instrument].label if ident.instrument in INSTRUMENTS else "unknown",
                    group=INSTRUMENTS[ident.instrument].group if ident.instrument in INSTRUMENTS else "other",
                    confidence=ident.confidence, evidence=list(ident.evidence))
        r["flags"] = [f for f in r["flags"] if f.get("code") not in ("name_audio_mismatch", "unknown_instrument")]
        for e in ident.evidence:
            if e.startswith("named as"):
                r["flags"].append({"level": "warn", "code": "name_audio_mismatch", "message": e})
        if ident.instrument == "unknown":
            r["flags"].append({"level": "question", "code": "unknown_instrument", "message": "could not tell what this is from the name or the audio."})


def _place_files(results: list[dict]) -> None:
    """Find files that do not start where the others do, and say what to do about each."""
    from . import placement

    entries = []
    for r in results:
        group = INSTRUMENTS[r["instrument"]["id"]].group if r["instrument"]["id"] in INSTRUMENTS else "other"
        entries.append({"name": r["path"], "path": r["path"], "duration_s": r["duration_s"], "pitched": group != "drums",
                        "envelope": r["onsets"].get("_envelope")})
    common, _ = placement.common_length([e["duration_s"] for e in entries])
    for r, found in zip(results, placement.analyse_folder(entries)):
        if not found:
            continue
        r["start"] = found
        d = found.get("length_diff_s", 0.0)
        if abs(d) > placement.LENGTH_TOLERANCE_S:
            how = "shorter" if d < 0 else "longer"
            r["flags"].append({"level": "warn", "code": "length_differs", "message": (
                f"{r['file']} is {abs(d):.3f} s {how} than the other stems ({r['duration_s']:.3f} s against {common:.3f} s): it was not bounced "
                f"over the same range, so the file does not say where in the song it starts. Placed at 0 like the rest, it plays at the wrong point."),
                "length_diff_s": d})
        offset = found.get("offset_ms")
        do, options = placement.action_for(offset)
        if found["confidence"] in ("high", "medium") and offset is not None:
            if abs(offset) < 1.0:
                level, code = "info", "start_confirmed"
                message = f"{r['file']} is where the other stems start: {found['note']}."
            elif found.get("full_length"):
                level, code = "question", "start_uncertain"
                message = (f"{found['note'][0].upper()}{found['note'][1:]}. It has the length of the other stems, so it may be a track "
                           f"printed with a delay on purpose as easily as a region that was moved: ask before moving it. If it was moved, {do} "
                           f"with `session set --track <track> {options}`.")
            else:
                level = "warn" if found["confidence"] == "high" else "question"
                code = "start_found" if found["confidence"] == "high" else "start_uncertain"
                message = (f"{found['note'][0].upper()}{found['note'][1:]}. To line it up, {do}: "
                           f"`session set --track <track> {options} --reason \"found by inspect\"`.")
            r["flags"].append({"level": level, "code": code, "message": message, "confidence": found["confidence"],
                               "offset_ms": offset, "options": options})
        elif found["confidence"] != "unknown" or abs(d) > placement.LENGTH_TOLERANCE_S:
            r["flags"].append({"level": "question", "code": "start_unknown", "message": (
                f"{r['file']}: {found['note']}. Ask where it starts, or place it by ear and say so."), "confidence": found["confidence"],
                "offset_ms": offset})


def _hum(x: np.ndarray, sample_rate: int) -> dict:
    """Look for mains hum: narrow lines at 50 or 60 Hz and their harmonics."""
    mono = dsp.to_mono(x)
    nper = int(min(mono.size, 65536 if sample_rate >= 44100 else 16384))
    if nper < 4096:
        return {"hum_db": None, "hum_hz": None}
    f, pxx = signal.welch(mono, fs=sample_rate, nperseg=nper)
    db = 10.0 * np.log10(np.maximum(pxx, 1e-20))
    df = f[1] - f[0]
    best = (None, -999.0)
    for f0 in HUM_FUNDAMENTALS_HZ:
        hits = 0
        worst = -999.0
        for k in range(1, 5):
            fh = f0 * k
            if fh > sample_rate / 2.5:
                break
            i = int(round(fh / df))
            if i + 3 >= db.size:
                break
            peak = float(db[max(0, i - 1): i + 2].max())
            reach = int(2.5 / df)
            if db[max(0, i - reach): i + reach + 1].max() > peak:
                continue  # the line belongs to a note next to the mains frequency (a bass G1 is 49 Hz), not to the mains
            lo, hi = int((fh - 12) / df), int((fh + 12) / df)
            neighbourhood = np.concatenate([db[max(0, lo): max(0, i - 4)], db[i + 4: hi]])
            median = float(np.median(neighbourhood)) if neighbourhood.size else -999.0
            excess = peak - median
            if excess > 12.0:
                hits += 1
                worst = max(worst, excess)
        if hits >= 2 and worst > best[1]:
            best = (f0, worst)
    if best[0] is None:
        return {"hum_db": None, "hum_hz": None}
    return {"hum_db": round(best[1], 1), "hum_hz": best[0]}


def _onsets_and_tempo(x: np.ndarray, sample_rate: int) -> dict:
    import librosa

    mono = dsp.to_mono(x)
    # Pad with 100 ms of silence so a hit at t=0 still counts as a rise.
    pad = int(0.1 * sample_rate)
    y = np.concatenate([np.zeros(pad, dtype=np.float32), mono])
    if sample_rate != 22050:
        y = dsp.resample(y[np.newaxis, :], sample_rate, 22050)[0]
    sr = 22050
    hop = 256
    if y.size < 2048:
        return {"count": 0, "per_second": 0.0, "tempo_bpm": None, "times_s": []}
    oenv = librosa.onset.onset_strength(y=y, sr=sr, hop_length=hop)
    if oenv.size < 3 or not np.any(oenv > 0):
        return {"count": 0, "per_second": 0.0, "tempo_bpm": None, "times_s": []}
    times = librosa.onset.onset_detect(onset_envelope=oenv, sr=sr, hop_length=hop, units="time", backtrack=False)
    times = np.maximum(times - 0.1, 0.0)
    duration = x.shape[1] / sample_rate
    tempo = None
    if times.size >= 4:
        try:
            import librosa.feature.rhythm  # noqa: F401 - librosa loads submodules lazily; this one must be imported by name

            est = librosa.feature.rhythm.tempo(onset_envelope=oenv, sr=sr, hop_length=hop)
            tempo = float(np.atleast_1d(est)[0])
        except Exception:  # pragma: no cover
            tempo = None
    return {
        "count": int(times.size),
        "per_second": round(float(times.size / duration), 2) if duration else 0.0,
        "tempo_bpm": round(tempo, 1) if tempo else None,
        "times_s": [round(float(t), 3) for t in times[:400]],
        "_envelope": oenv.astype(np.float32),      # internal: `placement` compares the starts of the files with it
    }


def inspect_file(path: str | os.PathLike, *, with_onsets: bool = True, spectrogram_to: str | os.PathLike | None = None,
                 known_instrument: str | None = None) -> tuple[dict, np.ndarray, int]:
    """Measure one file. Returns (result, audio, sample_rate); the audio is passed back for plots."""
    info = audio.probe(path)
    x, sr = audio.load(path)
    return inspect_audio(info, x, sr, path=Path(path), with_onsets=with_onsets, spectrogram_to=spectrogram_to, known_instrument=known_instrument)


def inspect_audio(info: dict, x: np.ndarray, sr: int, *, path: Path | None = None, with_onsets: bool = True,
                  spectrogram_to: str | os.PathLike | None = None, known_instrument: str | None = None, stem: str | None = None) -> tuple[dict, np.ndarray, int]:
    flags: list[dict] = []

    def flag(level: str, code: str, message: str, **extra) -> None:
        d = {"level": level, "code": code, "message": message}
        d.update(extra)
        flags.append(d)

    clip = dsp.clipping(x, sample_rate=sr)
    sil = dsp.silence_bounds(x, sr)
    noise = dsp.noise_floor_db(x, sr)
    lr = loudness.measure(x, sr)
    tp, tp_at = dsp.true_peak(x, sr)
    dc = dsp.dc_offset(x)
    hum = _hum(x, sr)
    bands = dsp.band_levels_db(x, sr)
    stem = stem or (Path(path).stem if path else Path(info.get("file", "audio")).stem)
    ident, feats = identify.identify(stem, x, sr, known=known_instrument)

    if clip["clipped_runs"] > 0:
        flag("warn", "clipped", f"{clip['samples_at_full_scale']} samples sit at full scale in {clip['clipped_runs']} run(s); "
              f"the longest is {clip['longest_run_samples']} samples. That is distortion on the recording, not something a mix can fix.",
              **clip)
    elif clip["samples_at_full_scale"] > 0:
        flag("info", "touched_full_scale", f"{clip['samples_at_full_scale']} samples touch full scale; no flat-topped runs found.", **clip)
    if max(abs(float(v)) for v in dc) > dsp.db_to_lin(-50):
        flag("info", "dc_offset", f"DC offset of {max(abs(float(v)) for v in dc):+.5f}; a high-pass removes it, but it costs headroom on the recording.",
              dc_offset=[round(float(v), 6) for v in dc])
    pct = noise["percentiles_db"]
    flat_floor = (pct["20"] - pct["5"]) < 6.0  # a real noise floor is a plateau; a tone's nulls are not
    if noise["floor_db"] > -60 and noise["dynamic_range_db"] > 20 and flat_floor:
        flag("warn", "noisy", f"noise floor around {noise['floor_db']:.0f} dBFS in the quiet parts ({noise['dynamic_range_db']:.0f} dB below the loud parts); "
              f"audible hiss or bleed between notes.", **noise)
    if hum["hum_db"] is not None:
        flag("warn", "hum", f"mains hum at {hum['hum_hz']:g} Hz: harmonics stand {hum['hum_db']:.0f} dB above their neighbours (earth loop, dimmer or single-coil pickup).", **hum)
    if info.get("lossy"):
        flag("warn", "lossy", f"{info['format']}/{info['subtype']} is a lossy format; export stems as WAV or AIFF.")
    if info.get("channels", 1) > 2:
        flag("warn", "multichannel", f"{info['channels']} channels; only the first two are used.")
    dur = x.shape[1] / sr
    if sil["silent_fraction"] > 0.5:
        flag("info", "mostly_silent", f"{sil['silent_fraction']:.0%} of the file is below {sil.get('threshold_db', -60):.0f} dBFS; "
              f"it only plays in places (trim the gaps, or check it is not a forgotten track).", **sil)
    if dur >= 2.0 and sil["leading_silence_s"] >= 1.0:
        flag("info", "first_sound_at", f"first sound at {dsp.fmt_time(sil['leading_silence_s'])} (the file itself starts at 0).",
             time_s=round(sil["leading_silence_s"], 3))
    pk = dsp.peak_db(x)
    if pk < -18:
        flag("warn", "recorded_low", f"peak is only {pk:.1f} dBFS; bringing it up also brings up the noise floor.", peak_dbfs=round(pk, 2))
    for e in ident.evidence:
        if e.startswith("named as"):
            flag("warn", "name_audio_mismatch", e)
    if ident.instrument == "unknown":
        flag("question", "unknown_instrument", "could not tell what this is from the name or the audio.")

    onsets = _onsets_and_tempo(x, sr) if with_onsets and dur >= 1.0 else {"count": 0, "per_second": 0.0, "tempo_bpm": None, "times_s": []}
    result = {
        "file": info.get("file") or (path.name if path else ""),
        "path": str(path) if path else info.get("path"),
        "format": f"{info.get('format')}/{info.get('subtype')}",
        "sample_rate": int(sr),
        "channels": int(x.shape[0]),
        "bit_depth": info.get("bit_depth"),
        "lossy": bool(info.get("lossy")),
        "duration_s": round(dur, 3),
        "bytes": info.get("bytes"),
        "silence": sil,
        "clipping": clip,
        "dc_offset": [round(float(v), 6) for v in dc],
        "noise": noise,
        "hum": hum,
        "level": {
            "integrated_lufs": lr.to_json()["integrated_lufs"], "loudness_range_lu": lr.to_json()["loudness_range_lu"],
            "short_term_max_lufs": lr.to_json()["short_term_max_lufs"], "peak_dbfs": round(pk, 2),
            "true_peak_dbtp": round(tp, 2), "rms_dbfs": round(dsp.rms_db(x), 2), "crest_factor_db": round(dsp.crest_factor_db(x), 2),
        },
        "spectrum": {
            "bands_hz": list(dsp.OCTAVE_BANDS_HZ), "band_levels_db": [round(float(v), 1) for v in bands],
            "centroid_hz": feats["centroid_hz"], "energy_fractions": {k: round(feats[k], 3) for k in ("low_frac", "low_mid_frac", "mid_frac", "high_mid_frac", "high_frac")},
        },
        "onsets": onsets,
        "instrument": {"id": ident.instrument, "label": INSTRUMENTS[ident.instrument].label if ident.instrument in INSTRUMENTS else "unknown",
                       "group": INSTRUMENTS[ident.instrument].group if ident.instrument in INSTRUMENTS else "other",
                       "confidence": ident.confidence, "evidence": ident.evidence, "qualifiers": ident.qualifiers},
        "flags": flags,
        "_features": feats,      # internal: kept for the folder-level decision below
    }
    if spectrogram_to:
        result["spectrogram_png"] = plots.spectrogram(spectrogram_to, x, sr, title=result["file"])
    return result, x, sr


def inspect_folder(folder: str | os.PathLike, *, recursive: bool = False, plots_dir: str | os.PathLike | None = None,
                   with_onsets: bool = True, progress=None, known: dict | None = None) -> dict:
    """Inspect every audio file in a folder and summarise the folder as a whole.

    ``known`` maps a resolved file path to the instrument a session settled on, so that the
    summary agrees with the session after a relabel.
    """
    folder = Path(folder)
    files = audio.find_audio_files(folder, recursive=recursive)
    results: list[dict] = []
    levels: list[tuple[str, np.ndarray, np.ndarray]] = []
    band_rows: dict[str, np.ndarray] = {}
    plots_dir = Path(plots_dir) if plots_dir else None
    known = {Path(k): v for k, v in (known or {}).items()}
    names = identify.without_shared_ending([f.stem for f in files])
    for i, (f, stem) in enumerate(zip(files, names)):
        if progress:
            progress(f"inspect {f.name}", i, len(files))
        info = audio.probe(f)
        x, sr = audio.load(f)
        spec_png = plots_dir / "inspect" / (f.stem + ".png") if plots_dir else None
        res, x, sr = inspect_audio(info, x, sr, path=f, with_onsets=with_onsets, spectrogram_to=spec_png, known_instrument=known.get(f.resolve()), stem=stem)
        results.append(res)
        t, env = dsp.envelope_db(x, sr, 100.0, 100.0)
        levels.append((res["file"], t, env))
        band_rows[res["file"]] = np.asarray(res["spectrum"]["band_levels_db"])
        del x
    _settle_folder_names(results)
    _place_files(results)
    rates = Counter(r["sample_rate"] for r in results)
    tempos = [r["onsets"]["tempo_bpm"] for r in results if r["onsets"]["tempo_bpm"] and r["onsets"]["per_second"] >= 0.5]
    tempo_est = float(np.median(tempos)) if tempos else None
    all_flags = [{"file": r["file"], **fl} for r in results for fl in r["flags"]]
    questions = [{"file": r["file"], "ask": f"What instrument is on {r['file']}?"}
                 for r in results if r["instrument"]["id"] == "unknown" or r["instrument"]["confidence"] in ("none", "low")]
    for r in results:
        for fl in r["flags"]:
            if fl["code"] == "start_unknown":
                questions.append({"file": r["file"], "ask": f"Where in the song does {r['file']} start? {fl['message']}"})
            elif fl["code"] == "start_uncertain":
                where = f"{fl['offset_ms'] / 1000:.2f} s later" if fl["offset_ms"] >= 0 else f"{-fl['offset_ms'] / 1000:.2f} s earlier"
                questions.append({"file": r["file"], "ask": f"Does {r['file']} start where the other stems do, or {where}? {fl['message']}"})
    summary = {
        "folder": str(folder),
        "files": len(results),
        "sample_rates": {str(k): v for k, v in sorted(rates.items())},
        "suggested_sample_rate": max(rates.items(), key=lambda kv: (kv[1], kv[0]))[0] if rates else None,
        "longest_duration_s": max((r["duration_s"] for r in results), default=0.0),
        "instruments": dict(Counter(r["instrument"]["id"] for r in results)),
        "tempo_estimate_bpm": round(tempo_est, 1) if tempo_est else None,
        "problems": [fl for fl in all_flags if fl["level"] in ("warn", "error")],
        "questions": questions,
        "stem_lufs_range": [min((r["level"]["integrated_lufs"] for r in results if r["level"]["integrated_lufs"] is not None), default=None),
                            max((r["level"]["integrated_lufs"] for r in results if r["level"]["integrated_lufs"] is not None), default=None)],
    }
    out_plots: list[str] = []
    if plots_dir and results:
        out_plots.append(plots.arrangement(plots_dir / "arrangement.png", levels))
        out_plots.append(plots.band_levels(plots_dir / "spectra.png", band_rows, list(dsp.OCTAVE_BANDS_HZ),
                                           title="Octave-band level of every stem (dB)"))
        out_plots += [r["spectrogram_png"] for r in results if r.get("spectrogram_png")]
    return {"summary": summary, "files": results, "plots": out_plots}
