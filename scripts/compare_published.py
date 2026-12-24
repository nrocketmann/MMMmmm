#!/usr/bin/env python
"""Compare a rough mix with a published mix of the same song, at equal loudness.

The published mix is often the whole song while the stems are an excerpt, so
this first finds where the excerpt sits in the published file (onset
cross-correlation) and then compares the matching section, the way
`roughmix check --reference` does: band groups, the largest band differences,
width by band, loudness range and crest factor.

    python scripts/compare_published.py <song folder or mix.wav> <published mix> [--offset SECONDS]

Use it for the practice loop (practice/README.md). The published mix is one
good answer, not the correct one: read the band groups, decide mistake or
taste, and do not tune starting points to it.

A section that repeats bar for bar can match a whole bar away. The script
prints the best match and its rivals; when a rival is nearly as good, the
offset is only fixed to within that period, which is enough for band groups
and width. To settle it, count the bars and give `--offset`.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import librosa  # noqa: E402

from roughmix import audio, dsp, loudness  # noqa: E402
from roughmix.check.check import compare_mixes, energy_shares, stereo_metrics, third_octave_db  # noqa: E402

SR = 44100
HOP_S = 256 / 22050      # onset frames at 22.05 kHz


def onsets(x: np.ndarray) -> np.ndarray:
    """Onset strength of a mono signal at 22.05 kHz, one value per 11.6 ms."""
    y = librosa.resample(np.asarray(x, float).mean(axis=0), orig_sr=SR, target_sr=22050, res_type="polyphase")
    S = np.abs(librosa.stft(y, n_fft=1024, hop_length=256))
    return librosa.onset.onset_strength(S=librosa.power_to_db(S ** 2, ref=np.max), sr=22050, hop_length=256, n_fft=1024)


def find_offset(excerpt: np.ndarray, full: np.ndarray) -> tuple[float, float, list[tuple[float, float]]]:
    """(offset s of the excerpt inside `full`, correlation there, rivals: [(offset s, correlation)]).

    A rival is a local peak of the correlation at least 0.15 s from the best one. Steady, repeating
    material gives rivals a beat or a bar away with nearly the same height; the offset is then only
    fixed to within that period, which is enough for band groups and not for anything sample-aligned.
    """
    e, f = onsets(excerpt), onsets(full)
    e = e - e.mean()
    f = f - f.mean()
    n = 1
    while n < len(e) + len(f):
        n *= 2
    xc = np.fft.irfft(np.conj(np.fft.rfft(e, n)) * np.fft.rfft(f, n), n)[: len(f) - len(e) + 1]
    power = np.concatenate([[0.0], np.cumsum(f ** 2)])
    window = power[len(e): len(e) + len(xc)] - power[: len(xc)]
    r = xc / np.sqrt(window * float(np.sum(e ** 2)) + 1e-12)
    peaks = np.where((r[1:-1] >= r[:-2]) & (r[1:-1] > r[2:]))[0] + 1
    i = int(np.argmax(r))
    rivals = sorted(((int(k) * HOP_S, float(r[k])) for k in peaks if abs(int(k) - i) * HOP_S >= 0.15), key=lambda t: -t[1])[:3]
    return i * HOP_S, float(r[i]), rivals


def load(path: Path, sr: int = SR) -> np.ndarray:
    x, _ = audio.load(path, sr)
    return dsp.to_stereo(x)


def describe(label: str, x: np.ndarray, sr: int) -> None:
    lr, st = loudness.measure(x, sr), stereo_metrics(x, sr)
    print(f"\n== {label}: integrated {lr.integrated_lufs:.1f} LUFS, loudness range {lr.loudness_range_lu:.1f} LU, "
          f"true peak {dsp.true_peak(x, sr)[0]:.1f} dBTP, crest {dsp.crest_factor_db(x):.1f} dB")
    print("   energy shares:", {k: round(v, 3) for k, v in energy_shares(third_octave_db(x, sr)).items()})
    print(f"   stereo: balance {st['channel_balance_db']:+.2f} dB, correlation {st['correlation_overall']:+.3f}, "
          f"mono loss worst {st['mono_loss_db_worst']:.2f} dB")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("rough", help="the song folder (holds mix.wav) or a mix file")
    ap.add_argument("published", help="the published mix, whole song or excerpt")
    ap.add_argument("--offset", type=float, default=None, help="where the excerpt starts in the published file, in seconds (found automatically otherwise)")
    ap.add_argument("--json", action="store_true", help="print the comparison as JSON instead")
    args = ap.parse_args(argv)
    rough_path = Path(args.rough)
    if rough_path.is_dir():
        rough_path = rough_path / "mix.wav"
    pub_path = Path(args.published)
    rough, pub = load(rough_path), load(pub_path)
    sr = SR
    rivals = []
    if args.offset is None and abs(rough.shape[1] - pub.shape[1]) > sr:
        off, r, rivals = find_offset(rough, pub)
        print(f"excerpt found at {off:.2f} s in the published mix (onset correlation {r:.2f}); rivals: "
              + ", ".join(f"{o:.2f} s at {c:.2f}" for o, c in rivals))
        close = [o for o, c in rivals if c > r - 0.1]
        if r < 0.3 or close:
            gaps = sorted({round(abs(o - off), 2) for o in close})
            print("the match is weak or the material repeats: the offset is only fixed to within "
                  f"{', '.join(f'{g} s' for g in gaps) or 'a beat'}, so read band groups and width, not sample-aligned numbers"
                  + ("; to settle it, count the bars and pass --offset" if close else ""))
    else:
        off = args.offset or 0.0
    start = int(round(off * sr))
    if start >= pub.shape[1]:
        sys.exit(f"offset {off:.2f} s is past the end of {pub_path}")
    section = pub[:, start: start + rough.shape[1]]
    if not args.json:
        describe("roughmix", rough, sr)
        describe("published (matching section)", section, sr)
    cmp = compare_mixes(rough, section, sr, "roughmix", "published", same_content=False)
    cmp["offset_s"] = off
    cmp["offset_rivals_s"] = [o for o, _ in rivals]
    if args.json:
        print(json.dumps(cmp, indent=2, default=str))
        return 0
    print(f"\n== loudness-matched difference, roughmix minus published (match gain {cmp.get('loudness_match_gain_db'):+.2f} dB)")
    for k, v in cmp["band_group_delta_db"].items():
        print(f"   {k:22s} {v:+.1f} dB")
    for d in cmp["largest_differences"]:
        print("   " + d["meaning"])
    print("   width by band (dB):", [round(float(v), 1) for v in cmp["width_delta_db_by_band"]])
    print("   loudness range (LU):", cmp["loudness_range_lu"], " crest (dB):", cmp["crest_factor_db"])
    print("\nDecide for each of the three largest differences: a mistake (fix the skill or the tool) or taste.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
