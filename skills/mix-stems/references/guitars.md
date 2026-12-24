# Guitars

## Electric guitar

- `overdriven-guitar-harshness` (high): prefer the less driven take or mic.
  Cut the measured harsh resonances; one source used 6 dB cuts at 5.2 and
  11.3 kHz, +2.5 dB at 670 Hz and a -2 dB high shelf at 8 kHz. Fix balance,
  polarity and timing between mics before more EQ; trim 2-6 kHz on cymbal or
  reinforcement layers in choruses.
- `rec-electric-guitar-lows-vs-bass` (medium): keep any warmth boost at
  160-300 Hz small and verify the bass stays dominant there. The guitar's
  main EQ areas: 2-3 kHz (midrange), 6-8 kHz (crispness), 160-300 Hz
  (warmth). Not applicable when there is no bass.
- High-pass: roughmix starts at 90 Hz (medium; one source cuts below 80 Hz).
- `rec-electric-guitar-check-compression-first` (medium): if the raw track
  already has a small dynamic spread, little or no compression; otherwise
  4:1 to 10:1, stopping short of flattening the performance. Clean, dynamic
  parts do not need those ratios.
- `double-tracks-for-width` (high): width from two different performances,
  panned one to each side and tight in time so chords do not bounce between
  speakers. A single guitar starts centred; two doubled tracks go to about 7
  and 5 o'clock, several are spread evenly between those positions, and every
  mic of one guitar stays on its guitar's side, which `session init` does by
  itself. With one guitar, a short mono delay panned opposite the source.
- `duck-midrange-under-vocal` (high): duck the rhythm guitars 1-3 dB while
  the vocal is present (fader automation in roughmix).
- `give-each-instrument-its-own-bands` (high): decide who owns each band.
  For wide-spectrum sources, shave off the unused extremes (the low woof and
  top fizz of a guitar mic) and add a narrow low-mid cut where needed.
- `delays-for-width-without-wash` (high): a tempo-based delay widens a
  single guitar without reverb wash.
- Lead guitar: near centre, just short of 12 o'clock; a tap delay set from
  the tempo (medium). Treat it like the rhythm guitars for EQ and
  compression. `session init` cannot tell lead from rhythm: if the name does
  not say, ask.
- Level: 8 LU under the vocal per track; a doubled pair sits lower still
  (roughmix's own number). Send: -20 dB (medium).

Band map (Hz, high): cut below 80; muddy 150-300; biting 800-3000; fizzy
5000-10000.

## Acoustic guitar

- `acoustic-guitar-low-end-in-dense-mix` (high): high-pass around 80-150 Hz
  and/or cut 150-300 Hz until it sits in the mix, even though it then sounds
  thin soloed. `rec-acoustic-guitar-hpf-140hz` (high) rolls off everything
  below 140 Hz; another source high-passed a DI and mic pair at 65 Hz. The
  disagreement is about density: roughmix starts at 80 Hz (medium), says so,
  and expects it raised in a dense mix or lowered for a solo instrument.
  The same rule adds 6-10 kHz for strumming motion, mild compression (no
  more than 4:1) and more reverb than the electric guitars.
- One source's EQ for a DI-and-mic pair (medium, an example of shape, not a
  recipe): a boost at 100 Hz on both channels, the mic cut above about 5 kHz
  for pick noise, the DI boosted at 300 Hz and 2 kHz.
- DI and mic: `multimic-align-or-pan-together` (high): either time-align and
  polarity-check them so they sum, or keep them panned together. A DI always
  leads the mic. roughmix only joins two mono files into one stereo track
  when their names end in L and R, so a DI and a mic stay two tracks:
  measure them with `roughmix phase song --pairs gtr-di:gtr-mic` and set
  `--delay-ms` and `--polarity` on the mic.
- `low-ratio-slow-release-as-avc` (medium): a low ratio (1.2:1, sub-millisecond
  attack, a release longer than a second) rides one loud section down
  without touching short-term dynamics. `parallel-compression-for-sustain`
  (medium): a heavily compressed copy (one source: 2:1, 10-12 dB on peaks,
  the copy shelved -6 dB from 2.7 kHz) lifts the sustain behind the vocal.
- `eq-in-context-not-solo` (high): shelving top end off a compressed acoustic
  so the vocal stays intelligible is the published example of a move that is
  right for the mix and wrong soloed.
- `rec-lr-balance-level-and-motion` (high): pan it opposite the piano's upper
  register or across from moving percussion, so each side has comparable
  level and activity. Send: -16 dB (medium). Level: 8 LU under the vocal.

Band map (Hz, high): boomy 80-150; boxy 150-300; hard 800-1500; presence
2500-4000; scratchy 4000-8000; airy above 8000.

## Timing

`align-bass-and-guitars-to-drums` (high): for a doubled pair, edit one guitar
to the drums first and the second to the first, so an offending part is
always identifiable; short crossfades at every cut, several bars of run-up
before each edit, and judgement in context.

## In roughmix

```bash
roughmix session set song --track gtr-1 --pan -0.6
roughmix session set song --track gtr-1 --send reverb=-20
roughmix session set song --track gtr-rhythm --insert '{"type": "bell", "freq_hz": 5200, "gain_db": -5, "q": 5, "reason": "harsh resonance, 4-6 kHz excess in render.json band_levels_db; overdriven-guitar-harshness"}'
```
