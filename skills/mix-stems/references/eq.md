# EQ

Three habits carry most of it, all high confidence:

- **Cut before you boost** (`cut-before-boost`). Solve problems by removing what
  is unwanted: cuts may be narrow and deep. A boost should be wide, small, and
  the exception; if heavy EQ seems necessary, the sound or the arrangement is
  the problem.
- **Judge in the mix** (`eq-in-context-not-solo`). Set EQ with everything
  playing and accept a setting that helps the mix even when the soloed track now
  sounds thin. Never finalise a tone soloed.
- **High-pass what does not need bass** (`highpass-non-bass-tracks`, high;
  `eq-highpass-everything-that-does-not-need-bass`, low, ours). Just below the
  track's lowest useful fundamental, except for electronic music where the sub
  is the instrument. `session init` already high-passes every track at its
  instrument's starting point.

## Diagnose with the band map

`diagnose-eq-with-band-map` (high): find the track and the band, then cut
there. The published maps (Hz):

| Instrument | What lives where |
|---|---|
| Vocals | low cut below about 100; boxy 200-400; nasal 800-1500; penetrating 2000-4000; airy 7000-12000 |
| Electric guitar | cut below 80; muddy 150-300; biting 800-3000; fizzy 5000-10000 |
| Bass | deep bass 50-100; character 200-400; hard 1000-2000; fret noise 2000-7000 |
| Acoustic guitar | boomy 80-150; boxy 150-300; hard 800-1500; presence 2500-4000; scratchy 4000-8000; airy above 8000 |
| Drums | kick weight 70-100; kick click 3000-5000; boomy below 120; boxy 150-300; snare definition 1000-3000; stick impact 2000-4500; cymbal sizzle 5000-12000 |

Where to look in roughmix: `render.json` gives `band_levels_db` per track
(octave bands) and `check.json` gives `spectrum.band_owners` (who holds each
band of the mix) plus `spectrum.third_octave_db`. The band an instrument does
not own is the band to cut on that instrument (`give-each-instrument-its-own-bands`,
high).

## Whole-mix moves

- Boxiness sits around 150-500 Hz, with one engineer picking out 350-450 Hz:
  cut the biggest low-mid contributors there (`clarity-lowmid-cut-plus-wide-air-boost`,
  high). If the mix still lacks clarity, a broad boost of about +3 dB near
  12 kHz with a 1-2 dB cut somewhere in 150-300 Hz is the published recipe.
  Not when the style is deliberately dark or lo-fi.
- To match a dull track to bright drums: high-pass it and add a wide boost
  somewhere in 1-6 kHz.
- Narrow annoyance (a hat ring, a snare buzz): cut where the offender lives,
  on that track only, not on every drum track (`cut-where-the-offender-lives`,
  medium; `snare-resonance-notches`, medium: narrow high-Q cuts about 12 dB
  deep, then ease the depth in the mix).
- Drum notches with normal (minimum-phase) EQ; linear-phase EQ only for broad,
  heavy tone-shaping of a single mic, where it keeps that mic's phase
  relationship with the others (`notch-drums-minimum-phase`, medium).
  roughmix's EQ is all minimum-phase, and it has no parallel paths to
  misalign.
- Mains hum: `inspect` reports the frequency; notch it and its harmonics
  (50 or 60, 100/120, 150/180 Hz ...) on that track.

## Per instrument, in short

- **Bass** (`bass-needs-lowmid-and-harmonics`, high): a little low-mid around
  150-500 Hz, character mostly 200-400; if the fundamentals are weak, an amp
  or saturation layer carries the pitch better than a boost. Then the bass can
  sit lower and still read. `rec-bass-hpf-50hz` (high): high-pass at 50 Hz
  (roughmix's starting point is 35 Hz so the low E survives; see `bass.md`).
- **Acoustic guitar** (`acoustic-guitar-low-end-in-dense-mix`, high): high-pass
  80-150 Hz and/or cut 150-300 Hz until it sits, however thin that sounds
  soloed. DI and mic: align them first (see `phase.md`).
- **Electric guitar** (`overdriven-guitar-harshness`, high): prefer the less
  driven take; deep cuts near the measured resonances (one source used 5.2 kHz
  and 11.3 kHz), a small top-shelf cut around 8 kHz, a small 670 Hz boost for
  body. Fix polarity and timing between mics before more EQ.
  `rec-electric-guitar-lows-vs-bass` (medium): keep warmth boosts at 160-300 Hz
  small and verify the bass still owns that band.
- **Kick** (`kick-tone-eq`, medium): high-pass just below the useful low end
  (30-33 Hz in the sources), boost at the measured fundamental for thud (+9 dB
  at 80 Hz in one example), trim a build-up near 200 Hz on the summed pair,
  a little 5-8 kHz for edge (the gate keeps the extra top-end bleed in check).
- **Snare** (`snare-eq-crispness-body`, medium): a little 4-8 kHz for
  crispness, cautious 100-150 Hz for body.
- **Toms** (`tom-weight-eq`, medium): as little as needed at the tom's own
  measured resonance, a little 4-8 kHz for attack.
- **Hi-hat** (`hat-mic-hpf-and-air`, medium): raise the high-pass as far as it
  goes without losing the hat's own hit; air with a high shelf or wide bell at
  15-16 kHz.
- **Overheads** (`rec-overheads-hpf-90hz-and-1k-cut`, high): high-pass at
  90 Hz, a small cut around 1 kHz; above 5 kHz sets cymbal brightness,
  150-880 Hz how present the toms are.
- **Pads, keyboards, guitars under a vocal**: shave off the unused extremes and
  add a narrow low-mid cut (`give-each-instrument-its-own-bands`, high), or duck
  them 1-3 dB while the vocal is present (`duck-midrange-under-vocal`, high).

## In roughmix

Inserts: `highpass`, `lowpass` (`freq_hz`, `order` 1/2/4: 6, 12 or 24 dB per
octave), `bell`, `lowshelf`, `highshelf` (`freq_hz`, `gain_db`, `q`),
`notch` (`freq_hz`, `q` up to 64). `freq_hz` is the -3 dB point of a
Butterworth filter, so a "90 Hz high-pass" is -3 dB at 90 Hz, not flat to 90.

```bash
roughmix session set song --track ac-gtr --insert '{"type": "bell", "freq_hz": 250, "gain_db": -3, "q": 1.2, "reason": "acoustic guitar boxy 150-300 Hz; check band_owners shows it holding 250 Hz over the vocal"}'
roughmix session set song --track snare-top --insert '{"type": "notch", "freq_hz": 865, "q": 12, "reason": "snare ring measured with inspect spectrum; snare-resonance-notches"}'
roughmix session set song --track oh --highpass 0      # remove the starting high-pass
```

After an EQ change, the evidence is in `check.json`: the band you cut should
have moved on that track (`render.json` `band_levels_db`) and the mix's band
picture should have shifted toward the reference or the previous version, not
away.

Starting points per instrument:

```bash
roughmix rules --starting-points kick,snare_top,overheads,bass,lead_vocals --limit 0
```
