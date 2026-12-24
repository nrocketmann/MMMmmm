# Vocals

The lead vocal is the element the songwriter listens to first, and in most
songs the one the rest of the mix is built around.

## Level first

- `ride-vocal-level-per-phrase` (high): a riding fader per phrase does what no
  compressor can; one source rode an exposed lead over a range of more than
  12 dB. In roughmix that is `automation: {"gain_db": [[time_s, db], ...]}`
  on the track, linear between points (`session-schema.md`).
- `balance-vocal-on-top` (what `check` enforces): in most songs the lead vocal
  is among the three loudest elements; if it is lower, raise it or lower what
  is above it before adding any effect. Not for instrument-led music, or a
  vocal used deliberately as texture.
- `rec-headroom-for-vocals` (medium): leave room so the vocal can be added
  without limiting.
- `section-based-settings` (high) and `rec-automation-by-section` (medium):
  find the level at a reference point in each section and automate between
  them; the chorus usually wants the vocal up and the cymbals trimmed. If the
  sections are meant to build, automate along that shape instead of
  flattening it.
- Lead-to-backing ratio per section (`evaluation.md`): loudness of the lead
  minus the loudness of everything else; no published target, so keep it
  within about 1.5 dB across sections once a value is chosen.

## Compression

- `vocal-compression-amount` (high): start with a few dB of gain reduction on
  the peaks; even for an obviously compressed effect, about 10 dB on the
  loudest peaks is usually the limit, and the rest is fader ride. One source's
  transparent second stage for an up-front vocal: 3:1, 6-9 dB reduction,
  36 ms release (medium). Another engineer quoted in the same article uses
  20-30 dB; `rules.yaml` `disagreements` records both, and roughmix follows
  the few-dB view.
- `rec-uneven-tracks-get-processors` (high): the essentials are a compressor
  or limiter on bass, a compressor on the lead vocal, gates on kick and
  snare; spare compressors go to the most uneven tracks, guitars and
  background vocals first. Unevenness that is intentional (quiet verses,
  loud choruses) takes automation instead.
- `de-ess-after-compression` (high): de-ess after the compressor and after
  any boost that caused the problem. roughmix has no de-esser; its
  approximation for an exposed lead is a high shelf at 8 kHz or a narrow
  bell on the measured sibilance (the 5-10 kHz excess over the track's
  median) switched on only for the sibilants by automation. Say so in the
  report.
- `rec-vocal-presence-vs-sibilance` (low, the proxy is ours): if the
  sibilance proxy is high, cut narrowly there; if it is low and the vocal
  sits dull, add upper-mid presence.
- `rec-bg-vocals-under-lead` (medium): backing vocals below the lead,
  compressed a little more, air above 9 kHz, reverb but less than the lead. A
  single harmony sits just off centre; several spread across the stage
  (`session init` spreads two or more backing-vocal tracks evenly between
  about 7 and 5 o'clock).

## EQ

Band map (Hz, high): low cut below about 100; boxy 200-400; nasal 800-1500;
penetrating 2000-4000; airy 7000-12000. `rec-vocal-low-mid-by-register`
(medium): a low voice gets a cut at 120-300 Hz, a high voice a small boost
there; 2-3 kHz up or down to suit the timbre. One source brought out breathy
detail on a dull-sounding lead with +7 dB at 14 kHz (medium). roughmix's
high-pass is 90 Hz so a low voice keeps its chest. `duck-midrange-under-vocal`
(high): when the vocal is buried, the fix is often 1-3 dB off the guitars and
pads while the vocal is present, not on the vocal.

## Space

`vocal-reverb-predelay` (medium): pre-delay lets a vocal carry a strong
reverb and still sit on top; short reverbs or early reflections add space
while keeping the voice in front. One source spread a centred vocal with a
short reverb (0.35 s decay) widened. roughmix's starting send is -12 dB to
the shared room; keep it there or below (`reverb-less-than-you-think`, high).

## Timing and pitch

`vocal-pitch-and-timing-with-restraint` (high): correct only clearly wrong
notes and long-note drift, and only partly (one source left 40-70 percent of
the drift); never grid-quantise a vocal. roughmix does neither; if a phrase
is early or late, move it with clips when asked, and measure the offset first.

## In roughmix

```bash
roughmix session set song --track lead-vox --gain-db -1 --relative
roughmix session set song --track lead-vox --insert '{"type": "compressor", "threshold_db": -22, "ratio": 3, "attack_ms": 8, "release_ms": 80, "makeup_db": 3, "reason": "lead vocal level wanders (loudness range 9 LU in inspect.json); vocal-compression-amount"}'
```

Automation in `session.json`:

```js
"automation": {"gain_db": [[0.0, -2], [31.5, -2], [33.0, 0], [64.0, 0], [65.5, -2]]}   // chorus up 2 dB
```

Evidence: `check.json` `balance.tracks[]` for the vocal's rank and distance
from the starting point, the `vocal_buried` flag if it fell out of the top
three, and the short-term loudness plot for the ride.
