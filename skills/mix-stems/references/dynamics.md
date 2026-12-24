# Dynamics: compressors, gates, parallel paths

`compress-only-where-needed` (high): compress a track only when its level is
obviously inconsistent, or when you deliberately want the thickness and
character compression brings. When the problem is a few loud syllables or
chords, ride the fader instead of dropping the threshold. Two costs to keep in
mind: the noise between sounds rises about 1 dB for every 1 dB of gain
reduction, and compression makes a poor recording room more obvious.
`rec-uneven-tracks-get-processors` (high): once the essentials are in place
(compressor or limiter on bass, compressor on the lead vocal, gates on kick
and snare), spare compressors go to the most uneven tracks (guitars and
background vocals are the usual candidates). Unevenness that is intentional
takes automation instead.

## The one lesson that bites every agent

**A compressor changes the level.** Pull 6 dB of peaks out and the track is
quieter; the user hears "worse", and the temptation is to compress more. So:

1. Read the measurement before choosing settings: `inspect.json` gives each
   stem's `level.loudness_range_lu`, `render.json` `tracks[]` its
   `lufs_raw` and `lufs_processed`.
2. Set `makeup_db` to roughly the average gain reduction, so `level_change_db`
   in `render.json` stays within about 1 dB of zero.
3. Judge the dynamics by what changed apart from the level: `check.json`
   `mix.loudness_range_lu` down, the quiet words up (`short_term_min_lufs`
   closer to `short_term_max_lufs`), the peaks not squashed
   (`crest_factor_db` not collapsing).

`check` notes `dynamics_changed_level` when a compressor, gate or expander
moved the level by more than 1 dB, and warns `limiter_working_hard` when the
master limiter does the work a fader should have done
(`master-limiter-headroom`, ours): lower `render.target_lufs` (a comparison
level, not a mastering choice) until the limiter only catches the peaks, or
deal with the few tracks whose peaks stick out. Do not compress the mix bus
to reach a number.

## Settings the sources give

- **Vocals** (`vocal-compression-amount`, high): start with a few dB of gain
  reduction on the peaks; even for an obviously compressed effect, about
  10 dB on the loudest peaks is usually the limit (one engineer quoted in the
  same article uses far more; `rules.yaml` `disagreements` has both). A
  transparent second stage in one source: 3:1, 6-9 dB reduction, 36 ms
  release (medium). A riding fader per phrase
  (`ride-vocal-level-per-phrase`, high) does what no compressor can; in
  roughmix that is `automation` on the track.
- **Bass** (`rec-bass-dynamics-by-evenness`, high): judge by how even the
  notes are, not by a gain-reduction number. Even: a limiter only. Uneven:
  from 3:1, threshold 3-6 dB below peak, attack and release set to the tempo.
- **Snare**: 8:1 with about 12 dB off each attack and a very fast attack in
  one source (`snare-sustain-in-dense-rock`); 2:1 or 3:1 for a flatter,
  fuller snare in another (`rec-snare-compress-when-attacky`, medium), not
  when a snappy snare is wanted.
- **Drum bus**: 5:1, 3-6 dB reduction, 20 ms attack, about 100 ms release in
  one source; a mix-bus figure of 2:1 with 0.3 ms attack and 2-3 dB
  reduction in another. `mix-through-bus-processing` (medium): if bus
  compression is used at all, insert it early and mix through it, because
  master-bus dynamics change balance decisions.
- **Mix bus** (`rec-mixbus-2to1-light`, medium): a little, 2:1, because
  mastering compresses again; not for material bound for a mastering
  engineer or for dynamic jazz and acoustic styles. In roughmix the master
  limiter handles peaks; leave master-bus compression to the engineer unless
  asked.
- **Acoustic guitars, any track with one loud moment** (`low-ratio-slow-release-as-avc`,
  medium): around 1.2:1 with a sub-millisecond attack and a release longer
  than a second rides one loud section down while barely touching
  short-term dynamics.
- **Electric guitar** (`rec-electric-guitar-check-compression-first`, medium):
  if the raw track already has a small dynamic spread, little or none;
  otherwise 4:1 to 10:1, stopping short of flattening the performance.

## Gates and bleed

Gates are for bleed, and bleed is often what makes a kit sound like a kit:

- `gate-kick` (high), `gate-toms` (high), `gate-drum-spill` (high: toms,
  snare, close mics), `rec-gate-kick-snare-bleed` (high: the gate must not
  open on the neighbour and must not eat hits; not for few-mic or
  live-in-the-room recordings).
- `kick-gate-compress-eq-chain` (medium): the kick's chain is gate,
  compressor, EQ in that order.
- `gate-snare-bleed-consistent` (medium): set threshold and release so the
  bleed is either uniformly present or uniformly absent across hits; a
  snare with ghost notes takes a partial range rather than a full gate.
- `gating-dries-kit-add-room` (medium): a gated kit needs a room send back,
  unless the overheads already carry a strong live room.

Two ways to gate in roughmix: `slice --hold-ms` (cuts the clip, so the gate
cannot chatter and the DAW session shows it as regions) or a `gate` insert
(`threshold_db`, `ratio`, `attack_ms`, `release_ms`). Prefer slicing for kick
and toms; the insert for anything that needs a release tail.

## Parallel paths

`parallel-compression-for-sustain` (medium) on acoustic guitars or drums: a
heavily compressed copy blended under the dry track, with its top end shelved
off if it fights the vocal. `parallel-compression-for-weight` (medium) on the
drum bus: fed from a send of the uncompressed channels, threshold about
40 dB below peak, 2:1. Two rules from the sources: the parallel copy must be
sample-aligned with the dry path (`parallel-path-alignment`, high), and
attack first: an attack boost followed by a lower fader keeps the punch a
compressor would remove (`attack-boost-then-lower-fader`, high). In roughmix
a parallel path is an `fx` bus with a compressor and a `pre` send from the
track; its output is rendered into the export as a return track (`export.md`).

`transient-shaping` (high): in one article, +5 dB attack and -6 dB sustain on
the kick's outer mic and +3 dB attack on the snare; on an unaligned kit,
transient processing on the close mics stands in for time alignment. roughmix
has no transient designer: say so when a rule calls for one and leave it in
the report for the engineer.

`under-snare-as-glue` (high): the bottom snare mic hears the whole kit;
compress it firmly and its spill glues the kit together without adding room.
Invert its polarity first.

## In roughmix

```json
{"type": "compressor", "threshold_db": -22, "ratio": 3, "attack_ms": 8, "release_ms": 80, "makeup_db": 4, "reason": "..."}
{"type": "gate", "threshold_db": -45, "ratio": 20, "attack_ms": 1, "release_ms": 80, "reason": "..."}
{"type": "expander", "threshold_db": -40, "ratio": 2, "attack_ms": 5, "release_ms": 150, "reason": "..."}
```

`render.json` reports, per insert in `tracks[].inserts[]`, `level_in_db`,
`level_out_db`, `level_change_db`, `gain_reduction_max_db` and
`gain_reduction_mean_db`. Those numbers are how you know what the compressor
did without hearing it.
