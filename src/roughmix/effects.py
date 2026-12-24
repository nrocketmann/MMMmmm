"""Insert effects: one registry of types, their parameters, validation and processing.

An insert is a plain dict in session.json::

    {"type": "highpass", "freq_hz": 80.0, "order": 2, "reason": "rumble and plosives below 80 Hz"}

Types are processed in order on a track's (or bus's) whole timeline, in float32,
with fresh plugin instances each render so the result is deterministic. EQ,
compression, gating, limiting, reverb and delay come from pedalboard; the rest
(polarity, alignment delay, spectral noise reduction, stereo width) is NumPy/SciPy.
"""

from __future__ import annotations

import math
from typing import Any, Callable

import numpy as np
from scipy import signal

from . import dsp

EPS = 1e-12


class InsertError(ValueError):
    pass


# ---------------------------------------------------------------------------
# Parameter specs
# ---------------------------------------------------------------------------

class P:
    """A numeric parameter: name, default, allowed range."""

    def __init__(self, name: str, default: float, lo: float, hi: float, unit: str = ""):
        self.name, self.default, self.lo, self.hi, self.unit = name, float(default), float(lo), float(hi), unit


class Opt:
    """A parameter with a fixed set of allowed values."""

    def __init__(self, name: str, default: Any, choices: tuple):
        self.name, self.default, self.choices = name, default, choices


TYPES: dict[str, dict] = {
    "gain": dict(label="Gain", params=[P("gain_db", 0.0, -120.0, 48.0, "dB")]),
    "polarity": dict(label="Polarity invert", params=[]),
    "delay_align": dict(label="Alignment delay", params=[P("time_ms", 0.0, -100.0, 100.0, "ms")]),
    "highpass": dict(label="High-pass", params=[P("freq_hz", 80.0, 10.0, 2000.0, "Hz"), Opt("order", 2, (1, 2, 4))]),
    "lowpass": dict(label="Low-pass", params=[P("freq_hz", 12000.0, 300.0, 24000.0, "Hz"), Opt("order", 2, (1, 2, 4))]),
    "bell": dict(label="Bell EQ", params=[P("freq_hz", 1000.0, 20.0, 20000.0, "Hz"), P("gain_db", 0.0, -24.0, 24.0, "dB"), P("q", 1.0, 0.1, 16.0)]),
    "lowshelf": dict(label="Low shelf", params=[P("freq_hz", 120.0, 20.0, 1000.0, "Hz"), P("gain_db", 0.0, -24.0, 24.0, "dB"), P("q", 0.707, 0.1, 4.0)]),
    "highshelf": dict(label="High shelf", params=[P("freq_hz", 8000.0, 1000.0, 20000.0, "Hz"), P("gain_db", 0.0, -24.0, 24.0, "dB"), P("q", 0.707, 0.1, 4.0)]),
    "notch": dict(label="Notch", params=[P("freq_hz", 400.0, 20.0, 20000.0, "Hz"), P("q", 8.0, 1.0, 64.0)]),
    "compressor": dict(label="Compressor", params=[
        P("threshold_db", -18.0, -80.0, 0.0, "dB"), P("ratio", 3.0, 1.0, 40.0, ":1"),
        P("attack_ms", 10.0, 0.05, 200.0, "ms"), P("release_ms", 100.0, 5.0, 2000.0, "ms"),
        P("makeup_db", 0.0, -24.0, 36.0, "dB")]),
    "gate": dict(label="Gate", params=[
        P("threshold_db", -50.0, -120.0, 0.0, "dB"), P("ratio", 20.0, 1.0, 100.0, ":1"),
        P("attack_ms", 1.0, 0.05, 100.0, "ms"), P("release_ms", 80.0, 5.0, 2000.0, "ms")]),
    "expander": dict(label="Expander", params=[
        P("threshold_db", -40.0, -120.0, 0.0, "dB"), P("ratio", 2.0, 1.05, 8.0, ":1"),
        P("attack_ms", 5.0, 0.05, 100.0, "ms"), P("release_ms", 150.0, 5.0, 2000.0, "ms")]),
    "limiter": dict(label="Limiter", params=[
        P("ceiling_dbtp", -1.0, -24.0, -0.1, "dBTP"), P("release_ms", 60.0, 5.0, 1000.0, "ms"),
        P("lookahead_ms", 5.0, 0.1, 20.0, "ms"), Opt("true_peak", True, (True, False))]),
    "reverb": dict(label="Reverb", params=[
        P("size", 0.6, 0.0, 1.0), P("damping", 0.4, 0.0, 1.0), P("mix", 1.0, 0.0, 1.0),
        P("width", 1.0, 0.0, 1.0), P("predelay_ms", 0.0, 0.0, 200.0, "ms")]),
    "delay": dict(label="Delay", params=[
        P("time_ms", 250.0, 1.0, 3000.0, "ms"), P("feedback", 0.3, 0.0, 0.95), P("mix", 1.0, 0.0, 1.0)]),
    "noise_reduce": dict(label="Noise reduction", params=[
        P("strength", 0.5, 0.0, 1.0), P("floor_db", -18.0, -60.0, -3.0, "dB")]),
    "width": dict(label="Stereo width", params=[P("amount", 1.2, 0.0, 2.5)]),
    "plugin": dict(label="VST3/AU plugin", params=[Opt("format", "vst3", ("vst3", "au"))], plugin=True),
}

DYNAMICS_TYPES = ("compressor", "gate", "expander", "limiter")


def validate_insert(ins: dict) -> list[tuple[str, str, str]]:
    """Return [(level, message, hint)]. 'error' stops a render, 'warning' is advice."""
    out: list[tuple[str, str, str]] = []
    t = ins.get("type")
    if t not in TYPES:
        known = ", ".join(sorted(TYPES))
        return [("error", f"unknown insert type '{t}'", f"known types: {known}")]
    spec = TYPES[t]
    if spec.get("plugin"):
        if not isinstance(ins.get("path"), str) or not ins["path"]:
            out.append(("error", "plugin insert needs a 'path' to a .vst3 bundle or .component", "third-party plugins are optional; the default mix must not depend on them"))
        for k in ("params",):
            if k in ins and not isinstance(ins[k], dict):
                out.append(("error", f"'{k}' must be an object of parameter name -> value"))
    for p in spec["params"]:
        if isinstance(p, Opt):
            v = ins.get(p.name, p.default)
            if v not in p.choices:
                out.append(("error", f"{p.name} must be one of {list(p.choices)}", f"got {v!r}"))
        else:
            v = ins.get(p.name, p.default)
            if not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(v):
                out.append(("error", f"{p.name} must be a number", f"got {v!r}"))
            elif not p.lo <= v <= p.hi:
                out.append(("error", f"{p.name} must be between {p.lo:g} and {p.hi:g} {p.unit}".strip(), f"got {v:g}"))
    if t == "delay":
        if "note" in ins:
            try:
                _note_beats(str(ins["note"]))
            except InsertError as e:
                out.append(("error", str(e), "examples: '1/4', '1/8', '1/8.' (dotted), '1/8t' (triplet)"))
        elif "time_ms" not in ins:
            out.append(("warning", "delay has neither 'time_ms' nor 'note'; using the default 250 ms", "tempo-sync with 'note' when the session has a tempo"))
    return out


def _get(ins: dict, name: str, default):
    v = ins.get(name, default)
    return type(default)(v) if isinstance(default, (int, float)) and not isinstance(default, bool) else v


def describe_insert(ins: dict, tempo: float | None = None) -> str:
    """Short human-readable description for the report and DAW track notes."""
    t = ins.get("type")
    if t not in TYPES:
        return str(t)
    if t == "gain":
        return f"Gain {_get(ins, 'gain_db', 0.0):+.1f} dB"
    if t == "polarity":
        return "Polarity inverted"
    if t == "delay_align":
        return f"Aligned {_get(ins, 'time_ms', 0.0):+.2f} ms"
    if t in ("highpass", "lowpass"):
        order = int(_get(ins, "order", 2))
        return f"{TYPES[t]['label']} {_get(ins, 'freq_hz', 80.0):g} Hz ({order * 6} dB/oct)"
    if t in ("bell", "lowshelf", "highshelf"):
        return f"{TYPES[t]['label']} {_get(ins, 'freq_hz', 1000.0):g} Hz {_get(ins, 'gain_db', 0.0):+.1f} dB (Q {_get(ins, 'q', 1.0):g})"
    if t == "notch":
        return f"Notch {_get(ins, 'freq_hz', 400.0):g} Hz (Q {_get(ins, 'q', 8.0):g})"
    if t == "compressor":
        return (f"Compressor {_get(ins, 'threshold_db', -18.0):g} dB, {_get(ins, 'ratio', 3.0):g}:1, "
                f"{_get(ins, 'attack_ms', 10.0):g}/{_get(ins, 'release_ms', 100.0):g} ms, makeup {_get(ins, 'makeup_db', 0.0):+.1f} dB")
    if t in ("gate", "expander"):
        return (f"{TYPES[t]['label']} {_get(ins, 'threshold_db', -50.0):g} dB, {_get(ins, 'ratio', 20.0):g}:1, "
                f"{_get(ins, 'attack_ms', 1.0):g}/{_get(ins, 'release_ms', 80.0):g} ms")
    if t == "limiter":
        return f"Limiter ceiling {_get(ins, 'ceiling_dbtp', -1.0):g} dBTP, release {_get(ins, 'release_ms', 60.0):g} ms"
    if t == "reverb":
        return (f"Reverb size {_get(ins, 'size', 0.6):.2f}, damping {_get(ins, 'damping', 0.4):.2f}, "
                f"mix {_get(ins, 'mix', 1.0):.2f}, width {_get(ins, 'width', 1.0):.2f}"
                + (f", pre-delay {_get(ins, 'predelay_ms', 0.0):g} ms" if _get(ins, "predelay_ms", 0.0) else ""))
    if t == "delay":
        if "note" in ins:
            return f"Delay {_get(ins, 'note', '1/4')} note, feedback {_get(ins, 'feedback', 0.3):.2f}, mix {_get(ins, 'mix', 1.0):.2f}"
        return f"Delay {_get(ins, 'time_ms', 250.0):g} ms, feedback {_get(ins, 'feedback', 0.3):.2f}, mix {_get(ins, 'mix', 1.0):.2f}"
    if t == "noise_reduce":
        return f"Noise reduction strength {_get(ins, 'strength', 0.5):.2f}, floor {_get(ins, 'floor_db', -18.0):g} dB"
    if t == "width":
        return f"Stereo width {_get(ins, 'amount', 1.2):.2f}"
    if t == "plugin":
        return f"Plugin {ins.get('path')} (not rendered into DAW exports)"
    return t


# ---------------------------------------------------------------------------
# Custom processors
# ---------------------------------------------------------------------------

def _note_beats(note: str) -> float:
    """'1/4' -> 1.0 beat, '1/8.' -> 0.75, '1/8t' -> 1/3, '1/4' at 4/4. Whole notes are 4 beats."""
    s = note.strip().lower()
    mult = 1.0
    if s.endswith("."):
        mult, s = 1.5, s[:-1]
    elif s.endswith("t"):
        mult, s = 2.0 / 3.0, s[:-1]
    try:
        num, den = s.split("/")
        beats = 4.0 * float(num) / float(den)
    except ValueError:
        raise InsertError(f"cannot parse note '{note}'")
    if beats <= 0:
        raise InsertError(f"cannot parse note '{note}'")
    return beats * mult


def make_align_delay(time_ms: float, sample_rate: int) -> Callable:
    shift = dsp.seconds_to_frames(time_ms / 1000.0, sample_rate)   # the parameter is in milliseconds

    def proc(x: np.ndarray) -> np.ndarray:
        if shift == 0:
            return x
        out = np.zeros_like(x)
        if shift > 0:
            out[:, shift:] = x[:, : x.shape[1] - shift]
        else:
            out[:, : x.shape[1] + shift] = x[:, -shift:]
        return out

    return proc


def make_butterworth(kind: str, freq_hz: float, order: int, sample_rate: int) -> Callable:
    """A Butterworth high- or low-pass with a true -3 dB point at freq_hz.

    ``order`` is the filter order: 1 = 6 dB/oct, 2 = 12 dB/oct, 4 = 24 dB/oct.
    Maximally flat in the pass-band, which is what you want for a mix high-pass;
    pedalboard's own filters are single-order with a gentle knee.
    """
    nyq = sample_rate / 2.0
    fc = min(max(freq_hz, 5.0), nyq * 0.95)
    sos = signal.butter(max(1, int(order)), fc / nyq, btype="highpass" if kind == "highpass" else "lowpass", output="sos")

    def proc(x: np.ndarray) -> np.ndarray:
        return signal.sosfilt(sos, x, axis=-1).astype(np.float32)

    return proc


def make_notch(freq_hz: float, q: float, sample_rate: int) -> Callable:
    b, a = signal.iirnotch(freq_hz / (sample_rate / 2.0), q)
    sos = signal.tf2sos(b, a)

    def proc(x: np.ndarray) -> np.ndarray:
        return signal.sosfilt(sos, x, axis=-1).astype(np.float32)

    return proc


def make_width(amount: float) -> Callable:
    def proc(x: np.ndarray) -> np.ndarray:
        x = dsp.to_2d(x)
        if x.shape[0] < 2 or amount == 1.0:
            return x
        st = dsp.to_stereo(x)
        mid = 0.5 * (st[0] + st[1])
        side = 0.5 * (st[0] - st[1]) * amount
        return np.stack([mid + side, mid - side]).astype(np.float32)

    return proc


def make_noise_reduce(strength: float, floor_db: float, sample_rate: int, info: dict | None = None) -> Callable:
    """Spectral subtraction: learn the noise spectrum from the quietest frames, then
    subtract it. Skips itself when the track has no quiet passage to learn from."""
    floor = dsp.db_to_lin(floor_db)
    n_fft, hop = 2048, 512

    def channel(mono: np.ndarray) -> np.ndarray:
        f, t, Z = signal.stft(mono, fs=sample_rate, nperseg=n_fft, noverlap=n_fft - hop, boundary="zeros", padded=True)
        mag = np.abs(Z)
        frame_level = 20.0 * np.log10(np.sqrt((mag ** 2).sum(axis=0)) + EPS)
        p10, p50 = np.percentile(frame_level, 10), np.percentile(frame_level, 50)
        if p50 - p10 < 10.0:
            if info is not None:
                info.setdefault("notes", []).append(
                    f"skipped: the quietest 10% of frames are only {p50 - p10:.0f} dB below the median, so there is no clean passage to learn the noise from (try a gate instead)"
                )
            return mono
        noise = np.percentile(mag, 10, axis=1, keepdims=True)
        snr = (mag ** 2) / (noise ** 2 + EPS)
        gain = np.sqrt(np.clip(1.0 - strength * 1.5 / (snr + EPS), floor * floor, 1.0))
        # Release smoothing: let the gain come back up slowly so residual noise does not warble.
        rel = math.exp(-hop / (0.12 * sample_rate))
        g = gain[:, 0].copy()
        out_gain = np.empty_like(gain)
        for j in range(gain.shape[1]):
            target = gain[:, j]
            g = np.where(target < g, target, g + (1.0 - rel) * (target - g))
            out_gain[:, j] = g
        _, y = signal.istft(Z * out_gain, fs=sample_rate, nperseg=n_fft, noverlap=n_fft - hop, boundary=True)
        return y[: mono.shape[0]].astype(np.float32)

    def proc(x: np.ndarray) -> np.ndarray:
        x = dsp.to_2d(x)
        return np.stack([channel(ch) for ch in x]) if x.shape[0] > 1 else channel(x[0])[np.newaxis, :]

    return proc


def make_reverb(size: float, damping: float, mix: float, width: float, predelay_ms: float, sample_rate: int) -> Callable:
    import pedalboard

    pre = dsp.seconds_to_frames(predelay_ms / 1000.0, sample_rate)   # the parameter is in milliseconds

    def proc(x: np.ndarray) -> np.ndarray:
        dry = dsp.to_stereo(x)
        late = np.concatenate([np.zeros((2, pre), dtype=np.float32), dry], axis=1)[:, : x.shape[1]] if pre > 0 else dry
        # The dry path is added here: the plugin would play it 6 dB hot, and the pre-delay belongs to the wet signal only.
        wet = pedalboard.Reverb(room_size=size, damping=damping, wet_level=mix, dry_level=0.0, width=width)(late, sample_rate)
        return (wet + (1.0 - mix) * dry).astype(np.float32)

    return proc


def make_delay(time_ms: float, feedback: float, mix: float, sample_rate: int) -> Callable:
    import pedalboard

    def proc(x: np.ndarray) -> np.ndarray:
        d = pedalboard.Delay(delay_seconds=time_ms / 1000.0, feedback=feedback, mix=mix)
        return d(dsp.to_stereo(x), sample_rate).astype(np.float32)

    return proc


def load_plugin(ins: dict, sample_rate: int):
    """Optional third-party plugin. Fails loudly, with a hint, when it cannot be loaded."""
    import pedalboard

    path = ins["path"]
    fmt = ins.get("format", "vst3")
    try:
        # pedalboard picks AU or VST3 from the bundle extension itself.
        plugin = pedalboard.load_plugin(path, parameter_values=ins.get("params") or {})
    except Exception as e:  # pragma: no cover - depends on host plugins
        raise InsertError(f"cannot load plugin '{path}': {e}. Remove the insert or fix the path; the default mix does not need plugins") from e
    return plugin


# ---------------------------------------------------------------------------
# Chain
# ---------------------------------------------------------------------------

def _env_db(x: np.ndarray, sample_rate: int) -> np.ndarray:
    _, env = dsp.envelope_db(x, sample_rate, 50.0, 25.0)
    return env


def apply_inserts(x: np.ndarray, inserts: list[dict], sample_rate: int, tempo: float | None = None,
                  stats: list[dict] | None = None) -> np.ndarray:
    """Run enabled inserts in order. ``stats`` collects per-insert level notes for the report."""
    import pedalboard

    x = dsp.to_2d(x)
    for ins in inserts:
        if not ins.get("enabled", True):
            continue
        t = ins["type"]
        note: dict = {"type": t, "description": describe_insert(ins, tempo), "reason": ins.get("reason", "")}
        level_in = dsp.rms_db(x)
        env_in = _env_db(x, sample_rate) if t in DYNAMICS_TYPES else None
        before_makeup = None
        if t == "gain":
            x = (x * dsp.db_to_lin(_get(ins, "gain_db", 0.0))).astype(np.float32)
        elif t == "polarity":
            x = (-x).astype(np.float32)
        elif t == "delay_align":
            x = make_align_delay(_get(ins, "time_ms", 0.0), sample_rate)(x)
        elif t in ("highpass", "lowpass"):
            x = make_butterworth(t, _get(ins, "freq_hz", 80.0), int(_get(ins, "order", 2)), sample_rate)(x)
        elif t == "bell":
            x = pedalboard.PeakFilter(cutoff_frequency_hz=_get(ins, "freq_hz", 1000.0), gain_db=_get(ins, "gain_db", 0.0), q=_get(ins, "q", 1.0))(x, sample_rate)
        elif t == "lowshelf":
            x = pedalboard.LowShelfFilter(cutoff_frequency_hz=_get(ins, "freq_hz", 120.0), gain_db=_get(ins, "gain_db", 0.0), q=_get(ins, "q", 0.707))(x, sample_rate)
        elif t == "highshelf":
            x = pedalboard.HighShelfFilter(cutoff_frequency_hz=_get(ins, "freq_hz", 8000.0), gain_db=_get(ins, "gain_db", 0.0), q=_get(ins, "q", 0.707))(x, sample_rate)
        elif t == "notch":
            x = make_notch(_get(ins, "freq_hz", 400.0), _get(ins, "q", 8.0), sample_rate)(x)
        elif t == "compressor":
            c = pedalboard.Compressor(threshold_db=_get(ins, "threshold_db", -18.0), ratio=_get(ins, "ratio", 3.0),
                                      attack_ms=_get(ins, "attack_ms", 10.0), release_ms=_get(ins, "release_ms", 100.0))
            y = c(x, sample_rate)
            mk = _get(ins, "makeup_db", 0.0)
            x = (y * dsp.db_to_lin(mk)).astype(np.float32) if mk else y.astype(np.float32)
            before_makeup = y   # gain reduction is the compressor's own work; level_change_db is what remains after makeup
        elif t in ("gate", "expander"):
            g = pedalboard.NoiseGate(threshold_db=_get(ins, "threshold_db", -50.0), ratio=_get(ins, "ratio", 20.0),
                                     attack_ms=_get(ins, "attack_ms", 1.0), release_ms=_get(ins, "release_ms", 80.0))
            x = g(x, sample_rate).astype(np.float32)
        elif t == "limiter":
            l = pedalboard.BrickwallLimiter(ceiling_db=_get(ins, "ceiling_dbtp", -1.0), release_ms=_get(ins, "release_ms", 60.0),
                                            lookahead_ms=_get(ins, "lookahead_ms", 5.0), true_peak=bool(_get(ins, "true_peak", True)))
            y = l(dsp.to_stereo(x), sample_rate).astype(np.float32)
            x = y[:1] if x.shape[0] == 1 else y   # a mono track stays mono: as a stereo pair it would read 3 dB louder and lose its pan
        elif t == "reverb":
            x = make_reverb(_get(ins, "size", 0.6), _get(ins, "damping", 0.4), _get(ins, "mix", 1.0),
                            _get(ins, "width", 1.0), _get(ins, "predelay_ms", 0.0), sample_rate)(x)
        elif t == "delay":
            if "note" in ins:
                beats = _note_beats(str(ins["note"]))
                time_ms = 1000.0 * beats * 60.0 / (tempo or 120.0)
                note["note_ms"] = round(time_ms, 1)
            else:
                time_ms = _get(ins, "time_ms", 250.0)
            x = make_delay(time_ms, _get(ins, "feedback", 0.3), _get(ins, "mix", 1.0), sample_rate)(x)
        elif t == "noise_reduce":
            x = make_noise_reduce(_get(ins, "strength", 0.5), _get(ins, "floor_db", -18.0), sample_rate, note)(x)
        elif t == "width":
            x = make_width(_get(ins, "amount", 1.2))(x)
        elif t == "plugin":
            x = load_plugin(ins, sample_rate)(x, sample_rate).astype(np.float32)
        else:
            raise InsertError(f"unknown insert type '{t}'")
        x = dsp.to_2d(x)
        if stats is not None:
            note["level_in_db"] = round(level_in, 2)
            note["level_out_db"] = round(dsp.rms_db(x), 2)
            note["level_change_db"] = round(dsp.rms_db(x) - level_in, 2)
            if env_in is not None:
                env_out = _env_db(before_makeup if before_makeup is not None else x, sample_rate)
                m = min(env_in.size, env_out.size)
                gr = env_in[:m] - env_out[:m]
                active = env_in[:m] > float(env_in.max()) - 30.0  # only where the signal is actually working
                note["gain_reduction_max_db"] = round(float(gr.max()), 2) if m else 0.0
                note["gain_reduction_mean_db"] = round(float(gr[active].mean()), 2) if m and active.any() else 0.0
            if note.get("notes"):
                note["notes"] = list(note["notes"])
            stats.append(note)
    return x

def limit(x: np.ndarray, sr: int, settings: dict) -> tuple[np.ndarray, dict]:
    """Master true-peak limiting with a guarantee: limit, measure, trim if the ceiling was still exceeded.

    Returns (audio, stats). This is what the render engine and ``doctor`` both run,
    so a session never exceeds ``ceiling_dbtp`` even if the limiter's own
    true-peak mode lands a hundredth of a dB high.
    """
    settings = dict(settings or {})
    ins = {"type": "limiter", "ceiling_dbtp": float(settings.get("ceiling_dbtp", -1.0)), "release_ms": float(settings.get("release_ms", 60.0)),
           "lookahead_ms": float(settings.get("lookahead_ms", 5.0)), "true_peak": bool(settings.get("true_peak", True))}
    stats: list[dict] = []
    y = apply_inserts(x, [ins], sr, None, stats)
    info = dict(stats[0]) if stats else dict(ins)
    tp, _ = dsp.true_peak(y, sr)
    trim = 0.0
    if tp > ins["ceiling_dbtp"]:
        trim = ins["ceiling_dbtp"] - tp - 0.01
        y = (y * dsp.db_to_lin(trim)).astype(np.float32)
        tp, _ = dsp.true_peak(y, sr)
    y = np.ascontiguousarray(y, dtype=np.float32)
    info["final_trim_db"] = round(trim, 2)
    info["true_peak_after_dbtp"] = round(float(tp), 2)
    return y, info
