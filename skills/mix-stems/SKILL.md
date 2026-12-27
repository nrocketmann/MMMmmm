---
name: mix-stems
description: Use roughmix to make or revise a rough mix from stems or multitracks, check placement and microphone phase, clean up recordings, or prepare a DAW session.
---

# Mix stems with roughmix

Run commands from the repository. `roughmix` below means `uv run roughmix`.
Run `uv sync` for setup and check that `roughmix doctor` returns `"ok": true`.
Commands print JSON. Check `ok` and read `error` on failure.

Keep the stems read-only. Use a separate song folder outside the stems
folder. For revisions, open the existing `session.json`. Initializing again
with `--force` overwrites the mix decisions. Get permission before sending
any audio elsewhere.

## Identify the material

```bash
roughmix session init /path/to/stems --out song
```

Supply `--tempo`, `--genre` and `--reference` only when known. Review
`tracks[]` (instrument, confidence, evidence), `stereo_pairs`, `placed`,
`warnings` and `questions` against the musician's notes.

**Listen when audio input is available.** Audition active passages of
representative stems, especially ambiguous tracks, and listen to the
rendered mix. Verify observations with measurements. If you cannot hear
the files, disclose that limitation and base your assessment on the
measurements. Respect any requirement to stop if listening is unavailable.

Correct labels before balancing. Substitute the actual track ID in this
example and skip the relabeling step if the label is already correct.

```bash
roughmix session set song --track lead-vox --instrument lead_vocals --starting-point --reason "The musician identified the lead vocal"
roughmix inspect /path/to/stems --session song --out song/inspect.json
```

`--starting-point` recalculates the fader, replaces the high-pass filter
and sends, and sets pan when the instrument has a pan default. Omit it
to preserve those settings. Check that the defaults fit the recording,
especially for a stem that contains multiple instruments.

Read `summary.problems` in `inspect.json`. Report clipping, noise and broken
files. Ask about unresolved starts or identities when they materially
affect the mix. If asked to proceed, state your assumptions.

- **Placement.** Different lengths can reflect trimmed tails. Respect
  known project starts and verify any automatic moves. Read
  [placement](references/placement.md) before changing offsets or
  resolving uncertain starts.
- **Multiple captures of one performance.** Before processing, read
  [phase](references/phase.md) and run `roughmix phase song`. Review
  `pairs[].actions` before applying polarity or alignment. Independent
  performances need no mic alignment.
- **Cleanup.** Read [editing](references/editing.md) before slicing.
  Preview cuts with `--dry-run`. Keep related mics together. Preserve
  performance timing unless the musician requests timing edits.

## Balance and check

**Evaluate the arrangement section by section.** A track can carry the
melody in one passage and accompany another part in the next. Check those
transitions in context. Use automation where a static balance fails and
preserve intentional changes in dynamics. Whole-song loudness can hide
a local imbalance. Compare the parts during the passage in question.

Group related decisions in a first pass. Record reasons with `--reason`
and on inserts. For automation, clips, routing or inserts, consult the
[session schema](references/session-schema.md). Gain automation adds dB
to the fader. Pan automation replaces the static pan.

```bash
roughmix session validate song
roughmix check song
```

`check` renders `mix.wav` and `mix.mp3`. Review `check.json` for errors,
loudness, true peak, stereo balance and mono loss. Fix errors first.
Other flags guide investigation. A deviation from a starting level can
be intentional.

In `render.json`, compare tracks using `lufs_in_mix` after pan.
`lufs_post_fader` is before pan. Check insert `level_change_db` so a
volume change doesn't mask the effect of processing.

For optional guidance, query the relevant rules and read their
`measure`, `action` and `avoid_when` fields. Avoid loading the full YAML.

```bash
roughmix rules kick bass --limit 3
roughmix rules --id section-based-settings
roughmix rules --starting-points kick,bass --limit 0
```

## Revise and hand over

Isolate a change when diagnosing a problem or testing a specific revision.

```bash
roughmix session set song --track snare-top --gain-db -2 --relative --reason "The musician wants less snare"
roughmix check song --previous song/mix.wav
```

`check --previous` reads the old mix before overwriting it and compares
at equal loudness in `comparison.previous`. Don't run `render` in between.
Copy the previous mix and session first if both versions are needed.
Recheck the affected sections and listen again when possible.

For a DAW handoff, read [export](references/export.md), run
`roughmix export song` and review the export notes. State what the
session omits and which formats have been verified.

Run `roughmix report song` and read `report.md`. Give the musician the
mix paths, main decisions, uncertainties and a few timestamped listening
cues. Include measured loudness and peaks. Explain that this rough mix
is a preview for revision before a final engineering pass.
