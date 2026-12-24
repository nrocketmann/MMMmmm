---
name: mix-stems
description: Turn a folder of raw stems or multitracks into a rough mix (mix.wav), a measured check of that mix, and DAW session files (AAF, DAWproject, REAPER) using the `roughmix` toolkit. Use whenever the user has stems, multitracks, a recording-session folder, individual instrument tracks, or asks for a rough mix, a quick mix, a demo mix, a mix to check a song, phase or polarity checks on drum mics, gating or cleanup of stems, or session files for an engineer - even when they only say "mix these", "can you mix my song" or "make these stems sound decent".
---

# Mix stems into a rough mix

A rough mix lets a musician hear the arrangement, the performance and the
recording problems, and try ideas alone, before paying an engineer. It does not
replace one; say so once, at the end.

You cannot listen. Measure, make one change, measure again, and let the user
judge by ear. The loop that matters is: **they hear a mix, they say what is
wrong, you fix that and hand back the next one.** Get a first mix to them
quickly.

`roughmix` means `uv run roughmix` from the repository folder. Every command
prints one JSON object; an error is `{"ok": false, "error": {...}}` with exit
code 1. The stems are never modified: every decision lives in `session.json`,
in a song folder **outside** the stems folder.

## 1. First mix

```bash
roughmix session init /path/to/stems --out song --tempo 120        # --tempo and --genre only if known
roughmix inspect /path/to/stems --session song --out song/inspect.json
roughmix phase song --apply-polarity                               # only if an instrument has several mics
roughmix check song                                                # renders mix.wav and mix.mp3, then measures them
```

If something is missing on the machine, `roughmix doctor` says what.

**`session init`** names each track from its file name or its sound, and sets
a starting fader, high-pass, pan and reverb send per instrument. The mics of
one instrument share its loudness; doubled parts are spread across the field.
Read `tracks[]` (`instrument`, `confidence`, `evidence`), `warnings` and
`questions`, and fix a wrong name before anything else, because the starting
point depends on it:

```bash
roughmix session set song --track mystery-thing --instrument tom --starting-point --reason "the user says it is a floor tom"
```

**`inspect`** lists recording faults in `summary.problems`
(`inspect-and-label-tracks-first`). Clipping, noise and broken files go in the
report, not in a repair. Hum gets a `notch` insert. Count-ins, talk and rumble
between takes are cut with `slice` (`references/editing.md`).

**`phase`** comes before EQ: a flipped mic sounds like a missing low end. It
flips only confident cases and re-measures. Read `applied.polarity_conflicts`
and `pairs[].actions`, and `references/phase.md` before aligning anything with
`--align-to` or `--advance-ms`.

**`check`** gives `flags[]`. Fix an `error` first (`silent_return`: an effect
return gets a send but plays nothing). The others are things to listen for,
not verdicts. Give the user the mix now, with the two or three things worth
listening for.

## 2. Change one thing

```bash
roughmix session set song --track snare-top --gain-db -2 --relative --reason "too loud, says the user"
roughmix check song --previous song/mix.wav
```

`check` reads the previous mix before it renders over it, and compares the two
at equal loudness (`comparison.previous`). Do not run `render` in between. Keep
the change if the number moved the way you meant; otherwise put it back and
say so. Copy `mix.wav` first when the user wants both versions to choose from.

| The user says | Do |
|---|---|
| "snare too loud" | `--track snare-top --gain-db -2 --relative` (and `snare-bottom`) |
| "vocals buried in the chorus" | `--track lead-vox --gain-db 2 --relative`, or gain automation in `session.json` for that section |
| "guitars too wide" | `--pan` closer to centre on each of the pair |
| "too much reverb" | `session set song --bus-gain reverb=-10`, or one track's `--send reverb=-24` |
| "kick and bass clash" | `rules kick bass`, then EQ the one that does not own the band |
| "make it louder" | `render.target_lufs` is a level for comparing versions; loudness is added at mastering |

More of these are in `references/follow-ups.md`. Effects go in as JSON, each
with a `reason` that names the measurement or the user's words:

```bash
roughmix session set song --track lead-vox \
    --insert '{"type": "compressor", "threshold_db": -22, "ratio": 3, "attack_ms": 8, "release_ms": 80, "makeup_db": 4, "reason": "vocal swings 9 dB between phrases (inspect loudness_range_lu)"}'
```

What a session cannot express with a flag (automation, clips, new buses) is
edited in `session.json` by hand: `references/session-schema.md`.

When you do not know what to do, look it up instead of guessing:

```bash
roughmix rules snare bleed gate                                    # words, any order
roughmix rules --applies-to vocals --confidence high
roughmix rules --starting-points kick,snare_top,lead_vocals --limit 0
```

A rule gives `measure`, `action` and `avoid_when`. If you cannot take its
measurement, treat it as background.

## 3. Hand over

```bash
roughmix report song           # report.md: what was done and why, what is uncertain, what needs ears
roughmix export song           # daw/: AAF, DAWproject, REAPER and aligned WAVs, when an engineer needs a session
```

Read `report.md` before you pass it on. Read `references/export.md` before you
promise that a DAW opens anything: no export has been opened in one yet, and
only the WAVs are certain.

## Keep in mind

- **One change, one measurement.**
- **A compressor changes the level.** Read `inserts[].level_change_db` in
  `render.json` and add `makeup_db`, or you are judging loudness.
- **Cut before you boost, high-pass what does not need bass, keep the low end
  centred.**
- **Do not fix the performance.** Slicing cleans up; it does not move hits.
  Quantising happens only when asked, and you say so. Drum mics are cut
  together.
- **Report numbers and what to listen for.** Never write that a mix "sounds
  great".

## Where the numbers are

| Where | What to look at |
|---|---|
| `session init` | `tracks[]`, `warnings`, `questions`, `stereo_pairs`; the balance is in `session.json` (`gain_reason`, `pan_reason`) |
| `inspect` | `summary.problems[]`, `summary.tempo_estimate_bpm`, `files[].level`, `.clipping.runs_s`, `.noise` |
| `phase` | `pairs[]` (`verdict`, `delay_ms`, `confidence`, `polarity_ambiguous`, `actions`), `overhead_positions[]`, `applied` |
| `slice` | `hits.count`, `hits.times_s`, `region_count`, `notes` |
| `render.json` | `master`, `buses[]`, `tracks[]` (`lufs_post_fader`, `lufs_in_mix`, `band_levels_db`, `inserts[].gain_reduction_max_db`) |
| `check` | `flags[]`, `balance.tracks[]` (`lufs_in_mix`, `delta_from_starting_point_db`), `spectrum.energy_shares`, `spectrum.band_owners`, `stereo`, `comparison` (`band_group_delta_db`, `largest_differences`) |
| `export` | `versions.processed.notes[]` (what the session does not carry), `versions.*.tracks[]` |

`lufs_in_mix` is measured after pan, so a centred mono track reads about 3 dB
above its `lufs_post_fader`. Compare `lufs_in_mix` only with `lufs_in_mix`.

## When to ask the user

- A track you cannot identify.
- Anything that needs ears, or where the sources disagree and the choice
  changes the character of the song (`disagreements` in `rules.yaml`).
- Before publishing or sending their material anywhere.
- A "finished" or "release-ready" mix: explain what a rough mix is, and offer
  the `edited` export for their engineer.

## References

Read the one you need, when you need it:

| File | Read it when |
|---|---|
| `references/phase.md` | Any multi-miked instrument: polarity, alignment, overheads, mic and DI |
| `references/editing.md` | Slicing, gating, silence removal, timing edits, quantising |
| `references/balance.md` | Building order, equal-loudness start, vocal on top, sections, comparing versions |
| `references/eq.md` | Band maps per instrument, high-pass points, cut-before-boost, notches, mono |
| `references/dynamics.md` | Compressors, gates, parallel paths, transient shaping, makeup gain |
| `references/space.md` | Reverbs and delays, sends, returns, width, panning |
| `references/drums.md` | The kit: overheads, kick, snare, toms, hats, drum bus |
| `references/bass.md` | Bass with the kick, low mid, dynamics by evenness |
| `references/guitars.md` | Electric and acoustic guitars, doubles, width, harshness |
| `references/vocals.md` | Lead and backing vocals, compression, riding, de-essing, space |
| `references/keys.md` | Piano, organ, synths, pads under a vocal |
| `references/genres.md` | What changes between pop, rock, singer-songwriter, hip-hop, electronic, jazz |
| `references/evaluation.md` | The fifteen ways to judge a rough mix without ears, and their limits |
| `references/export.md` | What each DAW file carries and does not, verified versus unverified |
| `references/session-schema.md` | Every field of `session.json` and of each insert type |
| `references/follow-ups.md` | Turning what the user says into one edit |
| `knowledge/rules.yaml` | The full knowledge base: 111 rules, starting points, disagreements, sources |

Look things up with `roughmix rules` rather than reading `rules.yaml` whole.
