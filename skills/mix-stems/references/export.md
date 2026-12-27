# Export: what each DAW file carries

`roughmix export song` writes `song/daw/`:

```
daw/
  processed/   <song>.aaf, <song>.dawproject, <song>.RPP, audio/*.wav, README.txt
  edited/      the same four things
  export.json  every number the files were built from, and the notes
```

Options: `--daws aaf,dawproject,reaper` (default all three), `--versions
processed,edited` (default both), `--bit-depth 24` (default, PCM) or `32`
(float), `--out`.

## The two versions

| | `processed` | `edited` |
|---|---|---|
| Audio | every insert rendered in; polarity and alignment delays applied; clip fades baked in | the cut only, no effects; no fades in the audio |
| Fades | baked (they happened before the effects, so no DAW could redo them) | live DAW fades, adjustable |
| Fader, pan | live | live |
| Gain automation | live; its points include the fader, because in a DAW they replace it | the same |
| Pan automation | not carried | not carried |
| Sends | none live; each is rendered into its return track's audio and listed (`export.json` `tracks[].sends_baked`, `README.txt`) | none |
| FX returns | one track per `fx` bus, holding the rendered wet signal | none |
| Group buses | live (REAPER folders, DAWproject submix channels; AAF: no buses, the group fader is folded into the tracks) | live |
| Master fader | the loudness gain, so the session sums to the level of `mix.wav` | set so the raw sum peaks at -1 dBTP; not the loudness of `mix.wav` |
| Master and group effects, limiter | not in the session (they are in `mix.wav`) | none exist |

Why sends are not live: the return already plays the wet signal roughmix
rendered, and roughmix's reverb is not a plugin the DAW can load. A live send
on top of it would add the dry signal twice. An engineer who wants the sends
live clears the return's audio, inserts the effect described on the return
line of `README.txt`, and recreates the listed sends.

## The WAVs always work

`audio/` holds one aligned WAV per track (and one per return in `processed`),
all starting at 0:00. If no session file opens, importing every file at 0:00
gives the same tracks with the same timing. A sliced drum track is one track
with many clips, never a track per hit.

## What is verified, and how

| Format | Read back with | Not verified |
|---|---|---|
| DAWproject | the official `Project.xsd` and `MetaData.xsd` (MIT, Bitwig), on every file the tests write | opening in Bitwig, Studio One or Cubase |
| REAPER `.RPP` | REAPER's own parser (WDL `rppxml`), in the tests | opening in REAPER |
| AAF | `pyaaf2` read-back and OpenTimelineIO's AAF adapter; Avid's own definitions used for dissolve, gain, pan | opening in Logic or Pro Tools |
| playing the session like a DAW | a test sums the exported WAVs as the session files describe (clips, fades, fader or automation, pan, master) and requires the result to match the engine's `mix.wav` below -90 dBFS | the three DAWs' own playback |

Honest status: nothing here has been opened in a DAW yet. The AAF fade
geometry (CutPoint takes its frames from the start of the following clip)
follows Avid's sample and the OTIO reader, not a Logic test. `scripts/export_test.py`
builds a three-tone session (two clips with fades on one track, a fader
level, hard pans) whose `CHECKLIST.txt` says what to listen for in each
format; whoever can open a DAW should run it before promising anything.

AAF specifics, reported in `export.json` `versions.processed.notes[]` when
they apply: group faders are folded into track faders (no buses in AAF),
overlapping clips on one track are trimmed (an AAF track cannot hold
overlapping regions), and the return is a plain track.

## Determinism

The same session exports byte-identical files: no timestamps in the AAF, the
zip or the WAVs (the WAV `PEAK` chunk is stripped). A diff between two
export folders is therefore a real difference, worth saying when handing
files to an engineer.

## Before you promise a DAW anything

1. `roughmix doctor` lists `daws_found` on this machine; tell the user which
   file to open for theirs:
   - `aaf`: Logic Pro (File > Import > AAF, or File > Open; Logic needs
     *Enable Complete Features* ticked under Logic Pro > Preferences >
     Advanced), Pro Tools, Media Composer. Apple's guide says an AAF brings
     in the tracks, their positions and volume automation; fades and pan are
     not mentioned, so check those first.
   - `dawproject`: Bitwig Studio (5.0.9 or later), Studio One (6.5 or later),
     Cubase (14 or later). Logic, Pro Tools and REAPER do not import it.
   - `RPP`: REAPER.
   - Nothing (GarageBand, Ableton Live): the WAVs from `audio/`, all at 0:00.
   The Logic and DAWproject entries were read from the vendors' pages on
   2026-12-23; the others are from memory. Confirm in the DAW's own
   documentation before promising.
2. Read `export.json` `versions.<version>.notes` and repeat what is not
   carried: group and master effects, the limiter (the session peaks at
   `peak_dbtp_in_daw` without it), live sends, pan automation.
3. Hand over `daw/processed/` for a session that sounds like `mix.wav`, or
   `daw/edited/` for an engineer who wants to start from the cut. Either way
   the `README.txt` in that folder states the numbers.
