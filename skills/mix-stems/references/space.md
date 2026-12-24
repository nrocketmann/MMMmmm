# Space: reverb, delay, width, panning

`reverb-less-than-you-think` (high) is the rule with the least exceptions.
Reverb hides problems and makes a rough mix sound more finished than it is;
a songwriter needs to hear the problems. Start with less than feels right.

## The reverb return

`session init` creates one `fx` bus called `reverb` with a medium room, a
high-pass and a -6 dB fader, and gives a few instruments a small send (see the
table below). Three published numbers shape it:

- High-pass the return around 200 Hz (`reverb-low-cut-no-bass`, high): nothing
  below the vocal's chest needs reverb, and the low end of a reverb is mud.
- Wet share around 20 percent for a mix overall (one source, high): that is
  the send level you are aiming at, not the return's `mix` (the return is
  wet-only: `mix: 1.0`).
- Set the return 3-4 dB below the level that seems right (high): reverb grows
  on you; the measurement does not.

Change the return, not every send, when everything is too wet:

```bash
roughmix session set song --bus-gain reverb=-10
```

Add a different reverb (a plate for the snare, a short room for the vocal) as a
second `fx` bus in `session.json`, with its own insert, and send to it by id.

## Who gets what

The starting points (medium confidence unless noted; `roughmix rules
--starting-points lead_vocals,snare_top,acoustic_guitar --limit 0`):

| Instrument | Send (dB) | Why |
|---|---|---|
| lead_vocals | -12 | a little room; plates and delays are the vocal's own decision |
| backing_vocals | -14 | less than the lead (`rec-bg-vocals-under-lead`, medium) |
| acoustic_guitar | -16 | more than the electric guitars |
| electric_guitar | -20 | a low room, if any |
| snare_top | -18 | the snare often gets its own reverb (`rec-drum-room-send-ordering`, medium) |
| bass, kick | none | no reverb on bass or kick (`reverb-low-cut-no-bass`, high) |

`vocal-reverb-predelay` (medium): use pre-delay on the vocal so the
consonants stay in front of the reverb (`predelay_ms` on the `reverb`
insert). One source spread a centred vocal with a short reverb (0.35 s
decay, image widened).

## Delay and width

- `delays-for-width-without-wash` (high): a delay gives width without the
  wash of a reverb. Eighth-note ping-pong on drum loops, 3/16 on vocals and
  guitars in the sources. roughmix's `delay` insert takes `note` ("3/16") when
  the session has a tempo, else `time_ms`; as a return bus it is the cleaner
  route (`mix: 1.0`, a send).
- `double-tracks-for-width` (high): two takes, panned apart, beat any stereo
  effect. `session init` spreads two or more guitars, acoustic guitars,
  backing-vocal tracks or keyboard tracks: two to about 7 and 5 o'clock,
  several evenly between those positions, with every mic of one instrument on
  the same side; a single part stays where its starting point puts it.
- Micro-pitch-shifted delays of 20-50 ms are a published widener; roughmix's
  `width` insert (`amount` above 1 widens) is the approximation. Use it on a
  stereo bus, never on a mono track, and check mono.
- `pan-low-end-centre-modest-width` (high): bass, kick and lead vocal centred;
  modest width for the rest; `res-unmask-by-panning` (medium): two instruments
  in one band can be separated by pan instead of EQ.

## Mono

Every effect return has to survive mono (`check-mono-sum`, high;
`rec-mono-fold-down-check`, high; `mono-compatibility`, what `check` enforces).
`check.json` `stereo.mono_loss_db_by_band` and `mono_loss_db_worst` say which
band loses what; a return that loses more than about 3 dB in a band is too
wide or out of polarity there. Fix the return, not the mix.

## In roughmix

```js
// in "buses": a second return, a plate for the snare
{"id": "plate", "name": "Snare Plate", "kind": "fx", "bus": "master", "gain_db": -10, "pan": 0, "sends": [],
 "inserts": [{"type": "reverb", "size": 0.8, "damping": 0.6, "mix": 1.0, "width": 1.0, "predelay_ms": 15, "reason": "snare plate"}]}
// on the snare track
"sends": [{"bus": "plate", "gain_db": -14, "tap": "post", "reason": "snare gets its own reverb"}]
```

(`session.json` tolerates `//` comments and trailing commas, so an agent can
paste snippets like this straight in.) `tap` is `post` (after the fader) or
`pre` (after inserts, before the fader). In the DAW export the return is a
track carrying its rendered wet signal and no send is live; every send is
listed in `export.json` (`tracks[].sends_baked`) and in the session's
`README.txt`, so an engineer can rebuild them (see `export.md`).
