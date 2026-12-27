# roughmix

**A rough mix of your stems, made by your coding agent, in one request.**

Point an agent (any coding agent that can run shell commands) at a folder of
raw stems. It produces a rough mix you can listen to, a report on what it
did and why, and optional session files for your engineer. You can listen
and revise without a DAW.

Use the preview to judge the arrangement and catch recording problems
before working with a mix engineer.

## Examples

[Compare three mixes](examples/README.md) at the same loudness. After cloning,
open `examples/index.html` in your browser to switch between the unmixed
stems and each rough mix as it plays.

## Installation

On macOS or Linux, install Git and [uv](https://docs.astral.sh/uv/getting-started/installation/).
If you use Homebrew, run `brew install git uv`.

Clone the repository and run the setup check from its root directory.

```bash
git clone https://github.com/nrocketmann/MMMmmm.git
cd MMMmmm
uv sync --locked
uv run roughmix doctor
```

`uv sync` creates a local `.venv`, downloads Python 3.13 if needed, and
installs the dependencies from `uv.lock`. The package requires Python 3.12
or newer. Look for `"ok": true` at the top of the doctor's output. If a
check fails, read its `detail` and `hint`, then run the check again.

## Quick start

Open the `MMMmmm` folder in your coding agent. The [mix-stems skill](skills/mix-stems/SKILL.md)
is included in the checkout, so the agent can use it directly. For example,
replace the path below with your stems folder.

> Read `AGENTS.md` in the roughmix repository, then mix the stems in
> `~/song/stems`. Tempo 120. Americana. I want the vocal up front.

Tempo, genre, a reference track, a target DAW and listening notes are optional.

For revisions, try “snare too loud, guitars wider”. The agent edits
the existing session and renders it again.

## What you get

One folder next to your stems (the stems themselves are never modified):

| File | What it is |
|---|---|
| `mix.wav`, `mix.mp3` | the rough mix, at a stated loudness with a true-peak ceiling |
| `report.md` | what was done and why, the recording problems, what is uncertain, what needs a human |
| `session.json` | every edit and setting, so the mix can be revised or re-rendered |
| `inspect.json`, `check.json`, `render.json` | measurements of the recordings, mix and individual tracks |
| `stems_processed/` | processed, full-length WAVs that all start at zero |
| `daw/` (optional) | AAF, DAWproject and REAPER sessions, in a processed and an edited-only version, plus aligned WAVs |

## How it works

Agents with audio input listen to representative stems and the rendered
mix. Agents without audio input disclose that limitation and work from
measurements. You make the final call on taste.

1. **Inspect.** Check instrument labels, stem start times and recording
   problems. For multiple mics on one instrument, check phase and polarity.
2. **Balance.** Start with per-instrument defaults. Assess the arrangement
   section by section and automate changes where a static balance falls short.
3. **Verify.** Render and check loudness, peaks, dynamics, spectrum, stereo
   balance and mono compatibility. Compare revisions at equal loudness.
4. **Hand over.** Report decisions, uncertainties and listening cues.
   Export a session when the musician needs one.

`knowledge/rules.yaml` supplies the engine's starting points. For optional
guidance, `uv run roughmix rules kick bass --limit 3` searches the notes
and returns relevant measurements, actions and sources. Derived values
are marked separately.

## What it does not do

- No pitch correction, no timing or quantise edits, no sample replacement, no
  added layers, unless you ask, and then only with the timing tools that
  exist and with it said out loud.
- No mastering. `mix.wav` sits at a comparison level so versions compare
  fairly; loudness is added at mastering.
- No de-esser, transient designer or side-chain compressor (the report says so
  when a rule calls for one).

## Status

Tested on macOS with Python 3.13 and Linux with Python 3.12 and 3.13. The audio chain is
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
both songs need another pass. A fresh agent has also run the skill from
the documentation alone.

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
