# Practice

Practice mixes live here as a **manifest and a log, never as audio**. The
material comes from Cambridge-MT's multitrack library, which is free for
educational use only: do not commit it, do not put it in a demo, and do not
use a mix of it in a portfolio without the artist's permission. Training an AI
model on it needs a licence from the contributors, and research use has not
been agreed with them (https://cambridge-mt.com/ms/mtk-faq). Download it
into a folder outside this repository when you need it, and delete it after.

- `manifest.yaml`: the practice projects, in order, and what each one is for.
- `log.md`: one entry per pass: what the mix got wrong, and what changed in
  the skill or the tool because of it.

## The loop

1. Mix the project with only the skill files, as a new user's agent would.
2. `roughmix check`, and a comparison with the published mix at equal
   loudness: `uv run python scripts/compare_published.py <song> <published mix>`
   finds where the excerpt sits in the published file and prints balance by
   group, the largest band differences, width and dynamics. A published mix
   is one good answer: read the numbers, do not tune to them.
3. List the three largest differences and decide for each: a mistake, or a
   matter of taste.
4. For each mistake, fix the skill or the tool, not just that mix. Note the
   change in `log.md`.
5. Re-run the earlier projects to confirm nothing got worse.

The published mix is one good answer, not the correct one. Do not tune the
skills to copy it; stop when a pass produces only taste differences.

A **cold test** is part of this: give a fresh agent session nothing but the
repository and a stems folder, watch where it gets stuck, and fix the
instructions.
