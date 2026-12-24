"""PNG plots. The agent cannot hear, so these are its second opinion.

Every function writes one PNG and returns its path. Images are kept modest in
size (about 1600 px wide) so they are cheap to open and look at.
"""

from __future__ import annotations

import math
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
from scipy import signal  # noqa: E402

from .. import dsp  # noqa: E402

plt.rcParams.update({"figure.dpi": 100, "font.size": 9, "axes.titlesize": 10, "axes.titleweight": "bold"})
DPI = 100


def _save(fig, path: Path) -> str:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.tight_layout()
    fig.savefig(str(path), dpi=DPI)
    plt.close(fig)
    return str(path)


def spectrogram(path, x: np.ndarray, sample_rate: int, title: str = "", fmin: float = 25.0, fmax: float = 20000.0,
                duration_db: float = 80.0, width: float = 14.0, height: float = 4.5) -> str:
    """Log-frequency spectrogram of a mono fold-down. Bright is loud; the floor is 80 dB down."""
    mono = dsp.to_mono(x)
    n_fft = 4096 if sample_rate >= 44100 else 2048
    hop = n_fft // 4
    f, t, Z = signal.stft(mono, fs=sample_rate, nperseg=n_fft, noverlap=n_fft - hop, boundary="zeros", padded=True)
    mag = np.abs(Z)
    # Interpolate onto a log-frequency grid so octaves have equal height.
    fmax = min(fmax, sample_rate / 2 * 0.95)
    logf = np.geomspace(fmin, fmax, 360)
    sel = (f >= fmin * 0.9) & (f <= fmax * 1.1)
    db = dsp.lin_to_db_array(mag[sel])
    log_db = np.empty((logf.size, db.shape[1]))
    fr = f[sel]
    for j in range(db.shape[1]):
        log_db[:, j] = np.interp(logf, fr, db[:, j])
    top = float(log_db.max()) if log_db.size else 0.0
    img = np.clip(log_db - (top - duration_db), 0, duration_db)
    duration = x.shape[1] / sample_rate
    fig, ax = plt.subplots(figsize=(width, height))
    ax.imshow(img, origin="lower", aspect="auto", cmap="magma", vmin=0, vmax=duration_db,
              extent=[0, duration, math.log10(fmin), math.log10(fmax)], interpolation="nearest")
    ax.set_xlim(0, duration)
    ticks = [t for t in (31.5, 63, 125, 250, 500, 1000, 2000, 4000, 8000, 16000) if fmin <= t <= fmax]
    ax.set_yticks([math.log10(v) for v in ticks])
    ax.set_yticklabels([f"{v:g}" for v in ticks])
    ax.yaxis.set_minor_locator(matplotlib.ticker.NullLocator())
    ax.set_ylabel("Hz")
    ax.set_xlabel("Time (s)")
    ax.set_title(f"{title}  (0 to -{duration_db:.0f} dB)" if title else f"spectrogram (0 to -{duration_db:.0f} dB)")
    return _save(fig, Path(path))


def levels(path, series: dict[str, tuple[np.ndarray, np.ndarray]], title: str = "Level over time", floor_db: float = -90.0,
           highlight: str | None = None, width: float = 14.0, height: float = 4.0) -> str:
    """Line plot of several RMS/LUFS curves: name -> (times_s, db)."""
    fig, ax = plt.subplots(figsize=(width, height))
    for name, (t, db) in series.items():
        d = np.where(np.isfinite(db), db, floor_db)
        lw = 1.8 if name == highlight else 1.0
        ax.plot(t, d, label=name, linewidth=lw)
    ax.set_ylim(floor_db, 0)
    ax.set_xlim(0, max((t[-1] for t, _ in series.values() if len(t)), default=1.0))
    ax.set_xlabel("Time (s)")
    ax.set_ylabel("dB")
    ax.grid(alpha=0.3)
    ax.legend(loc="lower right", ncol=min(4, max(1, len(series))), fontsize=8)
    ax.set_title(title)
    return _save(fig, Path(path))


def arrangement(path, tracks: list[tuple[str, np.ndarray, np.ndarray]], title: str = "Arrangement: level of every track over time",
                floor_db: float = -80.0, width: float = 14.0, height: float | None = None) -> str:
    """Heatmap: one row per track (name, times_s, db). Shows who plays when without listening."""
    if not tracks:
        raise ValueError("no tracks to plot")
    height = height or max(3.0, 0.34 * len(tracks) + 1.2)
    names = [n for n, _, _ in tracks]
    t_max = max((t[-1] for _, t, _ in tracks if len(t)), default=1.0)
    cols = int(max(60, min(1800, t_max * 10)))  # 100 ms resolution, capped
    grid = np.full((len(tracks), cols), floor_db)
    for r, (_, t, db) in enumerate(tracks):
        if len(t) == 0:
            continue
        d = np.where(np.isfinite(db), db, floor_db)
        x = np.linspace(0, t_max, cols)
        grid[r] = np.interp(x, t, d, left=floor_db, right=floor_db)
    fig, ax = plt.subplots(figsize=(width, height))
    ax.imshow(grid, origin="upper", aspect="auto", cmap="inferno", vmin=floor_db, vmax=0, extent=[0, t_max, len(tracks), 0], interpolation="nearest")
    ax.set_yticks(np.arange(len(names)) + 0.5)
    ax.set_yticklabels(names, fontsize=8)
    ax.set_xlabel("Time (s)")
    ax.set_xlim(0, t_max)
    ax.set_title(f"{title}  (0 to {floor_db:.0f} dB)")
    return _save(fig, Path(path))


def spectra(path, curves: dict[str, tuple[np.ndarray, np.ndarray]], title: str = "Spectrum", floor_db: float = -100.0,
            width: float = 10.0, height: float = 4.5) -> str:
    """Line plot of band spectra: label -> (frequencies_hz, db)."""
    fig, ax = plt.subplots(figsize=(width, height))
    for label, (f, db) in curves.items():
        ax.plot(f, np.maximum(db, floor_db), label=label, linewidth=1.4, marker="o", markersize=2.5)
    ax.set_xscale("log")
    ax.set_xlim(20, 20000)
    ticks = [31.5, 63, 125, 250, 500, 1000, 2000, 4000, 8000, 16000]
    ax.set_xticks(ticks)
    ax.set_xticklabels([f"{t:g}" for t in ticks])
    ax.set_ylim(floor_db, 0)
    ax.grid(alpha=0.3, which="major")
    ax.set_xlabel("Hz")
    ax.set_ylabel("dB")
    ax.legend(fontsize=8)
    ax.set_title(title)
    return _save(fig, Path(path))


def band_delta(path, deltas: dict[str, np.ndarray], bands_hz: np.ndarray, title: str = "Level difference by band (dB)",
               limit_db: float = 12.0, width: float = 10.0, height: float | None = None) -> str:
    """Heatmap of differences: label -> per-band dB difference (positive = louder)."""
    labels = list(deltas)
    grid = np.array([np.clip(deltas[k], -limit_db, limit_db) for k in labels]) if labels else np.zeros((0, len(bands_hz)))
    height = height or max(2.2, 0.45 * len(labels) + 1.2)
    fig, ax = plt.subplots(figsize=(width, height))
    im = ax.imshow(grid, origin="upper", aspect="auto", cmap="RdBu_r", vmin=-limit_db, vmax=limit_db, interpolation="nearest")
    ax.set_xticks(np.arange(len(bands_hz)))
    ax.set_xticklabels([f"{b:g}" for b in bands_hz], fontsize=7, rotation=45)
    ax.set_yticks(np.arange(len(labels)))
    ax.set_yticklabels(labels, fontsize=8)
    ax.set_xlabel("Hz")
    ax.set_title(title)
    fig.colorbar(im, ax=ax, label="dB", fraction=0.03, pad=0.02)
    return _save(fig, Path(path))


def band_levels(path, rows: dict[str, np.ndarray], bands_hz: list[float], title: str = "Octave-band level (dB)",
                floor_db: float = -100.0, width: float = 10.0, height: float | None = None) -> str:
    """Heatmap of absolute band levels: label -> per-band dB."""
    labels = list(rows)
    grid = np.array([np.maximum(rows[k], floor_db) for k in labels]) if labels else np.zeros((0, len(bands_hz)))
    height = height or max(2.2, 0.42 * len(labels) + 1.2)
    fig, ax = plt.subplots(figsize=(width, height))
    im = ax.imshow(grid, origin="upper", aspect="auto", cmap="inferno", vmin=floor_db, vmax=0, interpolation="nearest")
    ax.set_xticks(np.arange(len(bands_hz)))
    ax.set_xticklabels([f"{b:g}" for b in bands_hz], fontsize=8)
    ax.set_yticks(np.arange(len(labels)))
    ax.set_yticklabels(labels, fontsize=8)
    ax.set_xlabel("Hz")
    ax.set_title(title)
    fig.colorbar(im, ax=ax, label="dB", fraction=0.03, pad=0.02)
    return _save(fig, Path(path))


def bars(path, names: list[str], values: list[float], title: str = "", floor_db: float = -70.0, width: float = 10.0, height: float | None = None) -> str:
    """Horizontal bar chart, loudest at the top: one bar per track."""
    height = height or max(2.5, 0.38 * len(names) + 1.2)
    order = sorted(range(len(names)), key=lambda i: values[i])
    fig, ax = plt.subplots(figsize=(width, height))
    y = np.arange(len(order))
    vals = [max(values[i], floor_db) for i in order]
    ax.barh(y, vals, left=floor_db, color="#3b6fb6")
    ax.set_yticks(y)
    ax.set_yticklabels([names[i] for i in order], fontsize=8)
    for yi, i in zip(y, order):
        ax.text(max(values[i], floor_db) + 0.4, yi, f"{values[i]:.1f}", va="center", fontsize=7)
    ax.set_xlim(floor_db, max(vals) + 8)
    ax.set_xlabel("LUFS")
    ax.grid(axis="x", alpha=0.3)
    ax.set_title(title)
    return _save(fig, Path(path))


def correlation(path, t: np.ndarray, curves: dict[str, np.ndarray], title: str = "Stereo correlation over time (+1 in phase, -1 out of phase)") -> str:
    fig, ax = plt.subplots(figsize=(14, 3.6))
    for label, c in curves.items():
        ax.plot(t, c, label=label, linewidth=1.0)
    ax.axhline(0, color="k", linewidth=0.8)
    ax.set_ylim(-1, 1)
    ax.set_xlim(0, t[-1] if len(t) else 1)
    ax.set_xlabel("Time (s)")
    ax.set_ylabel("correlation")
    ax.grid(alpha=0.3)
    ax.legend(loc="lower right", ncol=min(4, max(1, len(curves))), fontsize=8)
    ax.set_title(title)
    return _save(fig, Path(path))


def waveform(path, x: np.ndarray, sample_rate: int, title: str = "", markers_s: list[float] | None = None, window: tuple[float, float] | None = None) -> str:
    """Peak-envelope waveform with optional markers (hit times, edit points)."""
    mono = dsp.to_mono(x)
    t0, t1 = window or (0.0, mono.shape[0] / sample_rate)
    i0, i1 = int(t0 * sample_rate), min(mono.shape[0], int(t1 * sample_rate))
    seg = mono[i0:i1]
    if seg.size == 0:
        seg = np.zeros(1, dtype=np.float32)
    width_px = 1600
    block = max(1, seg.size // width_px)
    nblocks = seg.size // block
    peaks = np.abs(seg[: nblocks * block]).reshape(nblocks, block).max(axis=1) if nblocks else np.abs(seg)
    tt = t0 + (np.arange(nblocks if nblocks else 1) + 0.5) * block / sample_rate
    fig, ax = plt.subplots(figsize=(14, 3.0))
    ax.fill_between(tt, -peaks, peaks, color="#3b6fb6", linewidth=0)
    for m in markers_s or []:
        if t0 <= m <= t1:
            ax.axvline(m, color="#d62728", linewidth=0.6, alpha=0.7)
    ax.set_xlim(t0, t1)
    ax.set_ylim(-1, 1)
    ax.set_xlabel("Time (s)")
    ax.set_title(title)
    return _save(fig, Path(path))


def difference(path, a: np.ndarray, b: np.ndarray, sample_rate: int, label_a: str, label_b: str, title: str = "") -> str:
    """Spectrogram of A minus B in dB after loudness matching. Blue = A louder, red = B louder."""
    from .. import loudness

    n = min(a.shape[1], b.shape[1])
    a, b = a[:, :n], b[:, :n]
    la, lb = loudness.integrated_loudness(a, sample_rate), loudness.integrated_loudness(b, sample_rate)
    if math.isfinite(la) and math.isfinite(lb):
        b = b * dsp.db_to_lin(la - lb)
    ta, fa, A = dsp.spectrogram_db(dsp.to_mono(a), sample_rate, 2048, 512)
    tb, fb, B = dsp.spectrogram_db(dsp.to_mono(b), sample_rate, 2048, 512)
    m = min(A.shape[-1], B.shape[-1])
    diff = A[0, :, :m] - B[0, :, :m]
    sel = (fa >= 25) & (fa <= 20000)
    fig, ax = plt.subplots(figsize=(14, 4.5))
    ax.imshow(diff[sel], origin="lower", aspect="auto", cmap="RdBu_r", vmin=-12, vmax=12, extent=[0, n / sample_rate, math.log10(25), math.log10(20000)])
    ticks = [31.5, 63, 125, 250, 500, 1000, 2000, 4000, 8000, 16000]
    ax.set_yticks([math.log10(v) for v in ticks])
    ax.set_yticklabels([f"{v:g}" for v in ticks])
    ax.yaxis.set_minor_locator(matplotlib.ticker.NullLocator())
    ax.set_xlabel("Time (s)")
    ax.set_ylabel("Hz")
    ax.set_title(title or f"{label_a} minus {label_b}, loudness matched (blue: {label_a} louder, red: {label_b} louder, +-12 dB)")
    return _save(fig, Path(path))
