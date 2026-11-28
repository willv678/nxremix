#!/usr/bin/env python3
"""Synced before/after video wipe slider from capture pairs.

    python -I tools/video_showcase.py spec.json [--out DIR]
    python -I tools/video_showcase.py --before A --after B --out DIR [--name N]
        [--fps 30] [--title T] [--before-label Stock] [--after-label Remastered]
        [--webm] [--height 1080] [--crf 18]

Writes <out>/index.html, <out>/manifest.json and <out>/video/. Each scene is two
stacked videos (before under, after on top and clipped by a draggable wipe bar)
that play as one frame-locked loop. The page is self-contained (inline CSS/JS,
no network) and works from file://. Output is game-derived, so the tool refuses
to write inside this repo. Needs ffmpeg and ffprobe.

Spec (JSON):
  title, subtitle, out
  fps (default 30), height (optional max output height), crf (default 18),
  gop (optional keyframe interval), webm (bool: add a VP9 source),
  fragment (bool: also write <out>/fragment.html), autoplay (bool),
  before_label, after_label (defaults Stock / Remastered)
  scenes: [{name, note, before, after, before_label, after_label,
            fps, start, frames, height, crf, gop}]
before / after is one of: a video file (mp4/mov/mkv/webm/m4v), a directory of
frames (png/jpg, natural order: frame_2 before frame_10), a glob pattern, or a
list of image paths (used in the order given). Relative paths resolve against
the spec file's folder. --before / --after also take several image paths.

Encoding: both sides get the same frame count (the shorter side after
start/frames trimming; a cut is reported), the same constant fps and the same
even dimensions (the after side's, capped by height; the before side is scaled
to it with Lanczos). H.264 yuv420p, no audio, no B-frames, +faststart, bt709
tags, every frame a keyframe for loops up to 60 frames and one every half
second above that. Image bursts are one frame per image. Video inputs are
re-encoded and resampled to fps by time, so a source at another rate drops or
repeats frames (reported); start/frames count frames at the output fps. Both
outputs are checked with ffprobe before the page is written.

Keys on the page: Space play/pause, Left/Right one frame (Shift: 10), S 0.5x,
1/2/3 wipe to before/middle/after, [ ] nudge the wipe, Home first frame.
"""
import argparse
import glob
import html
import json
import re
import shutil
import subprocess
import sys
import tempfile
from fractions import Fraction
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
VIDEO_EXT = {".mp4", ".mov", ".mkv", ".webm", ".m4v"}
IMAGE_EXT = {".png", ".jpg", ".jpeg"}
TOOL_DIRS = ["/opt/homebrew/bin", "/usr/local/bin"]
INTRA_MAX = 60  # loops up to this many frames are encoded all-intra
DEFAULTS = {"fps": 30, "crf": 18, "height": None, "gop": None}


def check_out(out: Path) -> Path:
    out = Path(out).expanduser().resolve()
    if out == REPO or REPO in out.parents:
        raise SystemExit(f"refusing to write inside the repo: {out}")
    return out


def slug(s: str, i: int) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")
    return f"{i + 1:02d}-{s or 'scene'}"


def say(msg: str):
    print(msg, file=sys.stderr)


def tool(name: str) -> str:
    p = shutil.which(name)
    if p:
        return p
    for d in TOOL_DIRS:
        if (Path(d) / name).is_file():
            return str(Path(d) / name)
    raise SystemExit(f"{name} not found: install ffmpeg (brew install ffmpeg) or put it on PATH")


def run(cmd: list) -> str:
    cmd = [str(c) for c in cmd]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode:
        raise SystemExit(f"{Path(cmd[0]).name} failed ({r.returncode}): {' '.join(cmd)}\n"
                         f"{r.stderr.strip()[-2000:]}")
    return r.stdout


def has_encoder(name: str) -> bool:
    return bool(re.search(rf"^\s*V\S*\s+{re.escape(name)}\s", run([tool("ffmpeg"), "-hide_banner", "-encoders"]), re.M))


def parse_fps(v) -> Fraction:
    try:
        if isinstance(v, bool):
            raise ValueError
        f = Fraction(str(v))
    except (ValueError, ZeroDivisionError):
        raise SystemExit(f"spec: bad fps {v!r}") from None
    if f <= 0:
        raise SystemExit(f"spec: fps must be positive, got {v!r}")
    return f


def natural_key(s) -> list:
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", str(s))]


def resolve_input(src, base=None) -> dict:
    """{"kind": "video", "path"} or {"kind": "frames", "files": [...]}."""
    base = Path(base) if base else Path.cwd()

    def full(s):
        p = Path(str(s)).expanduser()
        return p if p.is_absolute() else base / p

    def images(paths, what):
        bad = [str(p) for p in paths if p.suffix.lower() not in IMAGE_EXT or not p.is_file()]
        if bad:
            raise SystemExit(f"{what}: not an image file (png/jpg): {bad[0]}")
        if not paths:
            raise SystemExit(f"{what}: no frames (png/jpg)")
        return {"kind": "frames", "files": paths}

    if isinstance(src, (list, tuple)):
        return images([full(s) for s in src], "frame list")
    if not isinstance(src, str) or not src:
        raise SystemExit(f"spec: before/after must be a path, a glob or a list of images, got {src!r}")
    p = full(src)
    if p.is_dir():
        files = [f for f in p.iterdir() if f.suffix.lower() in IMAGE_EXT and f.is_file()]
        return images(sorted(files, key=lambda f: natural_key(f.name)), str(p))
    if p.is_file():
        ext = p.suffix.lower()
        if ext in VIDEO_EXT:
            return {"kind": "video", "path": p}
        if ext in IMAGE_EXT:
            return images([p], str(p))
        raise SystemExit(f"{p}: not a video ({'/'.join(sorted(x[1:] for x in VIDEO_EXT))}) or an image")
    if any(c in src for c in "*?["):
        files = [Path(f) for f in glob.glob(str(p), recursive=True)]
        files = [f for f in files if f.suffix.lower() in IMAGE_EXT and f.is_file()]
        return images(sorted(files, key=natural_key), f"glob {src}")
    raise SystemExit(f"input not found: {p}")


def probe(path, count=False) -> dict:
    """First video stream's fields, plus "audio" (number of audio streams)."""
    cmd = [tool("ffprobe"), "-v", "error"] + (["-count_frames"] if count else []) + [
        "-show_entries", "stream=codec_type,codec_name,width,height,pix_fmt,has_b_frames,"
        "r_frame_rate,avg_frame_rate,nb_read_frames", "-of", "json", path]
    streams = json.loads(run(cmd)).get("streams", [])
    vid = [s for s in streams if s.get("codec_type") == "video"]
    if not vid:
        raise SystemExit(f"{path}: no video stream")
    return dict(vid[0], audio=sum(s.get("codec_type") == "audio" for s in streams))


def rate_of(info: dict):
    try:
        return Fraction(info.get("avg_frame_rate") or "0")
    except (ValueError, ZeroDivisionError):
        return None


def count_frames(inp: dict, fps: Fraction) -> int:
    """Frames the side yields at the output fps, before trimming."""
    if inp["kind"] == "frames":
        return len(inp["files"])
    out = run([tool("ffmpeg"), "-v", "error", "-nostdin", "-nostats", "-progress", "pipe:1",
               "-i", inp["path"], "-map", "0:v:0", "-vf", f"fps={fps}", "-an", "-f", "null", "-"])
    got = re.findall(r"^frame=\s*(\d+)", out, re.M)
    return int(got[-1]) if got else 0


def out_size(src: tuple, height=None) -> tuple:
    w, h = src
    if height and h > height:
        w, h = round(w * height / h), height
    return max(2, w - w % 2), max(2, h - h % 2)


def gop_for(n: int, fps: Fraction, gop=None) -> int:
    return int(gop) if gop else (1 if n <= INTRA_MAX else max(1, round(fps / 2)))


def link_frames(files: list, tmp: Path) -> str:
    """Numbered links (copies if links fail) so any file name works; returns the pattern."""
    exts = {".jpg" if f.suffix.lower() == ".jpeg" else f.suffix.lower() for f in files}
    if len(exts) != 1:
        raise SystemExit(f"a burst must be all png or all jpg, got {sorted(exts)} near {files[0]}")
    ext = exts.pop()
    for k, f in enumerate(files):
        dst = tmp / f"{k:06d}{ext}"
        try:
            dst.symlink_to(Path(f).resolve())
        except OSError:
            shutil.copyfile(f, dst)
    return str(tmp / f"%06d{ext}")


def encode(inp: dict, dst: Path, fps: Fraction, size: tuple, start: int, n: int,
           gop: int, crf: int, vp9=False):
    vf = [f"scale={size[0]}:{size[1]}:flags=lanczos:out_color_matrix=bt709:out_range=tv",
          "setsar=1", "format=yuv420p"]
    if vp9:
        codec = ["-c:v", "libvpx-vp9", "-crf", min(63, crf + 12), "-b:v", "0", "-auto-alt-ref", "0",
                 "-row-mt", "1", "-deadline", "good", "-cpu-used", "2"]
        tail = []
    else:
        codec = ["-c:v", "libx264", "-preset", "medium", "-profile:v", "high", "-crf", crf, "-bf", "0"]
        tail = ["-movflags", "+faststart"]
    with tempfile.TemporaryDirectory(prefix="nxr-vs-") as tmp:
        if inp["kind"] == "frames":
            src = ["-framerate", fps, "-start_number", "0",
                   "-i", link_frames(inp["files"][start:start + n], Path(tmp))]
        else:
            src = ["-i", inp["path"]]
            vf = [f"fps={fps}", f"trim=start_frame={start}:end_frame={start + n}", "setpts=PTS-STARTPTS"] + vf
        run([tool("ffmpeg"), "-hide_banner", "-loglevel", "error", "-nostdin", "-y", *src,
             "-map", "0:v:0", "-vf", ",".join(vf), "-an", "-sn", "-dn", "-map_metadata", "-1", *codec,
             "-pix_fmt", "yuv420p", "-g", gop, "-r", fps, "-fps_mode", "cfr", "-frames:v", n,
             "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
             "-color_range", "tv", *tail, dst])


def verify(path: Path, n: int, size: tuple, fps: Fraction, h264=True) -> tuple:
    v = probe(path, count=True)
    got = (int(v.get("nb_read_frames") or -1), v.get("width"), v.get("height"))
    if got != (n, *size):
        raise SystemExit(f"{path.name}: expected {n} frames at {size[0]}x{size[1]}, "
                         f"ffprobe read {got[0]} at {got[1]}x{got[2]}")
    if v["audio"] or v.get("pix_fmt") != "yuv420p":
        raise SystemExit(f"{path.name}: expected yuv420p and no audio, got {v.get('pix_fmt')}, {v['audio']} audio")
    if h264:
        rates = {Fraction(v["r_frame_rate"]), Fraction(v["avg_frame_rate"])}
        if rates != {fps} or v.get("has_b_frames"):
            raise SystemExit(f"{path.name}: expected constant {fps} fps and no B-frames, got "
                             f"{v['r_frame_rate']} / {v['avg_frame_rate']}, has_b_frames {v.get('has_b_frames')}")
    return got


def first(*vals):
    return next((v for v in vals if v is not None), None)


def validate(spec: dict):
    if not isinstance(spec, dict):
        raise SystemExit("spec: must be a JSON object")
    scenes = spec.get("scenes")
    if not isinstance(scenes, list) or not scenes:
        raise SystemExit("spec has no scenes")

    def ints(d, where):
        for k, lo, hi in (("crf", 0, 51), ("height", 2, 1 << 15), ("gop", 1, 1 << 15),
                          ("start", 0, 1 << 30), ("frames", 1, 1 << 30)):
            v = d.get(k)
            if v is None or (where == "spec" and k in ("start", "frames")):
                continue
            if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
                raise SystemExit(f"{where}: {k} must be an integer within {lo}..{hi}, got {v!r}")
        if d.get("fps") is not None:
            parse_fps(d["fps"])

    ints(spec, "spec")
    for i, sc in enumerate(scenes):
        where = f"scene {i + 1}"
        if not isinstance(sc, dict):
            raise SystemExit(f"{where}: must be an object")
        for side in ("before", "after"):
            v = sc.get(side)
            ok = (isinstance(v, str) and v) or (isinstance(v, list) and v and all(isinstance(x, str) and x for x in v))
            if not ok:
                raise SystemExit(f"{where}: '{side}' must be a path, a glob or a non-empty list of image paths")
        ints(sc, where)


def build_scene(sc: dict, i: int, out: Path, spec: dict, base=None) -> dict:
    name = sc.get("name", "")
    sid = slug(name, i)
    tag = f"scene {i + 1} ({name or sid})"
    opt = {k: first(sc.get(k), spec.get(k), d) for k, d in DEFAULTS.items()}
    fps = parse_fps(opt["fps"])
    sides = {t: resolve_input(sc[t], base) for t in ("before", "after")}
    info = {t: probe(s["path"] if s["kind"] == "video" else s["files"][0]) for t, s in sides.items()}
    for t, s in sides.items():
        r = rate_of(info[t])
        if s["kind"] == "video" and r and r != fps:
            say(f"{tag}: {t} video is {float(r):.3f} fps, resampled to {float(fps):.3f} (frames dropped or repeated)")
    start = sc.get("start") or 0
    have = {t: count_frames(s, fps) - start for t, s in sides.items()}
    n = min(have.values())
    if n < 1:
        raise SystemExit(f"{tag}: no frames left after start={start} "
                         f"(before {have['before'] + start}, after {have['after'] + start})")
    cut = sorted(t for t in have if have[t] > n) if sc.get("frames") is None or sc["frames"] > n else []
    n = min(n, sc.get("frames") or n)
    if cut:
        say(f"{tag}: before has {have['before']} frames, after {have['after']}; {cut[0]} cut to {n}")
    size = out_size((info["after"]["width"], info["after"]["height"]), opt["height"])
    gop = gop_for(n, fps, opt["gop"])
    files, posters, checks = {}, {}, {}
    for t, s in sides.items():
        files[t] = [f"video/{sid}-{t}.mp4"]
        encode(s, out / files[t][0], fps, size, start, n, gop, opt["crf"])
        checks[t] = verify(out / files[t][0], n, size, fps)
        if spec.get("webm"):
            files[t].append(f"video/{sid}-{t}.webm")
            encode(s, out / files[t][1], fps, size, start, n, gop, opt["crf"], vp9=True)
            if verify(out / files[t][1], n, size, fps, h264=False) != checks[t]:
                raise SystemExit(f"{tag}: {t} webm and mp4 differ")
        posters[t] = f"video/{sid}-{t}.jpg"
        run([tool("ffmpeg"), "-hide_banner", "-loglevel", "error", "-nostdin", "-y", "-i", out / files[t][0],
             "-frames:v", "1", "-q:v", "3", "-update", "1", out / posters[t]])
    if checks["before"] != checks["after"]:
        raise SystemExit(f"{tag}: sides differ after encoding: before {checks['before']}, after {checks['after']}")
    return {"id": sid, "name": name, "note": sc.get("note", ""),
            "before_label": first(sc.get("before_label"), spec.get("before_label"), "Stock"),
            "after_label": first(sc.get("after_label"), spec.get("after_label"), "Remastered"),
            "frames": n, "fps": float(fps), "rate": str(fps), "width": size[0], "height": size[1],
            "duration": float(n / fps), "gop": gop, "start": start,
            "source_frames": {t: have[t] + start for t in have}, "truncated": cut,
            "inputs": {t: s["kind"] for t, s in sides.items()},
            "files": files, "posters": posters, "autoplay": bool(spec.get("autoplay"))}


def e(s) -> str:
    return html.escape(str(s))


def num(x: float) -> str:
    return f"{x:.6f}".rstrip("0").rstrip(".")


def render_scene(s: dict, prefix: str = "") -> str:
    sid = e(s["id"])

    def video(t):
        kind = {".mp4": "video/mp4", ".webm": "video/webm"}
        srcs = "".join(f'<source src="{e(prefix + f)}" type="{kind[Path(f).suffix]}">' for f in s["files"][t])
        return (f'<video class="vs-{t[0]}" muted loop playsinline preload="auto" disablepictureinpicture '
                f'poster="{e(prefix + s["posters"][t])}" aria-label="{e(s[t + "_label"])}">{srcs}</video>')

    return f'''<section class="vs-scene" id="{sid}" data-fps="{num(s["fps"])}" data-frames="{s["frames"]}" data-autoplay="{int(s["autoplay"])}">
<header><h2>{e(s["name"])}</h2><p>{e(s["note"])}</p></header>
<div class="vs-stage" tabindex="0" role="slider" aria-label="Before and after wipe: {e(s["name"])}" aria-valuemin="0" aria-valuemax="100" aria-valuenow="50" style="aspect-ratio:{s["width"]}/{s["height"]}">
{video("before")}{video("after")}
<span class="vs-tag vs-l">{e(s["before_label"])}</span><span class="vs-tag vs-r">{e(s["after_label"])}</span><div class="vs-bar"><i></i></div></div>
<div class="vs-ctl"><button type="button" class="vs-play" id="{sid}-play" aria-pressed="false">Play</button><button type="button" class="vs-slow" id="{sid}-slow" aria-pressed="false" title="Slow motion (S)">0.5x</button><button type="button" class="vs-prev" id="{sid}-prev" aria-label="Previous frame" title="Previous frame (Left)">&lt;</button><button type="button" class="vs-next" id="{sid}-next" aria-label="Next frame" title="Next frame (Right)">&gt;</button>
<span class="vs-count" id="{sid}-count">frame 1 / {s["frames"]}</span><input type="range" class="vs-scrub" id="{sid}-scrub" min="0" max="{s["frames"] - 1}" step="1" value="0" aria-label="Frame">
<span class="vs-sync" id="{sid}-drift" title="Offset between the two videos, and how often the follower was re-seeked">drift 0.0 ms, resyncs 0</span><span class="vs-info">{s["width"]}x{s["height"]}, {num(s["fps"])} fps</span></div>
</section>'''


CSS = """
.vs{--vs-fg:#e6e6e8;--vs-mut:#8b8b92;--vs-line:#25252a;color:var(--vs-fg);font:15px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif}
.vs *{box-sizing:border-box}
.vs-scene{margin-top:44px}.vs-scene header h2{margin:0;font-size:22px;font-weight:600}.vs-scene header p{margin:2px 0 12px;color:var(--vs-mut)}
.vs-stage{position:relative;width:100%;overflow:hidden;border-radius:8px;background:#000;cursor:ew-resize;touch-action:pan-y;user-select:none;-webkit-user-select:none;outline-offset:3px;--p:50%}
.vs-stage video{position:absolute;inset:0;width:100%;height:100%;display:block;object-fit:fill;pointer-events:none}
.vs-stage .vs-a{clip-path:inset(0 0 0 var(--p))}
.vs-bar{position:absolute;top:0;bottom:0;left:var(--p);width:2px;margin-left:-1px;background:#fff;box-shadow:0 0 0 1px #0006;pointer-events:none}
.vs-bar i{position:absolute;top:50%;left:50%;width:34px;height:34px;margin:-17px;border-radius:50%;background:#fff;box-shadow:0 1px 6px #0008}
.vs-bar i:before,.vs-bar i:after{content:"";position:absolute;top:12px;border:5px solid transparent}
.vs-bar i:before{left:3px;border-right-color:#222}.vs-bar i:after{right:3px;border-left-color:#222}
.vs-tag{position:absolute;top:10px;padding:3px 9px;border-radius:99px;background:#000a;font-size:12px;pointer-events:none}.vs-tag.vs-l{left:10px}.vs-tag.vs-r{right:10px}
.vs-ctl{display:flex;flex-wrap:wrap;gap:8px 10px;align-items:center;margin-top:10px}
.vs-ctl button{background:none;color:var(--vs-fg);border:1px solid var(--vs-line);border-radius:6px;padding:6px 12px;min-width:40px;font:inherit;font-size:13px;cursor:pointer}
.vs-ctl button:hover,.vs-ctl button[aria-pressed=true]{border-color:var(--vs-mut)}
.vs-ctl .vs-play{min-width:68px}
.vs-count,.vs-sync,.vs-info{font-size:12px;font-variant-numeric:tabular-nums;white-space:nowrap;color:var(--vs-mut)}
.vs-count{color:var(--vs-fg);min-width:104px}.vs-sync{min-width:150px}
.vs-scrub{flex:1 1 200px;min-width:120px;margin:0;accent-color:#e6e6e8}
.vs-wait .vs-count:after{content:" (loading)";color:var(--vs-mut)}
.vs-keys{margin:14px 0 0;color:var(--vs-mut);font-size:12px}
@media(max-width:560px){.vs-scrub{flex-basis:100%;order:9}.vs-info{display:none}}
"""

PAGE_CSS = """
html{background:#0e0e10}body{margin:0;background:#0e0e10;color:#e6e6e8;font:15px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif}
main{max-width:1500px;margin:0 auto;padding:0 16px 64px}
.top{padding:40px 0 0}.top h1{font-size:clamp(24px,4vw,38px);margin:0 0 6px;font-weight:600;letter-spacing:-.01em}
.top p{margin:0;color:#8b8b92}
@media(max-width:560px){main{padding:0 12px 48px}.top{padding-top:24px}}
"""

# The block between the vs-pure markers is the sync math; the tests extract it and run it under node.
JS = """
(function(){
'use strict';
/*vs-pure-begin*/
function timeOf(i,fps){return (i+0.5)/fps}
function frameOf(t,fps,n){var i=Math.floor(t*fps+1e-6);return i<0?0:(i>n-1?n-1:i)}
function wrapFrame(i,n){return ((i%n)+n)%n}
function wrapTime(t,dur){return dur>0?((t%dur)+dur)%dur:t}
function drift(tA,tB,dur){var d=tB-tA;if(dur>0){if(d>dur/2)d-=dur;else if(d<-dur/2)d+=dur}return d}
function needsResync(tA,tB,fps,dur){return Math.abs(drift(tA,tB,dur))>0.5/fps}
function wrapped(prev,now,dur){return dur>0&&prev-now>dur/2}
/*vs-pure-end*/
var G=window.vsShared=window.vsShared||{scenes:[],last:null,keys:false};
function init(sc){
 if(sc.vsApi)return;
 var fps=parseFloat(sc.dataset.fps),n=parseInt(sc.dataset.frames,10),dur=n/fps;
 function q(s){return sc.querySelector(s)}
 var stage=q('.vs-stage'),a=q('.vs-a'),b=q('.vs-b'),bPlay=q('.vs-play'),bSlow=q('.vs-slow'),
     bPrev=q('.vs-prev'),bNext=q('.vs-next'),scrub=q('.vs-scrub'),count=q('.vs-count'),sync=q('.vs-sync');
 /* a (after) is the master clock, b (before) follows it */
 var st={playing:false,auto:sc.dataset.autoplay==='1',slow:false,frame:0,resyncs:0,lead:0,last:0,t0:0,prevT:0,p:50,vis:0,k:0,drag:false};
 var api={el:sc,state:st};
 function rate(){return st.slow?0.5:1}
 function ui(){
  count.textContent='frame '+(st.frame+1)+' / '+n;scrub.value=st.frame;
  bPlay.textContent=st.playing?'Pause':'Play';bPlay.setAttribute('aria-pressed',st.playing);bSlow.setAttribute('aria-pressed',st.slow)
 }
 function show(d){
  var ms=(d*1000).toFixed(1);if(ms==='-0.0')ms='0.0';
  sc.dataset.drift=ms;sc.dataset.resyncs=st.resyncs;sync.textContent='drift '+ms+' ms, resyncs '+st.resyncs
 }
 function measure(){var d=drift(a.currentTime,b.currentTime,dur);show(d);return d}
 function seekBoth(i){st.frame=wrapFrame(i,n);var t=timeOf(st.frame,fps);st.prevT=t;a.currentTime=t;b.currentTime=t;ui()}
 /* Hard resync of the follower. While playing, aim ahead by the measured seek latency, and
    leave 250 ms between attempts unless forced (loop wrap, seek, rate change, stall). */
 function resync(force){
  var d=measure();
  if(!needsResync(a.currentTime,b.currentTime,fps,dur)||a.seeking||b.seeking)return false;
  var now=performance.now();
  if(!force&&now-st.last<250)return false;
  var live=st.playing&&!a.paused;
  st.last=now;st.resyncs++;st.t0=live?now:0;
  b.currentTime=live?wrapTime(a.currentTime+st.lead*rate(),dur):a.currentTime;
  show(d);return true
 }
 function step(){
  if(!st.playing)return;
  var t=a.currentTime,w=wrapped(st.prevT,t,dur);
  st.prevT=t;st.frame=frameOf(t,fps,n);ui();resync(w)
 }
 function arm(){
  var k=++st.k;
  function next(){if(a.requestVideoFrameCallback)a.requestVideoFrameCallback(f);else window.requestAnimationFrame(f)}
  function f(){if(k!==st.k)return;step();if(st.playing&&k===st.k)next()}
  next()
 }
 function halt(){st.k++;a.pause();b.pause()}
 /* Starts playback only when both sides can play and sit on the same time. */
 function tryStart(){
  if(!st.playing||(!a.paused&&!b.paused))return;
  if(a.readyState<3||b.readyState<3){sc.classList.add('vs-wait');return}
  sc.classList.remove('vs-wait');
  if(a.seeking||b.seeking)return;
  a.playbackRate=b.playbackRate=rate();
  if(needsResync(a.currentTime,b.currentTime,fps,dur)){st.resyncs++;b.currentTime=a.currentTime;return}
  [a.play(),b.play()].forEach(function(p){if(p&&p.catch)p.catch(function(err){if(err&&err.name==='NotAllowedError')pause()})});
  arm()
 }
 function play(){st.playing=true;st.auto=false;ui();tryStart()}
 function pause(auto){st.playing=false;st.auto=!!auto;halt();sc.classList.remove('vs-wait');seekBoth(frameOf(a.currentTime,fps,n))}
 function toggle(){if(st.playing)pause();else play()}
 function stepBy(d){if(st.playing)pause();seekBoth(st.frame+d)}
 function slow(){st.slow=!st.slow;a.playbackRate=b.playbackRate=rate();ui();if(st.playing)resync(true)}
 function wipe(v){st.p=Math.max(0,Math.min(100,v));stage.style.setProperty('--p',st.p+'%');stage.setAttribute('aria-valuenow',Math.round(st.p))}
 function key(k,shift){
  if(k===' '||k==='Spacebar')toggle();
  else if(k==='ArrowLeft')stepBy(shift?-10:-1);
  else if(k==='ArrowRight')stepBy(shift?10:1);
  else if(k==='s'||k==='S')slow();
  else if(k==='1')wipe(100);else if(k==='2')wipe(50);else if(k==='3')wipe(0);
  else if(k==='[')wipe(st.p-2);else if(k===']')wipe(st.p+2);
  else if(k==='Home'){if(st.playing)pause();seekBoth(0)}
  else return false;
  return true
 }
 [a,b].forEach(function(v){
  v.addEventListener('loadedmetadata',function(){if(!st.playing)v.currentTime=timeOf(st.frame,fps)});
  v.addEventListener('canplay',tryStart);
  v.addEventListener('seeked',function(){
   if(v===b&&st.t0){st.lead=0.5*st.lead+0.5*Math.min(0.25,(performance.now()-st.t0)/1000);st.t0=0}
   if(st.playing&&(a.paused||b.paused))tryStart();
   else if(st.playing&&v===a)resync(true);
   else measure()
  });
  /* a real buffer underrun (not our own seek): stop both, restart together once both can play */
  v.addEventListener('waiting',function(){if(st.playing&&!v.seeking&&!a.paused&&!b.paused){halt();tryStart()}});
  v.addEventListener('stalled',function(){if(st.playing)resync(true)});
  v.addEventListener('ratechange',function(){if(st.playing)resync(true)})
 });
 a.addEventListener('timeupdate',step);
 bPlay.addEventListener('click',toggle);bSlow.addEventListener('click',slow);
 bPrev.addEventListener('click',function(){stepBy(-1)});bNext.addEventListener('click',function(){stepBy(1)});
 [bPlay,bSlow,bPrev,bNext].forEach(function(x){x.addEventListener('mousedown',function(ev){ev.preventDefault()})});
 scrub.addEventListener('input',function(){if(st.playing)pause();seekBoth(parseInt(scrub.value,10)||0)});
 sc.addEventListener('pointerdown',function(){G.last=api});
 function at(x){var r=stage.getBoundingClientRect();if(r.width>0)wipe((x-r.left)/r.width*100)}
 stage.addEventListener('pointerdown',function(ev){st.drag=true;stage.setPointerCapture(ev.pointerId);stage.focus({preventScroll:true});at(ev.clientX)});
 stage.addEventListener('pointermove',function(ev){if(st.drag)at(ev.clientX)});
 stage.addEventListener('pointerup',function(){st.drag=false});
 stage.addEventListener('pointercancel',function(){st.drag=false});
 if(window.IntersectionObserver){
  new window.IntersectionObserver(function(es){es.forEach(function(en){
   st.vis=en.isIntersecting?Math.max(en.intersectionRatio,0.001):0;
   if(!st.vis){if(st.playing)pause(true)}else if(st.auto)play()
  })},{threshold:[0,0.25,0.5,0.75,1]}).observe(stage)
 }else{st.vis=1;if(st.auto)play()}
 api.key=key;api.play=play;api.pause=pause;api.seek=function(i){if(st.playing)pause();seekBoth(i)};api.wipe=wipe;
 sc.vsApi=api;G.scenes.push(api);
 wipe(50);ui();show(0);
 [a,b].forEach(function(v){if(v.readyState>=1)v.currentTime=timeOf(0,fps)})
}
/* keys go to the scene holding focus, else the one last clicked if still on screen, else the most visible */
function active(){
 var el=document.activeElement,s=el&&el.closest?el.closest('.vs-scene'):null,best=null;
 if(s&&s.vsApi)return s.vsApi;
 if(G.last&&G.last.state.vis>0)return G.last;
 G.scenes.forEach(function(x){if(x.state.vis>0&&(!best||x.state.vis>best.state.vis))best=x});
 return best
}
function onKey(ev){
 if(ev.defaultPrevented||ev.ctrlKey||ev.metaKey||ev.altKey)return;
 var t=ev.target||{},tag=t.tagName||'',ours=t.closest?t.closest('.vs-scene'):null;
 if(t.isContentEditable||tag==='TEXTAREA'||tag==='SELECT'||(tag==='INPUT'&&!ours))return;
 if((tag==='BUTTON'||tag==='A'||tag==='SUMMARY')&&!ours)return;
 var api=active();if(!api)return;
 if(ev.type==='keyup'){if(ours&&tag==='BUTTON'&&(ev.key===' '||ev.key==='Spacebar'))ev.preventDefault();return}
 if(api.key(ev.key,ev.shiftKey))ev.preventDefault()
}
if(!G.keys){G.keys=true;document.addEventListener('keydown',onKey);document.addEventListener('keyup',onKey)}
document.querySelectorAll('.vs-scene').forEach(init);
})();
"""

KEYS = ("Drag the bar to wipe. Space: play or pause. Left / Right: one frame (Shift: 10). S: 0.5x. "
        "1 / 2 / 3: wipe to before, middle, after. [ ]: nudge the wipe. Home: first frame.")


def render_fragment(scenes: list, prefix: str = "") -> str:
    """Scenes plus their style and script, no html/head shell, for embedding in another page.

    prefix is put in front of every video path (the host page's path to this output folder).
    """
    body = "\n".join(render_scene(s, prefix) for s in scenes)
    return f'<style>{CSS}</style>\n<div class="vs">\n{body}\n<p class="vs-keys">{e(KEYS)}</p>\n</div>\n<script>{JS}</script>\n'


def render_page(spec: dict, scenes: list) -> str:
    title = spec.get("title", "NXRemix")
    return f'''<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="dark"><title>{e(title)}</title><style>{PAGE_CSS}</style></head>
<body><main><div class="top"><h1>{e(title)}</h1><p>{e(spec.get("subtitle", ""))}</p></div>
{render_fragment(scenes)}</main></body></html>'''


def build(spec: dict, out=None, base=None) -> Path:
    validate(spec)
    if not (out or spec.get("out")):
        raise SystemExit("no output folder: set 'out' in the spec or pass --out")
    out = check_out(out or spec["out"])
    tool("ffmpeg"), tool("ffprobe")
    if spec.get("webm") and not has_encoder("libvpx-vp9"):
        raise SystemExit("webm asked for, but this ffmpeg has no libvpx-vp9 encoder")
    (out / "video").mkdir(parents=True, exist_ok=True)
    scenes = [build_scene(sc, i, out, spec, base) for i, sc in enumerate(spec["scenes"])]
    manifest = {"title": spec.get("title", "NXRemix"), "subtitle": spec.get("subtitle", ""),
                "page": "index.html", "scenes": scenes}
    if spec.get("fragment"):
        manifest["fragment"] = "fragment.html"
        (out / "fragment.html").write_text(render_fragment(scenes), encoding="utf-8")
    (out / "manifest.json").write_text(json.dumps(manifest, indent=1) + "\n", encoding="utf-8")
    (out / "index.html").write_text(render_page(spec, scenes), encoding="utf-8")
    return out / "index.html"


def main(argv=None):
    ap = argparse.ArgumentParser(description="Synced before/after video wipe slider.",
                                 epilog="Spec format: see the module docstring.")
    ap.add_argument("spec", nargs="?", help="JSON spec file (or use --before/--after)")
    ap.add_argument("--out", help="output folder (overrides the spec's 'out')")
    ap.add_argument("--before", nargs="+", help="video, frame folder, glob or image paths")
    ap.add_argument("--after", nargs="+", help="video, frame folder, glob or image paths")
    ap.add_argument("--name", help="scene name (pair form)")
    ap.add_argument("--note", help="scene note (pair form)")
    ap.add_argument("--start", type=int, help="first frame to use (pair form)")
    ap.add_argument("--frames", type=int, help="number of frames to use (pair form)")
    ap.add_argument("--title")
    ap.add_argument("--subtitle")
    ap.add_argument("--before-label", help="default Stock")
    ap.add_argument("--after-label", help="default Remastered")
    ap.add_argument("--fps", help="output frame rate, default 30 (30, 59.94 or 60000/1001)")
    ap.add_argument("--height", type=int, help="maximum output height")
    ap.add_argument("--crf", type=int, help="x264 quality, default 18")
    ap.add_argument("--gop", type=int, help="keyframe interval in frames")
    ap.add_argument("--webm", action="store_true", help="add a VP9 WebM source")
    ap.add_argument("--fragment", action="store_true", help="also write fragment.html (no html/head shell)")
    ap.add_argument("--autoplay", action="store_true", help="play each scene when it scrolls into view")
    a = ap.parse_args(argv)
    pair_only = [k for k in ("name", "note", "start", "frames") if getattr(a, k) is not None]
    if a.spec:
        if a.before or a.after or pair_only:
            ap.error("give a spec file or --before/--after, not both (--name, --note, --start, --frames are pair form)")
        spec = json.loads(Path(a.spec).read_text())
        base = Path(a.spec).resolve().parent
    else:
        if not (a.before and a.after and a.out):
            ap.error("need a spec file, or --before, --after and --out")
        sc = {"name": a.name or "Scene", "note": a.note or "",
              "before": a.before[0] if len(a.before) == 1 else a.before,
              "after": a.after[0] if len(a.after) == 1 else a.after}
        sc.update({k: getattr(a, k) for k in ("start", "frames") if getattr(a, k) is not None})
        spec = {"title": a.title or a.name or "NXRemix", "scenes": [sc]}
        base = Path.cwd()
    if not isinstance(spec, dict):
        raise SystemExit("spec: must be a JSON object")
    for k in ("title", "subtitle", "before_label", "after_label", "fps", "height", "crf", "gop"):
        if getattr(a, k) is not None:
            spec[k] = getattr(a, k)
    for k in ("webm", "fragment", "autoplay"):
        if getattr(a, k):
            spec[k] = True
    print(build(spec, a.out, base))


if __name__ == "__main__":
    sys.exit(main())
