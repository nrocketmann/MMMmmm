# Phase and timing between microphones

Use this for multiple captures of one performance, including a mic and
DI or a triggered layer. For a misplaced file see `placement.md`. For
requested changes to the performance see `editing.md`.

## Measure before editing

```bash
roughmix phase song
roughmix phase song --pairs kick-in:kick-out
```

The first command checks related tracks. Use explicit pairs for a
specific question. The latest run writes `phase.json` alongside the
session. Check the following fields in `pairs[]`.

- `verdict` and `actions` describe the evidence and proposed correction.
  `unrelated` means too little shared signal to infer an offset.
- Positive `delay_ms` means the second track arrives later. Check
  `confidence` and `stable_over_time` before treating it as a fixed delay.
- Compare `correlation_at_zero` and `correlation_at_best_delay` with
  `correlation_by_band` and `correlation_by_band_at_delay`. Opposite
  signs can occur when shifting a strong frequency by half a period.
  A `lag_artefact` or `polarity_ambiguous` result calls for checking
  the sum before acting. A delay alone doesn't justify moving a mic.

The separate `overhead_positions[]` estimates the position of each close
mic in the stereo overheads.

## Apply only the correction you need

```bash
roughmix phase song --apply-polarity
```

This solves polarity for the group using confident pairs. Check
`applied.polarity_flipped` and `applied.polarity_conflicts`. The latter
lists pairs that contradict stronger evidence. `--force` includes
low-confidence cases. The tool remeasures after a change, so `pairs[]`
describes the result.

```bash
roughmix phase song --align-to oh
```

Substitute the reference track ID for `oh`. Alignment can only delay
early tracks. Review `applied.aligned` and `applied.align_skipped`.
Compare the summed attack and low end in context, including in mono.
Natural mic spacing may be intentional. To undo alignment, restore each
track's previous `delay_ms`. This example assumes the delay was zero.

```bash
roughmix session set song --track snare-top --delay-ms 0 --reason "Restore the original mic timing"
```

## Late layers

An `advance` action for a delayed trigger needs a separate edit. Check
the first milliseconds of each clip for musical content and save the
session first.

```bash
roughmix session set song --track kick-sub --advance-ms 7.336 --reason "Measured trigger latency against the kick mic"
```

`--advance-ms` reduces any existing delay first, then skips the remaining
amount at the start of each clip. Resetting the delay alone cannot
recover that audio. Rerun `roughmix phase song` after a manual correction
and verify the sum.
