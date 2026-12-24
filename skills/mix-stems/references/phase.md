# Phase and timing between microphones

A phase problem sounds like an EQ problem: a snare with no body, a kick that
disappears when the close mics are added, a piano that is thin in the middle.
EQ cannot fix it. So for any instrument recorded with more than one mic, or
with a mic and a DI, this comes before every other decision
(`phase-before-processing`, high confidence).

## What `roughmix phase` measures

For every pair of related tracks (same instrument, or a track and the
overheads) it cross-correlates the two over windows where both are loud:

- `verdict`: `aligned`, `delay`, `polarity`, `delay+polarity`, `unrelated`
- `delay_ms`: positive when the second track arrives later; sub-sample accuracy
- `correlation_at_zero` and `correlation_at_best_delay`: the sign at zero lag is
  the polarity; the value at the best lag is how alike the two really are
- `correlation_by_band` and `correlation_by_band_at_delay`: the same sign,
  band by band, at zero lag and once the second track is shifted by the delay
- `confidence`: high when the answer is the same across the whole song
  (`stable_over_time`)
- `polarity_ambiguous` and `lag_artefact`: see below
- `actions`: what the tool would do, and why

**When the two readings disagree.** Two mics of one drum can correlate
positively at zero lag and negatively a millisecond or two apart: the shift
stands the strongest band on its half-period, which looks like an inverted
mic. When that happens (`polarity_ambiguous` true) the mics are in the same
polarity and simply hear different parts of the instrument, the head and the
wires of a snare for instance; the pair is left alone, and its delay is not an
arrival offset, so nothing is aligned by it. The reverse case, a bottom mic
that really is inverted, shows the same pattern with the signs swapped and is
still flipped. The low-frequency sum is the physical test: as recorded the two
mics' lows add, with one flipped they cancel.

`overhead_positions[]` says where each close mic sits in the overhead image
(transfer gain to the left and right overhead channel): that is the pan the
kit already has in the overheads, and the published advice is to pan close mics
to match it rather than inventing a picture (`pan-close-mics-to-overhead-image`,
high).

## Procedure

```bash
roughmix phase song                        # measure only
roughmix phase song --apply-polarity       # flip what is confidently inverted
roughmix phase song --align-to oh          # delay early close mics to the overheads
```

After either edit the kit is measured again, so `pairs[]` shows how it now stands.

`--apply-polarity` leaves low-confidence pairs alone and solves the whole kit
at once, so that every mic agrees with the rest; the majority of the "primary"
mics (the overheads or room, or the main close mic of a drum) keep their
recorded polarity, which is why it is usually the bottom and secondary mics
that flip. The pairs are trusted in order: a reading taken where the mics
coincide before one taken at a distance, then by correlation. A pair that
contradicts what is already accepted is listed in `applied.polarity_conflicts`
and ignored; read that list, and re-measure before trusting a kit that has
one. `--force` also applies the low-confidence cases. `--align-to` can
only *delay* a track, so the reference should be the latest-arriving mic
(normally the overheads or the room), and a mic that arrives after it is left
alone (`applied.align_skipped` lists those). Both record their changes in the
session history, and `report.md` lists them.

Check the result with the measurement the rules name: per-pair correlation
positive after the change, and the summed low end of the kit gets louder, not
quieter, when the close mics are added.

`phase` cross-correlates every pair over the whole song: two to three minutes
on a six-minute session. Send its JSON to a file and allow for that.

## A track that arrives after what it belongs with

`--align-to` can only make a track later. When a measurement shows a track
arriving *after* the instrument it belongs to, that track is the one to move
earlier, never everything else later:

```bash
roughmix session set song --track kick-sub --advance-ms 7.336 --reason "triggered sub tone: its latency, measured with phase"
```

Any delay already on the track is given back first; the rest is skipped from
the start of its clips, so the track loses its first few milliseconds (check
that nothing musical is there). The common case is a triggered layer, named
`Kick Sub`, `Snare Sample`, `Kick Trig` or the like: a drum module or a
trigger adds a constant 5 to 10 ms of latency. `phase` marks those in
`actions[]` (`action: advance`) and gives the number. Which of a pair to move,
in order: the overheads or room never move; a triggered layer moves onto the
acoustic mic; otherwise the earlier one is delayed. Judge the move by the
summed low end, as with polarity. One real session had a 53 Hz sub tone 7.3
ms behind the kick mic; as recorded the pair's low end summed to 0.98 times
the two tracks' energy, aligned 1.42 times.

## Rules that apply here

| Rule | Confidence | What it says |
|---|---|---|
| `overhead-polarity-match` | high | If the two overhead channels are in opposite polarity the kit sounds hollow and three-dimensional. Fix that first of all. |
| `polarity-per-mic-audition` | high | Add each close mic to the overheads one at a time and keep the polarity that gives the fuller low end; never rely on a standard flip pattern. |
| `bottom-snare-flip-and-align` | high | The bottom mic usually arrives in opposite polarity to the top; invert it, then nudge it so the transients coincide. |
| `kick-mic-pair-align` | medium | Inside/outside kick mics: slide one until the first peaks coincide, and keep the move only if it reads harder (it does not pay off on every recording). |
| `overhead-pair-time-align` | medium | The overhead pair itself should agree in time (one article's pair sat an estimated 0.3-0.4 ms apart, worked out by the researcher from the mic distances). |
| `multimic-align-or-pan-together` | high | Mic and DI of the same instrument: align them and check polarity, or always treat them as one unit. |
| `parallel-path-alignment` | high | A parallel processed copy must be sample-aligned with its dry path, or the comb filtering lands on everything. |
| `layered-hits-align-or-separate` | medium | Samples layered on recorded hits: slice them and line them up with the loop's hits, or give the layer its own aligned channel. |
| `polarity-audit-whole-song` | medium | Re-check over the whole song: a polarity that looks right in one section can be wrong in another. |
| `time-align-or-not` | medium | See the disagreement below. |

## The disagreement: align close mics to the overheads, or not?

`rules.yaml` `disagreements` holds both views ("time-aligning close mics to
the overheads"):

- Aligning gives a more phase-coherent attack that cuts through a dense mix,
  at the cost of weight and body, more dynamics work, and a tendency for the
  room and overhead mics to push the drums back.
- Leaving the offsets keeps the close mics clearer and more up-front and
  makes each hit broader and more solid at the same level, at the cost of
  transient smack unless transient processors are used.

Three things hold either way:

- Audition each mic in both polarities; a preset flip pattern is a habit, not
  advice (`polarity-per-mic-audition`).
- If you align, align to one reference (the overheads) and keep the kit mics
  aligned with each other, because every later edit is applied to all of
  them together (`kit-mics-edit-together`, ours).
- Do not judge alignment by the look of the waveform: measure the sum
  (`align-bass-and-guitars-to-drums`, `judge-close-mics-in-kit`).

What to do: apply polarity when the measurement is confident, and say so.
Apply alignment only when the measurement shows the close mics fighting the
overheads (the summed low end falls when a close mic comes in, or attack is
the priority in a dense mix), say that you did, and offer to remove the
`delay_ms` if the user prefers the kit as recorded. The alignment lives in
`delay_ms` on each track, so undoing it is one edit:

```bash
roughmix session set song --track snare-top --delay-ms 0 --reason "the user prefers the kit as recorded"
```

One practice session showed why `bottom-snare-flip-and-align` is a thing to
measure and not a habit: its bottom mic was already in polarity with the top
(every low band agreed at zero lag) and a flip took the low-frequency sum from
1.4 times the parts to 0.6.

## Timing between instruments

Bass and guitars against the drums (`align-bass-and-guitars-to-drums`, high) is
an *editing* job, not a phase job: nudge notes until their onsets sit with the
kick and snare, use short crossfades at every cut, and judge in context. For a
doubled pair, edit one guitar to the drums first and the second to the first.
roughmix does not move notes on its own (timing correction is off by default);
when the user asks for it, do it with clips in `session.json` and measure the
median onset offset before and after. For vocals
(`vocal-pitch-and-timing-with-restraint`, high): less is more, and only where
the user asked.
