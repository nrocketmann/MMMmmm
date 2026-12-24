# roughmix

**A rough mix of your stems, made by your coding agent, in one request.**

Point an agent (any coding agent that can run shell commands) at a folder of
raw stems. It produces a decent rough mix you can listen to, a report that
says what it did and why, and session files your engineer can open. No DAW
needed.

It is for songwriters who have recorded something and want to hear where it
stands before paying for a mix: is the arrangement working, is the vocal
carrying the song, which problems are in the recording rather than the mix.
A rough mix is a diagnostic that saves an engineer's time. It is **not** a
replacement for a mix engineer, and it does not try to be.

## Quick start

```bash
git clone <repository-url> roughmix && cd roughmix
uv sync                     # needs uv (https://docs.astral.sh/uv/) and Python 3.12+
uv run roughmix doctor      # checks the install; must print "ok": true
```

Then tell your agent, in your own words:

> Read `AGENTS.md` in the roughmix repository, then mix the stems in
> `~/song/stems`. Tempo 120. Americana. I want the vocal up front.

The agent reads `AGENTS.md`, which points it to the `mix-stems` skill, and
works from there. Optional extras it can use: a reference track, the tempo,
the genre, the target DAW, notes such as "vocals up front".

Follow-ups work the same way: "snare too loud, guitars wider" edits the
session and re-renders; it does not start over.

## What you get

One folder next to your stems (the stems themselves are never modified):

| File | What it is |
|---|---|
| `mix.wav`, `mix.mp3` | the rough mix, at a stated loudness with a true-peak ceiling |
| `report.md` | what was done and why, the recording problems, what is uncertain, what needs a human |
| `session.json` | every edit and setting, so the mix can be revised or re-rendered |
| `check.json`, `render.json` | the measurements behind every decision |
| `stems_processed/` | processed, full-length WAVs that all start at zero |
| `daw/` | AAF, DAWproject and REAPER sessions, in a processed and an edited-only version, plus aligned WAVs |

## How it works

The agent cannot listen, so nothing is decided by ear. Each step is a
measurement followed by a rule from published mixing practice:

1. **Inspect.** Format, clipping, noise, hum, silence, tempo, and which
   instrument each stem probably is.
2. **Phase.** For multi-miked instruments, correlation, delay and polarity
   between the mics.
3. **A first balance** from starting points per instrument, then a render.
4. **Check.** Loudness, dynamics, spectrum, stereo, mono compatibility, and a
   comparison with the previous version at equal loudness.
5. **Revise.** You say what is wrong; the agent makes one change with a
   written reason, measures again, and hands back the next mix.
6. **Export and report.**

The rules live in `knowledge/rules.yaml`: 111 rules distilled from mixing
articles, tutorials and papers, each with a confidence, a way to measure it,
and a link to its source. Where the sources disagree, the disagreement is
recorded rather than resolved; where a number is roughmix's own rather than a
source's, it is marked as derived.

## What it does not do

- No pitch correction, no timing or quantise edits, no sample replacement, no
  added layers, unless you ask, and then only with the timing tools that
  exist and with it said out loud.
- No mastering. `mix.wav` sits at a comparison level so versions compare
  fairly; loudness is added at mastering.
- No de-esser, transient designer or side-chain compressor (the report says so
  when a rule calls for one).
- It does not judge taste. Whether the vocal is loud enough is yours to hear;
  the report tells you what to listen for.

## Status

Working, tested on macOS (Apple Silicon) with Python 3.13. The audio chain is
covered by tests against plain sums, and the DAW exports are validated
against their schemas and read back with independent parsers (AAF also
through OpenTimelineIO, REAPER through its own parser). **No export has been
opened in a real DAW yet**, so the AAF fades and pan in Logic are unconfirmed;
the aligned WAVs in every export always work.

Two real multitracks from the Cambridge-MT library have been through it,
each compared at equal loudness with the engineer's published mix: a
ten-track Americana session and a 22-track indie-rock session with two mics
per instrument. On the second, the low end landed within 1 dB of the
engineer's mix; what each pass changed is in `practice/log.md`. Those numbers
predate a fix to the render engine (it applied every track effect twice), so
both songs need another pass. A fresh agent
has also run the skill from the documentation alone. Expect a rough mix to be
2 to 4 dB lighter at 2 to 4 kHz and narrower than a finished mix: presence
EQ, compression and width are the mixing, not the rough mix.

## Requirements

macOS or Linux, [uv](https://docs.astral.sh/uv/), Python 3.12 or newer. A
Linux CI workflow is included.

## For the engineer receiving a session

`daw/processed/` sounds like `mix.wav`: effects, fades and sends are rendered
into the audio; faders, pan and gain automation are live. `daw/edited/` is the
cut with no effects, for starting from scratch. Each folder has a
`README.txt` with the numbers and with what the session does not carry
(group and master effects, the limiter). A small test session for checking the
exports in your DAW is one command: `uv run python scripts/export_test.py`.

## Licence and credits

GPL-3.0-or-later. The audio engine builds on
[pedalboard](https://github.com/spotify/pedalboard) (GPLv3), with
soundfile/libsndfile, NumPy, SciPy, librosa and matplotlib; AAF
files are written with [pyaaf2](https://github.com/markreidv/pyaaf2);
DAWproject files are validated against Bitwig's published schema.

The knowledge base contains original notes only, with links to the sources
(Sound On Sound, Recording magazine, the DL4AM tutorial, the Diff-MST paper
and the work it cites). Practice material comes from
[Cambridge-MT](https://cambridge-mt.com/ms/mtk/)'s multitrack library, which
is free for educational use only: it is not included here and no mix of it is
used as a demo.

`roughmix` is a working name.
