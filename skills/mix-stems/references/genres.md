# Genres

`rules.yaml` has no genre section: the sources are pop, rock and
singer-songwriter sessions, with notes on jazz, electronic and hip-hop where
they differ. Genre knowledge in roughmix is therefore a list of places where
a general rule bends. Where a genre is not covered at all (metal, country,
classical, most folk traditions), the general rules apply unchanged and the
reference track decides the rest (`reference-compare-loudness-matched`, high).

`session init --genre pop` records the genre for the report. It changes no
starting point.

## Pop, rock, dance

- Build order: rhythm section first (`balance-rhythm-section-first`, high).- Build order: rhythm section first (`balance-rhythm-section-first`, high).
- The kit: close mics first for rock, adding only enough overheads to make the
  cymbals right; more overhead and less close mic for jazz or indie
  (`rules.yaml` `disagreements`; `build-from-overheads`, high, is the other
  view).
- Compression: heavy is fine where aggression is wanted; another view in the
  same article keeps it to a few dB (`disagreements`). Guitar 4:1 to 10:1 when
  the raw track is not already compressed; a snare that shrinks in dense
  guitars takes heavy compression to get its sustain back
  (`snare-sustain-in-dense-rock`, medium).
- Reverb: less than feels right in modern pop and rock (`reverb-less-than-you-think`,
  high); several purpose-specific spaces is the other view.
- The vocal: the lyric usually dominates, so the backing is carved, ducked or
  shelved to keep it intelligible (`duck-midrange-under-vocal`, high). The
  other view, for band material, keeps the backing strong and only tones some
  instruments down when the vocal returns.
- Sections: top end added to kick and snare in the chorus, cymbal layers
  trimmed 2-6 kHz there, bass up a couple of dB (`section-based-settings`,
  high).
- Keys: high-pass 120 Hz, the pop setting (`rec-keys-hpf-120hz`, high).
- Acoustic-led songs: the acoustic spread wide (doubled) and electric rhythm
  guitars near centre; an acoustic-only song keeps it nearer centre (medium).
- Doubles and layers are fair game provided nothing registers as artificial
  (`double-tracks-for-width`, high; `disagreements`).

## Singer-songwriter, acoustic, folk

- Build around the lead vocal; a small acoustic ensemble gets all instruments
  near the same level, then tweaks (`balance-rhythm-section-first`, avoid).
- The acoustic guitar keeps more low end (lower the 80 Hz starting point);
  a solo piano uses 40 Hz instead of 120 Hz.
- Few-mic kits: the overheads are the low end, so no 90 Hz high-pass
  (`rec-overheads-hpf-90hz-and-1k-cut`, avoid), and bleed is part of the
  sound (`rec-gate-kick-snare-bleed`, avoid).
- The sources' "natural" view suits it: a few dB on tracks, little or no bus
  compression, hardly any automation once the arrangement is right
  (`disagreements`).
- The vocal keeps its expressive pitch and timing; never grid-quantise it
  (`vocal-pitch-and-timing-with-restraint`, high); a low voice gets a cut at
  120-300 Hz and the other way round (`rec-vocal-low-mid-by-register`,
  medium, where the sources disagree).
- A live sound as an honest document: no samples or added doubles
  (`double-tracks-for-width`, avoid; `programmed-drums-need-performance` does
  not apply).

## Jazz

- Overhead-led kit with more overhead and less close mic; a few-mic jazz
  setup keeps its overhead low end (`disagreements`;
  `rec-overheads-hpf-90hz-and-1k-cut`, avoid).
- Piano at 40 Hz instead of 120 Hz (`rules.yaml` starting points, piano).
- No bus compression, or only a little peak limiting (`disagreements`;
  `rec-mixbus-2to1-light`, avoid for dynamic jazz).

## Hip-hop, electronic, dance

- The sub is an instrument: keep it and make room for it
  (`eq-highpass-everything-that-does-not-need-bass`, avoid); the bass
  high-pass at 50 Hz does not apply to sub-bass or 808-style parts
  (`rec-bass-hpf-50hz`, avoid).
- `check` notes `heavy_sub` when more than about 12 percent of the energy is
  under 60 Hz. In these styles that is expected; confirm it is the kick or
  the bass and not an unfiltered pad (`spectrum.band_owners`).
- Mono matters (phones, clubs): pull the overheads in from hard left and right
  to about 8 and 4 o'clock (`disagreements`: overhead panning width) and read
  `stereo.mono_loss_db_by_band`.
- Programmed and looped drums take no drum-room reverb
  (`rec-drum-room-send-ordering`, avoid) and need performance: different
  patterns per section and fills into the changes
  (`programmed-drums-need-performance`, medium). Layered loops are either
  sliced and aligned to the programmed hits or high-passed, the common
  practice (`layered-hits-align-or-separate`; `disagreements`).
- A low-mid-heavy bass synth against a low voice piles up in 100-500 Hz (the
  catalog; see `bass.md`).

## Lo-fi and deliberately dark styles

The clarity recipe does not apply (`clarity-lowmid-cut-plus-wide-air-boost`,
avoid); so do not brighten toward a reference that is meant to be dark.

## What to do with all this

1. Take the genre from what the user says and what the stems look like, and
   record it: `roughmix session set song --genre "singer-songwriter"`. If you
   are unsure, leave it unset rather than guess.
2. Apply the bends above as `avoid_when` checks on each rule you use: the
   `roughmix rules` output prints `avoid_when` with every rule; read it.
3. Ask for a reference track in the style when none is given, and compare the
   broad picture only (`balance.md`).
