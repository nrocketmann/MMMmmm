# AGENTS.md

**roughmix** turns a folder of raw stems into a rough mix that a musician can
listen to and revise by saying what is wrong with it. It is a preview that
saves an engineer's time, never a replacement for one.

## Mixing someone's stems

```bash
uv sync                     # needs uv; Python 3.12 or newer
uv run roughmix doctor      # must print "ok": true
```

Follow `skills/mix-stems/SKILL.md` and open its references as needed.
To install it, copy or symlink `skills/mix-stems/` into your agent's skills
folder. For optional guidance, use `uv run roughmix rules <words>`.
Do not read `knowledge/rules.yaml` whole.

The stems are read-only. Work in a song folder outside the stems folder.

## For contributors

- `uv run pytest` runs the whole suite (about a minute). It covers the render
  chain against plain sums, slicing, phase, loudness, the CLI, the exporters
  (schema validation, independent read-back, and playing the exported files
  the way a DAW would), the knowledge base and the skill's documentation.
- Layout: `src/roughmix/{analyze,edit,render,export,check}`, `cli.py` on top;
  `knowledge/rules.yaml` (original notes with source links only; no article
  text, ever); `skills/mix-stems/`; `tests/`; `practice/` (manifest and logs
  only, never audio).
- `python scripts/export_test.py <dest>` builds a three-tone session for
  whoever can open a DAW to check the exports feature by feature.
- `src/roughmix/analyze/placement.py` finds where a stem of another length
  than the rest starts (attacks and pitch against the rest of the folder);
  `tests/test_placement.py` builds the song it is measured on.
- `python scripts/compare_published.py <song> <published mix>` compares a
  practice mix with the published mix of the same song at equal loudness
  (`practice/README.md`).
- When a practice mix exposes a mistake, fix the skill or the tool, not just
  that mix, and note it in `practice/log.md`.
- Licence: GPL-3.0-or-later (the audio engine builds on pedalboard, which is
  GPLv3). Cambridge-MT material is for educational use only and is never
  committed, demonstrated or used without the artist's permission.
