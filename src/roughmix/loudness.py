"""Loudness measurement per ITU-R BS.1770-4.

``integrated_loudness`` is a vectorised re-implementation that matches
``pyloudnorm.Meter.integrated_loudness`` on real material (the tests
cross-check the two). It exists because pyloudnorm loops over blocks
in Python, which is slow when inspecting dozens of stems, and because we also
need short-term and momentary curves for plots.

The K-weighting coefficients are computed exactly as in BS.1770-4 Annex 1 (the
formulation of Brecht DeMan that reproduces the ITU's 48 kHz table), so a
997 Hz sine at -18 dBFS on one channel reads -21.01 LUFS. Note that
pyloudnorm 0.2.0 still uses the older rounded filter parameters and reads that
tone about 0.2 LU higher; the two agree within about 0.05 LU on music.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
from scipy import signal

from . import dsp

# BS.1770-4 Annex 1 filter parameters.
_SHELF_GAIN_DB = 3.999843853973347
_SHELF_Q = 0.7071752369554196
_SHELF_FC = 1681.974450955533
_HPF_Q = 0.5003270373238773
_HPF_FC = 38.13547087602444
_ABSOLUTE_GATE_LUFS = -70.0
_RELATIVE_GATE_LU = -10.0
_LRA_ABSOLUTE_GATE_LUFS = -70.0
_LRA_RELATIVE_GATE_LU = -20.0


def _high_shelf(gain_db: float, q: float, fc: float, sample_rate: float) -> tuple[np.ndarray, np.ndarray]:
    """Stage 1: the head shelf, in the form that reproduces the ITU coefficient table."""
    k = math.tan(math.pi * fc / sample_rate)
    vh = 10.0 ** (gain_db / 20.0)
    vb = vh ** 0.499666774155
    a0 = 1.0 + k / q + k * k
    b = np.array([vh + vb * k / q + k * k, 2.0 * (k * k - vh), vh - vb * k / q + k * k]) / a0
    a = np.array([1.0, 2.0 * (k * k - 1.0) / a0, (1.0 - k / q + k * k) / a0])
    return b, a


def _high_pass(q: float, fc: float, sample_rate: float) -> tuple[np.ndarray, np.ndarray]:
    """Stage 2: the RLB high-pass."""
    k = math.tan(math.pi * fc / sample_rate)
    a0 = 1.0 + k / q + k * k
    return np.array([1.0, -2.0, 1.0]), np.array([1.0, 2.0 * (k * k - 1.0) / a0, (1.0 - k / q + k * k) / a0])


class KWeighting:
    """The BS.1770 pre-filter (head shelf + high-pass), shared by every measurement here."""

    def __init__(self, sample_rate: float):
        b1, a1 = _high_shelf(_SHELF_GAIN_DB, _SHELF_Q, _SHELF_FC, sample_rate)
        b2, a2 = _high_pass(_HPF_Q, _HPF_FC, sample_rate)
        self.sos = np.concatenate([signal.tf2sos(b1, a1), signal.tf2sos(b2, a2)])
        self.sample_rate = sample_rate

    def apply(self, x: np.ndarray) -> np.ndarray:
        """Filter a (channels, samples) float array; returns float64."""
        x = dsp.to_2d(x)
        return signal.sosfilt(self.sos, x.astype(np.float64), axis=-1)


def _block_power(x_weighted: np.ndarray, sample_rate: int, block_s: float, step_s: float) -> tuple[np.ndarray, np.ndarray]:
    """Mean-square power per overlapping block, summed over channels.

    Returns (block_start_times_s, z) where z[j] = sum over channels of the mean
    square in block j (BS.1770 eq. 1 without the channel weights, which are 1.0 for L/R).
    """
    n = x_weighted.shape[1]
    block = max(1, int(round(block_s * sample_rate)))
    step = max(1, int(round(step_s * sample_rate)))
    if n < block:
        z = np.array([float(np.mean(np.square(x_weighted))) * x_weighted.shape[0]]) if n else np.zeros(1)
        return np.zeros(1), z
    starts = np.arange(0, n - block + 1, step)
    z = np.zeros(starts.shape[0], dtype=np.float64)
    for ch in x_weighted:
        csum = np.concatenate([[0.0], np.cumsum(np.square(ch))])
        z += (csum[starts + block] - csum[starts]) / block
    return starts / sample_rate, z


def _loudness(z: np.ndarray) -> np.ndarray:
    with np.errstate(divide="ignore", invalid="ignore"):
        return -0.691 + 10.0 * np.log10(np.maximum(z, dsp.MIN_LINEAR))


def integrated_loudness(x: np.ndarray, sample_rate: int) -> float:
    """Gated integrated loudness in LUFS. Silence returns -inf."""
    x = dsp.to_2d(x)
    if x.shape[1] == 0 or not np.any(x):
        return -math.inf
    _, z = _block_power(KWeighting(sample_rate).apply(x), sample_rate, 0.4, 0.1)
    l = _loudness(z)
    above_abs = l > _ABSOLUTE_GATE_LUFS
    if not above_abs.any():
        return -math.inf
    z_abs_gated = z[above_abs].mean()
    relative_gate = _loudness(np.array([z_abs_gated]))[0] + _RELATIVE_GATE_LU
    gated = z[(l > relative_gate) & above_abs]
    if gated.size == 0:
        return -math.inf
    return float(_loudness(np.array([gated.mean()]))[0])


def short_term(x: np.ndarray, sample_rate: int) -> tuple[np.ndarray, np.ndarray]:
    """3 s blocks every 1 s. Returns (times_s, lufs)."""
    t, z = _block_power(KWeighting(sample_rate).apply(x), sample_rate, 3.0, 1.0)
    return t, _loudness(z)


def loudness_range(x: np.ndarray, sample_rate: int) -> float:
    """EBU Tech 3342 loudness range in LU, from the short-term curve. NaN when too short/quiet."""
    _, st = short_term(x, sample_rate)
    st = st[np.isfinite(st) & (st > _LRA_ABSOLUTE_GATE_LUFS)]
    if st.size == 0:
        return float("nan")
    integrated_power = 10.0 * np.log10(np.mean(10.0 ** (st / 10.0)))
    rel = st[st > integrated_power + _LRA_RELATIVE_GATE_LU]
    if rel.size == 0:
        return float("nan")
    return float(np.percentile(rel, 95) - np.percentile(rel, 10))


@dataclass
class LoudnessReport:
    integrated_lufs: float
    loudness_range_lu: float
    short_term_max_lufs: float
    short_term_min_lufs: float
    momentary_max_lufs: float
    short_term_times: np.ndarray
    short_term_lufs: np.ndarray

    def to_json(self) -> dict:
        return {
            "integrated_lufs": round(self.integrated_lufs, 2) if math.isfinite(self.integrated_lufs) else None,
            "loudness_range_lu": round(self.loudness_range_lu, 2) if math.isfinite(self.loudness_range_lu) else None,
            "short_term_max_lufs": round(self.short_term_max_lufs, 2) if math.isfinite(self.short_term_max_lufs) else None,
            "short_term_min_lufs": round(self.short_term_min_lufs, 2) if math.isfinite(self.short_term_min_lufs) else None,
            "momentary_max_lufs": round(self.momentary_max_lufs, 2) if math.isfinite(self.momentary_max_lufs) else None,
        }


def measure(x: np.ndarray, sample_rate: int) -> LoudnessReport:
    """Everything we normally want from one signal, filtering it only once."""
    x = dsp.to_2d(x)
    w = KWeighting(sample_rate).apply(x)
    _, z_mom = _block_power(w, sample_rate, 0.4, 0.1)
    mom = _loudness(z_mom)
    l = mom
    above_abs = l > _ABSOLUTE_GATE_LUFS
    if not np.any(x) or not above_abs.any():
        integrated = -math.inf
    else:
        rel_gate = _loudness(np.array([z_mom[above_abs].mean()]))[0] + _RELATIVE_GATE_LU
        g = z_mom[(l > rel_gate) & above_abs]
        integrated = float(_loudness(np.array([g.mean()]))[0]) if g.size else -math.inf
    t_st, z_st = _block_power(w, sample_rate, 3.0, 1.0)
    st = _loudness(z_st)
    finite = st[np.isfinite(st) & (st > _ABSOLUTE_GATE_LUFS)]
    if finite.size:
        power = 10.0 * np.log10(np.mean(10.0 ** (finite / 10.0)))
        rel = finite[finite > power + _LRA_RELATIVE_GATE_LU]
        lra = float(np.percentile(rel, 95) - np.percentile(rel, 10)) if rel.size else float("nan")
        st_max, st_min = float(finite.max()), float(finite.min())
    else:
        lra, st_max, st_min = float("nan"), -math.inf, -math.inf
    mom_finite = mom[np.isfinite(mom) & (mom > _ABSOLUTE_GATE_LUFS)]
    return LoudnessReport(
        integrated_lufs=integrated,
        loudness_range_lu=lra,
        short_term_max_lufs=st_max,
        short_term_min_lufs=st_min,
        momentary_max_lufs=float(mom_finite.max()) if mom_finite.size else -math.inf,
        short_term_times=t_st,
        short_term_lufs=st,
    )
