"""The render engine: session.json in, mix.wav + mix.mp3 + stems_processed/ out.

Signal flow per track::

    clips (fades, clip gain) -> polarity -> alignment delay -> inserts
        -> [pre-fader sends] -> fader (gain plus automation) -> [post-fader sends]
        -> pan -> bus

Buses do the same (minus clips) and feed their parent bus or the master. The
master runs its inserts, a trim, then (when a target loudness is set) a computed
gain to hit that loudness and a true-peak limiter so the file never exceeds
``master.limiter.ceiling_dbtp``.

Everything is float32 and deterministic: the same session renders sample-for-sample
identically every time (the tests assert this).
"""

from __future__ import annotations

import json
import math
import time as _time
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np

from .. import audio, dsp, effects, loudness, session as S
from ..session import MASTER, bus_by_id, bus_order, render_settings, track_bus


class RenderError(Exception):
    pass


@dataclass
class TrackResult:
    id: str
    name: str
    instrument: str
    group: str
    bus: str
    channels: int
    clips: int
    muted: bool
    gain_db: float
    pan: float
    lufs_raw: float | None        # clips assembled, no inserts, no fader
    lufs_processed: float | None  # after inserts, before the fader (= stems_processed)
    lufs_post_fader: float | None  # after the fader, before pan: the frame the starting points use
    lufs_in_mix: float | None     # after fader and pan, as it contributes to the mix
    peak_db_processed: float
    inserts: list[dict] = field(default_factory=list)
    band_levels_db: list[float] | None = None
    stem: str | None = None


@dataclass
class BusResult:
    id: str
    name: str
    kind: str
    gain_db: float
    pan: float
    lufs_in_mix: float | None
    inserts: list[dict] = field(default_factory=list)
    stem: str | None = None


@dataclass
class MasterResult:
    lufs_before_normalize: float | None
    normalize_gain_db: float
    lufs: float | None
    loudness_range_lu: float | None
    true_peak_dbtp: float
    sample_peak_dbfs: float
    clipped_samples: int
    limiter: dict | None
    inserts: list[dict] = field(default_factory=list)
    final_trim_db: float = 0.0
    true_peak_before_limiter_dbtp: float | None = None  # what a DAW session without the limiter would hit


@dataclass
class RenderResult:
    mix_path: str | None
    mp3_path: str | None
    stems_dir: str | None
    sample_rate: int
    duration_s: float
    tracks: list[TrackResult]
    buses: list[BusResult]
    master: MasterResult
    render_seconds: float
    mix: np.ndarray | None = field(default=None, repr=False)
    short_term: tuple | None = field(default=None, repr=False)

    def to_json(self) -> dict:
        d = asdict(self)
        d.pop("mix", None)
        st = d.pop("short_term", None)
        if st is not None:
            d["short_term_lufs"] = [None if not math.isfinite(v) else round(float(v), 2) for v in st[1]]
            d["short_term_times_s"] = [round(float(v), 2) for v in st[0]]
        return d


# ---------------------------------------------------------------------------
# Source loading
# ---------------------------------------------------------------------------

class SourceCache:
    """Loads each source once per track and forgets it when the track is done."""

    def __init__(self, session: dict, base_dir: Path, sample_rate: int):
        self.session, self.base_dir, self.sr = session, base_dir, sample_rate
        self._cache: dict[str, tuple[np.ndarray, list[dict]]] = {}
        self.warnings: list[str] = []

    def get(self, source_id: str) -> tuple[np.ndarray, list[dict]]:
        if source_id in self._cache:
            return self._cache[source_id]
        src = self.session["sources"].get(source_id)
        if src is None:
            raise RenderError(f"clip references unknown source '{source_id}'")
        paths = src.get("paths") or [src["path"]]
        paired = bool(src.get("paths"))  # explicit stereo pair of mono files: first channel of each
        parts = []
        infos = []
        resolved = [S.resolve_path(p, self.base_dir) for p in paths]
        for p, rp in zip(paths, resolved):
            x, _ = audio.load(rp, target_sample_rate=self.sr)
            if paired and x.shape[0] > 1:
                x = x[:1]
                self.warnings.append(f"source '{source_id}': {p} has more than one channel; using the first")
            infos.append(audio.probe(rp))
            parts.append(x)
        n = max(p.shape[1] for p in parts)
        if paired:
            data = np.zeros((len(parts), n), dtype=np.float32)
            for i, p in enumerate(parts):
                data[i, : p.shape[1]] = p[0]
                if p.shape[1] != n:
                    self.warnings.append(f"source '{source_id}': file {i + 1} is shorter than the others; padded with silence")
        else:
            # A real stereo file keeps both channels.
            data = np.zeros((min(2, parts[0].shape[0]), n), dtype=np.float32)
            data[:, : parts[0].shape[1]] = parts[0][: data.shape[0]]
        self._cache[source_id] = (data, infos)
        return self._cache[source_id]

    def clear(self) -> None:
        self._cache.clear()


# ---------------------------------------------------------------------------
# Clip assembly
# ---------------------------------------------------------------------------

def _track_channels(track: dict, session: dict) -> int:
    n = 1
    for c in track.get("clips", []):
        src = session["sources"].get(c.get("source"))
        if src:
            n = max(n, len(src.get("paths") or [src.get("path")]), int(src.get("channels", 1) or 1))
    return min(2, n)


def assemble_clips(track: dict, session: dict, cache: SourceCache, total: int) -> np.ndarray:
    """Place every clip on the track timeline. No effects, no fades beyond those in the clip."""
    sr = cache.sr
    ch = _track_channels(track, session)
    out = np.zeros((ch, total), dtype=np.float32)
    for ci, c in enumerate(track.get("clips", [])):
        data, _ = cache.get(c["source"])
        s0 = dsp.seconds_to_frames(float(c.get("source_start", 0.0)), sr)
        nfr = dsp.seconds_to_frames(float(c.get("length", 0.0)), sr)
        p0 = dsp.seconds_to_frames(float(c.get("position", 0.0)), sr)
        if nfr <= 0:
            continue
        seg = np.zeros((data.shape[0], nfr), dtype=np.float32)
        src_seg = data[:, s0: s0 + nfr] if s0 < data.shape[1] else data[:, :0]
        seg[:, : src_seg.shape[1]] = src_seg
        seg = dsp.apply_fades(seg, dsp.seconds_to_frames(float(c.get("fade_in", 0.0)), sr),
                              dsp.seconds_to_frames(float(c.get("fade_out", 0.0)), sr), c.get("fade_shape", "linear"))
        g = float(c.get("gain_db", 0.0) or 0.0)
        if g:
            seg *= dsp.db_to_lin(g)
        if seg.shape[0] == 1 and ch == 2:
            seg = np.repeat(seg, 2, axis=0)
        end = min(p0 + nfr, total)
        if end > p0:
            out[:, p0:end] += seg[:, : end - p0]
    return out


# ---------------------------------------------------------------------------
# Fader and pan
# ---------------------------------------------------------------------------

def _sample_axis(n: int, sr: int) -> np.ndarray:
    return np.arange(n, dtype=np.float64) / sr


def fader_points(entity: dict) -> list[tuple[float, float]]:
    """(time_s, dB) breakpoints of the whole fader: gain automation on top of the static ``gain_db``. Empty without automation."""
    fader = float(entity.get("gain_db", 0.0) or 0.0)
    return [(float(p[0]), float(p[1]) + fader) for p in ((entity.get("automation") or {}).get("gain_db") or [])]


def fader_curve(entity: dict, n: int, sr: int) -> np.ndarray | float:
    """Static gain as a float, or a per-sample linear gain when automation moves the fader."""
    pts = fader_points(entity)
    if pts:
        t = np.asarray([p[0] for p in pts], dtype=np.float64)
        v = np.asarray([p[1] for p in pts], dtype=np.float64)
        curve_db = np.interp(_sample_axis(n, sr), t, v)
        return np.power(10.0, curve_db / 20.0).astype(np.float32)
    return dsp.db_to_lin(float(entity.get("gain_db", 0.0) or 0.0))


def pan_array(entity: dict, n: int, sr: int) -> np.ndarray:
    pts = (entity.get("automation") or {}).get("pan") or []
    if pts:
        t = np.asarray([p[0] for p in pts], dtype=np.float64)
        v = np.asarray([p[1] for p in pts], dtype=np.float64)
        return np.clip(np.interp(_sample_axis(n, sr), t, v), -1.0, 1.0)
    return np.full(n, float(entity.get("pan", 0.0) or 0.0))


def apply_pan_array(x: np.ndarray, pans: np.ndarray, law: str) -> np.ndarray:
    """Like dsp.apply_pan but for a per-sample pan position."""
    p = pans
    if law == "0db":
        gl, gr = 1.0 - np.maximum(p, 0.0), 1.0 - np.maximum(-p, 0.0)
    else:
        theta = (p + 1.0) * (np.pi / 4.0)
        gl, gr = np.cos(theta), np.sin(theta)
    if x.shape[0] == 1:
        return np.stack([(x[0] * gl).astype(np.float32), (x[0] * gr).astype(np.float32)])
    return np.stack([(x[0] * gl).astype(np.float32), (x[1] * gr).astype(np.float32)])


def _panned(x: np.ndarray, entity: dict, n: int, sr: int, law: str) -> np.ndarray:
    if (entity.get("automation") or {}).get("pan"):
        return apply_pan_array(x, pan_array(entity, n, sr), law)
    pan = float(entity.get("pan", 0.0) or 0.0)
    if pan == 0.0 and x.shape[0] == 2 and law == "0db":
        return x
    return dsp.apply_pan(x, pan, law)


# ---------------------------------------------------------------------------
# Audibility (mute / solo)
# ---------------------------------------------------------------------------

def _ancestors(bus: dict, session: dict) -> list[dict]:
    out = []
    seen = set()
    cur = bus
    while (cur or {}).get("bus") and cur["bus"] != MASTER and cur["bus"] not in seen:
        seen.add(cur["bus"])
        cur = bus_by_id(session, cur["bus"])
        if cur is None:
            break
        out.append(cur)
    return out


def _feeds(track: dict, bus_id: str, session: dict) -> bool:
    """Does this track reach bus_id through group buses (or sends, for fx buses)?"""
    cur = track_bus(track)
    hops = 0
    while cur != MASTER and hops < 32:
        if cur == bus_id:
            return True
        b = bus_by_id(session, cur)
        if b is None:
            break
        cur = b.get("bus") or MASTER
        hops += 1
    return False


def audibility(session: dict) -> tuple[dict[str, bool], dict[str, bool]]:
    """(track_id -> audible, bus_id -> audible) honouring mute and solo-in-place."""
    tracks = session.get("tracks", [])
    buses = [b for b in session.get("buses", [])]
    solo = S.solo_active(session)
    t_ok: dict[str, bool] = {}
    for t in tracks:
        if t.get("mute"):
            t_ok[t["id"]] = False
            continue
        if not solo:
            t_ok[t["id"]] = True
            continue
        own_bus = bus_by_id(session, track_bus(t))
        chain_solo = bool(own_bus and own_bus.get("solo")) or any(b.get("solo") for b in _ancestors(own_bus, session)) if own_bus else False
        t_ok[t["id"]] = bool(t.get("solo")) or chain_solo
    b_ok: dict[str, bool] = {}
    for b in buses:
        if b.get("mute"):
            b_ok[b["id"]] = False
            continue
        if not solo:
            b_ok[b["id"]] = True
            continue
        if b.get("solo") or any(a.get("solo") for a in _ancestors(b, session)):
            b_ok[b["id"]] = True
            continue
        if b.get("kind") == "fx":
            b_ok[b["id"]] = any(t_ok.get(t["id"]) and any(s.get("bus") == b["id"] for s in t.get("sends", [])) for t in tracks)
        else:
            b_ok[b["id"]] = any(t_ok.get(t["id"]) and _feeds(t, b["id"], session) for t in tracks)
    return t_ok, b_ok


# ---------------------------------------------------------------------------
# Render
# ---------------------------------------------------------------------------

TAIL_TYPES = ("reverb", "delay")


def _has_tail(session: dict) -> bool:
    chains = [t.get("inserts", []) for t in session.get("tracks", [])] + [b.get("inserts", []) for b in session.get("buses", [])] + [session.get("master", {}).get("inserts", [])]
    return any(i.get("type") in TAIL_TYPES and i.get("enabled", True) for ch in chains for i in ch)


def _lufs(x: np.ndarray, sr: int) -> float | None:
    v = loudness.integrated_loudness(x, sr)
    return round(v, 2) if math.isfinite(v) else None


def render_session(session: dict, base_dir: Path, out_dir: Path, *, write_mix: bool = True, write_stems: bool = True,
                   write_mp3: bool | None = None, return_audio: bool = False, collect_bands: bool = False,
                   stem_subtype: str | None = None, progress=None, on_track=None, on_bus=None) -> RenderResult:
    """Render the session into ``out_dir``. Never writes anywhere under the sources.

    ``on_track(track, edited, processed, edited_without_fades)`` and
    ``on_bus(bus, processed)``, both before the fader, let an exporter collect audio as it is
    rendered instead of running the whole pipeline twice.
    """
    t0 = _time.time()
    errors, warnings = S.validate_session(session, base_dir)
    if errors:
        raise S.SessionError([f"{i.path}: {i.message}" for i in errors], [f"{i.path}: {i.message}" for i in warnings])
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    sr = int(session["sample_rate"])
    law = session.get("pan_law", "0db")
    tempo = session.get("tempo")
    r = render_settings(session)
    rs = S.master_settings(session)
    rs.setdefault("inserts", [])
    rs.setdefault("gain_db", 0.0)
    body = S.project_length_s(session)
    tail = float(r.get("tail_seconds", 1.0)) if _has_tail(session) else 0.0
    total = dsp.seconds_to_frames(body + tail, sr)
    if total <= 0:
        raise RenderError("the session has no audio: every track is empty or muted")
    cache = SourceCache(session, base_dir, sr)
    t_ok, b_ok = audibility(session)
    stem_subtype = stem_subtype or r.get("stem_subtype", "FLOAT")
    stems_dir = out_dir / "stems_processed" if write_stems else None
    if stems_dir:
        stems_dir.mkdir(parents=True, exist_ok=True)

    inputs: dict[str, np.ndarray] = {MASTER: np.zeros((2, total), dtype=np.float32)}
    track_results: list[TrackResult] = []
    bus_results: dict[str, BusResult] = {}

    def acc(bus_id: str) -> np.ndarray:
        if bus_id not in inputs:
            inputs[bus_id] = np.zeros((2, total), dtype=np.float32)
        return inputs[bus_id]

    def fader_and_pan(entity: dict, processed: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Audio that has been through the inserts -> fader -> pan. Returns (post_fader, panned). Sends are tapped on the way."""
        curve = fader_curve(entity, total, sr)
        post = processed * curve if isinstance(curve, np.ndarray) else (processed * curve if curve != 1.0 else processed)
        for s in entity.get("sends", []):
            if not b_ok.get(s.get("bus"), False):
                continue
            tap = processed if s.get("tap", "post") == "pre" else post
            sig = tap if float(s.get("gain_db", 0.0) or 0.0) == 0.0 else tap * dsp.db_to_lin(float(s.get("gain_db", 0.0)))
            acc(s["bus"])[:] += dsp.to_stereo(sig)
        panned = _panned(post, entity, total, sr, law)
        return post, panned

    used_stems: set[str] = set()

    def stem_name(base: str) -> str:
        return S.unique_slug(S.slugify(base, "stem"), used_stems) + ".wav"

    # 1. Every track first, so sends from later tracks reach buses defined earlier.
    for ti, track in enumerate(session["tracks"]):
        if progress:
            progress(f"render {track.get('name', track['id'])}", ti, len(session["tracks"]) + len(session["buses"]))
        tid = track["id"]
        bid = track_bus(track)
        audible = t_ok.get(tid, True)
        edited = assemble_clips(track, session, cache, total)
        nofade = None
        if on_track is not None:
            bare = dict(track)
            bare["clips"] = [{**c, "fade_in": 0.0, "fade_out": 0.0} for c in track.get("clips", [])]
            nofade = assemble_clips(bare, session, cache, total)
        cache.clear()
        ch = edited.shape[0]
        if track.get("polarity"):
            edited = -edited
            if nofade is not None:
                nofade = -nofade
        if float(track.get("delay_ms", 0.0) or 0.0):
            align = effects.make_align_delay(float(track["delay_ms"]), sr)
            edited = align(edited)
            if nofade is not None:
                nofade = align(nofade)
        stats: list[dict] = []
        processed = effects.apply_inserts(edited, track.get("inserts", []), sr, tempo, stats) if track.get("inserts") else edited
        if on_track is not None:
            on_track(track, edited, processed, nofade)
        tr = TrackResult(
            id=tid, name=track.get("name") or tid, instrument=track.get("instrument", "unknown"),
            group=track.get("group", "other"), bus=bid, channels=ch, clips=len(track.get("clips", [])),
            muted=not audible, gain_db=float(track.get("gain_db", 0.0) or 0.0), pan=float(track.get("pan", 0.0) or 0.0),
            lufs_raw=_lufs(edited, sr), lufs_processed=_lufs(processed, sr), lufs_post_fader=None, lufs_in_mix=None,
            peak_db_processed=round(dsp.peak_db(processed), 2), inserts=stats,
        )
        if write_stems:
            name = stem_name(tr.name)
            audio.write_wav(stems_dir / name, processed, sr, stem_subtype)
            tr.stem = f"stems_processed/{name}"
        if audible:
            post, panned = fader_and_pan(track, processed)
            tr.lufs_post_fader = _lufs(post, sr)
            tr.lufs_in_mix = _lufs(panned, sr)
            if collect_bands:
                tr.band_levels_db = [round(float(v), 2) for v in dsp.band_levels_db(panned, sr)]
            acc(bid)[:] += panned
        track_results.append(tr)
    # 2. Buses, each after everything that feeds it.
    for bi, bus in enumerate(bus_order(session)):
        bid = bus["id"]
        if progress:
            progress(f"render bus {bus.get('name', bid)}", len(session["tracks"]) + bi, len(session["tracks"]) + len(session["buses"]))
        stats = []
        inp = inputs.pop(bid, None)
        audible = b_ok.get(bid, False)
        br = BusResult(id=bid, name=bus.get("name") or bid, kind=bus.get("kind", "group"), gain_db=float(bus.get("gain_db", 0.0) or 0.0),
                       pan=float(bus.get("pan", 0.0) or 0.0), lufs_in_mix=None, inserts=stats)
        if audible and inp is not None and inp.any():
            processed = effects.apply_inserts(inp, bus.get("inserts", []), sr, tempo, stats)
            post, out = fader_and_pan(bus, processed)
            if on_bus is not None:
                on_bus(bus, processed)
            br.lufs_in_mix = _lufs(out, sr)
            if write_stems and bus.get("kind") == "fx":
                name = stem_name("_fx_" + br.name)
                audio.write_wav(stems_dir / name, post, sr, stem_subtype)
                br.stem = f"stems_processed/{name}"
            parent = bus.get("bus") or MASTER
            acc(parent)[:] += out
        bus_results[bid] = br

    # Master
    mix = inputs[MASTER]
    del inputs
    if not mix.any():
        raise RenderError("the mix would be silent: every track is muted or has no audio")
    mstats: list[dict] = []
    mix = effects.apply_inserts(mix, rs.get("inserts", []), sr, tempo, mstats)
    if float(rs.get("gain_db", 0.0) or 0.0):
        mix = (mix * dsp.db_to_lin(float(rs["gain_db"]))).astype(np.float32)
    lufs_before = _lufs(mix, sr)
    target = r.get("target_lufs")
    normalize_gain = 0.0
    if target is not None and lufs_before is not None:
        normalize_gain = float(target) - lufs_before
        mix = (mix * dsp.db_to_lin(normalize_gain)).astype(np.float32)
    lim = rs.get("limiter")
    limiter_info: dict | None = None
    final_trim = 0.0
    tp_before_lim = round(dsp.true_peak(mix, sr)[0], 2) if mix.any() else None
    if lim is not None and lim.get("enabled", True) and mix.any():
        mix, limiter_info = effects.limit(mix, sr, lim)
        final_trim = float(limiter_info.get("final_trim_db", 0.0) or 0.0)
    mix = np.ascontiguousarray(mix, dtype=np.float32)
    tp, _ = dsp.true_peak(mix, sr)
    lr = loudness.measure(mix, sr)
    master = MasterResult(
        lufs_before_normalize=lufs_before, normalize_gain_db=round(normalize_gain, 2),
        lufs=_lufs(mix, sr), loudness_range_lu=round(lr.loudness_range_lu, 2) if math.isfinite(lr.loudness_range_lu) else None,
        true_peak_dbtp=round(tp, 2), sample_peak_dbfs=round(dsp.peak_db(mix), 2),
        clipped_samples=int((np.abs(mix) >= 1.0).sum()), limiter=limiter_info, inserts=mstats, final_trim_db=round(final_trim, 2),
        true_peak_before_limiter_dbtp=tp_before_lim,
    )
    mix_path = mp3_path = None
    if write_mix:
        mix_path = str(audio.write_wav(out_dir / "mix.wav", mix, sr, "FLOAT"))
        if (r.get("mp3", True) if write_mp3 is None else write_mp3):
            mp3_path = str(audio.write_mp3(out_dir / "mix.mp3", mix, sr))
    if not return_audio:
        mix = None
    res = RenderResult(mix_path=mix_path, mp3_path=mp3_path, stems_dir=str(stems_dir) if stems_dir else None, sample_rate=sr,
                       duration_s=round(total / sr, 3), tracks=track_results, buses=list(bus_results.values()), master=master,
                       render_seconds=round(_time.time() - t0, 2), mix=mix, short_term=(lr.short_term_times, lr.short_term_lufs))
    return res


def write_render_json(result: RenderResult, path: Path) -> None:
    path.write_text(json.dumps(result.to_json(), indent=2) + "\n", encoding="utf-8")
