"""Small DSP helpers shared by analysis, rendering and export.

Every function works on float32 arrays shaped ``(channels, samples)`` unless the
docstring says otherwise. Mono is ``(1, n)``; bare 1-D input is tolerated and
treated as a single channel.
"""

from __future__ import annotations

import math
from typing import Sequence

import numpy as np
from scipy import signal

MIN_LINEAR = 1e-12  # -240 dBFS; anything below this is silence for our purposes


# ---------------------------------------------------------------------------
# Conversions
# ---------------------------------------------------------------------------

def to_2d(x: np.ndarray) -> np.ndarray:
    """Return ``x`` as a C-contiguous float32 array of shape (channels, samples)."""
    x = np.asarray(x, dtype=np.float32)
    if x.ndim == 1:
        x = x[np.newaxis, :]
    elif x.ndim == 2 and x.shape[0] > x.shape[1] and x.shape[1] <= 2:
        # Ambiguous (samples, channels) layout from a file reader.
        x = x.T
    elif x.ndim != 2:
        raise ValueError(f"expected 1-D or 2-D audio, got shape {x.shape}")
    return np.ascontiguousarray(x, dtype=np.float32)


def to_mono(x: np.ndarray) -> np.ndarray:
    """Fold to a single channel by averaging."""
    x = to_2d(x)
    if x.shape[0] == 1:
        return x[0]
    return x.mean(axis=0, dtype=np.float32)


def to_stereo(x: np.ndarray) -> np.ndarray:
    """Return exactly two channels: mono is duplicated, wider layouts are folded to L/R."""
    x = to_2d(x)
    if x.shape[0] == 1:
        return np.repeat(x, 2, axis=0)
    if x.shape[0] == 2:
        return x
    return np.stack([x[0], x[1]])


def db_to_lin(db: float) -> float:
    return float(10.0 ** (db / 20.0))


def lin_to_db(lin: float | np.ndarray) -> float:
    """20*log10 with a floor at -240 dBFS, so silence never produces -inf in JSON."""
    return float(20.0 * math.log10(max(float(lin), MIN_LINEAR)))


def lin_to_db_array(a: np.ndarray, floor_db: float = -240.0) -> np.ndarray:
    a = np.asarray(a, dtype=np.float64)
    with np.errstate(divide="ignore", invalid="ignore"):
        out = 20.0 * np.log10(np.maximum(a, MIN_LINEAR))
    out = np.where(np.isfinite(out), out, floor_db)
    return out


def seconds_to_frames(seconds: float, sample_rate: int) -> int:
    """Seconds to a whole number of frames, rounded to nearest (ties away from zero)."""
    return int(math.floor(seconds * sample_rate + 0.5)) if seconds >= 0 else -int(math.floor(-seconds * sample_rate + 0.5))


# ---------------------------------------------------------------------------
# Levels
# ---------------------------------------------------------------------------

def rms(x: np.ndarray) -> float:
    x = np.asarray(x, dtype=np.float64)
    return float(np.sqrt(np.mean(np.square(x)))) if x.size else 0.0


def rms_db(x: np.ndarray) -> float:
    return lin_to_db(rms(x))


def peak(x: np.ndarray) -> float:
    return float(np.max(np.abs(x))) if np.size(x) else 0.0


def peak_db(x: np.ndarray) -> float:
    return lin_to_db(peak(x))


def dc_offset(x: np.ndarray) -> np.ndarray:
    """Per-channel mean sample value (DC offset), shape (channels,)."""
    return np.asarray(x, dtype=np.float64).mean(axis=1) if x.size else np.zeros(x.shape[0])


def crest_factor_db(x: np.ndarray) -> float:
    """Peak minus RMS. A cheap stand-in for 'how spiky' a signal is."""
    r = rms(x)
    if r <= MIN_LINEAR:
        return 0.0
    return lin_to_db(peak(x)) - lin_to_db(r)


def true_peak(x: np.ndarray, sample_rate: int, oversampling: int = 4) -> tuple[float, float]:
    """Inter-sample (true) peak per ITU-R BS.1770 Annex 2: 4x oversampling, max abs.

    Returns ``(true_peak_dbtp, position_seconds)``. Oversampling runs in chunks so
    long mixes do not need four times their size in memory.
    """
    x = to_2d(x)
    if x.shape[1] == 0:
        return -240.0, 0.0
    chunk = 1 << 19
    overlap = 256
    best = 0.0
    best_pos = 0
    n = x.shape[1]
    start = 0
    while start < n:
        end = min(start + chunk, n)
        seg = x[:, max(0, start - overlap):min(n, end + overlap)]
        y = signal.resample_poly(seg, oversampling, 1, axis=-1)
        # Keep only the part belonging to [start, end).
        lo = 0 if start == 0 else overlap * oversampling
        y = y[:, lo: lo + (end - start) * oversampling]
        flat = int(np.argmax(np.abs(y)))
        val = float(np.abs(y).ravel()[flat])
        if val > best:
            best = val
            ch, idx = divmod(flat, y.shape[1])
            best_pos = (start + idx / oversampling) / sample_rate
        start = end
    if best <= 0.0:
        return -240.0, 0.0
    return lin_to_db(best), best_pos


def resample(x: np.ndarray, sr_in: int, sr_out: int) -> np.ndarray:
    """Resample the last axis with a high-quality polyphase filter. No-op when rates match."""
    x = to_2d(x)
    if sr_in == sr_out:
        return x
    try:  # soxr ships with librosa and is both faster and cleaner
        import soxr

        return to_2d(soxr.resample(x, sr_in, sr_out, axis=-1).astype(np.float32))
    except Exception:  # pragma: no cover - fallback path
        from fractions import Fraction

        frac = Fraction(int(sr_out), int(sr_in)).limit_denominator(10000)
        y = signal.resample_poly(x, frac.numerator, frac.denominator, axis=-1)
        return to_2d(y)


# ---------------------------------------------------------------------------
# Fades and pan
# ---------------------------------------------------------------------------

FADE_SHAPES = ("linear", "equal_power", "smooth")


def fade_curve(n: int, shape: str = "linear") -> np.ndarray:
    """A 0..1 ramp of ``n`` samples. The last sample is exactly 1.0 for every shape."""
    if n <= 0:
        return np.zeros(0, dtype=np.float32)
    if n == 1:
        return np.ones(1, dtype=np.float32)
    t = np.linspace(0.0, 1.0, n, dtype=np.float64)
    if shape == "linear":
        c = t
    elif shape == "equal_power":
        c = np.sin(t * np.pi / 2.0)
    elif shape == "smooth":
        c = t * t * (3.0 - 2.0 * t)
    else:
        raise ValueError(f"unknown fade shape {shape!r}; expected one of {FADE_SHAPES}")
    c = np.clip(c, 0.0, 1.0)
    c[0] = 0.0
    c[-1] = 1.0
    return c.astype(np.float32)


def apply_fades(seg: np.ndarray, fade_in: int, fade_out: int, shape: str = "linear") -> np.ndarray:
    """Apply fade-in and fade-out (in samples) to a copy of ``seg``. Samples outside
    the fades are untouched, which keeps 'slice then render' bit-identical elsewhere."""
    n = seg.shape[1]
    fi = max(0, min(int(fade_in), n))
    fo = max(0, min(int(fade_out), n - fi))  # fades never overlap: the fade-out gets what the fade-in leaves
    out = seg.copy()
    if fi > 0:
        out[:, :fi] *= fade_curve(fi, shape)[np.newaxis, :]
    if fo > 0:
        out[:, n - fo:] *= fade_curve(fo, shape)[::-1][np.newaxis, :]
    return out


PAN_LAWS = ("0db", "-3db")


def pan_gains(pan: float, law: str = "0db") -> tuple[float, float]:
    """(left, right) linear gains for a pan position in [-1, 1].

    ``0db`` keeps a centred source at unity on both sides, so a session with no
    edits sums exactly like the plain sum of its stems. ``-3db`` is the
    constant-power law used by most consoles: centred sources sit 3 dB lower per
    side and panning keeps the total power constant.
    """
    p = float(np.clip(pan, -1.0, 1.0))
    if law == "0db":
        return 1.0 - max(p, 0.0), 1.0 - max(-p, 0.0)
    if law == "-3db":
        theta = (p + 1.0) * np.pi / 4.0
        return float(np.cos(theta)), float(np.sin(theta))
    raise ValueError(f"unknown pan law {law!r}; expected one of {PAN_LAWS}")


def apply_pan(x: np.ndarray, pan: float, law: str = "0db") -> np.ndarray:
    """Pan a mono or stereo signal to stereo.

    Mono sources are panned (gain toward one side). Stereo sources are balanced,
    which is what DAWs do by default: the opposite channel is attenuated and the
    near channel is left alone.
    """
    gl, gr = pan_gains(pan, law)
    x = to_2d(x)
    if x.shape[0] == 1:
        return np.stack([x[0] * gl, x[0] * gr])
    st = to_stereo(x)
    return np.stack([st[0] * gl, st[1] * gr])


# ---------------------------------------------------------------------------
# Spectral helpers
# ---------------------------------------------------------------------------

# Nominal octave-band centre frequencies (base-10 "preferred" series).
OCTAVE_BANDS_HZ = (31.5, 63.0, 125.0, 250.0, 500.0, 1000.0, 2000.0, 4000.0, 8000.0, 16000.0)
THIRD_OCTAVE_BANDS_HZ = (
    25.0, 31.5, 40.0, 50.0, 63.0, 80.0, 100.0, 125.0, 160.0, 200.0, 250.0, 315.0, 400.0, 500.0,
    630.0, 800.0, 1000.0, 1250.0, 1600.0, 2000.0, 2500.0, 3150.0, 4000.0, 5000.0, 6300.0, 8000.0,
    10000.0, 12500.0, 16000.0, 20000.0,
)


def band_edges(centers: Sequence[float]) -> list[tuple[float, float]]:
    """Lower/upper edge of each base-10 band (edges are the geometric means)."""
    edges = []
    for i, c in enumerate(centers):
        lo = c / 10 ** 0.05 if i == 0 else math.sqrt(centers[i - 1] * c)
        hi = c * 10 ** 0.05 if i == len(centers) - 1 else math.sqrt(c * centers[i + 1])
        edges.append((lo, hi))
    return edges


def band_levels_db(x: np.ndarray, sample_rate: int, centers: Sequence[float] = OCTAVE_BANDS_HZ) -> np.ndarray:
    """Energy in each fractional-octave band, in dBFS (full scale = a sine at 0 dBFS
    peak reads about -3 dB). Welch PSD, integrated over each band."""
    x = to_stereo(x) if to_2d(x).shape[0] >= 2 else to_2d(x)
    nper = int(min(len(x[0]), max(1024, sample_rate // 6)))
    if nper < 64 or x.shape[1] < nper:
        return np.full(len(centers), -240.0)
    power = np.zeros(len(centers))
    edges = band_edges(centers)
    for ch in x:
        f, pxx = signal.welch(ch, fs=sample_rate, nperseg=nper, noverlap=nper // 2, detrend="constant")
        # Integrate the PSD step-wise over each band.
        df = f[1] - f[0]
        cum = np.concatenate([[0.0], np.cumsum(pxx * df)])
        f_lo = np.concatenate([[0.0], f])
        for i, (lo, hi) in enumerate(edges):
            a = np.searchsorted(f_lo, lo, side="right") - 1
            b = np.searchsorted(f_lo, hi, side="right") - 1
            a = max(0, min(a, len(cum) - 1))
            b = max(a, min(b, len(cum) - 1))
            power[i] += cum[b] - cum[a]
    power /= x.shape[0]
    return lin_to_db_array(np.sqrt(power))


def spectral_centroid_hz(x: np.ndarray, sample_rate: int) -> float:
    """Power-weighted mean frequency; a rough 'brightness' number in Hz."""
    mono = to_mono(x)
    if mono.size < 1024:
        return 0.0
    f, pxx = signal.welch(mono, fs=sample_rate, nperseg=4096)
    total = float(pxx.sum())
    return float((f * pxx).sum() / total) if total > 0 else 0.0


def spectrogram_db(x: np.ndarray, sample_rate: int, n_fft: int = 2048, hop: int | None = None) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Magnitude spectrogram in dB for plotting. Returns (times_s, freqs_hz, db[ch, bin, frame])."""
    x = to_2d(x)
    hop = hop or n_fft // 4
    f, t, Z = signal.stft(x, fs=sample_rate, nperseg=n_fft, noverlap=n_fft - hop, boundary="zeros", padded=True)
    mag = lin_to_db_array(np.abs(Z))
    return t, f, mag


# ---------------------------------------------------------------------------
# Envelopes
# ---------------------------------------------------------------------------

def envelope_db(x: np.ndarray, sample_rate: int, win_ms: float = 50.0, hop_ms: float = 10.0) -> tuple[np.ndarray, np.ndarray]:
    """RMS envelope in dB over time for a mono signal. Returns (times_s, db)."""
    mono = to_mono(x).astype(np.float64)
    win = max(1, int(sample_rate * win_ms / 1000.0))
    hop = max(1, int(sample_rate * hop_ms / 1000.0))
    if mono.size < win:
        return np.zeros(1), np.array([rms_db(mono)])
    sq = np.square(mono)
    csum = np.concatenate([[0.0], np.cumsum(sq)])
    starts = np.arange(0, mono.size - win + 1, hop)
    ms = (csum[starts + win] - csum[starts]) / win
    return starts / sample_rate, lin_to_db_array(np.sqrt(ms))


def bandpassed(x: np.ndarray, sample_rate: int, lo_hz: float | None, hi_hz: float | None, order: int = 4) -> np.ndarray:
    """Zero-phase Butterworth band-pass (either edge may be None). Returns mono."""
    mono = to_mono(x)
    nyq = sample_rate / 2.0
    if lo_hz and hi_hz:
        sos = signal.butter(order, [lo_hz / nyq, min(hi_hz, nyq * 0.98) / nyq], btype="bandpass", output="sos")
    elif lo_hz:
        sos = signal.butter(order, lo_hz / nyq, btype="highpass", output="sos")
    elif hi_hz:
        sos = signal.butter(order, min(hi_hz, nyq * 0.98) / nyq, btype="lowpass", output="sos")
    else:
        return mono
    return signal.sosfiltfilt(sos, mono).astype(np.float32)


def noise_floor_db(x: np.ndarray, sample_rate: int, win_ms: float = 50.0) -> dict:
    """Noise-floor estimate from short-window RMS: the 5th-percentile window level.

    Reports several percentiles so the caller can see how flat the floor is.
    A real noise floor shows up as a plateau (p5 ≈ p10 ≈ p20).
    """
    _, env = envelope_db(x, sample_rate, win_ms=win_ms, hop_ms=win_ms / 2)
    if env.size == 0:
        return {"floor_db": -240.0, "percentiles_db": {}}
    pct = {p: float(np.percentile(env, p)) for p in (1, 5, 10, 20, 50, 95)}
    return {
        "floor_db": pct[5],
        "percentiles_db": {str(k): v for k, v in pct.items()},
        "dynamic_range_db": pct[95] - pct[5],
    }


def silence_bounds(x: np.ndarray, sample_rate: int, threshold_db: float = -60.0, min_ms: float = 50.0) -> dict:
    """Leading/trailing silence and the fraction of the file that is below threshold."""
    hop = max(1, int(sample_rate * 0.01))
    _, env = envelope_db(x, sample_rate, win_ms=20.0, hop_ms=10.0)
    if env.size == 0:
        return {"leading_silence_s": 0.0, "trailing_silence_s": 0.0, "silent_fraction": 0.0}
    loud = env > threshold_db
    if not loud.any():
        return {"leading_silence_s": float(x.shape[1] / sample_rate), "trailing_silence_s": float(x.shape[1] / sample_rate), "silent_fraction": 1.0}
    first = int(np.argmax(loud)) * hop / sample_rate
    last = (len(env) - 1 - int(np.argmax(loud[::-1]))) * hop / sample_rate
    duration = x.shape[1] / sample_rate
    return {
        "leading_silence_s": round(first, 3),
        "trailing_silence_s": round(max(0.0, duration - last), 3),
        "silent_fraction": round(float(1.0 - loud.mean()), 4),
        "threshold_db": threshold_db,
    }


def clipping(x: np.ndarray, threshold_db: float = -0.05, sample_rate: float | None = None, max_runs: int = 20) -> dict:
    """Count samples at or above full scale, and runs of 3+ in a row which suggest
    a clipped waveform rather than a single honest peak.

    With ``sample_rate`` the first ``max_runs`` such runs are also located in time
    (``runs_s``), so a report can tell the engineer where to listen."""
    x = to_2d(x)
    thr = db_to_lin(threshold_db)
    at_fs = np.abs(x) >= thr
    count = int(at_fs.sum())
    runs = 0
    longest = 0
    found: list[tuple[int, int, int]] = []  # (start sample, length, channel)
    if count:
        for ci, ch in enumerate(at_fs):
            padded = np.concatenate([[False], ch, [False]])
            d = np.diff(padded.astype(np.int8))
            starts = np.flatnonzero(d == 1)
            ends = np.flatnonzero(d == -1)
            lengths = ends - starts
            long = lengths >= 3
            runs += int(long.sum())
            longest = max(longest, int(lengths.max()) if lengths.size else 0)
            found += [(int(st), int(ln), ci) for st, ln in zip(starts[long], lengths[long])]
    out = {
        "samples_at_full_scale": count,
        "clipped_runs": runs,
        "longest_run_samples": longest,
        "likely_clipped": runs > 0 or count > 0,
    }
    if sample_rate:
        found.sort()
        out["runs_s"] = [{"at_s": round(st / sample_rate, 3), "length_ms": round(ln / sample_rate * 1000.0, 1), "channel": ci}
                         for st, ln, ci in found[:max_runs]]
    return out


def fmt_time(seconds: float) -> str:
    """Seconds to ``m:ss.mmm``, for timestamps in the report."""
    seconds = max(0.0, float(seconds))
    m, s = divmod(seconds, 60.0)
    return f"{int(m)}:{s:06.3f}"
