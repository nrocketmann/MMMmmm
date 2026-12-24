"""Synthetic test material, generated on demand: nothing here is real audio.

Every fixture is built from sines, noise and envelopes so the tests know the
right answer in advance (hit times, delays, polarity, loudness).
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import numpy as np
import soundfile as sf

from roughmix import audio, session as S

SR = 48000
DUR = 6.0


def _save(path: Path, x: np.ndarray, sr: int = SR, subtype: str = "PCM_24") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(path), np.asarray(x, dtype=np.float32).T, sr, subtype=subtype)


def _kick(n: int, sr: int) -> np.ndarray:
    t_all = np.arange(n) / sr
    kick = np.zeros(n, dtype=np.float64)
    for k in range(int(DUR * 2)):  # a hit every 0.5 s
        i = int(k * 0.5 * sr)
        length = int(0.3 * sr)
        tt = np.arange(length) / sr
        freq = 50 + 70 * np.exp(-tt * 35)                      # a proper sweep from 120 Hz down to 50 Hz
        phase = 2 * np.pi * np.cumsum(freq) / sr
        kick[i:i + length] += np.sin(phase) * np.exp(-tt * 12) * 0.8
    return kick.astype(np.float32)


def make_kit(stems: Path, sr: int = SR) -> Path:
    """A seven-track kit/instrument folder: kick in/out, snare top/bottom, bass, lead vocal, stereo guitar.

    Ground truth: kick hits at 0.0, 0.5, 1.0 ... s; snare hits at 0.25, 0.75 ... s;
    vocal phrases start at 0, 1, 2 ... s (six of them); bass is one continuous note.
    """
    stems = Path(stems)
    stems.mkdir(parents=True, exist_ok=True)
    n = int(DUR * sr)
    t = np.arange(n) / sr
    rng = np.random.default_rng(7)
    kick = _kick(n, sr)
    _save(stems / "Kick In.wav", kick[None, :], sr)
    _save(stems / "Kick Out.wav", (kick * 0.5 + rng.normal(0, 0.001, n)).astype(np.float32)[None, :], sr)
    noise = rng.normal(0, 0.25, (2, n)).astype(np.float32)
    env = np.zeros(n)
    for k in range(int(DUR * 2)):
        i = int((k * 0.5 + 0.25) * sr)
        env[i:] = np.maximum(env[i:], np.exp(-np.arange(n - i) / (0.12 * sr)))
    snare = noise * env.astype(np.float32)
    _save(stems / "Snare Top.wav", snare[0], sr)
    _save(stems / "Snare Bottom.wav", snare[1] * 0.7, sr)
    bass = (0.4 * np.sin(2 * np.pi * 82.4 * t) * (0.7 + 0.3 * np.sin(2 * np.pi * 2 * t))).astype(np.float32)
    _save(stems / "Bass DI.wav", bass[None, :], sr)
    vox = np.zeros(n, dtype=np.float32)
    for k in range(6):
        i = int(k * 1.0 * sr)
        length = int(0.8 * sr)
        tt = np.arange(length) / sr
        vox[i:i + length] += (0.3 * np.sin(2 * np.pi * 220 * tt) * (1 + 0.2 * np.sin(2 * np.pi * 5 * tt)) * np.hanning(length)).astype(np.float32)
    _save(stems / "Lead Vox.wav", vox[None, :], sr, "FLOAT")
    gtr = np.stack([np.sin(2 * np.pi * 330 * t), np.sin(2 * np.pi * 331 * t)]).astype(np.float32) * 0.2
    _save(stems / "Ac Gtr.wav", gtr, sr)
    return stems


def make_phase_kit(stems: Path, sr: int = SR) -> Path:
    """A drum kit with known geometry relative to the overheads, the way a real kit is laid out.

    The overheads hang above the kit and hear every hit 4.0 ms after the close mics
    (about 1.4 m away). Kick In and Kick Out are on time, Snare Top 0.4 ms after
    them and Snare Bottom 3.6 ms after them *and* polarity-inverted.
    """
    stems = Path(stems)
    stems.mkdir(parents=True, exist_ok=True)
    n = int(DUR * sr)
    rng = np.random.default_rng(11)
    hit = np.zeros(n, dtype=np.float64)
    for k in range(int(DUR * 4)):  # a click every 0.25 s
        i = int(k * 0.25 * sr)
        length = int(0.05 * sr)
        tt = np.arange(length) / sr
        hit[i:i + length] += rng.normal(0, 1.0, length) * np.exp(-tt * 80)
    hit = hit.astype(np.float32)

    def delayed(samples: int, gain: float = 1.0) -> np.ndarray:
        y = np.zeros(n, dtype=np.float32)
        if samples >= 0:
            y[samples:] = hit[: n - samples] * gain
        else:
            y[:samples] = hit[-samples:] * gain
        return y

    ms = lambda v: int(round(v * sr / 1000.0))  # noqa: E731
    _save(stems / "OH L.wav", delayed(ms(4.0))[None, :], sr)
    _save(stems / "OH R.wav", delayed(ms(4.0))[None, :], sr)
    _save(stems / "Kick In.wav", delayed(0)[None, :], sr)
    _save(stems / "Kick Out.wav", delayed(0, 0.6)[None, :], sr)
    _save(stems / "Snare Top.wav", delayed(ms(0.4))[None, :], sr)
    _save(stems / "Snare Bottom.wav", (-delayed(ms(3.6), 0.7))[None, :], sr)
    return stems


def plain_session(stems: Path, out_dir: Path, *, name: str = "test", tempo: float = 120.0) -> tuple[dict, Path]:
    """One track per file, no effects, no fader, no normalisation: the render must equal the plain sum."""
    files = audio.find_audio_files(stems)
    sess = S.new_session(name, SR, tempo=tempo, target_daw="logic")
    for f in files:
        info = audio.probe(f)
        sid = S.slugify(f.stem)
        sess["sources"][sid] = {"path": S.portable_path(f, out_dir), "sample_rate": info["sample_rate"], "channels": info["channels"],
                                "frames": info["frames"], "duration_s": info["duration_s"], "subtype": info["subtype"]}
        sess["tracks"].append({"id": sid, "name": f.stem, "instrument": "unknown", "group": "other", "bus": "master",
                               "clips": [{"source": sid, "source_start": 0.0, "length": info["duration_s"], "position": 0.0,
                                          "fade_in": 0.0, "fade_out": 0.0}], "inserts": [], "gain_db": 0.0, "pan": 0.0})
    sess["render"]["target_lufs"] = None
    sess["master"]["limiter"]["enabled"] = False
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / "session.json"
    S.save_session(sess, path)
    loaded, base = S.load_session(path)
    return loaded, base


_export_test = None


def export_test_builder():
    """The plan's three-tone export test, shared with ``scripts/export_test.py``."""
    global _export_test
    if _export_test is None:
        spec = importlib.util.spec_from_file_location("export_test_script", Path(__file__).resolve().parents[1] / "scripts" / "export_test.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _export_test = mod
    return _export_test
