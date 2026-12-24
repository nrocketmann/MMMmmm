# Follow-ups: turning what the user says into one edit

The user listens to `mix.wav` and says what is wrong in plain words. Each
complaint is one or two commands; never start over, and always measure before
and after (`check --previous`). Say what you changed and what moved. Pass
`--reason "..."` with the user's words on every `session set`: the report
quotes it next to the fader or pan it explains.

## Level

| The user says | Do |
|---|---|
| "snare too loud" | `session set song --track snare-top --gain-db -2 --relative` (and `snare-bottom` if it carries the body) |
| "vocals too quiet" / "buried in the chorus" | `session set song --track lead-vox --gain-db +2 --relative`; for one section only, gain automation on the track (`session-schema.md`) |
| "kick too big" | `--track kick-in --gain-db -2 --relative` (and `kick-out`); if it is tone rather than level, `rules kick-tone-eq` |
| "bass too loud" | `--track bass-di --gain-db -2 --relative`; check `spectrum.energy_shares` first: more than about 12 percent under 60 Hz is often something else unfiltered |
| "guitars too loud" | `--track gtr-1 --gain-db -2 --relative` on each of the pair |
| "everything else is too loud / the vocal fights the band" | `duck-midrange-under-vocal`: 1-3 dB of gain automation on guitars and pads while the vocal is present |
| "too quiet" / "too loud" as a file | that is `render.target_lufs`, a comparison level; explain that loudness is added at mastering, and raise it only if they want a louder file |
| "that's not a snare, it's a tom" (a wrong identification) | `session set song --track X --instrument tom --starting-point --reason "the user says so"`: the label, the fader, the high-pass, the pan and the send in one go |
| "one mic of the guitar is way louder than the other" | that is the two captures sharing one guitar's loudness; `--gain-db` on that mic with `--relative`, and say what the pair now sums to |

## Tone

| The user says | Do |
|---|---|
| "muddy" / "boomy" | `check` `spectrum.energy_shares` and `band_owners`; high-pass what does not need bass (`session set --track X --highpass 100`), then `eq.md` |
| "harsh" | find the band (usually 2-6 kHz) and its owner in `band_owners`; a narrow bell cut on that track with a `reason` |
| "dull" | the `clarity-lowmid-cut-plus-wide-air-boost` recipe before any broad boost: a small cut at 150-300 Hz on the biggest low-mid contributor |
| "thin" | often a polarity or timing problem on a multi-miked instrument: `phase.md` before EQ |
| "snare rings" | `rules snare-resonance-notches`; measure the ring, then a `notch` at that frequency |
| "cymbals harsh" | `cut-where-the-offender-lives`: the narrow cut on the track that holds the frequency |
| "vocal sounds small / boxy" | `rec-vocal-low-mid-by-register`: cut or boost 120-300 Hz by the voice's register |

## Space and image

| The user says | Do |
|---|---|
| "too much reverb" | `session set song --bus-gain reverb=-10` (the return, once; the fader is an absolute value, the default is -6), or a single track's `--send reverb=-24` |
| "too dry" | raise the return a little (`--bus-gain reverb=-3` from the default -6), then stop: `reverb-less-than-you-think` |
| "vocal reverb is swamping the words" | `predelay_ms` on the return's reverb insert, or a shorter `size` |
| "guitars too wide" | set `pan` on every part closer to centre (`--pan -0.4` / `--pan 0.4`); keep each guitar's mics on the same side |
| "drums sound further away / thinner than the raw stems" | suspect the alignment: `session set song --track snare-top --delay-ms 0` (per aligned track) and `check --previous` |
| "snare lost its body" | `phase` again: read `pairs[]` for `snare-bottom` against `snare-top`; if the bottom was flipped, `--polarity off` on it and compare |
| "mix leans to one side" | `check` `stereo.channel_balance_db`; re-pan the part that moved a side (`rec-lr-balance-level-and-motion`) |
| "disappears on my phone" | `check` `stereo.mono_loss_db_by_band`; narrow the track or return named there |

## Timing and cleanup

| The user says | Do |
|---|---|
| "there's a count-in / talking at the start" | `slice song --tracks lead-vox --mode silence --threshold-db -60 --no-group-cut`; repeat per track |
| "kick is ringing / lots of bleed" | `slice song --tracks kick-in kick-out --instrument kick --hold-ms 350` (dry run first) |
| "drums sound sloppy" | only now, and only if they confirm: `slice ... --quantize-grid 1/16 --quantize-tempo <bpm>`; say what you did (`editing.md`) |
| "bass and drums don't lock" | measure the onset offset (`align-bass-and-guitars-to-drums`); move clips only when asked |
| "there's a buzz / hum" | `inspect` reports `hum_hz` and clipping; a `notch` at the hum frequency and its harmonics; clipped parts go in the report, not in a repair |

## Performance and arrangement

These are the owner's decisions. Note them in the report, do not act:
a part that is out of time or tune (`timing-fix-before-balance`,
`vocal-pitch-and-timing-with-restraint`: off by default), a section that is
thin or crowded (`fix-arrangement-density`, `drop-or-mute-part-that-wont-sit`),
a loop that repeats in every section (`programmed-drums-need-performance`).

## After every edit

```bash
roughmix check song --previous song/mix.wav     # reads the old mix, then renders over it
roughmix report song                            # and export again once they are happy
```

Keep the change only if the number moved the way the rule said it would;
otherwise revert it and say so. If the user's complaint is a matter of taste
that no measurement settles (how loud the vocal should be, how big the kick),
give them two versions to choose from and say which number differs.
