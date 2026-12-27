# `session.json`: every field

One file holds every decision. It is plain JSON that a person or an agent can
read and edit by hand; every command validates it before it runs and reports
problems as paths (`tracks[2].inserts[1].freq_hz: ...`). `//` comments and
trailing commas are tolerated when it is read. Paths to stems are relative
to the session folder where possible, so the folder can be moved.

Use `session set` for settings with CLI flags. Edit `session.json`
for automation, clips, new buses and the limiter, then run
`roughmix session validate song`.

```bash
roughmix session set song --track lead-vox --gain-db -2 --relative --reason "vocal sits above the band, says the user"
roughmix session set song --track mystery-thing --instrument tom --starting-point --reason "the user says it is a floor tom"
roughmix session set song --track snare-top --delay-ms 0 --reason "undo the alignment at the user's request"
roughmix session set song --track bass --shift-ms 31324.3 --reason "its file is 32 s shorter than the other stems; it starts 31.324 s into the song (inspect)"
roughmix session set song --bus-gain reverb=-10 --reason "too wet, says the user"
```

`--track` takes an id or a name and repeats. `--instrument` changes the label
and the group (and the group bus it feeds). `--starting-point`, with it or alone,
measures the stem and applies the instrument's fader, high-pass, pan and reverb
send (an instrument with several captures shares its loudness between them). `--highpass` takes a
frequency (`0` removes it), `--insert` a JSON insert, `--remove-insert` a
type, `--send` `bus=gain_db` (`bus=off` removes), `--polarity` `on|off`,
`--delay-ms` a value, `--advance-ms` plays the track earlier (its delay
first, then the start of its clips), `--shift-ms` moves the whole track
later on the timeline (earlier with a negative number), for a file that
does not start where the other stems do (`placement.md`). `--mute`, `--unmute` and `--solo on|off`
need no other option. Session-wide: `--tempo`, `--genre`, `--target-lufs`
(`0` turns normalisation off), `--master-gain-db`, `--notes` (repeatable) and
`--bus-gain bus=dB` for a group or return fader. `--reason` is written next
to every change the command makes, for the report; give it whenever the user
asked for the change. The command's own help lists every option.

## Top level

| Key | What | Default |
|---|---|---|
| `schema_version` | always `1` | 1 |
| `name` | song name, used for output file names | |
| `sample_rate` | the session rate; sources at another rate are resampled | from the stems |
| `pan_law` | `"0db"` or `"-3db"` | `"0db"` |
| `tempo` | BPM or `null`; used by `delay` `note` values and quantise grids | from `init --tempo` or `null` |
| `time_signature` | `[beats, note]` | `[4, 4]` |
| `genre` | text for the report; changes no starting point | `null` |
| `notes` | list of strings | `[]` |
| `target_daw` | `null`, `"logic"`, `"protools"`, `"reaper"`, `"dawproject"`, `"wav"` | `null` |
| `reference` | `{"path": ...}` or `null`; `check` compares against it | `null` |
| `sources` | object: id → `{"path"}` or `{"paths": [left, right]}`, plus `sample_rate`, `channels`, `frames`, `duration_s`, `subtype` | |
| `tracks` | list, see below | |
| `buses` | list, see below | |
| `master` | `{"inserts": [], "gain_db": 0.0, "limiter": {...}}` | limiter on, ceiling -1 dBTP |
| `render` | `{"target_lufs": -16.0, "tail_seconds": 1.0, "mp3": true, "stem_subtype": "FLOAT"}`; `target_lufs` `null` turns normalisation off | |
| `history` | what each command changed, appended by the commands | `[]` |

`master.limiter`: `enabled` (true), `ceiling_dbtp` (-1.0), `release_ms`
(60), `lookahead_ms` (5), `true_peak` (true).

## Track

```js
{"id": "snare-top", "name": "Snare Top", "instrument": "snare_top", "group": "drums", "bus": "drums",
 "clips": [{"source": "snare-top", "source_start": 0.0, "length": 12.0, "position": 0.0,
            "fade_in": 0.002, "fade_out": 0.015, "fade_shape": "linear", "gain_db": 0.0, "name": "Snare Top"}],
 "inserts": [{"type": "highpass", "freq_hz": 120, "order": 2, "reason": "starting point for snare_top (rules.yaml)"}],
 "gain_db": -3.9, "pan": 0.0, "polarity": false, "delay_ms": 0.0,
 "sends": [{"bus": "reverb", "gain_db": -18.0, "tap": "post", "reason": "starting point send for snare_top (rules.yaml)"}],
 "automation": {"gain_db": [[0.0, 0], [31.5, 0], [33.0, 2]], "pan": [[0.0, 0.0], [60.0, 0.3]]},
 "evidence": ["name contains 'snare top'"], "qualifiers": ["top"], "index": null,
 "gain_reason": "starting point: ...", "pan_reason": "..."}
```

| Field | Meaning |
|---|---|
| `id` | lower-case letters, digits and dashes; unique |
| `name` | shown in reports and DAW files |
| `instrument` | one of the instruments below, or `unknown`; selects the starting points and the phase groupings |
| `group` | `drums`, `bass`, `guitars`, `keys`, `vocals`, `other`; used for balance tables |
| `bus` | the bus id it feeds, or `"master"` |
| `clips` | list; everything between clips is silence |
| `inserts` | list, in order of processing |
| `gain_db` | the fader; gain automation is added to it |
| `pan` | -1 hard left, 0 centre, 1 hard right; in the mix, pan automation replaces it |
| `mute`, `solo` | booleans; solo is solo-in-place (a soloed bus lets its tracks through) |
| `polarity` | `true` = inverted |
| `delay_ms` | alignment delay applied before the inserts |
| `advance_ms` | how far the track was moved earlier with `session set --advance-ms` (its clips start that far into the source); informational |
| `shift_ms` | how far the track was moved later on the timeline, in all, with `session set --shift-ms` or by `session init`; the clips' `position` is the edit itself |
| `placement` | from `session init`, for a file that does not span the session: `confidence`, `offset_ms`, `note`, `length_diff_s`, `attacks`, `pitch`, `applied` (`placement.md`) |
| `reason` | why polarity, delay or the start was changed |
| `sends` | list of `{"bus", "gain_db", "tap": "pre"|"post", "reason"}` |
| `automation` | `gain_db`: `[time_s, dB]` points, linear between them, added to the track's `gain_db` (0 = the fader as it stands, 2 = 2 dB above it), so `--gain-db` still moves the whole track; `pan`: `[time_s, -1..1]` points, which replace the track's `pan` |
| `qualifiers`, `index` | from the file name: mic words (in, out, top, bottom, di, amp, L, R, mic1, ...) and the instrument's number; `session init` uses them to group the captures of one instrument and to tell doubled parts apart. A leading track number is not the index |
| `evidence`, `gain_reason`, `pan_reason` | notes written by `session init` and `session set`; the report quotes them, so change them when you change the fader or pan by hand |

Clip fields: `source` (a source id), `source_start`, `length`, `position`
(all seconds; `position` ≥ 0), `fade_in`, `fade_out` (never more than the
clip: the fade-out gets what the fade-in leaves), `fade_shape`
(`linear`, `equal_power`, `smooth`), `gain_db`, `name`. A clip reaching past
the end of its source is padded with silence.

## Bus

```js
{"id": "drums", "name": "Drums", "kind": "group", "bus": "master", "inserts": [], "gain_db": 0.0, "pan": 0.0, "sends": []}
{"id": "reverb", "name": "Reverb", "kind": "fx", "bus": "master", "gain_db": -6.0, "pan": 0.0, "sends": [],
 "inserts": [{"type": "reverb", "size": 0.6, "damping": 0.4, "mix": 1.0, "width": 1.0, "predelay_ms": 20, "reason": "..."}]}
```

`kind` is `group` (collects the tracks routed to it; its fader is the group
fader) or `fx` (a return: it plays what its sends bring in, through its
inserts). `bus` is the parent, or `"master"`. Buses nest; loops are an error.
`session init` creates a group bus for every group with two or more tracks
and one `fx` bus called `reverb`.

## Signal flow

Per track: clips (position, fades, clip gain) → polarity → alignment delay →
inserts, in order → fader (`gain_db` plus gain automation, in dB) → pan (`pan`,
or pan automation instead of it) → its bus.
A `pre` send taps the signal after the inserts, a `post` send after the
fader. Per bus: what arrives (tracks, or sends for an `fx` bus) → inserts →
fader → pan → its parent. Master: sum → master inserts → `gain_db` →
normalise to `render.target_lufs` → limiter → final trim for the ceiling.

## Inserts

Every insert is `{"type": ..., parameters..., "reason": "..."}`; `enabled:
false` switches it off without deleting it. A missing `reason` is a warning,
and `check` flags it.

| Type | Parameters (default; range) |
|---|---|
| `gain` | `gain_db` (0; -120..48) |
| `polarity` | none |
| `delay_align` | `time_ms` (0; -100..100) |
| `highpass` | `freq_hz` (80; 10..2000), `order` (2; 1, 2, 4 = 6, 12, 24 dB/oct) |
| `lowpass` | `freq_hz` (12000; 300..24000), `order` (2) |
| `bell` | `freq_hz` (1000; 20..20000), `gain_db` (0; ±24), `q` (1; 0.1..16) |
| `lowshelf` | `freq_hz` (120; 20..1000), `gain_db` (0; ±24), `q` (0.707; 0.1..4) |
| `highshelf` | `freq_hz` (8000; 1000..20000), `gain_db` (0; ±24), `q` (0.707; 0.1..4) |
| `notch` | `freq_hz` (400; 20..20000), `q` (8; 1..64) |
| `compressor` | `threshold_db` (-18; -80..0), `ratio` (3; 1..40), `attack_ms` (10; 0.05..200), `release_ms` (100; 5..2000), `makeup_db` (0; -24..36) |
| `gate` | `threshold_db` (-50; -120..0), `ratio` (20; 1..100), `attack_ms` (1; 0.05..100), `release_ms` (80; 5..2000) |
| `expander` | `threshold_db` (-40), `ratio` (2; 1.05..8), `attack_ms` (5), `release_ms` (150) |
| `limiter` | `ceiling_dbtp` (-1; -24..-0.1), `release_ms` (60; 5..1000), `lookahead_ms` (5; 0.1..20), `true_peak` (true) |
| `reverb` | `size` (0.6), `damping` (0.4), `mix` (1.0 = wet only, right for a return), `width` (1.0), `predelay_ms` (0; 0..200) |
| `delay` | `time_ms` (250; 1..3000) or `note` (`"1/8"`, `"3/16"`, `"1/8."`, `"1/8t"`; needs a tempo), `feedback` (0.3; 0..0.95), `mix` (1.0) |
| `noise_reduce` | `strength` (0.5; 0..1), `floor_db` (-18; -60..-3) |
| `width` | `amount` (1.2; 0..2.5; above 1 widens); for stereo tracks |
| `plugin` | `format` (`"vst3"` or `"au"`), `path`, `params` (object); optional, and the default mix must not depend on them |

For Butterworth high-pass and low-pass filters, `freq_hz` is the −3 dB point.
There is no built-in de-esser, transient designer or side-chain compressor.

## Instruments

`kick`, `snare`, `snare_top`, `snare_bottom`, `hats`, `tom`, `overheads`,
`ride`, `crash`, `percussion`, `room`, `bass`, `electric_guitar`,
`acoustic_guitar`, `plucked`, `piano`, `organ`, `keys`, `lead_vocals`,
`backing_vocals`, `spoken`, `strings`, `brass`, `fx`, and `unknown` (kept
out of the way; no starting points). There is no lead-versus-rhythm guitar:
both are `electric_guitar`.

## Errors and warnings

Errors stop the command and nothing is written: a missing source file, a bad
number or unknown insert type, a pan outside -1..1, a send to a bus that does
not exist, unsorted automation, a routing or send loop, a duplicate id.
Warnings are advice: an effect or send without a `reason`, polarity and
delay set without a track `reason`, an instrument that is not known, an `fx`
bus no track sends to, a track with no clips, a clip that runs past its
source, a reference file that is not there. `roughmix session validate song`
lists both without changing anything.
