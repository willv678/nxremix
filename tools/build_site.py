#!/usr/bin/env python3
"""Static project site from real NXRemix artifacts.

    python -I tools/build_site.py --out DIR [--inputs site/inputs.json] [--work DIR]
        [--showcase DIR] [--video DIR ...] [--full] [--no-images] [--dump-data]
    python -I tools/build_site.py --astro-assets <portfolio>/public/projects/nxremix/fe3h
        [--astro-data <portfolio>/src/data/nxremix-fe3h.json]

Reads the page in site/ (index.html, site.css, site.js, content.json) and the
artifacts named by site/inputs.json, and writes one deployable folder:

    <out>/index.html     page with CSS, JS and data inline (no network, works from file://)
    <out>/img/           stills, crops, HUD proof crops, texture tiles
    <out>/video/         synced clip pairs and posters, when a video showcase is given
    <out>/build.json     what went in, what was skipped and why

Inputs (all read only; paths may use {work} and {repo}):
  showcase   a folder written by tools/showcase.py (index.html + img/)
  videos     folders written by video_showcase.py (manifest.json + video/)
  bench      Markdown files holding the phase benchmark tables
  profiles   host logs with DM_NVN_GPUPROF lines, one per phase / scene / size
  gate       stock and candidate PNG captures plus the recipe's UI mask
  textures   a dumped texture and its KTX2 PBR set, by content hash

--astro-assets syncs the same artifacts into an Astro site instead (willvarner.me):
web-sized media in the given public folder, and one JSON file the page imports.
Each comparison is one MP4 with the two versions stacked (before on top), the
form the site's CompareVideo component plays, plus a half-and-half poster; a
scene with a video pair gets its clip, the others a two-frame still. The folder
is owned by this tool: files a previous sync wrote and this one did not are
removed. Needs Pillow and ffmpeg. Nothing raw is copied: no PNG capture, no 4K.

The output holds game frames, so the tool refuses to write inside this repo.
The core needs only the standard library. Pillow is used when present (HUD
proof crops, crop recompression, texture tiles); numpy and texture2ddecoder
(the assets venv) are needed only for the texture tiles. A missing input or
library skips its section and is listed in build.json; nothing is invented.
"""
import argparse
import glob
import html
import json
import math
import re
import shutil
import statistics
import subprocess
import sys
from html.parser import HTMLParser
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SITE = REPO / "site"
RES_PIXELS = {"1440p": (2560, 1440), "1800p": (3200, 1800), "4K": (3840, 2160)}
CATS = ["shadow", "gbuf", "light", "forward", "chain", "composite", "ui", "compute", "other"]


def check_out(out) -> Path:
    out = Path(out).expanduser().resolve()
    if out == REPO or REPO in out.parents:
        raise SystemExit(f"refusing to write inside the repo: {out}")
    return out


def slugify(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(s).lower()).strip("-") or "x"


# ---------------------------------------------------------------- GPU profile

_ENC = re.compile(
    r"\[gpuprof\] F(\d+)\s+(\d+)\s+([\d.]+) us (?:"
    r"render pass (\d+) (\d+)x(\d+) colors (\d+) depth (\d+) loads (\d+) draws (\d+)"
    r"|compute / copy after pass (\d+))"
    r"(?: start \+([\d.]+))?(.*)")
_FRAME = re.compile(r"\[gpuprof\] frame (\d+): render ([\d.]+) ms, compute / copy ([\d.]+) ms")


def parse_gpuprof(text: str) -> list:
    """Frames of a DM_NVN_GPUPROF log, in log order.

    Each is {"frame", "render_ms", "compute_ms", "encoders": [...]}; an encoder is
    {"i", "us", "kind": "render" | "compute", "start", and for render passes
    "w", "h", "colors", "depth", "draws"; for compute "dispatches", "copies"}.
    """
    frames, order = {}, []
    for line in text.splitlines():
        if "[gpuprof]" not in line:
            continue
        m = _ENC.search(line)
        if m:
            f = int(m[1])
            if f not in frames:
                frames[f] = {"frame": f, "render_ms": None, "compute_ms": None, "encoders": []}
                order.append(f)
            e = {"i": int(m[2]), "us": float(m[3]), "start": float(m[12]) if m[12] else None}
            if m[4]:
                e.update(kind="render", w=int(m[5]), h=int(m[6]), colors=int(m[7]),
                         depth=int(m[8]), draws=int(m[10]))
            else:
                d = re.search(r"dispatches (\d+)", m[13] or "")
                c = re.search(r"copies (\d+)", m[13] or "")
                e.update(kind="compute", dispatches=int(d[1]) if d else 0, copies=int(c[1]) if c else 0)
            frames[f]["encoders"].append(e)
            continue
        m = _FRAME.search(line)
        if m:
            f = int(m[1])
            if f not in frames:
                frames[f] = {"frame": f, "render_ms": None, "compute_ms": None, "encoders": []}
                order.append(f)
            frames[f]["render_ms"] = float(m[2])
            frames[f]["compute_ms"] = float(m[3])
    out = [frames[f] for f in order]
    for fr in out:
        fr["encoders"].sort(key=lambda e: e["i"])
    return out


def classify_frame(frame: dict):
    """Tag every encoder of one frame with a pass category, by structure alone.

    Returns the render size (w, h), or None when the frame has no G-buffer pass
    (menus, movies, loading), in which case nothing is tagged.

      gbuf       the render pass with the most colour targets (3 or more)
      shadow     square depth passes before it
      chain      the longest run of consecutive smaller-than-frame passes after it
                 (the exposure and bloom downscale chain)
      composite  the full-size pass right after that run
      ui         every render pass after the composite
      light      full-size passes of at most 2 draws between G-buffer and chain
      forward    the other full-size passes there (sky, transparents, effects)
      compute    compute / copy encoders
      other      anything else
    """
    enc = frame["encoders"]
    rp = [e for e in enc if e["kind"] == "render"]
    if not rp:
        return None
    g = max(rp, key=lambda e: (e["colors"], e["w"] * e["h"], e["draws"]))
    if g["colors"] < 3:
        return None
    size = (g["w"], g["h"])
    gi = rp.index(g)
    after = rp[gi + 1:]
    small = [e["w"] * e["h"] < size[0] * size[1] and (e["w"], e["h"]) != size for e in after]
    best, run, k = (0, 0), 0, 0
    for k, s in enumerate(small):
        run = run + 1 if s else 0
        if run > best[1]:
            best = (k - run + 1, run)
    c0, clen = best
    comp = None
    if clen >= 2:
        for e in after[c0 + clen:]:
            if (e["w"], e["h"]) == size:
                comp = e
                break
    ci = after.index(comp) if comp is not None else len(after)
    for e in enc:
        if e["kind"] == "compute":
            e["cat"] = "compute"
    for e in rp[:gi]:
        e["cat"] = "shadow" if e["depth"] and e["w"] == e["h"] and e["draws"] else "other"
    g["cat"] = "gbuf"
    for k, e in enumerate(after):
        if comp is not None and k == ci:
            e["cat"] = "composite"
        elif k > ci:
            e["cat"] = "ui"
        elif clen >= 2 and c0 <= k < c0 + clen:
            e["cat"] = "chain"
        elif (e["w"], e["h"]) == size:
            e["cat"] = "light" if e["draws"] <= 2 else "forward"
        else:
            e["cat"] = "other"
    return size


def frame_cats(frame: dict) -> dict:
    out = dict.fromkeys(CATS, 0.0)
    for e in frame["encoders"]:
        out[e.get("cat", "other")] += e["us"] / 1000.0
    return out


def summarize_profile(frames: list, last: int = 8, size=None) -> dict | None:
    """Median GPU ms per category over the last profiled frames of the scene.

    Takes the final frame that has a G-buffer pass as the reference, and keeps up
    to `last` frames from the end whose render size matches it and whose G-buffer
    draw count is within 15% (the camera is where the reference frame's is).
    """
    scene = []
    for fr in frames:
        sz = classify_frame(fr)
        if sz and (size is None or tuple(size) == sz):
            g = next(e for e in fr["encoders"] if e.get("cat") == "gbuf")
            scene.append((fr, sz, g["draws"]))
    if not scene:
        return None
    ref_fr, ref_sz, ref_draws = scene[-1]
    keep = [fr for fr, sz, d in scene if sz == ref_sz and abs(d - ref_draws) <= 0.15 * max(ref_draws, 1)][-last:]
    per = [frame_cats(fr) for fr in keep]
    cats = {c: round(statistics.median(p[c] for p in per), 3) for c in CATS}
    total = round(statistics.median(sum(p.values()) for p in per), 3)
    encs = []
    for e in ref_fr["encoders"]:
        if e["us"] < 0.05:
            continue
        if e["kind"] == "render":
            label = f'{e["w"]}x{e["h"]}, {e["colors"]} target{"s" if e["colors"] != 1 else ""}, {e["draws"]} draw{"s" if e["draws"] != 1 else ""}'
        else:
            label = f'compute / copy, {e["dispatches"]} dispatch{"es" if e["dispatches"] != 1 else ""}'
        encs.append({"i": e["i"], "cat": e.get("cat", "other"), "ms": round(e["us"] / 1000.0, 3), "label": label})
    return {"size": list(ref_sz), "frames_used": len(keep), "frame_numbers": [fr["frame"] for fr in keep],
            "cats": cats, "total_ms": total, "ref_frame": ref_fr["frame"], "encoders": encs}


def composite_split(base: dict, variants: list) -> list:
    """Cost of an effect = the base run's composite minus the composite of a run without it."""
    out, left = [], base["cats"]["composite"]
    for name, summ in variants:
        ms = round(base["cats"]["composite"] - summ["cats"]["composite"], 3)
        if ms > 0:
            out.append({"name": name, "ms": ms})
            left -= ms
    if out and left > 0:
        out.append({"name": "everything else in the composite", "ms": round(left, 3)})
    return out


# ------------------------------------------------------------ benchmark tables

_HEAD = re.compile(r"^phase (\d+)(?:,| at)? (1440p|1800p|4k)(?: \+ metalfx)?$", re.I)
_CELL = re.compile(r"^([\d.]+)\s*(?:ms)?\s*(?:\((\d+(?:\.\d+)?)(?: fps)?\))?$")


def _rows(md: str):
    """Markdown tables as lists of rows of stripped cells (separator rows dropped)."""
    table = []
    for line in md.splitlines() + [""]:
        s = line.strip()
        if s.startswith("|") and s.endswith("|") and len(s) > 1:
            cells = [c.strip() for c in s[1:-1].split("|")]
            if not all(re.fullmatch(r":?-{2,}:?", c) for c in cells):
                table.append(cells)
        elif table:
            yield table
            table = []


def _res(s: str):
    m = re.match(r"\s*(1440p|1800p|4k)\b", s, re.I)
    return None if not m else ("4K" if m[1].lower() == "4k" else m[1].lower())


def parse_bench(md: str, source: str, tier_phase=None) -> list:
    """Benchmark points from the phase documents' tables.

    Two shapes are read: `scene | Phase N, SIZE | ...` (cells `36.8 ms (27 fps)`,
    `22.0 (45)` or `26.1 ms`), and, when tier_phase is given, `tier | scene |
    GPU ms | fps` whose tier cell starts with the size. Other columns and tables
    are ignored.
    """
    out = []
    for t in _rows(md):
        head = [c.lower() for c in t[0]]
        if head and head[0] == "scene":
            cols = {}
            for j, c in enumerate(t[0]):
                m = _HEAD.match(c.replace("`", "").strip())
                if m:
                    cols[j] = (int(m[1]), _res(m[2]))
            for r in t[1:]:
                for j, (phase, res) in cols.items():
                    m = _CELL.match(r[j].replace("*", "")) if j < len(r) else None
                    if m:
                        ms = float(m[1])
                        out.append({"phase": phase, "res": res, "scene": r[0].replace("*", ""), "ms": ms,
                                    "fps": float(m[2]) if m[2] else round(min(60.0, 1000.0 / ms), 1),
                                    "source": source})
        elif tier_phase is not None and head[:4] == ["tier", "scene", "gpu ms", "fps"]:
            res = None
            for r in t[1:]:
                res = _res(r[0]) or res
                try:
                    ms, fps = float(r[2]), float(r[3])
                except (ValueError, IndexError):
                    continue
                if res:
                    out.append({"phase": int(tier_phase), "res": res, "scene": r[1], "ms": ms, "fps": fps,
                                "source": source})
    return out


def merge_bench(points: list) -> list:
    """First point wins for a (phase, size, scene); order is the inputs' order."""
    seen, out = set(), []
    for p in points:
        k = (p["phase"], p["res"], p["scene"].lower())
        if k not in seen:
            seen.add(k)
            out.append(p)
    return out


# ------------------------------------------------------------------- showcase

class _Showcase(HTMLParser):
    """Reads the page tools/showcase.py writes: title, metric strip, scenes, crops."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.title = self.subtitle = ""
        self.metrics, self.scenes = [], []
        self._path, self._text, self._sc, self._crop, self._metric = [], None, None, None, None

    def _cls(self, a):
        return (dict(a).get("class") or "").split()

    def handle_starttag(self, t, a):
        d, cls = dict(a), self._cls(a)
        if t in ("img", "br", "meta", "link", "input"):
            if t == "img" and self._sc is not None:
                if self._crop is not None:
                    self._crop["imgs"].append(d.get("src", ""))
                elif "b" in cls or "a" in cls:
                    side = "before" if "b" in cls else "after"
                    self._sc[side] = d.get("src", "")
                    self._sc[side + "_full"] = d.get("data-full", "")
                    self._sc[side + "_label"] = d.get("alt", "")
            return
        self._path.append((t, cls))
        if t == "section" and "scene" in cls:
            self._sc = {"id": d.get("id", ""), "name": "", "note": "", "crops": [], "aspect": [16, 9]}
            self.scenes.append(self._sc)
        elif t == "div" and "cmp" in cls and self._sc is not None:
            m = re.search(r"aspect-ratio:\s*(\d+)\s*/\s*(\d+)", d.get("style", ""))
            if m:
                self._sc["aspect"] = [int(m[1]), int(m[2])]
        elif t == "figure" and "crop" in cls and self._sc is not None:
            self._crop = {"label": "", "size": "", "imgs": []}
            self._sc["crops"].append(self._crop)
        elif t == "div" and self._path[-2:-1] == [("div", ["strip"])]:
            self._metric = {"label": "", "value": ""}
            self.metrics.append(self._metric)
        if t == "small" and self._crop is not None:
            self._crop["label"] = (self._text or "").strip()
        if t in ("h1", "h2", "p", "figcaption", "small", "i", "b"):
            self._text = ""

    def handle_endtag(self, t):
        txt, self._text = (self._text or "").strip(), None
        parents = [p[0] for p in self._path]
        if t == "h1" and not self.title:
            self.title = txt
        elif t == "p" and "top" in [c for p in self._path for c in p[1]] and not self.subtitle:
            self.subtitle = txt
        elif self._sc is not None and "header" in parents and t == "h2":
            self._sc["name"] = txt
        elif self._sc is not None and "header" in parents and t == "p":
            self._sc["note"] = txt
        elif self._crop is not None and t == "small":
            self._crop["size"] = txt
        elif self._crop is not None and t == "figcaption":
            self._crop["label"] = self._crop["label"] or txt
        elif self._metric is not None and t == "i":
            self._metric["label"] = txt
        elif self._metric is not None and t == "b":
            self._metric["value"] = txt
        while self._path:
            top = self._path.pop()
            if top[0] == t:
                if t == "figure":
                    self._crop = None
                elif t == "section":
                    self._sc = None
                elif t == "div" and "strip" in top[1]:
                    self._metric = None
                break

    def handle_data(self, data):
        if self._text is not None:
            self._text += data


def parse_showcase(folder: Path) -> dict:
    p = _Showcase()
    p.feed((folder / "index.html").read_text(encoding="utf-8"))
    scenes = []
    for s in p.scenes:
        if not (s.get("before") and s.get("after")):
            continue
        scene, _, pair = s["name"].partition(":")
        s["scene"] = scene.strip() or s["name"]
        s["pair"] = pair.strip()
        s["crops"] = [{"label": c["label"], "size": c["size"], "before": c["imgs"][0], "after": c["imgs"][1]}
                      for c in s["crops"] if len(c["imgs"]) == 2]
        scenes.append(s)
    return {"title": p.title, "subtitle": p.subtitle, "metrics": [m for m in p.metrics if m["label"]],
            "scenes": scenes}


# ---------------------------------------------------------------------- media

def pil():
    try:
        from PIL import Image, ImageChops
        return Image, ImageChops
    except ImportError:
        return None


class Out:
    """The output folder: copies and writes, and remembers what it wrote."""

    def __init__(self, root: Path, images: bool = True):
        self.root, self.images = root, images
        self.files, self.skipped, self.inputs = {}, [], []

    def note(self, section: str, why: str):
        self.skipped.append({"section": section, "why": why})

    def path(self, rel: str) -> Path:
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        return p

    def done(self, rel: str) -> str:
        self.files[rel] = (self.root / rel).stat().st_size
        return rel

    def copy(self, src: Path, rel: str) -> str:
        shutil.copyfile(src, self.path(rel))
        return self.done(rel)

    def jpeg(self, im, rel: str, max_w=None, q=88) -> str:
        Image, _ = pil()
        im = im.convert("RGB")
        if max_w and im.width > max_w:
            im = im.resize((max_w, max(1, round(im.height * max_w / im.width))), Image.LANCZOS)
        im.save(self.path(rel), "JPEG", quality=q, optimize=True)
        return self.done(rel)

    def png(self, im, rel: str) -> str:
        im.save(self.path(rel), "PNG", optimize=True)
        return self.done(rel)


def build_scenes(folder: Path, out: Out, full: bool) -> dict:
    sc = parse_showcase(folder)
    P = pil() if out.images else None
    for s in sc["scenes"]:
        sid = slugify(s["id"] or s["name"])
        s["id"] = sid
        for side in ("before", "after"):
            src = folder / s[side]
            s[side] = out.copy(src, f"img/{sid}-{side}.jpg")
            fsrc = folder / s.pop(side + "_full", "")
            s[side + "_full"] = out.copy(fsrc, f"img/{sid}-{side}-full.jpg") if full and fsrc.is_file() else ""
        for k, c in enumerate(s["crops"]):
            for side in ("before", "after"):
                src = folder / c[side]
                if P and src.suffix.lower() == ".png":
                    with P[0].open(src) as im:
                        c[side] = out.jpeg(im, f"img/{sid}-crop{k + 1}-{side}.jpg", max_w=1280)
                else:
                    c[side] = out.copy(src, f"img/{sid}-crop{k + 1}-{side}{src.suffix.lower()}")
        s["video"] = None
    out.inputs.append({"kind": "showcase", "path": str(folder), "scenes": len(sc["scenes"])})
    return sc


def attach_videos(scenes: list, folders: list, out: Out):
    """Video pairs from video_showcase.py manifests, matched to scenes by name."""
    for folder in folders:
        mf = folder / "manifest.json"
        if not mf.is_file():
            out.note("video", f"no manifest.json in {folder}")
            continue
        man = json.loads(mf.read_text(encoding="utf-8"))
        for v in man.get("scenes", []):
            vid = slugify(v.get("id") or v.get("name"))
            item = {"fps": v["fps"], "frames": v["frames"], "width": v["width"], "height": v["height"],
                    "before_label": v.get("before_label", "Stock"), "after_label": v.get("after_label", "Remastered")}
            for side in ("before", "after"):
                item[side] = [out.copy(folder / f, f"video/{vid}-{side}{Path(f).suffix}") for f in v["files"][side]]
                item["poster_" + side] = out.copy(folder / v["posters"][side], f"video/{vid}-{side}.jpg")
            name = (v.get("name") or "").strip().lower()
            cands = [s for s in scenes if s["scene"].lower() == name and not s["video"]]
            exact = [s for s in cands if s.get("before_label", "").lower() == item["before_label"].lower()]
            target = (exact or cands or [None])[0]
            if target is None:
                target = {"id": "video-" + vid, "name": v.get("name", vid), "scene": v.get("name", vid),
                          "pair": f'{item["before_label"]} vs {item["after_label"]}', "note": v.get("note", ""),
                          "before": item["poster_before"], "after": item["poster_after"],
                          "before_full": "", "after_full": "", "before_label": item["before_label"],
                          "after_label": item["after_label"], "aspect": [v["width"], v["height"]], "crops": []}
                scenes.append(target)
            target["video"] = item
        out.inputs.append({"kind": "video", "path": str(folder), "scenes": len(man.get("scenes", []))})


# ------------------------------------------------------------------- HUD gate

def mask_boxes(mask: dict, scene: str, size) -> list:
    """The scene's UI boxes as pixel rects (x0, y0, x1, y1) at `size`, rounded outward for norm units."""
    sc = mask["scenes"][scene]
    units = sc.get("units", mask.get("units", "norm"))
    W, H = size
    out = []
    for b in sc["boxes"]:
        if units == "px":
            rw, rh = sc.get("ref_size", size)
            fx, fy = W / rw, H / rh
            x0, y0, x1, y1 = b["x"] * fx, b["y"] * fy, (b["x"] + b["w"]) * fx, (b["y"] + b["h"]) * fy
        else:
            x0, y0, x1, y1 = b["x"] * W, b["y"] * H, (b["x"] + b["w"]) * W, (b["y"] + b["h"]) * H
        x0, y0, x1, y1 = (round(v, 6) for v in (x0, y0, x1, y1))  # 0.1 + 0.2 must not reach the next pixel
        out.append({"name": b["name"], "rect": [max(0, math.floor(x0)), max(0, math.floor(y0)),
                                                 min(W, math.ceil(x1)), min(H, math.ceil(y1))]})
    return out


def diff_count(a, b) -> tuple:
    """(pixels with any channel different, largest channel difference) of two same-size RGB images."""
    _, ImageChops = pil()
    d = ImageChops.difference(a, b)
    r, g, bl = d.split()
    h = ImageChops.lighter(ImageChops.lighter(r, g), bl).histogram()
    changed = sum(h[1:])
    return changed, max((i for i, n in enumerate(h) if n), default=0)


def _crops(path: Path, boxes_for) -> dict:
    Image, _ = pil()
    with Image.open(path) as im:
        im = im.convert("RGB")
        boxes = boxes_for(im.size)
        return {"size": list(im.size), "boxes": boxes, "name": path.name,
                "crops": [im.crop(tuple(b["rect"])) for b in boxes], "path": path}


def best_pair(stocks: list, cands: list, boxes_for):
    """The stock / candidate pair with the fewest changed HUD pixels (animated HUD: matching phase)."""
    S = [_crops(p, boxes_for) for p in stocks]
    C = [_crops(p, boxes_for) for p in cands]
    best, tried = None, 0
    for s in S:
        for c in C:
            if s["size"] != c["size"]:
                continue
            tried += 1
            per = [diff_count(x, y) for x, y in zip(s["crops"], c["crops"])]
            key = (sum(p[0] for p in per), max((p[1] for p in per), default=0))
            if best is None or key < best[0]:
                best = (key, s, c, per)
            if key == (0, 0):
                return best + (tried,)
    return best + (tried,) if best else None


def build_gate(cfg: dict, expand, out: Out) -> dict | None:
    if not cfg or not cfg.get("pairs"):
        return None
    if not (out.images and pil()):
        out.note("gate", "Pillow not available: HUD proof strip needs the capture PNGs decoded")
        return None
    Image, _ = pil()
    mask_path = Path(expand(cfg["mask"]))
    mask = json.loads(mask_path.read_text(encoding="utf-8"))
    scene_key = cfg.get("mask_scene", mask.get("default_scene"))
    boxes_for = lambda size: mask_boxes(mask, scene_key, size)  # noqa: E731
    scenes = []
    for p in cfg["pairs"]:
        stocks = sorted(Path(f) for f in glob.glob(expand(p["stock"])))
        cands = sorted(Path(f) for f in glob.glob(expand(p["candidate"])))
        if not stocks or not cands:
            out.note("gate", f'{p["scene"]}: no captures match ({p["stock"]} / {p["candidate"]})')
            continue
        res = best_pair(stocks, cands, boxes_for)
        if res is None:
            out.note("gate", f'{p["scene"]}: stock and candidate sizes differ')
            continue
        (changed, mx), s, c, per, tried = res
        sid = slugify(p["scene"])
        boxes = []
        for b, (n, m), cs, cc in zip(s["boxes"], per, s["crops"], c["crops"]):
            x0, y0, x1, y1 = b["rect"]
            boxes.append({"name": b["name"], "rect": b["rect"], "pixels": (x1 - x0) * (y1 - y0), "changed": n,
                          "max_diff": m, "stock": out.png(cs, f"img/gate-{sid}-{slugify(b['name'])}-stock.png"),
                          "candidate": out.png(cc, f"img/gate-{sid}-{slugify(b['name'])}-cand.png")})
        with Image.open(c["path"]) as im:
            frame = out.jpeg(im, f"img/gate-{sid}-frame.jpg", max_w=1600, q=85)
        scenes.append({"scene": p["scene"], "size": s["size"], "pixels": sum(b["pixels"] for b in boxes),
                       "changed": changed, "max_diff": mx, "stock_name": s["name"], "candidate_name": c["name"],
                       "stock_run": Path(s["path"]).parent.parent.name, "candidate_run": Path(c["path"]).parent.parent.name,
                       "pairs_tried": tried, "pairs_available": len(stocks) * len(cands), "boxes": boxes, "frame": frame})
    if not scenes:
        return None
    out.inputs.append({"kind": "gate", "mask": str(mask_path), "mask_scene": scene_key, "scenes": len(scenes)})
    return {"mask_scene": scene_key, "scenes": scenes}


# ------------------------------------------------------------------- textures

def build_textures(items: list, expand, out: Out) -> list:
    if not items:
        return []
    if not (out.images and pil()):
        out.note("textures", "Pillow not available")
        return []
    try:
        import numpy as np
        sys.path.insert(0, str(REPO / "core" / "assets"))  # its modules import each other by bare name
        import ktx2
    except Exception as e:  # numpy missing, or the decoder's own imports
        out.note("textures", f"KTX2 reader not importable ({type(e).__name__}: {e})")
        return []
    Image, _ = pil()
    res = []
    for it in items:
        h = it["hash"]
        fmt = lambda s: expand(s).replace("{hash}", h)  # noqa: E731
        stock = Path(fmt(it["stock"]))
        cache = Path(fmt(it["cache"]))
        maps = {r: cache / f"{h}_{r}.ktx2" for r in ("albedo", "normal", "rough")}
        missing = [str(p) for p in [stock, maps["normal"], maps["rough"]] if not p.is_file()]
        if missing:
            out.note("textures", f'{it["name"]}: missing {missing[0]}')
            continue
        try:
            dec = {r: ktx2.decode_level(ktx2.read_ktx2(p), 0) for r, p in maps.items() if p.is_file()}
        except Exception as e:
            out.note("textures", f'{it["name"]}: cannot decode ({type(e).__name__}: {e})')
            continue
        tiles = []

        def tile(key, label, im, native, note):
            tiles.append({"key": key, "label": label, "size": f"{native[0]}x{native[1]}", "note": note,
                          "img": out.jpeg(im, f"img/tex-{h}-{key}.jpg", max_w=768, q=88)})

        with Image.open(stock) as im:
            tile("stock", "Stock", im.convert("RGB"), im.size, "the game's own texture, as dumped by hash")
        if "albedo" in dec:
            a = dec["albedo"]
            tile("albedo", "Albedo", Image.fromarray(a[..., :3]), (a.shape[1], a.shape[0]), "replacement colour, swapped by the host")
        n = dec["normal"]
        tile("normal", "Normal", Image.fromarray(n[..., :3]), (n.shape[1], n.shape[0]), "tangent-space normal, fragment slot 2")
        if int(n[..., 3].min()) < 250:
            tile("height", "Height", Image.fromarray(n[..., 3]), (n.shape[1], n.shape[0]), "the normal map's alpha: what parallax marches")
        r = dec["rough"]
        tile("rough", "Roughness", Image.fromarray(np.ascontiguousarray(r[..., 0])), (r.shape[1], r.shape[0]), "red channel, fragment slot 3")
        res.append({"hash": h, "name": it["name"], "note": it.get("note", ""), "cache": cache.name, "tiles": tiles})
    if res:
        out.inputs.append({"kind": "textures", "sets": len(res)})
    return res


# --------------------------------------------------------------------- budget

def build_budget(cfg: dict, expand, out: Out) -> dict:
    points = []
    for b in cfg.get("bench", []):
        p = Path(expand(b["file"]))
        if not p.is_file():
            out.note("bench", f"missing {p}")
            continue
        got = parse_bench(p.read_text(encoding="utf-8"), b.get("label", p.name), b.get("tier_phase"))
        out.inputs.append({"kind": "bench", "path": str(p), "points": len(got)})
        points += got
    profiles = []
    for pr in cfg.get("profiles", []):
        size = RES_PIXELS.get(pr["res"])

        def load(path):
            p = Path(expand(path))
            if not p.is_file():
                out.note("profile", f"missing {p}")
                return None
            return summarize_profile(parse_gpuprof(p.read_text(encoding="utf-8", errors="replace")),
                                     last=pr.get("frames", 8), size=size)

        base = load(pr["log"])
        if base is None:
            if Path(expand(pr["log"])).is_file():
                out.note("profile", f'{pr["log"]}: no profiled frame at {pr["res"]} with a G-buffer pass')
            continue
        variants = [(a["name"], s) for a in pr.get("without", []) if (s := load(a["log"]))]
        run = Path(expand(pr["log"])).parent.name
        profiles.append({"id": slugify(f'p{pr["phase"]}-{pr["scene"]}-{pr["res"]}'), "phase": pr["phase"],
                         "scene": pr["scene"], "res": pr["res"], "run": run, "note": pr.get("note", ""),
                         "split": composite_split(base, variants), **base})
        out.inputs.append({"kind": "profile", "path": expand(pr["log"]), "frames": base["frames_used"]})
    return {"bench": merge_bench(points), "profiles": profiles}


# ---------------------------------------------------------------- Astro sync

ASTRO_W, ASTRO_H = 1440, 810
FFMPEG_DIRS = ["/opt/homebrew/bin", "/usr/local/bin"]


def ffmpeg() -> str:
    p = shutil.which("ffmpeg") or next((f"{d}/ffmpeg" for d in FFMPEG_DIRS if Path(d, "ffmpeg").is_file()), None)
    if not p:
        raise SystemExit("ffmpeg not found: install it (brew install ffmpeg) or put it on PATH")
    return p


def stack_video(before: Path, after: Path, dst: Path, clip: dict | None, crf: int):
    """One H.264 file, `before` on top of `after`, each ASTRO_W x ASTRO_H. Stills become two frames."""
    scale = f"scale={ASTRO_W}:{ASTRO_H}:flags=lanczos,setsar=1"
    if clip:
        src = ["-i", str(before), "-i", str(after)]
        tail = ["-r", str(clip["fps"]), "-frames:v", str(clip["frames"])]
    else:
        src = ["-loop", "1", "-framerate", "2", "-i", str(before), "-loop", "1", "-framerate", "2", "-i", str(after)]
        tail = ["-r", "2", "-frames:v", "2"]
    cmd = [ffmpeg(), "-hide_banner", "-loglevel", "error", "-nostdin", "-y", *src, "-filter_complex",
           f"[0:v]{scale}[a];[1:v]{scale}[b];[a][b]vstack=inputs=2,format=yuvj420p", "-an", "-map_metadata", "-1",
           "-c:v", "libx264", "-preset", "slow", "-crf", str(crf), "-pix_fmt", "yuvj420p", "-color_range", "pc",
           "-fflags", "+bitexact", "-flags:v", "+bitexact", "-movflags", "+faststart", *tail, str(dst)]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode:
        raise SystemExit(f"ffmpeg failed for {dst.name}: {r.stderr.strip()[-800:]}")


def split_poster(before: Path, after: Path, at: float = 0.5):
    """The still the slider shows before its video loads: `before` left of the divider, `after` right of it."""
    Image, _ = pil()
    with Image.open(before) as a, Image.open(after) as b:
        a = a.convert("RGB").resize((ASTRO_W, ASTRO_H), Image.LANCZOS)
        b = b.convert("RGB").resize((ASTRO_W, ASTRO_H), Image.LANCZOS)
    x = round(max(0.0, min(1.0, at)) * ASTRO_W)
    if x < ASTRO_W:
        a.paste(b.crop((x, 0, ASTRO_W, ASTRO_H)), (x, 0))
    return a


def sync_astro(inputs: dict, assets_dir, data_path=None, work=None, showcase=None, videos=None) -> dict:
    """Write the Astro site's media folder and data file. Returns the data."""
    root = check_out(assets_dir)
    if not pil():
        raise SystemExit("--astro-assets needs Pillow (run with the work folder's or the assets venv's python)")
    if data_path is None:
        parts = root.parts
        if "public" not in parts:
            raise SystemExit("--astro-data is needed when the assets folder is not under a site's public/")
        site = Path(*parts[:len(parts) - 1 - parts[::-1].index("public")])
        data_path = site / "src" / "data" / "nxremix-fe3h.json"
        url = "/" + "/".join(parts[len(site.parts) + 1:])
    else:
        url = "/" + "/".join(root.parts[root.parts.index("public") + 1:]) if "public" in root.parts else ""
    data_path = check_out(data_path)
    work = str(Path(work or inputs.get("work", ".")).expanduser())
    cfg = inputs.get("astro", {})

    def expand(s: str) -> str:
        return str(Path(str(s).replace("{work}", work).replace("{repo}", str(REPO))).expanduser())

    old = []
    if data_path.is_file():
        try:
            old = list(json.loads(data_path.read_text(encoding="utf-8")).get("files", {}))
        except (ValueError, AttributeError):
            old = []
    root.mkdir(parents=True, exist_ok=True)
    out = Out(root)

    sc_dir = Path(expand(showcase or inputs.get("showcase", "")))
    if not (sc_dir / "index.html").is_file():
        raise SystemExit(f"no showcase at {sc_dir}")
    sc = parse_showcase(sc_dir)
    clips = {}
    for v in [Path(expand(x)) for x in (videos if videos is not None else inputs.get("videos", []))]:
        if (v / "manifest.json").is_file():
            for item in json.loads((v / "manifest.json").read_text(encoding="utf-8")).get("scenes", []):
                clips[(item.get("name") or "").strip().lower()] = (v, item)
    want = re.compile(cfg.get("pairs", "."), re.I)
    use_clips = cfg.get("clips", True)
    scenes, seen = [], set()
    for s in sc["scenes"]:
        slug = slugify(s["scene"])
        if not want.search(s["id"] or s["name"]) or slug in seen:
            continue
        seen.add(slug)
        before, after = sc_dir / s["before"], sc_dir / s["after"]
        clip = clips.get(s["scene"].lower()) if use_clips else None
        left, right = s["before_label"], s["after_label"]
        if clip:
            vdir, item = clip
            stack_video(vdir / item["files"]["before"][0], vdir / item["files"]["after"][0], out.path(f"{slug}.mp4"),
                        {"fps": item["fps"], "frames": item["frames"]}, cfg.get("clip_crf", 27))
            pa, pb = vdir / item["posters"]["before"], vdir / item["posters"]["after"]
            left, right = item.get("before_label", left), item.get("after_label", right)
        else:
            stack_video(before, after, out.path(f"{slug}.mp4"), None, cfg.get("still_crf", 21))
            pa, pb = before, after
        out.done(f"{slug}.mp4")
        at = cfg.get("divider", {}).get(slug, 0.5)
        out.jpeg(split_poster(pa, pb, at), f"{slug}.jpg", q=cfg.get("poster_q", 74))
        scenes.append({"slug": slug, "scene": s["scene"], "left": left, "right": right, "note": s["note"],
                       "src": f"{url}/{slug}.mp4", "poster": f"{url}/{slug}.jpg", "width": ASTRO_W, "height": ASTRO_H,
                       "divider": at, "clip": bool(clip)})

    budget = build_budget(inputs, expand, out)
    for p in budget["profiles"]:
        for k in ("frame_numbers",):
            p.pop(k, None)

    gate = None
    gcfg = dict(inputs.get("gate") or {})
    if gcfg.get("pairs"):
        Image, _ = pil()
        mask = json.loads(Path(expand(gcfg["mask"])).read_text(encoding="utf-8"))
        key = gcfg.get("mask_scene", mask.get("default_scene"))
        shown = [x.lower() for x in cfg.get("gate_images", [gcfg["pairs"][0]["scene"]])]
        rows = []
        for p in gcfg["pairs"]:
            stocks = sorted(Path(f) for f in glob.glob(expand(p["stock"])))
            cands = sorted(Path(f) for f in glob.glob(expand(p["candidate"])))
            res = best_pair(stocks, cands, lambda size: mask_boxes(mask, key, size)) if stocks and cands else None
            if res is None:
                out.note("gate", f'{p["scene"]}: no matching captures')
                continue
            (changed, mx), s, c, per, tried = res
            row = {"scene": p["scene"], "size": s["size"], "changed": changed, "max_diff": mx,
                   "pixels": sum((b["rect"][2] - b["rect"][0]) * (b["rect"][3] - b["rect"][1]) for b in s["boxes"]),
                   "stock": f'{Path(s["path"]).parent.parent.name}/{s["name"]}',
                   "candidate": f'{Path(c["path"]).parent.parent.name}/{c["name"]}', "boxes": []}
            if p["scene"].lower() in shown:
                sid = slugify(p["scene"])
                for b, (n, m), cs, cc in zip(s["boxes"], per, s["crops"], c["crops"]):
                    x0, y0, x1, y1 = b["rect"]
                    name = slugify(b["name"])
                    row["boxes"].append({
                        "name": b["name"].replace("_", " "), "rect": b["rect"], "pixels": (x1 - x0) * (y1 - y0),
                        "changed": n, "max_diff": m, "width": x1 - x0, "height": y1 - y0,
                        "stock": f'{url}/{out.png(cs, f"hud-{sid}-{name}-stock.png")}',
                        "candidate": f'{url}/{out.png(cc, f"hud-{sid}-{name}-after.png")}'})
            rows.append(row)
        if rows:
            gate = {"mask_scene": key, "scenes": rows}

    for f in old:
        if f not in out.files and (root / f).is_file() and Path(f).name == f:
            (root / f).unlink()
    data = {"note": "Written by nx-remix tools/build_site.py --astro-assets. Do not edit: run the sync again.",
            "base": url, "stats": sc["metrics"], "scenes": scenes, "bench": budget["bench"],
            "profiles": budget["profiles"], "gate": gate,
            "passes": json.loads((SITE / "content.json").read_text(encoding="utf-8"))["passes"], "skipped": out.skipped,
            "files": dict(sorted(out.files.items())), "bytes": sum(out.files.values())}
    data_path.parent.mkdir(parents=True, exist_ok=True)
    data_path.write_text(json.dumps(data, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return {"data": data, "data_path": data_path, "root": root}


# ----------------------------------------------------------------------- page

def e(s) -> str:
    return html.escape(str(s))


def fmt_ms(x: float) -> str:
    return f"{x:.1f}"


def render_stats(metrics: list) -> str:
    return "".join(f'<div class="stat"><dt>{e(m["label"])}</dt><dd>{e(m["value"])}</dd></div>' for m in metrics)


def render_bench_table(bench: list, phases: list) -> str:
    """The table view of the chart: every benchmark point, one row per scene and size."""
    res_order = list(RES_PIXELS)
    keys = sorted({(p["scene"], p["res"]) for p in bench}, key=lambda k: (k[0], res_order.index(k[1])))
    by = {(p["scene"], p["res"], p["phase"]): p for p in bench}
    head = "".join(f'<th scope="col">Phase {n}</th>' for n in phases)
    rows = []
    for scene, res in keys:
        cells = []
        for n in phases:
            p = by.get((scene, res, n))
            cells.append(f'<td>{fmt_ms(p["ms"])} ms <span class="dim">{p["fps"]:.0f} fps</span></td>' if p
                         else '<td class="dim">not measured</td>')
        rows.append(f'<tr><th scope="row">{e(scene)}</th><td>{e(res)}</td>{"".join(cells)}</tr>')
    return (f'<table class="data"><thead><tr><th scope="col">Scene</th><th scope="col">Render size</th>{head}</tr></thead>'
            f'<tbody>{"".join(rows)}</tbody></table>')


def render_page(data: dict, content: dict) -> str:
    page = (SITE / "index.html").read_text(encoding="utf-8")
    blob = json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False).replace("</", "<\\/")
    hero = next((s for s in data["scenes"] if s["id"] == data.get("hero")), data["scenes"][0] if data["scenes"] else None)
    hero_img = ""
    if hero:
        hero_img = (f'<img class="wipe-b" src="{e(hero["before"])}" alt="{e(hero["before_label"])}" draggable="false">'
                    f'<img class="wipe-a" src="{e(hero["after"])}" alt="{e(hero["after_label"])}" draggable="false">')
    parts = {
        "TITLE": e(content["title"]),
        "DESCRIPTION": e(content["description"]),
        "CSS": (SITE / "site.css").read_text(encoding="utf-8"),
        "JS": (SITE / "site.js").read_text(encoding="utf-8"),
        "DATA": blob,
        "STATS": render_stats(data["stats"]),
        "HERO_IMG": hero_img,
        "HERO_ASPECT": "/".join(str(x) for x in (hero["aspect"] if hero else [16, 9])),
        "BENCH_TABLE": render_bench_table(data["budget"]["bench"], content["phases_shown"]),
    }
    missing = [k for k in parts if "{{" + k + "}}" not in page]
    if missing:
        raise SystemExit(f"site/index.html has no {{{{{missing[0]}}}}} placeholder")
    page = re.sub(r"\{\{([A-Z_]+)\}\}", lambda m: parts.get(m[1], m[0]), page)
    left = re.search(r"\{\{[A-Z_]+\}\}", page.split("<script", 1)[0])
    if left:
        raise SystemExit(f"site/index.html: unknown placeholder {left[0]}")
    return page


def build(inputs: dict, out_dir, work=None, showcase=None, videos=None, full=False, images=True) -> dict:
    root = check_out(out_dir)
    work = str(Path(work or inputs.get("work", ".")).expanduser())

    def expand(s: str) -> str:
        return str(Path(str(s).replace("{work}", work).replace("{repo}", str(REPO))).expanduser())

    content = json.loads((SITE / "content.json").read_text(encoding="utf-8"))
    for sub in ("img", "video"):
        shutil.rmtree(root / sub, ignore_errors=True)
    root.mkdir(parents=True, exist_ok=True)
    out = Out(root, images)

    sc_dir = Path(expand(showcase or inputs.get("showcase", "")))
    if (sc_dir / "index.html").is_file():
        sc = build_scenes(sc_dir, out, full)
    else:
        out.note("showcase", f"no index.html in {sc_dir}")
        sc = {"title": "", "subtitle": "", "metrics": [], "scenes": []}
    vdirs = [Path(expand(v)) for v in (videos if videos is not None else inputs.get("videos", []))]
    attach_videos(sc["scenes"], [v for v in vdirs if v.is_dir()], out)
    for v in vdirs:
        if not v.is_dir():
            out.note("video", f"missing {v}")

    data = {
        "stats": sc["metrics"] or content.get("stats", []),
        "scenes": sc["scenes"],
        "hero": next((s["id"] for s in sc["scenes"] if re.search(inputs.get("hero", "^$"), s["id"])), None),
        "budget": build_budget(inputs, expand, out),
        "gate": build_gate(inputs.get("gate"), expand, out),
        "textures": build_textures(inputs.get("textures", []), expand, out),
        "passes": content["passes"],
        "phases": content["phases"],
        "pipeline": content["pipeline"],
    }
    (root / "index.html").write_text(render_page(data, content), encoding="utf-8")
    out.done("index.html")
    report = {"files": dict(sorted(out.files.items())), "bytes": sum(out.files.values()),
              "inputs": out.inputs, "skipped": out.skipped}
    (root / "build.json").write_text(json.dumps(report, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return {"data": data, "report": report, "index": root / "index.html"}


def main(argv=None):
    ap = argparse.ArgumentParser(description="Build the NXRemix project site from real artifacts.")
    ap.add_argument("--out", help="output folder for the standalone site (outside this repo)")
    ap.add_argument("--astro-assets", help="sync web-sized media into this folder of an Astro site's public/")
    ap.add_argument("--astro-data", help="the JSON file the Astro page imports (default <site>/src/data/nxremix-fe3h.json)")
    ap.add_argument("--inputs", default=str(SITE / "inputs.json"), help="artifact list (default site/inputs.json)")
    ap.add_argument("--work", help="the game's work folder ({work} in the inputs file)")
    ap.add_argument("--showcase", help="a tools/showcase.py output folder (overrides the inputs file)")
    ap.add_argument("--video", action="append", help="a video_showcase.py output folder (repeatable)")
    ap.add_argument("--full", action="store_true", help="also copy the full-size frames (large)")
    ap.add_argument("--no-images", action="store_true", help="skip everything that needs Pillow")
    ap.add_argument("--dump-data", action="store_true", help="print the page's data as JSON")
    a = ap.parse_args(argv)
    inputs = json.loads(Path(a.inputs).read_text(encoding="utf-8"))
    if not (a.out or a.astro_assets):
        ap.error("give --out, --astro-assets, or both")
    if a.astro_assets:
        r = sync_astro(inputs, a.astro_assets, a.astro_data, a.work, a.showcase, a.video)
        d = r["data"]
        print(f'{r["root"]}  ({len(d["files"])} files, {d["bytes"] / 1e6:.2f} MB), data {r["data_path"]}', file=sys.stderr)
        for f, n in d["files"].items():
            if n > (1_000_000 if f.endswith(".mp4") else 300_000):
                print(f"over the site's size budget: {f} ({n / 1e3:.0f} KB)", file=sys.stderr)
        for x in d["skipped"]:
            print(f'skipped {x["section"]}: {x["why"]}', file=sys.stderr)
        if not a.out:
            return
    r = build(inputs, a.out, a.work, a.showcase, a.video, a.full, not a.no_images)
    if a.dump_data:
        print(json.dumps(r["data"], indent=1, sort_keys=True))
    rep = r["report"]
    print(f'{r["index"]}  ({len(rep["files"])} files, {rep["bytes"] / 1e6:.1f} MB)', file=sys.stderr)
    for s in rep["skipped"]:
        print(f'skipped {s["section"]}: {s["why"]}', file=sys.stderr)


if __name__ == "__main__":
    sys.exit(main())
