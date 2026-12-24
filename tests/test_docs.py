"""The skill's documentation must stay true to the tool and the knowledge base.

Every rule id a reference cites has to exist in rules.yaml, every command it
shows has to be accepted by the real parser, and SKILL.md has to stay short
enough to load whole. Documentation that drifts from the code is how an agent
ends up running commands that do not exist.
"""

import re
import shlex
from pathlib import Path

import pytest
import yaml

from roughmix.cli import build_parser

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills" / "mix-stems"
SKILL_MD = SKILL / "SKILL.md"
DOCS = [SKILL_MD, *sorted((SKILL / "references").glob("*.md")), ROOT / "AGENTS.md"]

# Hyphenated tokens in the docs that are not rule ids: command-line flags come from the parser;
# the rest are track ids used in examples, file names and search words.
NOT_RULES = {
    SKILL.name, "kick-bass", "singer-songwriter", "other-track",         # the skill folder; words given to `roughmix rules`
    "lead-vox", "snare-top", "snare-bottom", "kick-in", "kick-out", "bass-di",
    "gtr-1", "gtr-di", "gtr-mic", "ac-gtr", "tom-1", "tom-2", "snare-bottom",  # example track ids
    *(p.stem for p in (SKILL / "references").glob("*.md")),               # reference file names
}


def _rule_ids() -> set[str]:
    data = yaml.safe_load((ROOT / "knowledge" / "rules.yaml").read_text())
    return {r["id"] for r in data["rules"]}


def _flags() -> set[str]:
    flags: set[str] = set()

    def walk(p):
        for a in p._actions:
            flags.update(o.lstrip("-").replace("_", "-") for o in a.option_strings)
            for sub in getattr(a, "choices", {}).values() if a.__class__.__name__ == "_SubParsersAction" else ():
                walk(sub)
    walk(build_parser())
    return flags


def test_skill_stays_under_500_lines():
    assert len(SKILL_MD.read_text().splitlines()) < 500


def test_every_reference_file_is_listed_and_every_listed_file_exists():
    listed = {Path(p).name for p in re.findall(r"references/([a-z-]+\.md)", SKILL_MD.read_text())}
    present = {p.name for p in (SKILL / "references").glob("*.md")}
    assert listed == present, f"listed but missing: {listed - present}; present but not listed: {present - listed}"
    # Reference files named in running text ("see `balance.md`") have to exist; `report.md` is an output, not a reference.
    for doc in (SKILL_MD, *sorted((SKILL / "references").glob("*.md"))):
        for name in re.findall(r"`([a-z-]+\.md)`", doc.read_text()):
            if name != "report.md":
                assert (SKILL / "references" / name).exists(), f"{doc.name} points at {name}, which does not exist"


def test_every_cited_rule_exists():
    ids, flags = _rule_ids(), _flags()
    cited = set()
    for doc in DOCS:
        for span in re.findall(r"`([^`\n]+)`", doc.read_text()):
            for tok in re.findall(r"\b[a-z][a-z0-9]*(?:-[a-z0-9]+)+\b", span):
                if tok in flags or tok in NOT_RULES:
                    continue
                cited.add(tok)
                assert tok in ids, f"{doc.name} cites `{tok}`, which is not a rule in knowledge/rules.yaml"
    # The reference set is meant to cover the knowledge base; a rule nobody cites is a rule an agent will not find.
    missing = sorted(ids - cited)
    assert not missing, f"rules no document cites: {missing}"


def _commands(doc: Path):
    """(line, command) for every roughmix command in fenced blocks, and inline spans that look complete."""
    in_fence, buf, buf_ln = False, "", 0
    for ln, line in enumerate(doc.read_text().splitlines(), 1):
        if line.strip().startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence:
            if line.rstrip().endswith("\\"):
                buf, buf_ln = (buf + " " + line.rstrip()[:-1]).strip(), buf_ln or ln
                continue
            if buf:
                yield buf_ln, buf + " " + line
                buf, buf_ln = "", 0
                continue
            for part in re.split(r"&&|;\s*(?=roughmix)", line):
                if part.strip().startswith("roughmix "):
                    yield ln, part.strip()
        else:
            for span in re.findall(r"`(roughmix [^`\n]+)`", line):
                for part in re.split(r"&&", span):
                    if len(shlex.split(part, comments=True)) >= 4:
                        yield ln, part.strip()


def test_every_documented_command_is_accepted_by_the_parser():
    parser = build_parser()
    checked = 0
    for doc in DOCS:
        for ln, cmd in _commands(doc):
            checked += 1
            try:
                parser.parse_args(shlex.split(re.sub(r"\s*\[[^\]]*\]", "", cmd), comments=True)[1:])  # drop "[optional]" groups
            except SystemExit:
                pytest.fail(f"{doc.name}:{ln}: the parser rejects `{cmd}`")
    assert checked > 40, "the docs stopped showing commands"
