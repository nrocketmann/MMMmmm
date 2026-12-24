"""REAPER project files (.rpp).

A .rpp is plain text: a tree of ``<NAME ...`` / ``>`` blocks with ``KEY value``
lines. REAPER fills in anything missing, so only the keys that carry the mix
are written: tracks, folders, items with fades, fader, pan, volume
envelopes, tempo. No sends: an FX return carries its rendered audio, and a live
receive on top of it would double the dry signal. Audio paths are relative to
the project file.
"""

from __future__ import annotations

import uuid
from pathlib import Path

from .model import XGroup, XModel, XTrack

# REAPER's own defaults for the keys every project carries.
_PROJECT_HEAD = [
    "RIPPLE 0", "GROUPOVERRIDE 0 0 0", "AUTOXFADE 1", "ENVATTACH 3", "POOLEDENVATTACH 0", "MIXERUIFLAGS 11 48",
    "PEAKGAIN 1", "FEEDBACK 0", "PANLAW 1", "PROJOFFS 0 0 0", "MAXPROJLEN 0 0", "GRID 3199 8 1 8 1 0 0 0",
    "TIMEMODE 1 5 -1 30 0 0 -1", "VIDEO_CONFIG 0 0 256", "PANMODE 3", "CURSOR 0", "ZOOM 60 0 0", "VZOOMEX 6 0",
    "USE_REC_CFG 0", "RECMODE 1", "SMPTESYNC 0 30 100 40 1000 300 0 0 1 0 0", "LOOP 0", "LOOPGRAN 0 4",
    'RECORD_PATH "" ""', "<RECORD_CFG", ">", "<APPLYFX_CFG", ">",
]


def _q(s: str) -> str:
    return '"' + str(s).replace("\\", "\\\\").replace('"', '\\"') + '"'


def _lin(db: float) -> float:
    return round(10.0 ** (db / 20.0), 6)


def _guid(*parts: str) -> str:
    # Deterministic: the same session exports byte-identically every time.
    return "{" + str(uuid.uuid5(uuid.NAMESPACE_URL, "roughmix/" + "/".join(parts))).upper() + "}"


def layout(model: XModel) -> list[tuple[object, int, int]]:
    """``(track or group, flags, depth_change_after)`` in folder order.

    flags: 1 = folder track, 2 = last member of its folder. ``depth_change_after``:
    +1 opens a folder after this track, -1 closes one (they combine for nesting).
    Session order is kept; a group's folder track is emitted just before its
    first member and the members follow contiguously.
    """
    groups = {g.name: g for g in model.groups}
    out: list[list] = []

    def emit_group(g: XGroup) -> None:
        seq = [t for t in model.tracks if t.group == g.name] + [k for k in model.groups if k.parent == g.name]
        out.append([g, 1, 1 if seq else 0])
        for i, m in enumerate(seq):
            last = i == len(seq) - 1
            if isinstance(m, XGroup):
                emit_group(m)
                if last:
                    out[-1][1] |= 2
                    out[-1][2] -= 1
            else:
                out.append([m, 2 if last else 0, -1 if last else 0])

    done: set[str] = set()
    for t in model.tracks:
        if not t.group:
            out.append([t, 0, 0])
            continue
        top = t.group
        while top in groups and groups[top].parent and groups[top].parent in groups and groups[top].parent != top:
            top = groups[top].parent
        if top not in done:
            done.add(top)
            emit_group(groups[top])
    return [tuple(x) for x in out]


def write_rpp(model: XModel, path: Path) -> list[str]:
    """Write ``model`` as a REAPER project. ``path`` must sit next to the model's audio folder."""
    path = Path(path)
    L: list[str] = ['<REAPER_PROJECT 0.1 "7.0/osx-arm64" 1735000000']
    L += ["  " + k for k in _PROJECT_HEAD]
    L += [
        f"  MASTER_VOLUME {_lin(model.master_gain_db):g} 0 -1 -1 1", "  MASTER_PANMODE 3", "  MASTER_FX 1", "  MASTER_SEL 0",
        "  MASTER_HWOUT 0 0 1 0 0 0 0 -1", "  MASTER_NCH 2 2", "  MASTER_MUTESOLO 0",
        "  MASTERTRACKVIEW 0 0.6667 0.5 0.5 0 0 0 0 0 0 0 0 0", "  MASTERHWOUT 0 0 1 0 0 0 0 -1",
        "  MASTER_AUTOMODE 0", "  MASTER_TRIM 0 0 0 0 0", "  MASTERPLAYOFFS 1 1",
    ]
    tempo = model.tempo if model.tempo else 120.0
    L.append(f"  TEMPO {tempo:g} {model.time_signature[0]} {model.time_signature[1]}")
    L += ["  PLAYRATE 1 0 0.25 4", "  SELECTION 0 0", "  SELECTION2 0 0", "  MASTERTRACKHEIGHT 0 0", "  MASTERPEAKCOL 16576"]

    item_no = 0
    for obj, flags, delta in layout(model):
        L.append(f"  <TRACK {_guid(model.version, 'track', obj.name)}")
        L.append(f"    NAME {_q(obj.name)}")
        L += ["    PEAKCOL 16576", "    BEAT -1", "    AUTOMODE 0"]
        if isinstance(obj, XGroup):
            L.append(f"    VOLPAN {_lin(obj.gain_db):g} {obj.pan:g} -1 -1 1")
            L.append("    MUTESOLO 0 0 0")
        else:
            # With an active envelope the fader acts as a trim, so it stays at unity and the envelope holds the gain.
            L.append(f"    VOLPAN {1.0 if obj.gain_automation else _lin(obj.gain_db):g} {obj.pan:g} -1 -1 1")
            L.append(f"    MUTESOLO {1 if obj.mute else 0} 0 0")
        L += [
            "    IPHASE 0", "    PLAYOFFS 1 1", f"    ISBUS {flags} {delta}", "    BUSCOMP 0 0 0 0 0", "    FOLDERCOMP 0 0 0 0 0",
            "    VU 2", "    TRACKHEIGHT 0 0 0 0 0 0 0 9", "    INQ 0 0 0 0.5 100 0 0 100", "    NCHAN 2", "    FX 1",
            f"    TRACKID {_guid(model.version, 'trackid', obj.name)}", "    PERF 0", "    MIDIOUT -1", "    MAINSEND 1 0",
        ]
        if isinstance(obj, XTrack) and obj.gain_automation:
            L.append("    <VOLENV2 1 0 1 0")
            L += ["      ACT 1 -1", "      VIS 1 1 1", "      LANEHEIGHT 0 0", "      ARM 0", "      DEFSHAPE 0 -1 -1"]
            for t, db in obj.gain_automation:
                L.append(f"      PT {t:.6f} {_lin(db):g} 0")
            L.append("    >")
        if isinstance(obj, XTrack):
            for k, c in enumerate(obj.clips, 1):
                if c.length <= 0:
                    continue
                g = _guid(model.version, "item", obj.id, str(k))
                L.append("    <ITEM")
                L += [
                    f"      POSITION {c.start:.6f}", "      SNAPOFFS 0", f"      LENGTH {c.length:.6f}", "      LOOP 0", "      ALLTAKES 0",
                    f"      FADEIN 1 {c.fade_in:.6f} 0 1 0 0 0",
                    f"      FADEOUT 1 {c.fade_out:.6f} 0 1 0 0 0",
                    "      MUTE 0 0", "      SEL 0", f"      IGUID {g}", f"      IID {item_no}", f"      NAME {_q(c.name)}",
                    "      VOLPAN 1 0 1 -1", f"      SOFFS {c.source_start:.6f}", "      PLAYRATE 1 1 0 -1 0 0.0025", "      CHANMODE 0",
                    f"      GUID {g}", "      <SOURCE WAVE", f"        FILE {_q(obj.file)}", "      >",
                ]
                L.append("    >")
                item_no += 1
        L.append("  >")
    L += ["  <PROJBAY", ">"]
    L.append(">")
    path.write_text("\n".join(L) + "\n", encoding="utf-8")
    return []
