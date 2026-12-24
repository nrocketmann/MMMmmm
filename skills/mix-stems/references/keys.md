# Keys, pianos, synths and percussion

## Piano and keyboards

- `rec-keys-hpf-120hz` (high): gently roll off below 120 Hz so the keyboard's
  low end stops clashing with the bass and kick, add a shelf above 6 kHz for
  key attack and some 2-3 kHz for presence. The goal: kick and bass dominate
  the sub-120 Hz band of the mix. Not for a solo piano or a piano-led group
  with no bass.
- Starting points: piano 9 LU under the vocal, high-pass 120 Hz (high); keys
  (synths) 9 under, 120 Hz (high); organ 10 under, 80 Hz (low confidence,
  ours). The piano note in `rules.yaml`: 120 Hz is for pop mixes where the
  piano sits above the bass; use 40 Hz for a solo or jazz piano.
- Pan (`pan-low-end-centre-modest-width`, high): keep a stereo piano narrower
  than hard left to hard right, one channel to one side and the other just
  past centre. Low keys near centre (11 or 1 o'clock), high keys to one side
  (7 or 5 o'clock), so the piano's low frequencies stay centred (medium).
- `rec-lr-balance-level-and-motion` (high): each side of the mix should carry
  comparable level and activity (within about 1 dB, our threshold). A piano
  or keyboard is often the part that unbalances a side; check
  `check.json` `stereo.channel_balance_db` after panning it.
- Two tracks both identified as `keys` go to about 7 and 5 o'clock and
  several are spread evenly between those positions (`session init` does
  it); a single one stays where its starting point puts it.

## Pads and synths under a vocal

- `give-each-instrument-its-own-bands` (high): decide who owns each band. A
  pad or a wide synth covers the whole spectrum; shave off the unused
  extremes at both ends (take the top off pads and reinforcement layers) and
  add a narrow low-mid cut where needed.
- `duck-midrange-under-vocal` (high): duck the pads 1-3 dB while the vocal is
  present, by fader automation in roughmix.
- `rec-decide-in-context` (medium): accept a change only if the in-mix
  number moved the intended way; otherwise revert it. A pad that sounds
  right soloed is not evidence.

## Organ, strings, brass, other

Starting points, all roughmix's own and low confidence: strings 10 LU under
the vocal, high-pass 60 Hz; brass 10 under, 80 Hz; plucked instruments
(ukulele, banjo, mandolin) 9 under, 80 Hz; FX and foley 12 under, 100 Hz.
A featured soloist (a brass or string lead) is a lead instrument: near
centre, just short of 12 o'clock (medium). `session init` names these from
the file name (`strings`, `violin`, `trumpet`, `sax`, `banjo`, ...) and from
the sound where the name is vague; check `confidence` and `evidence` before
trusting either.

## Percussion

`rec-percussion-hpf-240hz` (high): roll off below 240 Hz and add 5-7 kHz
(around 10 kHz for shakers); a lone tambourine sits near centre (about 11 or
1 o'clock); route percussion through the room reverb; treat congas and hand
drums like toms (find the resonance, cut or boost it, then add low end for
body or upper mids for attack). Not for hand drums with low fundamentals
(congas, djembe): keep their body. Starting point: 9 LU under the vocal,
high-pass 240 Hz (high). Where percussion sat behind programmed drums, one
source brought it forward with a few dB of low shelf around 950 Hz (medium).

## In roughmix

```bash
roughmix rules --starting-points piano,keys,organ,percussion --limit 0
roughmix session set song --track piano --pan 0.3
roughmix session set song --track pad --insert '{"type": "highshelf", "freq_hz": 8000, "gain_db": -4, "q": 0.707, "reason": "pad top end covers the cymbals and vocal air; give-each-instrument-its-own-bands"}'
roughmix session set song --track shaker --insert '{"type": "bell", "freq_hz": 6000, "gain_db": 3, "q": 1.0, "reason": "rec-percussion-hpf-240hz: 5-7 kHz for cut"}'
```

Evidence: `check.json` `spectrum.band_owners` (does the pad hold bands the
vocal or cymbals should own?), `balance.tracks[]`, and `stereo.channel_balance_db`.
