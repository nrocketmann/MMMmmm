"""Keep the skill small and verify the references, rules and CLI examples it uses."""

import re
import shlex
from pathlib import Path

import pytest

from roughmix import knowledge
from roughmix.cli import build_parser

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills" / "mix-stems"
SKILL_MD = SKILL / "SKILL.md"
DOCS = [SKILL_MD, *sorted((SKILL / "references").glob("*.md")), ROOT / "AGENTS.md"]


def test_skill_entrypoint_stays_concise():
    assert len(SKILL_MD.read_text().split()) <= 900


def test_every_reference_file_is_listed_and_every_listed_file_exists():
    listed = {Path(p).name for p in re.findall(r"references/([a-z-]+\.md)", SKILL_MD.read_text())}
    present = {p.name for p in (SKILL / "references").glob("*.md")}
    assert listed == present, f"listed but missing: {listed - present}; present but not listed: {present - listed}"
    # References can also name each other. report.md is generated for each song.
    for doc in (SKILL_MD, *sorted((SKILL / "references").glob("*.md"))):
        for name in re.findall(r"`([a-z-]+\.md)`", doc.read_text()):
            if name != "report.md":
                assert (SKILL / "references" / name).exists(), f"{doc.name} points at {name}, which does not exist"


def test_every_cited_rule_exists():
    ids = knowledge.rules_by_id()
    for doc in DOCS:
        # Standalone rule IDs in prose. Command-line --id examples are checked below.
        for rid in re.findall(r"`([a-z][a-z0-9]*(?:-[a-z0-9]+)+)`", doc.read_text()):
            if rid != SKILL.name:
                assert rid in ids, f"{doc.name} cites unknown rule {rid}"


def _commands(doc: Path):
    """(line, command) for roughmix commands in fenced blocks and inline examples."""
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
                    yield ln, part.strip()


def test_every_documented_command_is_accepted_by_the_parser():
    parser = build_parser()
    checked = set()
    for doc in DOCS:
        for ln, cmd in _commands(doc):
            try:
                args = parser.parse_args(shlex.split(cmd, comments=True)[1:])
            except SystemExit:
                pytest.fail(f"{doc.name}:{ln}: the parser rejects `{cmd}`")
            if args.command == "rules":
                for rid in args.id or []:
                    assert rid in knowledge.rules_by_id(), f"{doc.name}:{ln}: unknown rule {rid}"
            if doc == SKILL_MD:
                checked.add(args.command)
    assert {"session", "inspect", "check", "report"} <= checked
