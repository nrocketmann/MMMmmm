# Evaluation: judging a rough mix without ears

You cannot listen, so every judgement is a measurement plus a rule about
where the number should sit. Two cautions from the research shape how the
numbers are used:

- Features are **indicators only**. They move with arrangement and timbre as
  much as with mixing, and in the Diff-MST study the human mixes scored worse
  than the model on several features without being worse mixes.
- Closeness to a reference is not the goal: engineers depart from a target on
  purpose (`rules.yaml` `disagreements`). For a rough mix the question is
  "what stands out, and does it need fixing or ears", not "how close".

The method is `res-diagnose-then-iterate-until-in-range` (medium): give each
attribute an allowed range, change one parameter at a time, and stop when it
is back inside it. The sources give no thresholds; every number below that
says "about" is roughmix's and needs calibrating on real multitracks.

## The fifteen recipes

"Roughmix" says where the number comes from, if it does.

| # | Recipe | What it tells you | In roughmix |
|---|---|---|---|
| 1 | Loudness and dynamics profile | Level, dynamic scale, peak headroom; version against version, and against a reference for scale only | `check.json` `mix` (`integrated_lufs`, `loudness_range_lu`, `short_term_min/max_lufs`, `true_peak_dbtp`); `comparison.previous` / `comparison.reference` |
| 2 | Spectral band energy difference | Tilt, low-end weight, presence, air against another mix | `spectrum.energy_shares` (six groups), `spectrum.third_octave_db`; `comparison.*.band_delta_db_a_minus_b` and `band_group_delta_db` |
| 3 | Spectral descriptor set | Centroid, bandwidth, contrast, flatness, roll-off | Not for the mix; `session init` reports a stem's `centroid_hz` for identification only |
| 4 | Dynamics features | RMS, crest factor, spread of short-term level | `mix.crest_factor_db`, `mix.loudness_range_lu`; `comparison.*.crest_factor_db` |
| 5 | Stereo width and imbalance | Width (side against mid) and left/right balance | `stereo.channel_balance_db`, `stereo.correlation_overall`; `comparison.*.stereo_width_db`, `width_delta_db_by_band` |
| 6 | Mono fold-down loss | How much vanishes when left and right are summed | `stereo.mono_loss_db_by_band`, `mono_loss_db_worst`, flag `mono_loss` |
| 7 | Multi-resolution STFT distance | Distance between two renders of the same performance | Not computed; it is a full-reference measure for the same content only |
| 8 | Fréchet Audio Distance | Distributional similarity between sets of clips | Not computed |
| 9 | Equal-loudness baseline anchor | Is the mix closer to the reference than the trivial equal-loudness sum of the stems? | Not built in; see below |
| 10 | Per-track masking margin | How far each track sits above the rest in its strongest band | Partly: `spectrum.band_owners` (the loudest three tracks per octave band) and `balance.tracks[].lufs_in_mix` |
| 11 | Per-section feature consistency | Whether the character drifts across sections | Partly: the short-term loudness plot (`plots/check/loudness.png`) and `render.json` `short_term_lufs` over `short_term_times_s` |
| 12 | Lead-to-backing ratio per section | Where the lead sits against everything else | By hand from `balance.tracks[].lufs_in_mix` (lead minus the loudness sum of the rest); no published target |
| 13 | Feature curve error | Whether level and brightness move the same way over time | Not computed |
| 14 | Transient integrity after gating and compression | Did the gate eat hits or shorten decays? | Partly: `slice --dry-run` `hits.count` before and after, `render.json` per track `lufs_raw` vs `lufs_processed` and the insert statistics |
| 15 | Human listening protocol | What a listener prefers | The user: `check` flags name what to listen for |

## What each reading is worth

- **Version against version** is the strongest comparison roughmix makes:
  `check --previous` loudness-matches the two renders, so a change shows only
  if it changed something other than level. `comparison.previous.time_aligned.difference_to_sum_db`
  says how much of the two mixes cancels: below about -20 dB they are nearly
  the same mix.
- **Against a commercial reference** is weak and broad: it is mastered, so
  expect a few LU of loudness-range difference; it has other instruments, so
  read the six band groups, never single bands; compare a chorus with a
  chorus.
- **Mono loss**: 0 dB is fully correlated, about -3 dB is uncorrelated
  (normal for a wide reverb or overheads), clearly below -3 dB is partial
  cancellation. The thresholds are ours; read the per-band list to find the
  culprit, then fix that return or track, not the mix.
- **Crest factor**: one click dominates it. Trust `loudness_range_lu` and the
  short-term percentiles for dynamics.
- **Against a finished mix, expect three gaps that are not balance errors.**
  Measured on two practice songs at equal loudness, one against a mastered
  preview and one against the engineer's unmastered mix: 2.5 to 4 dB less
  energy at 2 to 4 kHz (the snare top and the overheads carried almost none
  of it raw; the engineers' presence and attack EQ and their compression
  put it there), a crest factor about 2 dB higher (no track or bus
  compression), and in the low bands a narrower image (mono stems, bass and
  kick centred as the rules say). Closing them is mixing, not rough mixing:
  name them in the report, and apply presence EQ or compression only when a
  measurement or the user asks for it.

## The equal-loudness baseline

The anchor is worth building once per song when a reference exists: copy the
session, remove every insert and pan, set each fader so every stem sits at
the same loudness (`inspect.json` `level.integrated_lufs` per stem), render,
and run the same `check --reference`. The rough mix should not be worse than
that baseline on any feature, and clearly better where its changes aimed.
Store the numbers next to the session.

## The loop in practice

1. `check`; read `flags[]` (level, code, message, the rule where one applies).
2. For each flag decide: a measurement you can act on (then one change, see
   `balance.md`, `eq.md`, `dynamics.md`, `space.md`), a matter of taste (then
   say so), or something the owner must hear (then it goes in the report).
3. `check --previous song/mix.wav` (it renders). Keep the change only if the number
   moved the way the rule said it would; otherwise revert it
   (`rec-decide-in-context`, medium).
4. Stop when `check` is quiet or the remaining flags are taste, and say
   which.

`report.md` lists what is uncertain and what needs a human. Never write that
a mix "sounds great": write what it measures and what to listen for.
