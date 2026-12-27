"""Which instrument is this stem? Name hints first, audio features as a cross-check.

The point is not a perfect classifier. It is to get the common cases right from
file names, to flag files whose name and audio disagree, and to say ``unknown``
honestly so the agent asks the user once, with every unknown listed together.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field

import numpy as np

from . import dsp

# ---------------------------------------------------------------------------
# Taxonomy
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Instrument:
    id: str
    label: str
    group: str
    # Tokens (already lower-cased and split) that name this instrument.
    # Longer phrases are matched first and win over single tokens.
    phrases: tuple[str, ...]
    # Audio plausibility: (min_hz, max_hz, min_fraction) of energy expected in a band.
    expect_band: tuple[float, float, float] | None = None


GROUPS = {
    "drums": "Drums",
    "bass": "Bass",
    "guitars": "Guitars",
    "keys": "Keys",
    "vocals": "Vocals",
    "other": "Other",
}

INSTRUMENTS: dict[str, Instrument] = {i.id: i for i in (
    Instrument("kick", "Kick drum", "drums", ("bass drum", "kick drum", "kickdrum", "kick", "kik", "bd"), (20, 150, 0.35)),
    Instrument("snare", "Snare", "drums", ("snare", "snr", "sd", "sn")),
    Instrument("snare_top", "Snare top", "drums", ("snare top", "snare tops", "sn top", "snt", "top snare", "snare up", "sn up")),
    Instrument("snare_bottom", "Snare bottom", "drums", ("snare bottom", "snare bot", "snare under", "sn bottom", "snbottom", "sn bot", "snb", "bottom snare",
                                                          "snare down", "sn down", "under snare")),
    Instrument("hats", "Hi-hat", "drums", ("hi hat", "hihat", "hi-hat", "closed hat", "open hat", "hat", "hats", "hh", "ch", "oh"), (4000, 20000, 0.25)),
    Instrument("tom", "Tom", "drums", ("floor tom", "rack tom", "tom", "toms", "ft", "rt", "ht", "mt", "lt")),
    Instrument("overheads", "Overheads", "drums", ("overheads", "overhead", "ovh", "ohs", "oh", "os")),
    Instrument("ride", "Ride", "drums", ("ride", "rd"), (3000, 20000, 0.2)),
    Instrument("crash", "Crash", "drums", ("crash", "cr"), (3000, 20000, 0.2)),
    Instrument("percussion", "Percussion", "drums", ("perc", "percs", "percussion", "shaker", "tambourine", "tamb", "conga", "bongos", "bongo", "cajon", "cowbell", "claps", "clap", "snaps", "snap", "loops", "loop", "drm", "drum loop")),
    Instrument("room", "Room / ambience mic", "drums", ("room mic", "room", "amb mic", "ambience mic", "trash mic", "amb")),
    Instrument("bass", "Bass", "bass", ("bass di", "bass amp", "upright bass", "double bass", "synth bass", "bass", "bss", "bs", "sub"), (30, 250, 0.3)),
    Instrument("electric_guitar", "Electric guitar", "guitars", ("elec gtr", "electric guitar", "electric gtr", "elec guitar", "eg", "gtr", "guitar", "amp", "lead gtr", "rhythm gtr")),
    Instrument("acoustic_guitar", "Acoustic guitar", "guitars", ("ac gtr", "acoustic guitar", "acoustic gtr", "acoustic", "acous", "ac guitar", "ac")),
    Instrument("plucked", "Other plucked strings", "guitars", ("ukulele", "uke", "banjo", "mandolin", "mando", "dobro", "pedal steel", "pedalsteel", "lap steel", "cittern", "bouzouki")),
    Instrument("piano", "Piano", "keys", ("upright piano", "grand piano", "piano", "pno")),
    Instrument("organ", "Organ", "keys", ("hammond", "organ", "leslie", "b3")),
    Instrument("keys", "Keys / synth", "keys", ("synth", "keys", "key", "pad", "pads", "rhodes", "wurli", "ep", "clav", "clavinet", "moog", "brass synth", "strings synth")),
    Instrument("lead_vocals", "Lead vocal", "vocals", ("lead vocal", "lead vox", "lead voc", "lead voice", "lead", "vox", "vocal", "vocals", "voc", "vc", "voice", "ldv", "lpv", "lv")),
    Instrument("backing_vocals", "Backing vocal", "vocals", ("backing vocal", "backing vox", "backing", "harmony", "harmonies", "harm", "bgv", "bgvs", "bvs", "bv", "bvg", "double", "dbl", "dub", "dt", "adlib", "ad lib", "oop", "oops", "response", "whisper")),
    Instrument("spoken", "Spoken word", "vocals", ("voiceover", "voice over", "spoken", "vo")),
    Instrument("strings", "Strings", "other", ("string quartet", "strings", "string", "violin", "vln", "cello", "vlc", "viola", "vla", "fiddle")),
    Instrument("brass", "Brass / winds", "other", ("trumpet", "tpt", "trombone", "bone", "sax", "saxophone", "asax", "tsax", "bsax", "flute", "clarinet", "clt", "horn", "winds", "harmonica", "harp")),
    Instrument("fx", "FX / foley", "other", ("sfx", "fx", "foley", "stomp", "click", "click track")),
)}

# Qualifiers worth keeping in the track name and using for phase pairs / stereo pairs.
QUALIFIERS = {
    "in": "in", "out": "out", "top": "top", "bot": "bottom", "bottom": "bottom", "beater": "beater", "shell": "shell",
    "di": "di", "amp": "amp", "direct": "di", "close": "close", "distant": "far", "far": "far", "mid": "mid",
    "l": "L", "left": "L", "r": "R", "right": "R", "mono": "mono", "stereo": "stereo", "m": "mid", "s": "side",
    "up": "top", "down": "bottom", "under": "bottom",
}

def tokenize_stem(stem: str) -> list[str]:
    """Lower-case, split on anything that is not a letter or digit, drop empties."""
    return [t for t in re.split(r"[^a-z0-9]+", stem.lower()) if t]


def without_shared_ending(stems: list[str]) -> list[str]:
    """File names without an ending that every file of the folder has.

    Logic's "All Tracks as Audio Files" glues the project's name onto each track's name, before
    the number of a repeated one: ``Bassmysong``, ``Drumsmysong_1``. An ending that names an
    instrument ('... guitar') stays.
    """
    if len(stems) < 4:
        return list(stems)
    parts = [re.match(r"(.*?)(_\d+)?$", s, re.S).groups(default="") for s in stems]
    tail = os.path.commonprefix([name[::-1].lower() for name, _ in parts])[::-1]
    kept = [name[: len(name) - len(tail)].rstrip(" _-") for name, _ in parts]
    if len(tail.strip(" _-")) < 4 or not all(kept) or identify_from_name(tail).instrument != "unknown":
        return list(stems)
    return [k + number for k, (_, number) in zip(kept, parts)]


def name_tokens(stem: str) -> list[list[str]]:
    """Token lists for a file name, most separated first.

    ``'06_ElecGtr1L'`` gives ``[['06', 'elec', 'gtr', '1', 'l'], ['06', 'elec', 'gtr', '1l'], ['06', 'elecgtr1l']]``
    so that ``'elec gtr'`` is found whether the words are spaced, run together in CamelCase or
    glued to a number. The last list is the plain tokens, for abbreviations such as ``'bgv'``.
    """
    camel = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", stem)
    camel = re.sub(r"(?<=[A-Z])(?=[A-Z][a-z])", " ", camel)
    digits = re.sub(r"(?<=[a-z])(?=[0-9])|(?<=[0-9])(?=[a-z])", " ", camel.lower())
    return [tokenize_stem(digits), tokenize_stem(camel), tokenize_stem(stem)]


def _find_phrase(variants: list[list[str]], phrase: str) -> tuple[int, int] | None:
    """(list index, position) where ``phrase`` starts in one of the token lists, or None.

    Multi-word phrases also match as one run-together token ('leadvox' for 'lead vox').
    """
    words = phrase.split()
    n = len(words)
    for vi, toks in enumerate(variants):
        for i in range(len(toks) - n + 1):
            if toks[i:i + n] == words:
                return vi, i
    if n > 1:
        squashed = phrase.replace(" ", "")
        for i, t in enumerate(variants[-1]):
            if t == squashed:
                return len(variants) - 1, i
    return None


DOUBLE_MARKERS = ("dt", "dbl", "dub", "double", "harmony", "harmonies", "harm", "adlib", "ad lib", "oop", "oops")


@dataclass
class Identification:
    instrument: str
    confidence: str          # "high" (clear name match), "medium", "low", "none"
    evidence: list[str] = field(default_factory=list)
    qualifiers: list[str] = field(default_factory=list)
    index: int | None = None  # a number in the name, e.g. "Tom 2"


def identify_from_name(stem: str) -> Identification:
    variants = name_tokens(stem)
    best: tuple | None = None  # (score, -order, id, phrase, list index, position)
    for order, (iid, inst) in enumerate(INSTRUMENTS.items()):
        for phrase in inst.phrases:
            hit = _find_phrase(variants, phrase)
            if hit:
                score = len(phrase.split()) * 10 + len(phrase)
                cand = (score, -order, iid, phrase, hit[0], hit[1])
                if best is None or cand > best:
                    best = cand
    if best is None:
        quals, idx = _qualifiers(variants[0])
        return Identification("unknown", "none", ["no instrument name in file name"], quals, idx)
    _, _, iid, phrase, vi, pos = best
    tokens = variants[vi]
    n = 1 if vi == len(variants) - 1 and phrase.replace(" ", "") != phrase else len(phrase.split())
    # Everything the matched phrase used up is not a qualifier; the rest of the
    # name may describe the mic (in/out, top/bottom, di/amp) or the side (L/R).
    used = set(range(pos, pos + n))
    evidence = [f"name contains '{phrase}'"]
    if iid == "lead_vocals":
        # A double or harmony marker elsewhere in the name makes it a backing part: 'Lead Vox DT'.
        for marker in DOUBLE_MARKERS:
            hit = _find_phrase(variants, marker)
            if hit and hit[0] == vi and not set(range(hit[1], hit[1] + len(marker.split()))) <= used:
                iid = "backing_vocals"
                evidence.append(f"name contains '{marker}' (a double or harmony part)")
                break
    quals, idx = _qualifiers(tokens, used)
    if iid.split("_")[0] in ("kick", "snare", "tom"):
        # 'Kick Sub' is usually a triggered sub tone, not a mic: it has latency and is aligned onto the drum's mic.
        quals += [w for w in ("sub", "sample", "trig", "trigger") if w in tokens and w not in quals]
    return Identification(iid, "high", evidence, quals, idx)


def _qualifiers(tokens: list[str], used: set[int] = frozenset()) -> tuple[list[str], int | None]:
    """Mic words (in/out, top/bottom, di/amp, L/R) and the instrument's number.

    A leading number ('05_LeadVox') numbers the track, not the instrument, and a number after 'mic'
    ('Gtr 1 Mic 2') numbers the mic; both are kept as qualifiers instead. Mic words count even when the
    matched phrase contains them ('Bass DI'), because they still tell two captures of one instrument apart.
    """
    quals: list[str] = []
    idx: int | None = None
    for pos, t in enumerate(tokens):
        if t in QUALIFIERS:
            q = QUALIFIERS[t]
            if q not in quals:
                quals.append(q)
        elif t.isdigit():
            if pos > 0 and tokens[pos - 1] == "mic":
                if f"mic{t}" not in quals:
                    quals.append(f"mic{t}")
            elif idx is None and pos > 0 and pos not in used:
                idx = int(t)
    return quals, idx


# ---------------------------------------------------------------------------
# Audio features
# ---------------------------------------------------------------------------

def audio_features(x: np.ndarray, sample_rate: int, onset_count: int | None = None) -> dict:
    """Cheap descriptors used to sanity-check a name and to guess when there is none."""
    mono = dsp.to_mono(x)
    bands = dsp.band_levels_db(x, sample_rate, dsp.THIRD_OCTAVE_BANDS_HZ)
    p = 10.0 ** (bands / 10.0)
    total = float(p.sum()) or 1.0
    centers = np.asarray(dsp.THIRD_OCTAVE_BANDS_HZ)

    def frac(lo, hi):
        sel = (centers >= lo) & (centers <= hi)
        return float(p[sel].sum() / total)

    env_t, env = dsp.envelope_db(x, sample_rate, 20.0, 10.0)
    # Onset density: rises of > 6 dB between 20 ms windows, at least 60 ms apart.
    rises = 0
    last = -1e9
    for i in range(1, len(env)):
        if env[i] - env[i - 1] > 6.0 and env[i] > -45.0 and (env_t[i] - last) > 0.06:
            rises += 1
            last = env_t[i]
    dur = x.shape[1] / sample_rate or 1.0
    return {
        "_band_power": p.tolist(),        # third-octave powers (internal; not shown in reports)
        "low_frac": frac(20, 150),        # kick / bass territory
        "low_mid_frac": frac(150, 500),
        "mid_frac": frac(500, 2000),
        "high_mid_frac": frac(2000, 6000),
        "high_frac": frac(6000, 20000),   # cymbal / air
        "centroid_hz": round(dsp.spectral_centroid_hz(x, sample_rate), 1),
        "onsets_per_s": round(rises / dur, 2),
        "crest_factor_db": round(dsp.crest_factor_db(x), 2),
        "channels": int(x.shape[0]),
    }


def guess_from_features(f: dict) -> Identification:
    """A coarse guess from audio alone. Always low confidence: the agent should ask."""
    low, bright, dense = f["low_frac"], f["high_frac"], f["onsets_per_s"]
    if low > 0.45 and f["centroid_hz"] < 250 and dense > 0.5:
        return Identification("kick", "low", ["most energy below 150 Hz with distinct hits"])
    if low > 0.4 and f["centroid_hz"] < 600 and dense <= 1.5:
        return Identification("bass", "low", ["most energy below 250 Hz, sustained"])
    if bright > 0.35 and dense > 1.0:
        return Identification("hats", "low", ["bright and percussive"])
    if bright > 0.25:
        return Identification("overheads", "low", ["bright, not percussive"])
    if f["mid_frac"] + f["high_mid_frac"] > 0.5 and dense > 1.0 and f["crest_factor_db"] > 12:
        return Identification("snare", "low", ["broadband and percussive"])
    if f["crest_factor_db"] < 10 and dense < 0.5:
        return Identification("keys", "low", ["sustained, few onsets"])
    return Identification("unknown", "none", ["audio features are not decisive"])


def cross_check(ident: Identification, f: dict) -> list[str]:
    """Messages when the name and the audio disagree. Empty when they agree or we cannot tell."""
    inst = INSTRUMENTS.get(ident.instrument)
    if inst is None or inst.expect_band is None or "_band_power" not in f:
        return []
    lo, hi, need = inst.expect_band
    centers = np.asarray(dsp.THIRD_OCTAVE_BANDS_HZ)
    p = np.asarray(f["_band_power"], dtype=np.float64)
    total = float(p.sum()) or 1.0
    have = float(p[(centers >= lo) & (centers <= hi)].sum() / total)
    if have < need * 0.6:
        return [
            f"named as {inst.label.lower()} but only {have:.0%} of its energy is in the expected {lo:.0f}-{hi:.0f} Hz band "
            f"(about {need:.0%} expected); it may be mislabelled, or filtered or broken on the way in"
        ]
    return []


def identify(stem: str, x: np.ndarray | None = None, sample_rate: int | None = None, known: str | None = None) -> tuple[Identification, dict]:
    """Combine the name and the audio. Returns (identification, features).

    ``known`` is the instrument a session already settled on: it overrides the name, and the
    sound is checked against it rather than against the name's first reading.
    """
    ident = identify_from_name(stem)
    feats: dict = {}
    if known and known in INSTRUMENTS:
        ident.instrument = known
        ident.confidence = "session"
        ident.evidence = [f"labelled {known} in the session"]
    if x is not None and sample_rate is not None:
        feats = audio_features(x, sample_rate)
        ident.evidence.extend(cross_check(ident, feats))
        if ident.instrument == "unknown":
            guess = guess_from_features(feats)
            ident.instrument = guess.instrument
            ident.confidence = guess.confidence
            ident.evidence.extend(guess.evidence)
    return ident, feats


def settle_folder(items: list[tuple[str, Identification]], features: list[dict] | None = None) -> None:
    """Decide, over a whole folder, what an ambiguous name means here, then judge the sound against the answer.

    ``OH`` is overheads on its own and an open hat next to a closed hat. The per-file cross-check
    ran against the name's first reading, so its note is taken again against the settled instrument;
    otherwise a stereo ``OH`` file keeps a note saying it was "named as hi-hat".
    """
    features = features or [{} for _ in items]
    resolve_overhead_conflict(items)
    for (_, ident), f in zip(items, features):
        if any(e.startswith("named as ") for e in ident.evidence):
            ident.evidence[:] = [e for e in ident.evidence if not e.startswith("named as ")]
            ident.evidence.extend(cross_check(ident, f))


def resolve_overhead_conflict(items: list[tuple[str, Identification]]) -> None:
    """``OH`` means overheads to most engineers but open-hat to some.

    A lone ``OH`` next to a closed-hat stem is an open hat; ``OH L``/``OH R`` or
    ``OHS`` is overheads. Applied in place over a whole folder.
    """
    has_closed_hat = any(i.instrument == "hats" and "oh" not in tokenize_stem(s) for s, i in items)
    oh_items = [(s, i) for s, i in items if i.instrument in ("hats", "overheads") and "oh" in tokenize_stem(s)]
    if not oh_items:
        return
    plural_or_paired = len(oh_items) >= 2 or any(
        "ohs" in tokenize_stem(s) or any(q in ("L", "R") for q in i.qualifiers) for s, i in oh_items
    )
    for s, i in oh_items:
        tokens = tokenize_stem(s)
        if "oh" not in tokens:
            continue
        if plural_or_paired:
            i.instrument = "overheads"
            i.evidence.append("OH taken as overheads (paired or plural)")
        elif has_closed_hat:
            i.instrument = "hats"
            i.evidence.append("OH taken as open hat (a closed-hat stem is present)")
        else:
            i.instrument = "overheads"
            i.evidence.append("OH taken as overheads; confirm with the user if unsure")
