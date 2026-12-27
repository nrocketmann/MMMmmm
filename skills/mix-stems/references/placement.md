# Placing a stem on the timeline

Use the musician's known start positions. File length alone cannot tell
you where a stem starts. A region bounce may need an offset, while an
export with trimmed tails may already be aligned.

## Check automatic placement

- If fewer than half the files share a length, `session init` assumes
  trimmed tails, starts everything at zero and skips the search. Check
  `notes[]`. A separately bounced region can slip through in this case.
- Otherwise, the tool compares an outlier's attacks and, for pitched
  material, its chroma against the common-length stems. It applies
  high-confidence offsets and lists moves in `placed[]`. Check the
  track's `placement`, `clips` and history before adjusting it again.
- A common-length file that matches much better at another offset
  generates a question only. A printed delay can look like a moved
  region. Leave the track in place unless the musician confirms a move.

Review `files[].start` and `files[].flags` in `inspect.json`. Look for
`length_differs`, `start_confirmed`, `start_found`, `start_uncertain` and
`start_unknown`. With `--session`, `start_placed` means the session already
accounts for the detected offset. Check `questions[]` even if there are
no warnings.

`offset_ms` is the estimated start relative to the other files.
`precision_ms` describes the spread of plausible attack matches.
`attack_candidates` can reveal competing placements a beat or a bar apart.
A repeating pattern, too little audio, or disagreement between pitch
and attacks can leave the start unresolved. Request a known start or a
full-length bounce when needed. If proceeding, report where you left it.

## Apply a confirmed correction

Choose the appropriate operation. These are alternative examples for an
unedited file starting at zero.

```bash
roughmix session set song --track bass --shift-ms 31324.3 --reason "Confirmed region starts 31.324 s into the song"
roughmix session set song --track bass --advance-ms 1010.7 --reason "First 1.011 s precedes project zero"
```

- `--shift-ms` adds a relative offset to each clip's `position` and retains
  its audio. To undo, shift by the negative amount. No clip can move
  before zero.
- `--advance-ms` consumes any existing track delay, then skips audio at
  the start of **each** clip. Save the session before using it. Undoing
  an advance may require restoring both `source_start` and `length`.

Verify the corrected entrance against the other instruments. Report any
offset or skipped audio. Keep performance timing intact.
