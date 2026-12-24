# Bass

Bass is mixed against the kick, not on its own (`bass-and-kick-as-pair`,
medium). `rec-order-bass-kick-first` (medium): set bass (level, EQ, centre)
and then kick before raising any other fader; the same article notes that
vocal-led songs are sometimes built from the voice instead (see
`balance.md`). `keep-rhythm-section-faders-steady` (high): once they sit,
fix later clashes at the instrument that caused them, not here.

## Kick and bass share a band

`rec-kick-bass-shared-band-carve` (high): both carry much of their energy in
80-120 Hz. Decide which one should be prominent: to make the kick stand out,
cut that band on the bass; to make the bass stand out, cut some thump from
the kick. The kick's own EQ moves are at 80 Hz and 120 Hz, with a boost from
1 kHz up if more beater click is wanted. Not needed when the two rarely
overlap in time.

`kick-bass-ducking` (medium): 2-3 dB of kick-triggered gain reduction on the
bass clears room for the kick. roughmix has no side-chain compressor. The
fader-automation equivalent is a short dip on the bass at each kick hit;
where the sources allow it, band separation (above) is the simpler route.
Whichever you do, say so in the report.

## Low mid and harmonics

`bass-needs-lowmid-and-harmonics` (high): a bass that sounds great alone can
vanish with the band. A little boost around 150-500 Hz (character mostly
200-400 Hz) and/or dirt from an amp or saturation so harmonics carry the
pitch; then the bass can sit lower and still read. If the low-mid congestion
of the mix grows, cut elsewhere.

Band map (Hz, high): deep bass 50-100; character 200-400; hard 1000-2000;
fret noise 2000-7000. One source's bass EQ: +3 dB at 80 Hz, +3 to +6 dB at
220 Hz (or 1-2 kHz for a punchier bass), high-shelf cut above 3 kHz.

## High-pass

`rec-bass-hpf-50hz` (high): high-pass at 50 Hz; not for sub-bass or 808-style
parts whose fundamental sits below it. roughmix's starting point is 35 Hz at
12 dB/oct so the low E (41 Hz) survives; the difference is a roughmix
adaptation, recorded in `rules.yaml`. `eq-highpass-everything-that-does-not-need-bass`
exempts the bass: it is the instrument that needs it.

## Dynamics

`rec-bass-dynamics-by-evenness` (high): judge by how even the notes are. If
they are even, a limiter alone catching peaks such as fret noise; if uneven,
compress from 3:1 (threshold 3-6 dB below peak, attack and release set to the
tempo), optionally followed by a limiter. Well-played dynamic parts need
neither. Add makeup so the level stays put (`dynamics.md`).

## Level, pan, space

- Starting point: 3 LU under the vocal (roughmix's own number, low
  confidence).
- Pan centre (`pan-low-end-centre-modest-width`, high;
  `balance-centred-low-end`, what `check` enforces).
- No reverb on bass (`reverb-low-cut-no-bass`, high; the starting send is
  none). Very short ambience is the only exception.
- `check.json` `spectrum.energy_shares.sub_20_60`: more than about a quarter
  of the energy under 60 Hz usually means something is unfiltered.

## Timing

`align-bass-and-guitars-to-drums` (high): bass notes that land early or late
against the kick make the groove stumble. Report the signed offset and its
median and 90th percentile; nudge only when the user wants it; line up
waveform phase across every cut so the crossfade does not dip, and judge the
edit in context, not on the look of the waveform.

## One masking case from the catalog

A low-mid-heavy bass synth against a baritone voice piled up in 100-500 Hz in
one mix (`roughmix rules --catalog`, the research catalog of starting
points). The fix was on the synth,
which is the general rule `give-each-instrument-its-own-bands` (high): decide
who owns each band.

## In roughmix

```bash
roughmix rules --starting-points bass --limit 0
roughmix session set song --track bass-di --gain-db -1 --relative
roughmix session set song --track bass-di --insert '{"type": "bell", "freq_hz": 250, "gain_db": 2, "q": 1.0, "reason": "bass character band 200-400 Hz; band_levels_db shows the bass 4 dB under the kick there"}'
```
