"""The knowledge base: well-formed, honest about provenance, and free of article text."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from roughmix import knowledge, identify

REQUIRED = ("id", "applies_to", "symptom", "measure", "action", "check", "sources", "confidence")


def test_rules_yaml_loads_and_every_rule_is_complete():
    rules = knowledge.load_rules()
    assert rules["version"] == 1
    assert len(rules["rules"]) >= 100
    ids = [r["id"] for r in rules["rules"]]
    assert len(ids) == len(set(ids)), "rule ids are unique"
    for r in rules["rules"]:
        for k in REQUIRED:
            assert r.get(k) not in (None, "", []), (r.get("id"), k)
        assert r["confidence"] in ("high", "medium", "low"), r["id"]
        assert r["sources"], f"{r['id']} has no source"
        assert isinstance(r.get("derived", False), bool)
        # A derived rule operationalises a sourced principle; it still has to point at that principle.
        if r.get("derived") and r["id"] in {"balance-vocal-on-top", "mono-compatibility", "balance-centred-low-end", "eq-highpass-everything-that-does-not-need-bass"}:
            assert r["confidence"] == "low", f"{r['id']}: roughmix's own thresholds are low confidence"


def test_every_source_is_a_known_link_and_no_article_text_is_stored():
    rules = knowledge.load_rules()
    known = set(rules["sources"])
    for r in rules["rules"]:
        for u in r["sources"]:
            assert u in known, f"{r['id']} cites {u}, which is not in the sources list"
    for u, s in rules["sources"].items():
        assert u.startswith("http"), u
        assert len(str(s.get("title", ""))) < 160, "titles are fine; articles are not"
        for k, v in s.items():
            if k in ("note",):
                assert len(str(v)) < 400
    text = Path(rules["_path"]).read_text(encoding="utf-8")
    # A rule is an original note, not a paragraph lifted from an article.
    for r in rules["rules"]:
        words = len(" ".join(str(r[k]) for k in ("symptom", "measure", "action", "check")).split())
        assert words < 300, f"{r['id']} reads like a copied passage ({words} words)"
    assert text.count("<p>") == 0 and text.count("<div") == 0, "no HTML: links only, never page dumps"


def test_the_rules_check_enforces_exist():
    from roughmix.check import check as check_mod
    import inspect

    src = inspect.getsource(check_mod)
    referenced = set(re.findall(r'rule="([a-z0-9-]+)"', src))
    by_id = knowledge.rules_by_id()
    assert referenced, "check refers to rules by id"
    for rid in referenced:
        assert rid in by_id, f"check cites {rid}, which rules.yaml does not define"
        assert by_id[rid]["derived"] is True


def test_starting_points_cover_every_instrument():
    sp = knowledge.StartingPoints()
    for inst in identify.INSTRUMENTS:
        offset, _ = sp.level_offset(inst)
        assert isinstance(offset, float)
        hp = sp.highpass(inst)
        if hp:
            assert 20 <= hp[0] <= 400 and hp[1] in (1, 2, 3, 4), inst
    # Values that published sources give are marked as such; defaults are marked derived.
    assert sp.highpass_origin("overheads") == "rules.yaml" and sp.highpass("overheads")[0] == 90
    assert sp.highpass_origin("percussion") == "rules.yaml" and sp.highpass("percussion")[0] == 240
    assert sp.pan_origin("bass") == "rules.yaml" and sp.pan("bass") == 0.0
    assert sp.send("bass") is None and sp.has_send_rule("bass"), "no reverb on bass is a rule, not an omission"
    assert sp.send("lead_vocals") == -12.0
    assert sp.reverb_return_highpass() == (200.0, 2)


def test_engine_sections_only_name_real_instruments():
    rules = knowledge.load_rules()
    sp = rules["starting_points"]
    for section in ("level_offset_lu", "highpass_hz", "pan", "send_db"):
        for item in sp[section]:
            assert item["applies_to"] in identify.INSTRUMENTS or item["applies_to"] in ("unknown", "reverb_return"), (section, item["applies_to"])
            if not item.get("derived"):
                assert item.get("sources"), f"{section}/{item['applies_to']} claims a source-less value"
    for item in sp["level_offset_lu"]:
        assert item["derived"] is True and item["confidence"] == "low", "the per-instrument balance is roughmix's own"
    assert len(sp["catalog"]) >= 100
    assert len(rules["evaluation"]) >= 10 and all("name" in e and "how" in e for e in rules["evaluation"])
    for key in ("disagreements", "background", "open_questions"):
        assert rules[key], key


def test_starting_points_survive_a_trimmed_rules_file(tmp_path):
    trimmed = tmp_path / "rules.yaml"
    trimmed.write_text("version: 1\nrules: []\nstarting_points: {}\n")
    sp = knowledge.StartingPoints(knowledge.load_rules(trimmed))
    assert sp.level_offset("lead_vocals") == (0.0, False)
    assert sp.highpass("kick") is None and sp.pan("bass") is None and sp.send("bass") is None
    assert sp.reverb_return_highpass() is None
