# Balance

Balance is the faders, before any processor.

## Build order

`static-balance-before-processing` (high): build the static balance first with
everything centred, so that separation comes from level rather than stereo
spread; then set the pans and re-check the balance, because pan changes the
perceived level; only then process the tracks for which the balance exposed a
specific problem.

Then where to start. `rules.yaml` `disagreements` lists four traditions;
roughmix's starting points follow the first:

- **Rhythm section first** (`balance-rhythm-section-first`, high;
  `rec-order-bass-kick-first`, medium): bass and kick against each other, then
  the rest of the drums, then rhythm instruments, vocals and lead instruments,
  backing vocals and percussion. For pop, rock and dance. Not for a small
  acoustic ensemble (set all instruments near the same level, then tweak) or a
  vocal-led song. Once the rhythm section sits, leave its faders alone
  (`keep-rhythm-section-faders-steady`, high) and fix later clashes at the
  instrument that caused them.
- **Around the vocal**: ballads and vocal-led arrangements can be built from
  the lead vocal down.
- **Everything at once**: push all faders up, or a very short rough balance of
  the whole song, before focusing on anything.
- **Whatever carries the song**, then the rest by decreasing importance (for
  unusual styles).

`session init` starts every stem at a per-instrument loudness. The published
version is equal loudness for every active track (`res-equal-loudness-starting-balance`,
medium: gain every active track to the same loudness, then make taste moves;
skip silent tracks). The per-instrument offsets roughmix adds are its own
(`level_offset_lu`, all low confidence) and follow the rhythm-section-first
order.

## Where the vocal sits

`check` warns `vocal_buried` when the lead vocal is not among the three
loudest elements in the mix (`balance-vocal-on-top`, roughmix's own threshold;
not for instrument-led music or a vocal used as texture). The published,
stronger version: ride the vocal per phrase (`ride-vocal-level-per-phrase`,
high), which in roughmix is `automation` on the track (breakpoints of time and
dB, see `session-schema.md`), or a compressor with the right attack and
release (see `dynamics.md`).

## Levels that change with the song

- `section-based-settings` (high): a setting that works in the verse is often
  wrong in the chorus. Use automation where only levels change, and separate
  channel strips where EQ or effects must differ. If the arrangement already
  creates the contrast, almost no automation is needed.
- `rec-automation-by-section` (medium): find the level at a reference point in
  each section and automate between those points. Where sections are meant to
  build, automate along that shape instead of flattening it.
- `fix-arrangement-density` (medium): a section that sounds thin is an
  arrangement problem; add or extend parts rather than processing. Not when
  the thinning is an intentional break.
- `drop-or-mute-part-that-wont-sit` (medium): the crowded case. Mute the part
  in busy passages, tighten sustained chords so they stop before the vocal
  phrases, or drop it.
- `low-level-and-distance-balance-check` (high; the measurement is ours): at a
  whisper and from a distance, the key elements (vocal, snare, kick, bass)
  should still lead. roughmix cannot apply those transforms; the nearest
  evidence is `check.json` `balance.tracks[]` (do those four lead by
  `lufs_in_mix`?) and the rest is a question for the user.
- `rec-headroom-for-vocals` (medium): pull the bus or the loudest tracks down
  so the vocals can be added without limiting. `track-headroom` (high): tracks
  peaking at about -10 dBFS and a clear margin below full scale, loudness
  being added at mastering. roughmix normalises `mix.wav` to
  `render.target_lufs` so that versions compare at equal loudness; that is a
  comparison level, not a mastering choice.

## Measuring a balance change

`check --previous` compares two renders after loudness matching, so a change
that only made everything louder shows nothing and a real change shows in the
bands it touched. `balance.tracks[]` gives, per track, `lufs_in_mix`,
`relative_to_loudest_db`, `starting_point_lufs` and
`delta_from_starting_point_db`. `check` notes (info, not a warning) when a
track sits more than 4 dB from its starting point: fine if you meant it, and
the reason belongs in the report. `lufs_in_mix` is the loudness of the
track's rendered stem after pan: a mono track panned centre sits in both
channels at unity and so reads about 3 dB above its `lufs_post_fader`, while
the same track panned hard to one side reads about the same as
`lufs_post_fader`. Compare `lufs_in_mix` with `lufs_in_mix`.

The starting balance counts instruments, not mics. `session init` groups the
captures of one instrument (two mics, a mic and a DI, a guitar's two mics, L
and R) by instrument name, number and mic words, and they share one
instrument's loudness: two mics each sit 3 dB under one mic's target, four
6 dB under. Without this, a multi-miked session came out with the drums as
the loudest group and eight guitar mics carrying four guitars' level. A part
that plays something else (another take, a double) has its own number or no
mic words, and keeps a whole instrument's loudness to itself. A relabel with
`--starting-point` follows the same rule.

## Stereo and the low end

`pan-low-end-centre-modest-width` (high): bass, kick and lead vocal centred;
modest positions for the rest (the band's stage layout is a reasonable
start); stereo instruments narrower than hard left to hard right; let effects
supply width. `check` flags `channel_imbalance` when the mix leans to one side
by more than 1.5 dB (`balance-centred-low-end`, ours). `session init` spreads
two or more doubled guitars, acoustic guitars, backing vocals or keyboard
parts across the field: two at about 7 and 5 o'clock, several evenly between
those positions; all the mics of one instrument go to the same side
(`double-tracks-for-width`, `multimic-align-or-pan-together`). With the 0 dB
pan law a part at 7 o'clock reads about 2.6 dB quieter in `lufs_in_mix` than
the same part centred; that is one reason to re-check the balance after
panning, as the rule says. `res-unmask-by-panning`
(medium): when two instruments fight in the same band, panning them apart is
cheaper than EQ, unless one of them must stay centred or the sides unbalance.

## Comparing with a reference

`reference-compare-loudness-matched` (high): choose a few commercial tracks in
the same style, ideally ones the artist named, and match the overall tonal
balance and the obvious level relationships before fine processing; re-check
after every major change. Not when the reference comes from a very different
genre or loudness era. `roughmix check song --reference path/to/reference.wav`
does the comparison and writes it to `comparison.reference`. A mastered
reference is louder and dynamically tighter than a rough mix; read the broad
picture (band groups, width, dynamic scale), never the level.

## Groups

`bus-groups-with-effects-inside` (high): subgroup the logical sections
(drums, backing vocals, percussion, pads, doubled guitars) so the mix is
steered by roughly eight faders or fewer; balance inside each group, then
between groups; return any effect fed from a group's members into that group.
In roughmix a group bus (`kind: group`) collects its tracks and can carry
inserts; `session init` creates one for every group with two or more tracks.
Group and master effects are in `mix.wav` but not in the DAW session (see
`export.md`), so keep the group buses free of effects unless it earns that.
