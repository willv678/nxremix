#!/usr/bin/env python3
"""Remake game textures with an image model: Nano Banana through the `agy` command, or any model by hand.

  remake_textures.py split <originals> <job> --style "<look of the game>" --materials <materials.json>
  remake_textures.py auto <job> [--at-once 2] [--limit N]     agy makes the missing pieces; stops when the quota is used up
  remake_textures.py collect <job>                            takes in what is in <job>/drop
  remake_textures.py status <job>
  remake_textures.py join <job> <out> [--keep keep.json]      finished textures, under their original names
  remake_textures.py sheets <originals> <remade> <out>        every remade picture under its original, same spot, to judge by eye

By hand: each folder in <job>/todo holds the pictures still to make and the prompt.txt for them. Save the results
into <job>/drop under any name: `collect` finds the piece each one belongs to by its content.

materials.json: {"<name of the original, without .png>": {"material": "tree bark: flaking plates, ...", "wrap": true}}
Only the textures named there are remade. "wrap" is for a texture that repeats: its edges are made to meet.
keep.json: {"<name>": [[x, y, width, height], ...]}, in pixels of the original: these parts stay as they were. A sheet with
many materials needs it: a model can turn leather into bark, or lose a word, where the shapes still match. Look at `sheets`.
Large textures go out in overlapping pieces, because the models return about 1024 pixels whatever they are given.
A result whose shapes moved is refused. Colours in the large are taken from the original, so nothing gets washed out.
A job holds game images: it must lie outside this repository. `auto` and the web apps send them to that service.
"""
from __future__ import annotations
import argparse, json, re, shutil, subprocess, sys, tempfile, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import numpy as np
from PIL import Image

REPO = Path(__file__).resolve().parents[1]
SEND, MAX_OUT, MIN_LAYOUT, MIN_LEAD = 1024, 2048, 0.85, 0.08
PICTURES = {'.png', '.jpg', '.jpeg', '.webp'}
BRAIN = Path.home() / '.gemini/antigravity-cli/brain'          # where agy keeps the images of a conversation
PROMPT = ('Remaster this raw 3D game texture into an ultra-crisp, next-gen PBR diffuse albedo map for {style}. Keep the exact '
          'composition, layout, color palette and UV boundaries identical to the original image so it maps cleanly onto the existing '
          '3D mesh. Replace the blurry low-resolution pixels with {material}. Cleanly defined edges and tactile micro-detail, never '
          'smooth modeling clay, waxy, painterly, or noisy photo grain. Render strictly flat and straight-on with completely even '
          'diffuse albedo lighting: no new shadows, no specular highlights or glare. Keep the overall brightness, and keep the content '
          'at all four edges exactly where it is. Keep the exact square aspect ratio. No text, no border, no new objects.')


def outside(p: str) -> Path:
    q = Path(p).expanduser().resolve()
    if q == REPO or REPO in q.parents: raise SystemExit(f'{q} is inside the repository: game images stay out of git')
    return q


def cuts(n: int, c: int, overlap: int = 48) -> list[int]:
    """Start of each piece of c pixels along n, evenly spread, neighbours sharing at least `overlap`."""
    if n <= c: return [0]
    k = -(-(n - overlap) // (c - overlap))
    return [round(i * (n - c) / (k - 1)) for i in range(k)]


def low(a: np.ndarray, r: float) -> np.ndarray:
    """a without detail finer than about r pixels, channel by channel."""
    h, w = a.shape[:2]; s = (max(1, round(w / r)), max(1, round(h / r)))
    one = lambda c: np.asarray(Image.fromarray(c.astype(np.float32)).resize(s, Image.BOX).resize((w, h), Image.BICUBIC))
    return one(a) if a.ndim == 2 else np.dstack([one(a[..., i]) for i in range(a.shape[2])])


def thumb(im: Image.Image) -> np.ndarray:
    a = np.asarray(im.convert('RGB').resize((96, 96), Image.BOX), np.float32)
    a = a - a.mean((0, 1)); return (a / max(float(np.sqrt((a * a).sum())), 1e-6)).ravel()


class Job:
    def __init__(self, folder: Path):
        self.dir = folder; self.meta = json.loads((folder / 'job.json').read_text())
        self.pieces = {f'{t}__{y}_{x}': (t, y, x) for t, v in self.meta.items() for y in v['ys'] for x in v['xs']}
        for d in ('todo', 'drop', 'done', 'refused'): (folder / d).mkdir(exist_ok=True)

    def sent(self, p: str) -> Path: return self.dir / 'sent' / f'{p}.png'
    def done(self, p: str) -> Path: return self.dir / 'done' / f'{p}.png'
    def missing(self) -> list[str]: return [p for p in self.pieces if not self.done(p).exists()]

    def refresh(self):
        """todo/ shows only what is still missing."""
        shutil.rmtree(self.dir / 'todo'); (self.dir / 'todo').mkdir()
        for p in self.missing():
            t = self.pieces[p][0]; d = self.dir / 'todo' / t; d.mkdir(exist_ok=True)
            shutil.copy(self.sent(p), d); (d / 'prompt.txt').write_text(self.meta[t]['prompt'] + '\n')

    def take(self, src: Path, piece: str | None = None) -> tuple[str | None, str]:
        """Check one result and file it. -> (piece or None, what happened)"""
        try: im = Image.open(src).convert('RGB')
        except Exception as e: return None, f'not a readable picture ({e})'
        if abs(im.width / im.height - 1) > 0.02: return None, f'not square ({im.width}x{im.height})'
        a = thumb(im); every = {p: float(a @ thumb(Image.open(self.sent(p)))) for p in ([piece] if piece else self.pieces)}
        best = sorted(every, key=every.get, reverse=True); p = best[0]
        if every[p] < MIN_LAYOUT: return None, f'shapes moved, or not from this job (best match {p}, {every[p]:.2f} of {MIN_LAYOUT})'
        if len(best) > 1 and every[p] - every[best[1]] < MIN_LEAD: return None, f'could be {p} or {best[1]}: name the file after the right one'
        if thumb_same(im, Image.open(self.sent(p))): return None, f'{p}: this is the picture that was sent, not a remade one'
        from tools import import_hero as H
        rgb = np.asarray(im, np.float32) / 255; note = ''
        mark = H.detect_watermark(rgb)
        if mark['found']: rgb = H.inpaint_patch(rgb, mark['box']); note = ', watermark removed'
        Image.fromarray((np.clip(rgb, 0, 1) * 255 + .5).astype(np.uint8)).save(self.done(p))
        return p, f'{p}: ok, layout {every[p]:.2f}{note}'


def thumb_same(a: Image.Image, b: Image.Image) -> bool:
    s = (512, 512); x, y = (np.asarray(i.convert('RGB').resize(s, Image.BOX), np.float32) for i in (a, b))
    return float(np.abs(x - y).mean()) < 1.0


def split(src: Path, job: Path, style: str, materials: dict) -> int:
    if (job / 'job.json').exists(): raise SystemExit(f'{job} already holds a job')
    meta = {}; (job / 'sent').mkdir(parents=True, exist_ok=True)
    for t, m in materials.items():
        f = src / f'{t}.png'
        if not f.exists(): raise SystemExit(f'{f} not found')
        im = Image.open(f); rgb = np.asarray(im.convert('RGB')); h, w = rgb.shape[:2]; pad = 32 if m.get('wrap') else 0
        rgb = np.pad(rgb, ((pad, pad), (pad, pad), (0, 0)), mode='wrap'); H, W = rgb.shape[:2]
        c = min(H, W, 384 if max(w, h) > 512 else 320); ys, xs = cuts(H, c), cuts(W, c)
        for y in ys:
            for x in xs:
                Image.fromarray(rgb[y:y + c, x:x + c]).resize((SEND, SEND), Image.BICUBIC).save(job / 'sent' / f'{t}__{y}_{x}.png')
        meta[t] = {'src': str(f.resolve()), 'pad': pad, 'c': c, 'ys': ys, 'xs': xs,
                   'prompt': m.get('prompt') or PROMPT.format(style=style, material=m['material'].rstrip('.'))}
    (job / 'job.json').write_text(json.dumps(meta, indent=1)); j = Job(job); j.refresh()
    print(f'{len(meta)} textures in {len(j.pieces)} pieces -> {job}/todo'); return 0


def collect(j: Job) -> int:
    bad = 0
    for f in sorted((j.dir / 'drop').iterdir()):
        if f.suffix.lower() not in PICTURES: continue
        p, what = j.take(f, f.stem if f.stem in j.pieces else None); print(f'{f.name}: {what}')
        if p: f.unlink()
        else: bad += 1; f.replace(j.dir / 'refused' / f.name)
    j.refresh(); return status(j) or (1 if bad else 0)


def status(j: Job) -> int:
    m = set(j.missing())
    for t in j.meta:
        ps = [p for p in j.pieces if j.pieces[p][0] == t]; print(f'  {t}: {sum(p not in m for p in ps)} of {len(ps)}')
    print(f'{len(j.pieces) - len(m)} of {len(j.pieces)} pieces done'); return 0


def agy_one(j: Job, p: str, limit: int) -> tuple[bool, str]:
    """-> (done, message); the message starts with QUOTA when the account has no images left."""
    ask = (f'Invoke the image-generator subagent exactly once, passing the image file {j.sent(p)} as the reference image to edit. Square '
           f'1:1 output at the highest resolution. Wait for it to finish before you end your turn. Edit instruction to pass on word for '
           f"word: '{j.meta[j.pieces[p][0]]['prompt']}' Run no shell commands and copy no files. When the image exists reply only DONE.")
    t0 = time.time()
    with tempfile.TemporaryDirectory() as d:
        r = subprocess.run(['agy', '-p', ask, '--sandbox', '--mode', 'accept-edits', '--add-dir', str(j.dir / 'sent'), '--output-format', 'json',
                            '--print-timeout', f'{limit}s'], cwd=d, capture_output=True, text=True, stdin=subprocess.DEVNULL)
    said = r.stdout + r.stderr
    try: folder = BRAIN / json.loads(r.stdout)['conversation_id']
    except (ValueError, KeyError, TypeError): folder = None
    while folder:
        got = [f for f in folder.glob('*') if f.suffix in PICTURES]
        if got:
            q, what = j.take(max(got, key=lambda f: f.stat().st_mtime), p); return bool(q), what
        if re.search(r'RESOURCE_?EXHAUSTED|\b429\b|quota', said, re.I) or time.time() - t0 > limit: break
        time.sleep(1)
    if re.search(r'RESOURCE_?EXHAUSTED|\b429\b|quota', said, re.I):
        m = re.search(r'reset after ((?:\d+[hms])+)', said); return False, 'QUOTA ' + (f'resets in {m[1]}' if m else 'used up')
    return False, f'{p}: no image. {said.strip()[-200:]}'


def auto(j: Job, at_once: int, most: int | None, limit: int = 150) -> int:
    if not shutil.which('agy'): raise SystemExit(f'agy is not installed. By hand: {j.dir}/todo, results into {j.dir}/drop')
    todo = j.missing()[:most]; stop: list[str] = []

    def one(p):
        if stop: return
        ok, what = agy_one(j, p, limit)
        if what.startswith('QUOTA'): stop.append(what)
        print(what, flush=True)
    with ThreadPoolExecutor(at_once) as ex: list(ex.map(one, todo))
    j.refresh(); status(j)
    if stop: print(f'Out of images: {stop[0]}. Run `auto` again then, or use {j.dir}/todo and /drop with another model.'); return 3
    return 0 if not set(todo) & set(j.missing()) else 1


def join(j: Job, out: Path, keep: dict | None = None) -> int:
    keep = keep or {}
    if set(keep) - set(j.meta): sys.exit(f'--keep names textures that are not in this job: {sorted(set(keep) - set(j.meta))}')
    out.mkdir(parents=True, exist_ok=True); miss = {j.pieces[p][0] for p in j.missing()}; n = 0
    for t, v in j.meta.items():
        if t in miss: print(f'{t}: pieces missing, skipped'); continue
        im = Image.open(v['src']); a = np.asarray(im.convert('RGB')); pad, c = v['pad'], v['c']; k = max(1, min(4, MAX_OUT // max(a.shape[:2])))
        a = np.pad(a, ((pad, pad), (pad, pad), (0, 0)), mode='wrap'); H, W = a.shape[:2]; q = c * k
        o = np.zeros((H * k, W * k, 3), np.float32); ww = np.zeros((H * k, W * k, 1), np.float32)

        def ramp(starts):                                                       # fade over the middle of the overlap, so rims never show
            e = np.minimum(np.arange(q) + .5, q - .5 - np.arange(q)) / k
            if len(starts) == 1: return np.ones(q, np.float32)
            return np.clip((e - 6) / max(1, c - max(np.diff(starts)) - 12), 1e-4, 1)
        win = np.outer(ramp(v['ys']), ramp(v['xs']))[..., None].astype(np.float32)
        for y in v['ys']:
            for x in v['xs']:
                g = np.asarray(Image.open(j.done(f'{t}__{y}_{x}')).resize((q, q), Image.LANCZOS), np.float32)
                s = np.asarray(Image.fromarray(a[y:y + c, x:x + c]).resize((q, q), Image.BICUBIC), np.float32)
                g = g + low(s - g, 8 * k); at = np.s_[y * k:y * k + q, x * k:x * k + q]; o[at] += g * win; ww[at] += win
        o = o / ww; o = o[pad * k:(H - pad) * k, pad * k:(W - pad) * k]; o = np.clip(o + .5, 0, 255).astype(np.uint8)
        if keep.get(t):
            old = np.asarray(im.convert('RGB').resize((o.shape[1], o.shape[0]), Image.LANCZOS))
            for x, y, w, h in keep[t]:
                if min(x, y) < 0 or min(w, h) < 1 or x + w > im.width or y + h > im.height: sys.exit(f'{t}: {[x, y, w, h]} is not inside {im.width}x{im.height}')
                at = np.s_[y * k:(y + h) * k, x * k:(x + w) * k]; o[at] = old[at]
        if 'A' in im.getbands() and im.getchannel('A').getextrema()[0] < 255:
            al = np.asarray(im.getchannel('A').resize((o.shape[1], o.shape[0]), Image.BICUBIC), np.float32)
            o = np.dstack([o, al.astype(np.uint8)])
        Image.fromarray(o).save(out / f'{t}.png'); n += 1; print(f'{t}: {o.shape[1]}x{o.shape[0]}')
    print(f'{n} textures -> {out}'); return 1 if miss else 0


def remade(folder: Path) -> dict[str, Path]:
    """Name of the original → its remade picture: `<name>.png`, or `<name>_albedo.ktx2` of a packed set."""
    return {**{p.stem: p for p in sorted(folder.glob('*.png'))}, **{p.name[:-len('_albedo.ktx2')]: p for p in sorted(folder.glob('*_albedo.ktx2'))}}


def picture(p: Path) -> Image.Image:
    if p.suffix != '.ktx2': return Image.open(p).convert('RGB')
    if str(REPO / 'core/assets') not in sys.path: sys.path.insert(0, str(REPO / 'core/assets'))
    import ktx2
    return Image.fromarray(ktx2.decode_level(ktx2.read_ktx2(p))[..., :3])


def sheets(originals: Path, folder: Path, out: Path, across: int = 8, cell: int = 230) -> int:
    """Sheets of `across` x 2 pairs: a third of the original above, the same spot of the remake below. Numbers pass what an eye refuses at once:
    stone that turned into brush strokes, drawn outlines, a square seam, a torn edge that eats into the neighbour on the same sheet."""
    from PIL import ImageDraw
    src = {p.stem: p for p in sorted(originals.rglob('*.png'))}; new = remade(folder); names = sorted(set(src) & set(new)); out.mkdir(parents=True, exist_ok=True)
    row = cell * 2 + 14
    for s in range(0, len(names), across * 2):
        o = Image.new('RGB', (cell * across, row * 2)); d = ImageDraw.Draw(o)
        for i, n in enumerate(names[s:s + across * 2]):
            x, y = i % across * cell, i // across * row; a, b = picture(src[n]), picture(new[n]); c = max(1, min(a.size) // 3); u, v = a.width // 4, a.height // 4; k = b.width / a.width
            o.paste(a.crop((u, v, u + c, v + c)).resize((cell - 2,) * 2, Image.BICUBIC), (x, y))
            o.paste(b.crop(tuple(round(q * k) for q in (u, v, u + c, v + c))).resize((cell - 2,) * 2, Image.LANCZOS), (x, y + cell)); d.text((x + 2, y + cell * 2), n[:34], fill='white')
        o.save(out / f'{s // (across * 2):02d}.jpg', quality=88)
    print(f'{len(names)} pairs on {-(-len(names) // (across * 2))} sheets -> {out}; {len(set(new) - set(src))} without an original'); return 0 if names else 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest='cmd', required=True)
    s = sp.add_parser('split'); s.add_argument('originals'); s.add_argument('job'); s.add_argument('--style', required=True); s.add_argument('--materials', required=True)
    for n in ('auto', 'collect', 'status', 'join'): sp.add_parser(n).add_argument('job')
    sp.choices['auto'].add_argument('--at-once', type=int, default=2); sp.choices['auto'].add_argument('--limit', type=int)
    sp.choices['join'].add_argument('out'); sp.choices['join'].add_argument('--keep')
    s = sp.add_parser('sheets'); s.add_argument('originals'); s.add_argument('remade'); s.add_argument('out')
    a = ap.parse_args(argv); sys.path.insert(0, str(REPO))
    if a.cmd == 'sheets': return sheets(Path(a.originals).expanduser(), Path(a.remade).expanduser(), outside(a.out))
    d = outside(a.job)
    if a.cmd == 'split': return split(Path(a.originals).expanduser(), d, a.style, json.loads(Path(a.materials).expanduser().read_text()))
    j = Job(d)
    return {'auto': lambda: auto(j, a.at_once, a.limit), 'collect': lambda: collect(j), 'status': lambda: status(j),
            'join': lambda: join(j, outside(a.out), json.loads(Path(a.keep).expanduser().read_text()) if a.keep else None)}[a.cmd]()


if __name__ == '__main__':
    sys.exit(main())
