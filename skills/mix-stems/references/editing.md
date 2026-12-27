# Editing clips

`slice` rewrites the selected tracks' clips in `session.json`. Each track
must use a single source. Copy the session first if you may need to undo
the cuts. Gaps between clips are silent. Source files stay intact.

## Preview before cutting

```bash
roughmix slice song --tracks kick-in kick-out --instrument kick --hold-ms 350 --dry-run
roughmix slice song --tracks lead-vox --mode silence --threshold-db -60 --dry-run
```

Check `notes`, `region_count` and `regions` (first 500 per track). Add
`--plots` with a directory to see detection markers. Repeat the chosen
command without `--dry-run` to apply.

### Onsets (default)

- Select all mics of the same performance together. The detector uses
  their mean, or the track named by `--trigger`, and shares hit times.
  Run separate commands for independent performances.
- Check `hits.count` and `hits.times_s`. Increase `--sensitivity` above 1
  for missed hits or decrease it for false triggers. `--min-gap-ms`
  controls how close two hits can be.
- By default the regions tile the timeline. `--hold-ms` limits how much
  audio survives after each hit. Check attacks and decays around the
  boundaries. Default fades are 2 ms in and 15 ms out, adjustable with
  `--fade-in-ms` and `--fade-out-ms`.

### Silence

This mode keeps regions above `--threshold-db` with padding. It cannot
distinguish speech or a count-in from music above the threshold. Review
the regions, especially quiet passages. Use `--min-len-ms`, `--pad-ms`
and `--merge-gap-ms` to refine them. By default all selected tracks keep
the union of the detected regions. Use `--no-group-cut` for independent
cuts in this mode.

## Timing and verification

Quantize only on request. In onset mode, `--quantize-grid 1/8` uses the
session tempo or `--quantize-tempo`. The maximum shift defaults to 40 ms
(`--quantize-max-shift-ms`), scaled by `--quantize-strength`. Report
what moved.

For manual edits, `position` is time on the song timeline and `source_start`
is time within the source. See `session-schema.md`. To correct the start
of an entire file, see `placement.md`.

If there is an earlier render, run `roughmix check song --previous song/mix.wav`.
Check that the intended material survived on every related track.
