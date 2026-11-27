#!/usr/bin/env python3
"""Static before/after gallery from capture pairs.

    python -I tools/showcase.py spec.json [--out DIR]

Writes <out>/index.html plus <out>/img/. The page is self-contained (inline
CSS/JS, no network) and works from file://. Output is game-derived, so the
tool refuses to write inside this repo.

Spec (JSON):
  title, subtitle, out, notes_md (optional, tiny markdown)
  metrics: [{label, value}]                  strip under the title
  scenes:  [{name, note, before, after,      absolute image paths
             before_label, after_label,
             crops: [{x, y, w, h, label}],   fractions 0..1 of the after frame
             metrics: {key: value}}]
The before image is resized (Lanczos) to the after size when they differ.
"""
import argparse
import html
import json
import re
import sys
from pathlib import Path

from PIL import Image

REPO = Path(__file__).resolve().parent.parent
SLIDER_W = 2560
JPEG_Q = 90


def check_out(out: Path) -> Path:
    out = Path(out).expanduser().resolve()
    if out == REPO or REPO in out.parents:
        raise SystemExit(f"refusing to write inside the repo: {out}")
    return out


def slug(s: str, i: int) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")
    return f"{i + 1:02d}-{s or 'scene'}"


def load(p) -> Image.Image:
    im = Image.open(p)
    im.load()
    return im.convert("RGB")


def crop_box(c: dict, size) -> tuple:
    w, h = size
    for k in ("x", "y", "w", "h"):
        if not 0 <= float(c[k]) <= 1:
            raise ValueError(f"crop {c.get('label')}: {k} must be within 0..1")
    x0 = min(w - 1, int(round(c["x"] * w)))
    y0 = min(h - 1, int(round(c["y"] * h)))
    x1 = min(w, x0 + max(1, int(round(c["w"] * w))))
    y1 = min(h, y0 + max(1, int(round(c["h"] * h))))
    return x0, y0, x1, y1


def build_scene(sc: dict, i: int, out: Path) -> dict:
    img_dir = out / "img"
    after = load(sc["after"])
    before = load(sc["before"])
    if before.size != after.size:
        before = before.resize(after.size, Image.LANCZOS)
    sid = slug(sc.get("name", ""), i)
    W, H = after.size
    sw = min(SLIDER_W, W)
    sh = max(1, round(H * sw / W))
    files = {}
    for tag, im in (("before", before), ("after", after)):
        small = im.resize((sw, sh), Image.LANCZOS) if (sw, sh) != im.size else im
        small.save(img_dir / f"{sid}-{tag}.jpg", "JPEG", quality=JPEG_Q, optimize=True)
        files[tag] = f"img/{sid}-{tag}.jpg"
        im.save(img_dir / f"{sid}-{tag}-full.jpg", "JPEG", quality=95, optimize=True)
        files[tag + "_full"] = f"img/{sid}-{tag}-full.jpg"
    crops = []
    for j, c in enumerate(sc.get("crops", [])):
        box = crop_box(c, after.size)
        row = {"label": c.get("label", f"crop {j + 1}"),
               "size": f"{box[2] - box[0]}x{box[3] - box[1]}"}
        for tag, im in (("before", before), ("after", after)):
            name = f"img/{sid}-crop{j + 1}-{tag}.png"
            im.crop(box).save(out / name, optimize=True)
            row[tag] = name
        crops.append(row)
    return {"id": sid, "name": sc.get("name", ""), "note": sc.get("note", ""),
            "bl": sc.get("before_label", "Before"), "al": sc.get("after_label", "After"),
            "files": files, "w": sw, "h": sh, "full": f"{W}x{H}",
            "crops": crops, "metrics": sc.get("metrics", {})}


def e(s) -> str:
    return html.escape(str(s))


def md(text: str) -> str:
    """Tiny markdown: paragraphs, '- ' lists, **bold**, `code`, # headings."""
    def inline(s):
        s = e(s)
        s = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", s)
        return re.sub(r"`(.+?)`", r"<code>\1</code>", s)
    out, lst = [], False
    for ln in text.splitlines():
        if ln.startswith("- "):
            if not lst:
                out.append("<ul>")
                lst = True
            out.append(f"<li>{inline(ln[2:])}</li>")
            continue
        if lst:
            out.append("</ul>")
            lst = False
        m = re.match(r"(#{1,3})\s+(.*)", ln)
        if m:
            n = len(m.group(1)) + 1
            out.append(f"<h{n}>{inline(m.group(2))}</h{n}>")
        elif ln.strip():
            out.append(f"<p>{inline(ln)}</p>")
    if lst:
        out.append("</ul>")
    return "\n".join(out)


def render_scene(s: dict) -> str:
    f = s["files"]
    mets = "".join(f"<span><i>{e(k)}</i>{e(v)}</span>" for k, v in s["metrics"].items())
    crops = "".join(
        f'<figure class="crop"><figcaption>{e(c["label"])} <small>{e(c["size"])} px</small></figcaption>'
        f'<div class="pair">'
        f'<a href="{e(c["before"])}" target="_blank"><img loading="lazy" src="{e(c["before"])}" '
        f'alt="{e(s["bl"])}: {e(c["label"])}"><b>{e(s["bl"])}</b></a>'
        f'<a href="{e(c["after"])}" target="_blank"><img loading="lazy" src="{e(c["after"])}" '
        f'alt="{e(s["al"])}: {e(c["label"])}"><b>{e(s["al"])}</b></a></div></figure>'
        for c in s["crops"])
    return f'''<section class="scene" id="{e(s["id"])}">
<header><h2>{e(s["name"])}</h2><p>{e(s["note"])}</p></header>
<div class="cmp" tabindex="0" role="slider" aria-label="Before and after: {e(s["name"])}" aria-valuemin="0" aria-valuemax="100" aria-valuenow="50" style="aspect-ratio:{s["w"]}/{s["h"]}">
<img class="b" src="{e(f["before"])}" data-small="{e(f["before"])}" data-full="{e(f["before_full"])}" alt="{e(s["bl"])}" draggable="false"><img class="a" src="{e(f["after"])}" data-small="{e(f["after"])}" data-full="{e(f["after_full"])}" alt="{e(s["al"])}" draggable="false">
<span class="tag l">{e(s["bl"])}</span><span class="tag r">{e(s["al"])}</span><div class="bar"><i></i></div></div>
<div class="tools"><button class="fs" type="button" aria-pressed="false">Full resolution ({e(s["full"])})</button><span class="hint">Drag, or use arrow keys. In full view, click the image to flip.</span><div class="m">{mets}</div></div>
{('<div class="crops">' + crops + '</div>') if crops else ''}
</section>'''


CSS = """
:root{--bg:#0e0e10;--fg:#e6e6e8;--mut:#8b8b92;--line:#25252a}
*{box-sizing:border-box}html{background:var(--bg)}
body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif}
main{max-width:1500px;margin:0 auto;padding:0 16px 64px}
.top{padding:40px 0 20px}.top h1{font-size:clamp(24px,4vw,38px);margin:0 0 6px;font-weight:600;letter-spacing:-.01em}
.top p{margin:0;color:var(--mut)}
.strip{display:flex;flex-wrap:wrap;gap:1px;background:var(--line);border:1px solid var(--line);border-radius:8px;overflow:hidden;margin:18px 0 8px}
.strip div{background:var(--bg);padding:10px 16px;flex:1 1 140px}
.strip i{display:block;font-style:normal;color:var(--mut);font-size:12px;text-transform:uppercase;letter-spacing:.06em}
.strip b{font-weight:500;font-size:17px}
.scene{margin-top:44px}.scene header h2{margin:0;font-size:22px;font-weight:600}.scene header p{margin:2px 0 12px;color:var(--mut)}
.cmp{position:relative;width:100%;overflow:hidden;border-radius:8px;background:#000;cursor:ew-resize;touch-action:pan-y;user-select:none;-webkit-user-select:none;outline-offset:3px;--p:50%}
.cmp img{position:absolute;inset:0;width:100%;height:100%;display:block}
.cmp .a{clip-path:inset(0 0 0 var(--p))}
.bar{position:absolute;top:0;bottom:0;left:var(--p);width:2px;margin-left:-1px;background:#fff;box-shadow:0 0 0 1px #0006;pointer-events:none}
.bar i{position:absolute;top:50%;left:50%;width:34px;height:34px;margin:-17px;border-radius:50%;background:#fff;box-shadow:0 1px 6px #0008}
.bar i:before,.bar i:after{content:"";position:absolute;top:12px;border:5px solid transparent}
.bar i:before{left:3px;border-right-color:#222}.bar i:after{right:3px;border-left-color:#222}
.tag{position:absolute;top:10px;padding:3px 9px;border-radius:99px;background:#000a;font-size:12px;pointer-events:none}.tag.l{left:10px}.tag.r{right:10px}
.tools{display:flex;flex-wrap:wrap;gap:10px 18px;align-items:center;margin-top:10px}
.hint{color:var(--mut);font-size:12px}
button{background:none;color:var(--fg);border:1px solid var(--line);border-radius:6px;padding:6px 12px;font:inherit;font-size:13px;cursor:pointer}
button:hover,button[aria-pressed=true]{border-color:var(--mut)}
.m{display:flex;flex-wrap:wrap;gap:4px 16px;font-size:13px;margin-left:auto}
.m i{font-style:normal;text-transform:uppercase;font-size:11px;letter-spacing:.06em;margin-right:6px;color:var(--mut)}
.scene.full .cmp{overflow:auto;aspect-ratio:auto!important;cursor:pointer;max-height:90vh;touch-action:auto}
.scene.full .cmp img{position:static;width:auto;height:auto;max-width:none;clip-path:none}
.scene.full .bar,.scene.full .tag,.scene.full .cmp .b{display:none}
.scene.full.showb .cmp .b{display:block}.scene.full.showb .cmp .a{display:none}
.crops{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(100%,520px),1fr));gap:14px;margin-top:16px}
.crop{margin:0;border:1px solid var(--line);border-radius:8px;padding:10px;background:#131316}
.crop figcaption{margin-bottom:8px;font-weight:500}.crop small{color:var(--mut);font-weight:400}
.pair{display:grid;grid-template-columns:1fr 1fr;gap:6px}.pair a{position:relative;display:block;color:inherit}
.pair img{width:100%;height:auto;display:block;border-radius:4px}
.pair b{position:absolute;left:6px;bottom:6px;font-size:11px;font-weight:500;padding:2px 7px;border-radius:99px;background:#000b}
.notes{margin-top:56px;max-width:760px;color:#c9c9ce}.notes h2,.notes h3,.notes h4{font-weight:600}
.notes code{background:#1c1c20;padding:1px 5px;border-radius:4px}
@media(max-width:560px){main{padding:0 12px 48px}.pair{grid-template-columns:1fr}.top{padding-top:24px}.m{margin-left:0}.hint{display:none}}
"""

JS = """
document.querySelectorAll('.scene').forEach(function(sc){
 var c=sc.querySelector('.cmp'),drag=false,p=50,btn=sc.querySelector('.fs');
 function set(v){p=Math.max(0,Math.min(100,v));c.style.setProperty('--p',p+'%');c.setAttribute('aria-valuenow',Math.round(p))}
 function at(x){var r=c.getBoundingClientRect();set((x-r.left)/r.width*100)}
 function full(){return sc.classList.contains('full')}
 c.addEventListener('pointerdown',function(e){if(full())return;drag=true;c.setPointerCapture(e.pointerId);c.focus({preventScroll:true});at(e.clientX)});
 c.addEventListener('pointermove',function(e){if(drag)at(e.clientX)});
 c.addEventListener('pointerup',function(){drag=false});
 c.addEventListener('pointercancel',function(){drag=false});
 c.addEventListener('keydown',function(e){
  if(full()){if(e.key===' '||e.key==='Enter'){sc.classList.toggle('showb');e.preventDefault()}return}
  var s=e.shiftKey?10:2;
  if(e.key==='ArrowLeft')set(p-s);else if(e.key==='ArrowRight')set(p+s);
  else if(e.key==='Home')set(0);else if(e.key==='End')set(100);else return;
  e.preventDefault()});
 c.addEventListener('click',function(){if(full())sc.classList.toggle('showb')});
 btn.addEventListener('click',function(){
  var on=!full();
  c.querySelectorAll('img').forEach(function(i){i.src=on?i.dataset.full:i.dataset.small});
  sc.classList.toggle('full',on);sc.classList.remove('showb');btn.setAttribute('aria-pressed',on);
 });
});
"""


def render_page(spec: dict, scenes: list) -> str:
    strip = "".join(f'<div><i>{e(m.get("label", ""))}</i><b>{e(m.get("value", ""))}</b></div>'
                    for m in spec.get("metrics", []))
    notes = f'<section class="notes">{md(spec["notes_md"])}</section>' if spec.get("notes_md") else ""
    title = spec.get("title", "NXRemix")
    return f'''<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="dark"><title>{e(title)}</title><style>{CSS}</style></head>
<body><main><div class="top"><h1>{e(title)}</h1><p>{e(spec.get("subtitle", ""))}</p></div>
{('<div class="strip">' + strip + '</div>') if strip else ''}
{"".join(render_scene(s) for s in scenes)}
{notes}</main><script>{JS}</script></body></html>'''


def build(spec: dict, out=None) -> Path:
    out = check_out(out or spec["out"])
    if not spec.get("scenes"):
        raise SystemExit("spec has no scenes")
    (out / "img").mkdir(parents=True, exist_ok=True)
    scenes = [build_scene(sc, i, out) for i, sc in enumerate(spec["scenes"])]
    (out / "index.html").write_text(render_page(spec, scenes), encoding="utf-8")
    return out / "index.html"


def main(argv=None):
    ap = argparse.ArgumentParser(description="Static before/after gallery.",
                                 epilog="Spec format: see the module docstring.")
    ap.add_argument("spec", help="JSON spec file")
    ap.add_argument("--out", help="override the spec's 'out'")
    a = ap.parse_args(argv)
    spec = json.loads(Path(a.spec).read_text())
    print(build(spec, a.out))


if __name__ == "__main__":
    sys.exit(main())
