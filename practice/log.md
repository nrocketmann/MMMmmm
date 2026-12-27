# Practice log

One entry per pass. Each says what went wrong and what changed in the skill
or the tool because of it. Nothing here is tuned to one mix.

## 2026-12-22: before the first practice project

No Cambridge-MT project has been mixed yet (the library's pages were not
reachable from the build session). Everything below comes from the test
suite's synthetic material and from reading the skill against the code.

- **Tool: exports double-counted dry signal.** The processed export wrote a
  reverb return holding the rendered wet signal *and* live sends to that
  return (REAPER `AUXRECV`, DAWproject `Send`), so a DAW would have added each
  sending track's dry signal a second time. The parity test never saw it
  because its "DAW-style replay" ignored sends. Now a send is baked into its
  return's audio and none is live; each is listed in `export.json`
  (`sends_baked`) and in the session's `README.txt` with instructions for
  rebuilding it. The kit test asserts that no exporter writes a live send.
- **Tool: no way to fix a wrong identification from the command line.** The
  skill told agents to hand-edit `session.json` (via a placeholder insert).
  `session set --instrument` and `--genre` added; `--bus-gain` (return fader)
  added so "too much reverb" is one command. Tested.
- **Skill: rules paraphrased into different claims.** A pass that compared
  every cited rule with its text in `rules.yaml` found and corrected:
  a vocal-compression rule inverted (the source caps an obvious effect at
  about 10 dB on peaks), a snare rule described as "a little compression"
  (the source used 8:1), a bus-compression rule stated backwards (insert
  early and mix through it), an arrangement rule about a thin section
  described as a crowded one, a bass EQ shelf quoted at 8 kHz (source: 3
  kHz), an overhead skew called "the published figure" (the researcher's own
  arithmetic), and two `check` flags and a JSON key path that did not exist.
  Added `tests/test_docs.py` so a rule id that is not in the knowledge base,
  or a documented command that the parser rejects, fails the suite.
- **Skill: `export.md`, `session-schema.md`, `evaluation.md`,
  `follow-ups.md`, `keys.md`, `genres.md` written**; `SKILL.md` now says
  what the export really carries (fades and sends baked in the processed
  version; live in the edited one).

The open table moved to the end of this file.

## 2026-12-22: the cold test, then projects 1 and 3

**Cold test.** A fresh agent session was given the repository and the ten
stems of project 1 (Secretariat, "Over The Top", Americana) and nothing
else. It produced a mix and a report in 34 tool calls and about twenty
minutes, without touching the stems or the repository, and listed what had
gone wrong. Every item below is one of its findings; each has a regression
test in `tests/test_cold_findings.py`.

- **Tool: an alignment delay of 2.739 ms came out as 2.739 seconds.** The
  engine passed milliseconds to a function that takes seconds; the same
  mistake made every reverb pre-delay twenty seconds, so the default reverb
  return was digital silence. Fixed; `check` now flags a silent return as an
  error (`silent_return`).
- **Tool: glued and CamelCase names came back `unknown`.** `ElecGtr1`,
  `LeadVox`, `KickIn` are how real sessions are labelled. The matcher now
  splits them; a double marker (`DT`, `Dbl`, `Harmony`) makes a lead vocal a
  backing part.
- **Tool: compressor gain reduction included the makeup gain.** Measured
  before makeup now; `level_change_db` is what remains after.
- **Tool: `rules` lookups came back empty** for quoted words, underscores and
  a repeated `--id`; `session init --notes` was dropped.
- **Skill and tool: a wrong identification could only be fixed by editing
  `session.json`.** `session set --instrument --starting-point` relabels a
  track and applies its starting point; `--reason` records why a fader or pan
  changed, and the report no longer calls an agent's label a guess from the
  sound.

**Project 1, re-run with the fixed tool.** Ten tracks, all identified with
high confidence, one snare alignment (2.7 ms), `check` quiet. Against the
published preview (mastered) at equal loudness: sub -1.2, bass +2.3, low mids
-0.1, mids -2.7, high mids -3.8, highs +0.6 dB; correlation 0.93 against
0.57; loudness range 2.9 LU against 0.8. Seven candidate balance changes
(vocal, snare, guitars, bass, overheads) did not move the mean difference
below about 1.9 dB, so the remaining gap is tone, width and mastering rather
than balance. **No starting point was tuned on this song.**

**Project 3** (Jokers, Jacks & Kings, "Sea Of Leaves", indie rock, 22 tracks,
two mics per instrument, five backing vocals). This is the session that
found real flaws; all three are tool mistakes, not taste.

- **Tool: the starting balance was applied per mic, not per instrument.** Two
  kick mics, a bass DI and amp, and two mics on each of four guitars each
  took a whole instrument's loudness, so the drums were the loudest group
  (-12.9 LUFS against vocals -14.0) and eight guitar mics carried four
  guitars' level. `session init` now groups the captures of one instrument
  (by instrument, number and mic words) and they share one instrument's
  loudness. After the fix: vocals loudest (-14.7), drums -15.0, bass -20.0,
  guitars -20.8.
- **Tool: `phase --apply-polarity` inverted the snare bottom.** Top and
  bottom correlated -0.59 two milliseconds apart, and the old verdict took
  that as an inverted mic. At zero lag they agreed in every low band (+0.56,
  +0.79, +0.67) and the low-frequency sum was 1.4 times the parts as recorded
  against 0.6 with one flipped. The verdict is now taken at zero when the
  bands disagree with each other at the best lag (`polarity_ambiguous`), the
  reversed case (a bottom mic that really is inverted) is still caught, the
  solver trusts coincident readings before distant ones, and a pair that
  contradicts the rest is reported (`polarity_conflicts`), not obeyed. The
  session's room mic is still flipped, on consistent medium-confidence
  evidence.
- **Tool: only exactly two doubled parts were spread.** Four guitars and five
  backing vocals all sat in the centre; against the engineer's mix the rough
  mix was 7 to 13 dB narrower in every band. The knowledge base already said
  "several harmonies are spread across the field"; `session init` now spreads
  two or more guitars, acoustic guitars, backing vocals or keyboard parts
  evenly between about 7 and 5 o'clock, each instrument's mics together.
  The width gap in the mid and high bands fell to 2 to 5 dB; the low bands
  stay narrow because bass and kick are centred, as the rules say.
- **Tool: `SnareUp` and `SnareDown` were generic snares**, a leading track
  number (`03_`) was taken as the instrument's number, and `Gtr1 Mic2` as
  guitar 2. Fixed: the mic words and the instrument's number are kept per
  track and used for the grouping above.

Against the engineer's **unmastered** mix at equal loudness (the excerpt sits
about 165 s into the 3:11 file, matched by onsets to within a bar), the three
largest remaining differences and the decision on each:

| Difference | Decision |
|---|---|
| 2 to 4 kHz 3 to 4.4 dB down (the same signature as project 1) | Taste, and mixing: the snare top and the overheads carried almost none of that band raw; it is presence and attack EQ and compression. No reference-free target exists in the sources, so nothing is tuned on it. Recorded in `evaluation.md` and in `rules.yaml` open questions |
| Crest factor 17.6 dB against 15.7 | Mixing: track and bus compression. Not a rough mix's job unless asked |
| Low bands 8 to 13 dB narrower | Partly fixed above; the rest is bass and kick centred and mono stems |

What did **not** need a change: the low end. Sub, bass and low mids sit within
0.9 dB of the engineer's mix, in both projects.

## 2026-12-23 — Multi-mic drum checks

- **Late triggers.** A delayed kick layer weakened the attack. The phase
  report now suggests an advance when it detects a late trigger. Compare
  the sum first. `--advance-ms` consumes existing track delay before
  skipping audio at the start of each clip.
- **Mono limiters.** A limiter turned mono into stereo and raised measured
  loudness by about 3 dB. The output now keeps its original channel count.
- **Overhead identification.** A warning from the initial filename guess
  survived a later correction. Inspection now uses the final folder labels
  and respects edits supplied with `--session`.
- **Headroom.** Aligning the kick layers raised the peaks and increased
  limiting. The `master-limiter-headroom` rule explains when to lower the
  loudness target to preserve the transient.
- **Handoff.** The skill now documents session controls, the report counts
  rendered returns separately, and `doctor` lists AAF for Logic Pro.

## 2026-12-23: a code review

Read against the code rather than a mix; each fix has a test in
`tests/test_review_findings.py`.

- **The mix applied every track effect twice.** A 12 dB/oct high-pass was
  24, a -3 dB cut was -6, and a compressor ran into itself. The stems and the
  DAW exports had each effect once, so they never matched `mix.wav`. **Every
  comparison above was made with this bug**, so the band figures for projects
  1 and 3 need another pass
  before a starting point is judged by them.
- **Exports:** a return's fader was both rendered in and live, a stem scaled
  down to fit 24 bits had its fader lowered instead of raised, and a group
  bus with an effect stopped the export. The default session now replays
  within -100 dB of the mix.
- **The revision loop:** `check --previous song/mix.wav` compared the new mix
  with itself, `--bus-gain` demanded a track, `--starting-point` alone did
  nothing, and a relabelled mono stem landed 3 dB low.
- **Editing:** a second `--apply-polarity` undid the first, slicing dropped an
  earlier `--advance-ms`, and quantising a gated track moved nothing.
- **Skill:** "vocals buried" said to turn the vocal down. `SKILL.md` is now
  one loop, and `AGENTS.md` points to it instead of repeating it.

## 2026-12-24 — Positioning a region bounce

A region exported separately from the rest of a session started too early.
File length revealed the mismatch. Attack timing and pitch together located
the region. Level envelopes alone gave a late estimate because notes swell
after the attack.

- `session init` can place a different-length stem when the evidence agrees.
  `inspect` reports the estimated offset. `session set --shift-ms` moves
  the clip without losing the beginning of the recording.
- Repeated drum patterns can match at several offsets. A full-length
  recording with a possible timing discrepancy now prompts a question.
  A printed delay can look like an accidental offset.
- `tests/test_placement.py` exercises the search with synthetic stems.

## 2026-12-26 — Logic track exports

Regression tests are in `tests/test_review_findings.py`.

- **Trimmed tails.** When fewer than half of the files share a length,
  the tool keeps their common start and reports why it skipped placement.
- **Placement search.** The search buffer now covers the full range of lags.
- **Instrument labels.** A shared suffix on every filename can hide the
  instrument name. The labeler strips that suffix before matching.
- **Level rides.** Automation now adds to each track fader in both the mix
  and the export, so a fader change also moves the automated sections.

## 2026-12-27 — Two fresh agents on the same synthetic mix

Both agents used the four stems from `tests/test_placement.py` with the
guitar scaled to 0.14 from 20 to 40 seconds (about 17 dB down). Both
were asked to keep the guitar audible throughout and preserve timing.

- The original skill led to four reference reads and a 16 dB gain ride.
  With the shorter skill the agent used only the session schema, listened
  to the transitions and applied a 15 dB ride. Both caught the drop even
  though the whole-song flags missed it. This checks the workflow on one
  fixture. It doesn't establish a general preference between the mixes.
- Both runs had to resample to 44.1 kHz because `check` tried to measure
  stereo correlation in a 16 kHz octave above the source's Nyquist limit.
  That correlation now returns null. Both sessions subsequently passed
  `check` and a loudness-matched revision at the original 22.05 kHz.
- A small loudness range alone led the checker to claim heavy compression.
  It now reports the measurement and leaves the cause open. Reports also
  omit DAW handoff instructions when no session was exported.

## Open questions

| Open | Closed by |
|---|---|
| No DAW has opened an export | the three-tone test from `scripts/export_test.py`, opened in Logic (AAF), REAPER and one DAWproject host |
| Thresholds marked "ours" in `rules.yaml` are uncalibrated | projects 2 and 4, compared with their published mixes |
| Whether a rough mix should carry a presence lift by default | a source with a reference-free tonal target, or a documented listening test; until then the report names the gap |
| The practice loop ran with the building agent, not a fresh one, on project 3 | a cold test on project 2 or 4 |
| The kick high-pass starting point (30 Hz) against a triggered sub layer | a pass with ears on a session that has one |
