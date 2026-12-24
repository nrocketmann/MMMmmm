"""Audio file discovery, probing, loading and writing.

All loading returns float32 arrays shaped (channels, samples). Sources are only
ever opened for reading; nothing in roughmix writes to a file inside a stems
folder.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

import numpy as np
import soundfile as sf

from . import dsp

# Formats libsndfile reads. Lossy ones are accepted but flagged by `inspect`:
# stems should be lossless, and a folder of MP3 stems is itself a recording problem.
AUDIO_EXTENSIONS = (
    ".wav", ".wave", ".aif", ".aiff", ".flac", ".ogg", ".oga", ".opus", ".mp3", ".mp2", ".wv", ".caf",
)
LOSSY_EXTENSIONS = (".ogg", ".oga", ".opus", ".mp3", ".mp2")
LOSSY_SUBTYPES = ("MPEG_LAYER_I", "MPEG_LAYER_II", "MPEG_LAYER_III", "VORBIS", "OPUS")


class AudioError(Exception):
    """Raised for unreadable or unsupported audio files."""


def _natural_key(s: str) -> list:
    return [int(p) if p.isdigit() else p.lower() for p in re.split(r"(\d+)", s)]


def find_audio_files(folder: str | os.PathLike, recursive: bool = False) -> list[Path]:
    """Audio files in a folder, in natural order (``Kick 2`` before ``Kick 10``)."""
    folder = Path(folder)
    if not folder.is_dir():
        raise AudioError(f"not a folder: {folder}")
    it = folder.rglob("*") if recursive else folder.iterdir()
    files = [p for p in it if p.is_file() and p.suffix.lower() in AUDIO_EXTENSIONS and not p.name.startswith(".")]
    files.sort(key=lambda p: _natural_key(str(p.relative_to(folder))))
    return files


def probe(path: str | os.PathLike) -> dict:
    """Format facts about a file without decoding it."""
    path = Path(path)
    try:
        info = sf.info(str(path))
    except Exception as e:  # soundfile raises RuntimeError/LibsndfileError
        raise AudioError(f"cannot read {path}: {e}") from e
    bits = None
    m = re.search(r"PCM_(\d+)", info.subtype)
    if m:
        bits = int(m.group(1))
    elif info.subtype in ("FLOAT", "DOUBLE"):
        bits = 32 if info.subtype == "FLOAT" else 64
    return {
        "path": str(path),
        "file": path.name,
        "format": info.format,
        "subtype": info.subtype,
        "bit_depth": bits,
        "lossy": path.suffix.lower() in LOSSY_EXTENSIONS or info.subtype in LOSSY_SUBTYPES,
        "sample_rate": int(info.samplerate),
        "channels": int(info.channels),
        "frames": int(info.frames),
        "duration_s": round(info.frames / info.samplerate, 4),
        "bytes": path.stat().st_size,
    }


def load(path: str | os.PathLike, target_sample_rate: int | None = None, start: float | None = None,
         length: float | None = None, max_channels: int = 2) -> tuple[np.ndarray, int]:
    """Decode (optionally a slice of) a file to float32 (channels, samples).

    ``start``/``length`` are seconds in the *file's* sample rate. When the file's
    rate differs from ``target_sample_rate`` it is resampled, because resampling
    only happens when sources disagree. Returns (audio, sample_rate_out).
    """
    path = Path(path)
    try:
        info = sf.info(str(path))
    except Exception as e:
        raise AudioError(f"cannot read {path}: {e}") from e
    sr = int(info.samplerate)
    total = int(info.frames)
    start_frame = 0 if start is None else max(0, min(dsp.seconds_to_frames(start, sr), total))
    frames = total - start_frame if length is None else max(0, min(dsp.seconds_to_frames(length, sr), total - start_frame))
    try:
        data, sr = sf.read(str(path), start=start_frame, frames=frames, dtype="float32", always_2d=True, fill_value=0.0)
    except Exception as e:
        raise AudioError(f"cannot decode {path}: {e}") from e
    x = np.ascontiguousarray(data.T, dtype=np.float32)  # (channels, samples)
    if x.shape[0] == 0:
        raise AudioError(f"{path} has no audio channels")
    if x.shape[0] > max_channels:
        x = x[:max_channels]
    if target_sample_rate is not None and int(sr) != int(target_sample_rate):
        x = dsp.resample(x, int(sr), int(target_sample_rate))
        sr = int(target_sample_rate)
    return x, sr


def _strip_peak_chunk(path: Path) -> None:
    """Remove libsndfile's PEAK chunk from a float WAV.

    The chunk carries the time the file was written, so two renders of the same
    audio a second apart would differ in bytes. Samples are untouched.
    """
    data = bytearray(path.read_bytes())
    if len(data) < 12 or data[0:4] != b"RIFF" or data[8:12] != b"WAVE":
        return
    pos = 12
    while pos + 8 <= len(data):
        cid = bytes(data[pos:pos + 4])
        size = int.from_bytes(data[pos + 4:pos + 8], "little")
        end = pos + 8 + size + (size & 1)
        if cid == b"PEAK":
            removed = end - pos
            del data[pos:end]
            data[4:8] = (int.from_bytes(data[4:8], "little") - removed).to_bytes(4, "little")
            path.write_bytes(bytes(data))
            return
        if cid == b"data":
            return
        pos = end


def write_wav(path: str | os.PathLike, x: np.ndarray, sample_rate: int, subtype: str = "FLOAT") -> Path:
    """Write a WAV (32-bit float by default, 24-bit PCM when asked). Never clips float output.

    Float files are byte-identical for identical audio: the PEAK chunk, which
    libsndfile stamps with the current time, is removed.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    x = dsp.to_2d(x)
    sf.write(str(path), x.T, int(sample_rate), format="WAV", subtype=subtype)
    if subtype in ("FLOAT", "DOUBLE"):
        _strip_peak_chunk(path)
    return path


def write_mp3(path: str | os.PathLike, x: np.ndarray, sample_rate: int) -> Path:
    """Write a 320 kbps-ish constant-bitrate MP3 through libsndfile (needs libsndfile >= 1.1)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    x = dsp.to_stereo(x)
    if "MP3" not in sf.available_formats():
        raise AudioError("this libsndfile build cannot write MP3 (needs libsndfile 1.1 or newer)")
    try:
        sf.write(str(path), x.T, int(sample_rate), format="MP3", subtype="MPEG_LAYER_III",
                 compression_level=0.0, bitrate_mode="CONSTANT")
    except TypeError:
        # Older soundfile: no bitrate_mode kwarg; best-quality constant bitrate is the default.
        sf.write(str(path), x.T, int(sample_rate), format="MP3", subtype="MPEG_LAYER_III", compression_level=0.0)
    return path


def wav_compatible(x: np.ndarray, bit_depth: int = 24) -> tuple[np.ndarray, float]:
    """Scale ``x`` so it fits integer PCM, returning (audio, gain_db_applied).

    Processed stems can legitimately exceed 0 dBFS before the fader (compression
    with makeup, EQ boosts). For float WAVs nothing is done; for 24-bit export
    the audio is scaled down and the caller must add the gain back on the DAW fader.
    """
    if bit_depth != 24:
        return x, 0.0
    pk = dsp.peak(x)
    if pk <= 0.999:
        return x, 0.0
    gain_db = 20.0 * np.log10(0.999 / pk)
    return (x * dsp.db_to_lin(gain_db)).astype(np.float32), gain_db
