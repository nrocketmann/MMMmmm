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

## 2026-12-23: a fresh agent on a real Logic session

A second cold test, this time on a session of the owner's own (ten tracks
exported from Logic Pro: a kit with an inside mic, a stereo overhead pair and
a room mic, toms, bass, one guitar, one vocal named after the singer, and a
triggered sub tone under the kick). A fresh agent was given the repository
and the stems and nothing else: 50 tool calls, about 17 minutes, the whole
workflow through export and report, stems and repository untouched. It
labelled the vocal from its sound and said so, kept the kit's polarity and
alignment decisions for measurement, tried a bass limiter and reverted it
when the loudness-matched comparison showed nothing, and lowered the target
loudness when the master limiter worked hard. Every item below is its
finding, or what checking its mix turned up.

- **Tool: a track that arrives late could not be moved earlier.** The
  triggered sub tone sat a constant 7.3 ms behind the kick mic (the
  trigger's latency; 53 Hz, almost nothing else in it). `--align-to` can
  only delay, so the agent left the pair apart, reasoning that "uncorrelated
  means no cancellation". Measured on the hits: as recorded the pair's low
  end summed to 0.98 times the two tracks' energy apart, 1.42 times aligned,
  and the sub's energy moved from 10-20 ms after the attack into the first
  10 ms. `session set --advance-ms` now plays a track earlier (its delay
  first, then the start of its clips), `phase` names a triggered layer
  (`Kick Sub`, `Snare Sample`, `Kick Trig`) in `actions[]` and gives the
  number, and `phase.md` says which of a pair to move.
- **Tool: a limiter insert turned a mono track into a stereo pair.** The
  agent read that the bass had got 2.97 dB louder with no makeup gain, and
  could not explain it; the loudness meter sums a pair's channels. A mono
  track now stays mono through a limiter (and keeps its pan).
- **Tool: the overheads file carried a stale warning.** `OH(4)` was
  correctly settled on as overheads over the folder, but the note from its
  first reading ("named as hi-hat but only 8% of its energy ...") stayed in
  the answer, in `inspect` and in the report. The sound is now judged again
  after the folder decision, `inspect` makes the same decision, and
  `inspect --session` uses the session's labels so the two files agree
  after a relabel.
- **Knowledge: `limiter_working_hard` had no rule behind it.** The
  documentation sends the agent to the rule book for every flag. Added
  `master-limiter-headroom` (ours): lower the target loudness until the
  limiter only catches peaks, or deal with the tracks whose peaks stick out.
- **Skill: `session set` was documented with eight of its twenty options**,
  including the one the agent needed (`--target-lufs`); the report said
  "starting points marked as internal defaults, not published advice:
  reference" and "11 aligned WAVs" without saying the eleventh is the
  rendered reverb return; `doctor` claimed Logic imports DAWproject, which
  it does not (Apple: File > Import > AAF, with Enable Complete Features on).
  All corrected.
- **The correction to the agent's mix.** With the sub advanced onto the
  kick, the hits peak higher and the master limiter worked harder (6.5 dB at
  the agent's target). Lowering the target to -19.5 LUFS, as the new rule
  says, cleared the flag (5.1 dB on the loudest hit, 0.05 dB on average) and
  left the sub tone 1.2 dB up on the agent's mix with every other band
  within 0.2 dB. Lowering the kick faders instead gave the gained low end
  back. The agent's own deliverable is kept beside the corrected one.
- **Left as found:** `phase` takes two to three minutes on a six-minute
  session (now said in `phase.md`), and trailing silence is not reported by
  `inspect`.

What this session says about the starting points: nothing needed tuning.
The open question it raises is the kick mic's own content below 40 Hz, which
the aligned hits push into the limiter; the kick high-pass starting point
is 30 Hz, and whether 40-45 Hz serves a triggered sub better is a matter for
the next pass with ears.

## 2026-12-23: a code review

Read against the code rather than a mix; each fix has a test in
`tests/test_review_findings.py`.

- **The mix applied every track effect twice.** A 12 dB/oct high-pass was
  24, a -3 dB cut was -6, and a compressor ran into itself. The stems and the
  DAW exports had each effect once, so they never matched `mix.wav`. **Every
  comparison above was made with this bug**, so the band figures for projects
  1 and 3 and the limiter figures for the Logic session need another pass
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

## 2026-12-26: three of the owner's songs, exported from Logic

What Logic's default "All Tracks as Audio Files" export did to `session
init`, before any mixing. Each fix has a test in `tests/test_review_findings.py`.

- **Trimmed tails read as unknown starts.** Logic cuts the silence at the end,
  so almost every file has its own length. One song got 14 questions about
  where its stems start. Lengths now count only when at least half the files
  share one; otherwise nothing is searched or moved, and `notes[]` says so.
- **The placement search crashed** on the other two songs: its buffer was
  smaller than the range of lags it searched.
- **The project's name is glued onto every file name** (`Bassmysong`), so few
  instruments were recognised. An ending that every file shares is dropped.
- **Gain automation replaced the fader instead of riding on it**, against
  `session-schema.md`, so `--gain-db` did nothing on an automated track. One
  song's agent worked around it by writing its points as absolute levels,
  another by using clip gains. The points now add to `gain_db`, in the mix and
  in the exports. The first song's ten automated tracks were converted, and its
  mix renders sample for sample as before.

Still open, and what would close it:

| Open | Closed by |
|---|---|
| No DAW has opened an export | the three-tone test from `scripts/export_test.py`, opened in Logic (AAF), REAPER and one DAWproject host |
| Thresholds marked "ours" in `rules.yaml` are uncalibrated | projects 2 and 4, compared with their published mixes |
| Whether a rough mix should carry a presence lift by default | a source with a reference-free tonal target, or the owner's decision; until then the report names the gap |
| The practice loop ran with the building agent, not a fresh one, on project 3 | a cold test on project 2 or 4 |
| The kick high-pass starting point (30 Hz) against a triggered sub layer | a pass with ears on a session that has one |

## 2026-12-24: the trick in the Logic session

The owner then said what the fresh agent and the check had both missed: the
bass in that session did not start with the rest. They asked whether an
agent could know that from code. It can, and the loudest signal had been in
the file table all along.

- **What it was.** The bass file is 345.831 s; every other stem is
  377.983 s. It had been bounced as a region, so the file does not say
  where it starts, and `session init` started it at 0 like the rest: the
  bass played 31 s early for the whole song. Neither agent compared the
  lengths; the report printed the duration and nothing read it.
- **Where it belongs: 31.324 s in (about 35 ms either way).** Four
  measurements agree: the bass's attacks against the attacks of the other
  nine stems (correlation 0.25 at that placement, 0.07 for the best match
  anywhere else), its pitch against the guitar and the vocal (0.21 against
  0.13), and, directly, its note attacks against the drum hits (70% within
  30 ms of a hit there; 17% at 50 ms later, against 10% by chance). Two
  hand measurements came out wrong first: comparing level envelopes gave
  31.38 s, because a bass note swells after the hit it belongs to. The
  attacks are what to trust.
- **Tool: the lengths are compared, and a file of another length is
  placed.** `analyze/placement.py`. `session init` starts the clip where
  attacks and pitch agree and asks when they do not; `inspect` flags
  `length_differs` and `start_found`; `session set --shift-ms` moves a
  track on the timeline. A file of the right length that sounds moved is a
  question, never a move: a track printed with a delay looks the same.
  Fourteen tests in `tests/test_placement.py`, on a synthetic song that
  changes every bar.
- **What the synthetic song taught before it passed.** A snare on every 2
  and 4 and a kick on a sixteenth grid match the song about equally well at
  many offsets, and the first version asked where each of them started. A
  file of the right length is now only reported when both measures are
  sure. On grid-locked music the harmony's best lag is a beat out as often
  as not: a trusted harmony match now chooses between the attack matches
  the attacks cannot separate, and the window in which the two must agree
  is the width of the harmony peak.
- **The correction.** The delivered mix with the bass started at 31.324 s:
  the limiter works 4.3 dB at most instead of 5.1, loudness range 16.9 LU
  instead of 12.9 (the first 31 s have no bass now, because the file has
  none), no check flags. The earlier version is kept beside it; the fresh
  agent's deliverable is as it was delivered.
- **Left as found:** the bass has no audio for the first 31.3 s of the
  stems' range. Whether it enters there or the trick took the front of the
  file away, only the owner knows; a bounce over the whole range settles it.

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
