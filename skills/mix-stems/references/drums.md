# Drums

The kit has an order, and every source follows it: polarity, then time, then
bleed, then build from the overheads, then close mics, then tone, then
dynamics, then room. Doing tone before polarity is the most common way to
end up with a thin, expensive-sounding kit (`phase-before-processing`, high).

## 1. Polarity and time

Read `phase.md` first. In one screen:

```bash
roughmix phase song --apply-polarity
roughmix phase song --align-to oh
```

- `overhead-polarity-match` (high): if the two overhead channels are in
  opposite polarity, invert one before anything else. Skip it when the
  correlation is only slightly negative and varies from hit to hit (normal
  stereo spacing).
- `bottom-snare-flip-and-align` (high): the bottom mic normally arrives in
  opposite polarity to the top; invert it and line up the transients.
- A well-recorded kit can need neither; a low-confidence verdict is not a
  verdict (`--force` is a decision, not a default).

## 2. Bleed

`gate-kick` (high), `gate-toms` (high), `gate-drum-spill` (high),
`rec-gate-kick-snare-bleed` (high): gate only as tightly as needed, a gate
must not open on a neighbour or eat hits, and all hat bleed on the snare is
not worth removing. In roughmix the cleanest gate is a slice, and kit mics
are cut together:

```bash
roughmix slice song --tracks kick-in kick-out --instrument kick --hold-ms 350 --dry-run
roughmix slice song --tracks tom-1 tom-2 --instrument tom --hold-ms 400 --dry-run
```

`gating-dries-kit-add-room` (medium): a gated kit loses the room the decay
carried; add a short room or plate and judge with the overheads up. Leave
few-mic and live-in-the-room recordings alone, and the hi-hat too
(`hat-mic-hpf-and-air`, medium: skip the gate unless separation is very poor).

## 3. Build from the overheads

`build-from-overheads` (high): the overheads are the kit. Fix their polarity
and timing, balance the pair until every drum is present at a usable level,
then bring close mics in one at a time to reinforce, not replace.
`judge-close-mics-in-kit` (high): never judge a close mic soloed; measure the
kit sum. The sources disagree on the order (`rules.yaml` `disagreements`):
one tutorial balances the close mics first for rock and adds only enough
overhead to make the cymbals right; jazz or indie use more overhead. `pan-close-mics-to-overhead-image` (high): pan each close mic where
its drum sits in the overheads (`phase.json` `overhead_positions`); heavy
spill makes that approximate, which is fine.

Starting points, all roughmix's own and low confidence
(`roughmix rules --starting-points overheads,kick,snare_top,snare_bottom,hats,tom --limit 0`):

| Track | LU under the vocal | High-pass |
|---|---|---|
| kick | 2 | 30 Hz (medium: rumble only) |
| snare top | 2 | 120 Hz |
| snare bottom | 5 | 60 Hz |
| overheads | 7 | 90 Hz (high) |
| toms | 7 | 40 Hz |
| hats | 9 | 300 Hz |

## 4. Tone

Band map (Hz, high): kick weight 70-100; kick click 3000-5000; boomy below
120; boxy 150-300; snare definition 1000-3000; stick impact 2000-4500;
cymbal sizzle 5000-12000.

- `rec-overheads-hpf-90hz-and-1k-cut` (high): high-pass at 90 Hz and a small
  cut around 1 kHz; above 5 kHz for cymbal brightness, 150-880 Hz for tom
  presence. Not for few-mic setups with no kick mic.
  `overheads-hpf-after-polarity` (high): if the kick loses focus once the
  overheads are up, first invert both overheads; only then high-pass (120 Hz
  at 24 dB/oct in one source).
- `kick-tone-eq` (medium): high-pass 30-33 Hz, boost the measured fundamental
  (one example: +9 dB at 80 Hz), trim a build-up near 200 Hz on a summed pair
  (-4 dB), a little 5-8 kHz for edge. Another source works at 80 Hz and
  120 Hz and boosts from 1 kHz up for beater click.
- `kick-gate-compress-eq-chain` (medium): gate, then compressor (4:1, 5-10 ms
  attack, about 10 dB on the loudest beats, recovered before the next beat),
  then EQ. Leave an already-even kick uncompressed.
- `snare-eq-crispness-body` (medium): a little 4-8 kHz, cautious 100-150 Hz,
  with the snare's balance in the overheads as the tonal reference. A second
  source places body at 240 Hz, snap at 3 kHz, attack near 1 kHz.
- `snare-resonance-notches` (medium): narrow, deep cuts at the measured ring
  (12 dB to start, eased in the mix). `cut-where-the-offender-lives` (medium):
  the narrow cut goes on the track that holds the frequency, only.
- `tom-weight-eq` (medium): as little as gets the job done at each tom's own
  resonance (80-250 Hz), a little 4-8 kHz for attack.
- `hat-mic-hpf-and-air` (medium): the high-pass as high as it goes without
  dulling the hat; air at 15-16 kHz if it lacks brightness.
- `drums-fit-low-mids` (medium): when the kit clouds the mix, make modest
  medium-narrow cuts on the drum tracks where they crowd it (one article:
  150 Hz on the kick, 280 Hz on the snare, 380 Hz on the overheads, 4-5 dB)
  rather than lowering the whole drum bus.
- `notch-drums-minimum-phase` (medium): drum notches with normal EQ;
  linear-phase filters pre-ring on transients.

## 5. Dynamics and punch

- `attack-boost-then-lower-fader` (high) and `transient-shaping` (high): a few
  dB of attack enhancement (one source: +5 dB attack and -6 dB sustain on the
  kick, +3 dB attack on the snare), then bring the fader down; the punch
  stays, the level does not.
- `snare-sustain-in-dense-rock` (medium): under loud guitars the snare shrinks
  to a click. Heavy compression brings its decay back (one source: 8:1, about
  12 dB off each attack, very fast attack and release), with soft clipping,
  the under-snare mic and short reverbs. It raises hat spill: use an
  automated release. A simple part can take a sample instead.
- `under-snare-as-glue` (high): the bottom mic hears the whole kit; compress
  it firmly and its spill glues the kit together without adding room.
- `parallel-compression-for-weight` (medium): a send of the uncompressed
  channels into a compressor (threshold about 40 dB below peak, 2:1), blended
  for weight. `parallel-path-alignment` (high): the return must be
  sample-aligned with the dry path or the sum combs.
- `overhead-compression-vintage` (medium): compress until the crashes just
  pump, only when a vintage character is wanted.
- `kick-snare-impact-parity` (low, ours): after any move, the kick's attack
  and the snare's impact should still be of the same order in the kit sum.

## 6. Room

`rec-drum-room-send-ordering` (medium): the snare gets the main drum reverb
(dedicated gated, plate, large-hall or small-room, or a blend of room and
plate returns); a little room to the kick; a touch to the overheads depending
on the recorded room. Not for programmed drums or recordings whose room mics
already carry it. See `space.md`.

## 7. Timing

`timing-fix-before-balance` (medium): fix timing before the balance, all mics
together, selectively, and only when asked. `layered-hits-align-or-separate`
(medium): samples layered on recorded hits are sliced and lined up, or kept
on their own aligned channel. `composite-hit-onset-policy` (low, ours): where
two instruments hit together, line up the kick. `programmed-drums-need-performance`
(medium): a loop that repeats in every section is an arrangement problem,
not a mixing one; note it in the report for the owner.

## Measuring the kit

`check.json`: `spectrum.energy_shares` (how much of the mix sits under 60
Hz), `spectrum.band_owners` (who leads each band), `balance.tracks[]` for
close mics against the overheads, `stereo.correlation_overall` (the overhead
pair's polarity shows up here). `render.json` `tracks[].band_levels_db` and
`inserts[].gain_reduction_max_db`. And the test every drum decision ends
with: the kit sum's low end should get louder when a close mic comes in; if
it gets thinner, go back to step 1.
