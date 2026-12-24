# Editing: slicing, gating, silence removal, timing

Cutting a track into clips is how roughmix cleans stems without touching the
files: everything between clips is simply not played. The edits live in
`session.json`, the stems stay as they were.

The first published rule of mixing is `edit-and-arrange-before-mixing` (high):
fix the arrangement and the obvious faults before any processor. The second is
that timing correction is a production decision, not a cleanup step, so it is
**off by default**.

## The two modes

**Onsets mode** keeps a region around every detected hit. With `--hold-ms` it
is a gate: each hit is kept for that long and everything after it goes.

```bash
roughmix slice song --tracks kick-in kick-out --instrument kick --dry-run
roughmix slice song --tracks kick-in kick-out --instrument kick --hold-ms 350 --fade-out-ms 20
roughmix slice song --tracks tom-1 tom-2 --instrument tom --hold-ms 400
```

**Silence mode** keeps everything above a threshold and drops what is below:
count-ins, chair squeaks, pre-song rumble, talk between takes.

```bash
roughmix slice song --tracks lead-vox --mode silence --threshold-db -60 --no-group-cut
roughmix slice song --tracks ac-gtr --mode silence --threshold-db -70
```

Always `--dry-run` first. Read `hits.count`, `hits.times_s` and `notes`: if the
detector finds the wrong number of hits, fix `--sensitivity` (above 1 finds
more, below 1 fewer), `--min-gap-ms`, or name the instrument, before keeping
anything.

## Kit mics are cut together

A kick recorded by two mics is one instrument. `group_cut` (the default) takes
the hit times from all the selected tracks together and gives every one of
them the same cut points, so the same hit survives on every mic and the phase
relationship you fixed earlier is preserved (`kit-mics-edit-together`, low
confidence, inferred by roughmix). Use `--no-group-cut` only for tracks that
are not the same instrument.

`--trigger other-track` takes the hit times from one track and applies them to
all selected tracks: useful when one mic sees the hits clearly and another is
mostly bleed.

## What the cut does to the sound

- Clips get a short fade in (2 ms) and out (15 ms) by default. A fade-out that
  is too short chops the tail of a cymbal or a snare; lengthen it
  (`--fade-out-ms 80`) rather than raising the hold time.
- Gating every close mic dries the kit out: there is no bleed left to glue it
  (`gating-dries-kit-add-room`, medium). Give a gated kit a room send, or gate
  only the mics that carry audible bleed.
- A gate that closes too early eats hits; one set too high opens on the
  neighbour instead (`rec-gate-kick-snare-bleed`, high, names both failures).
  After gating, compare the hit count and each hit's decay against the raw
  track (see `evaluation.md`, transient integrity).
- Slicing changes nothing outside the fades: the tests assert the render is
  identical outside them. If it is not, that is a bug, not a setting.

## Timing edits, only when asked

`--quantize-grid 1/8 --quantize-tempo 120` moves each hit onto the grid by up
to `--quantize-max-shift-ms` (40 ms by default), times `--quantize-strength`.
Hits already on the grid do not move. Say plainly when you have done this:
the user may not want their performance corrected. The published rule
(`timing-fix-before-balance`, medium) is selective: all mics together, before
balancing, and not for expressive playing with real tempo movement, where
heavy quantising sounds mechanical.

Where two instruments land together (snare with hi-hat, kick with hi-hat) the
article found that lining up the kick read most solid
(`composite-hit-onset-policy`, low, ours), and keep the kick's attack and the
snare's impact equal after any move (`kick-snare-impact-parity`, low, ours).

Manual edits are clips: to move a phrase, change its `position`; to trim a
noise, shorten a clip or add one. Every clip needs `source`, `source_start`,
`length` and `position` (see `session-schema.md`).

## After any edit

```bash
roughmix check song --previous song/mix.wav
```

and read `check.json`'s `comparison.previous`. A cut that removed a noise
should leave the band picture unchanged and the loudness range smaller, not
the other way round.
