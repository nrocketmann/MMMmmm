"""Access to knowledge/rules.yaml: the measured mixing rules and starting points.

The file lives at the repository root so agents read it in place; a wheel build
copies it next to the code. Rules carry source links and a confidence level.
Starting points are defaults to begin from and then verify, never targets.
"""

from __future__ import annotations

import math
import os
from functools import lru_cache
from pathlib import Path

import yaml


class RulesError(Exception):
    pass


def rules_path() -> Path:
    """Prefer the repo-root copy (editable install), fall back to the packaged copy."""
    here = Path(__file__).resolve()
    candidates = [here.parents[2] / "knowledge" / "rules.yaml", here.parent / "knowledge" / "rules.yaml"]
    for c in candidates:
        if c.is_file():
            return c
    raise RulesError(f"knowledge/rules.yaml not found (looked in {', '.join(str(c) for c in candidates)})")


@lru_cache(maxsize=1)
def load_rules(path: str | os.PathLike | None = None) -> dict:
    """Parsed rules.yaml. Raises RulesError with a helpful message when it is missing or malformed."""
    p = Path(path) if path else rules_path()
    try:
        data = yaml.safe_load(p.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise RulesError(f"rules file not found: {p}") from None
    except yaml.YAMLError as e:
        raise RulesError(f"rules file {p} is not valid YAML: {e}") from e
    if not isinstance(data, dict):
        raise RulesError(f"rules file {p} must contain a mapping")
    data.setdefault("rules", [])
    data.setdefault("starting_points", {})
    data.setdefault("sources", {})
    data["_path"] = str(p)
    return data


def rules_by_id(path: str | os.PathLike | None = None) -> dict[str, dict]:
    return {r["id"]: r for r in load_rules(path)["rules"]}


def _to_float(v, default):
    try:
        f = float(v)
        return f if math.isfinite(f) else default
    except (TypeError, ValueError):
        return default


# Fallbacks when a starting point is absent from the file. These are deliberately
# conservative and exist only so `session init --crude` works on a trimmed rules file.
_LEVEL_FALLBACK = {
    "lead_vocals": 0.0, "backing_vocals": -7.0, "kick": -2.0, "snare": -2.0, "snare_top": -2.0, "snare_bottom": -5.0,
    "bass": -3.0, "overheads": -7.0, "hats": -9.0, "tom": -7.0, "ride": -10.0, "crash": -10.0, "percussion": -9.0,
    "room": -10.0, "electric_guitar": -8.0, "acoustic_guitar": -8.0, "plucked": -9.0, "piano": -9.0, "organ": -10.0,
    "keys": -9.0, "strings": -10.0, "brass": -10.0, "spoken": 0.0, "fx": -12.0, "unknown": -9.0,
}


class StartingPoints:
    """Lookup of per-instrument defaults from rules.yaml, with sane fallbacks.

    Every getter says whether the value comes from rules.yaml or from the
    built-in fallback, so the session can say so in its reasons.
    """

    def __list(self, key: str) -> list[dict]:
        v = (self.rules.get("starting_points") or {}).get(key)
        return v if isinstance(v, list) else []

    def __init__(self, rules: dict | None = None):
        self.rules = rules or load_rules()
        sp = self.rules.get("starting_points", {}) or {}
        self._levels: dict[str, float] = dict(_LEVEL_FALLBACK)
        self._hp: dict[str, tuple[float, int]] = {}
        self._pan: dict[str, float] = {}
        self._sends: dict[str, float | None] = {}
        self._hp_sourced: set[str] = set()
        self._pan_sourced: set[str] = set()
        self.base_lufs = _to_float(sp.get("reference", {}).get("stem_lufs", -20.0), -20.0)
        self._levels_from_rules: set[str] = set()
        for item in self.__list("level_offset_lu"):
            if item.get("applies_to"):
                self._levels[item["applies_to"]] = _to_float(item.get("value"), 0.0)
                self._levels_from_rules.add(item["applies_to"])
        for item in self.__list("highpass_hz"):
            if not item.get("applies_to"):
                continue
            hp = item.get("value")
            if isinstance(hp, dict):
                self._hp[item["applies_to"]] = (_to_float(hp.get("freq_hz"), 80.0), int(_to_float(hp.get("order"), 2)))
            else:
                self._hp[item["applies_to"]] = (_to_float(hp, 80.0), int(_to_float(item.get("order"), 2)))
            if not item.get("derived") and item.get("sources"):
                self._hp_sourced.add(item["applies_to"])
        for item in self.__list("pan"):
            if item.get("applies_to"):
                self._pan[item["applies_to"]] = _to_float(item.get("value"), 0.0)
                if not item.get("derived") and item.get("sources"):
                    self._pan_sourced.add(item["applies_to"])
        for item in self.__list("send_db"):
            if item.get("applies_to"):
                v = item.get("value")
                self._sends[item["applies_to"]] = None if v is None else _to_float(v, -18.0)

    @staticmethod
    def _origin(sourced: bool) -> str:
        return "rules.yaml" if sourced else "roughmix default"

    def level_offset(self, instrument: str) -> tuple[float, bool]:
        """(offset in LU relative to the lead vocal, from_rules?)."""
        if instrument in self._levels_from_rules:
            return self._levels[instrument], True
        return self._levels.get(instrument, -9.0), False

    def highpass(self, instrument: str) -> tuple[float, int] | None:
        return self._hp.get(instrument)

    def highpass_origin(self, instrument: str) -> str:
        return self._origin(instrument in self._hp_sourced)

    def pan(self, instrument: str) -> float | None:
        return self._pan.get(instrument)

    def pan_origin(self, instrument: str) -> str:
        return self._origin(instrument in self._pan_sourced)

    def send(self, instrument: str) -> float | None:
        """Default reverb send in dB for the instrument, or None for 'no send' (also when nothing is defined)."""
        return self._sends.get(instrument)

    def has_send_rule(self, instrument: str) -> bool:
        return instrument in self._sends

    def reverb_return_highpass(self) -> tuple[float, int] | None:
        v = (self.rules.get("starting_points") or {}).get("reverb_return", {}).get("highpass_hz")
        if isinstance(v, dict):
            return (_to_float(v.get("freq_hz"), 200.0), int(_to_float(v.get("order"), 2)))
        return None
