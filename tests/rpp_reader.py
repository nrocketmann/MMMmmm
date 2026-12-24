"""Minimal REAPER .rpp reader for the tests.

Uses rppxml, which wraps REAPER's own project parser (the WDL one), so what
this returns is what REAPER itself reads back from the file.
"""

from rppxml import RPPXML, loads


def lines(node):
    """(name, params) for every line and block directly under ``node``."""
    out = []
    for c in node.children:
        if isinstance(c, RPPXML):
            out.append((c.name, list(c.params)))
        else:
            p = list(c)
            out.append((str(p[0]) if p else "", p[1:]))
    return out


def blocks(node, name):
    return [c for c in node.children if isinstance(c, RPPXML) and c.name == name]


def read(path):
    proj = loads(open(path, encoding="utf-8").read())
    tracks = []
    for t in blocks(proj, "TRACK"):
        d = {"items": [], "receives": [], "envelopes": {}, "name": None, "mute": 0, "volume": 1.0, "pan": 0.0, "isbus": (0, 0)}
        for n, p in lines(t):
            if n == "NAME":
                d["name"] = p[0]
            elif n == "VOLPAN":
                d["volume"], d["pan"] = float(p[0]), float(p[1])
            elif n == "ISBUS":
                d["isbus"] = (int(p[0]), int(p[1]))
            elif n == "MUTESOLO":
                d["mute"] = int(p[0])
            elif n == "AUXRECV":
                d["receives"].append({"source": int(p[0]), "mode": int(p[1]), "volume": float(p[2])})
        for env in [c for c in t.children if isinstance(c, RPPXML) and c.name.startswith("VOLENV")]:
            d["envelopes"][env.name] = [(float(p[0]), float(p[1])) for n, p in lines(env) if n == "PT"]
        for it in blocks(t, "ITEM"):
            item = {}
            for n, p in lines(it):
                if n in ("POSITION", "LENGTH", "SOFFS"):
                    item[n.lower()] = float(p[0])
                elif n == "FADEIN":
                    item["fade_in"] = float(p[1])
                elif n == "FADEOUT":
                    item["fade_out"] = float(p[1])
                elif n == "NAME":
                    item["name"] = p[0]
            for src in blocks(it, "SOURCE"):
                for n, p in lines(src):
                    if n == "FILE":
                        item["file"] = p[0]
            d["items"].append(item)
        tracks.append(d)
    top = dict((n, p) for n, p in lines(proj))
    return {"tracks": tracks, "tempo": [float(v) for v in top["TEMPO"][:3]], "master_volume": float(top["MASTER_VOLUME"][0])}
