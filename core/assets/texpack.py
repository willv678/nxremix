#!/usr/bin/env python3
"""Texture packs for the host's `DM_NVN_TEXPACK`: a game's own packaged textures, replaced by larger pictures.

    texpack.py decode DUMP OUT              a `DM_NVN_TEXPACK_DUMP` folder -> OUT/<key>.png (colour formats) and OUT/index.json
    texpack.py sheet  OUT SHEET.jpg [...]   contact sheet of the decoded pictures
    texpack.py names  OUT PNGS              each picture's key printed on it: packed, the game shows what every surface is made of
    texpack.py up     OUT PNGS [KEYS]       twice the size with Real-ESRGAN on this Mac (needs torch: setup_venv.sh)
    texpack.py pairs  OUT PNGS              gives a texture's small copy (drawn from afar) the picture made for its large one
    texpack.py pack   DUMP PNGS PACK        PNGS/<key>.png (any size) -> one pack file

The key of a texture is a hash of its level 0 as the game's file holds it, so it is the same on every run. Decoded pictures and packs hold
game art: they stay in the game's work folder, never in this repository.
"""
from __future__ import annotations

import argparse, json, math, struct, sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from PIL import Image

HEAD, ENT = struct.Struct('<IIII'), struct.Struct('<QIIIIIIIIQQ')
MAGIC, VERSION = 0x5054584e, 1
# Metal pixel format of the dump -> (bytes per 4x4 block, decoder in texture2ddecoder, sRGB)
BC = {130: (8, 'bc1', 0), 131: (8, 'bc1', 1), 134: (16, 'bc3', 0), 135: (16, 'bc3', 1), 140: (8, 'bc4', 0), 142: (16, 'bc5', 0), 152: (16, 'bc7', 0), 153: (16, 'bc7', 1)}
COLOUR = {130, 131, 134, 135, 152, 153}
ASTC4 = {0: 204, 1: 186}   # MTLPixelFormatASTC_4x4_LDR / _sRGB
ASTC6 = {0: 208, 1: 190}   # MTLPixelFormatASTC_6x6_LDR / _sRGB: under half the size, no visible loss on enlarged pictures
M = (1 << 64) - 1


def key(data: bytes) -> int:
    """The same as nvn_texpack_key (nvn_texpack.h)."""
    P, Q = 0x9e3779b185ebca87, 0xc2b2ae3d27d4eb4f
    v = [P, Q, ~P & M, ~Q & M]
    n = len(data) // 32 * 32
    for i in range(0, n, 32):
        for k, x in enumerate(struct.unpack_from('<4Q', data, i)):
            x = (v[k] + x * Q) & M
            v[k] = ((x << 31 | x >> 33) & M) * P & M
    h = len(data)
    for k in range(4):
        h ^= v[k]
        h = (((h << 27 | h >> 37) & M) * P + Q) & M
    for b in data[n:]:
        h ^= b * Q & M
        h = ((h << 11 | h >> 53) & M) * P & M
    h ^= h >> 33
    h = h * Q & M
    return h ^ h >> 29


def deswizzle(data: bytes, w: int, h: int, bpb: int, tile: int) -> bytes:
    """Level 0 from the Tegra X1's block-linear order to rows. w, h in blocks; tile: log2 of the GOBs in a block's height."""
    x, y = np.arange(w * bpb)[None, :], np.arange(h)[:, None]
    gobs, bh = (w * bpb + 63) // 64, 8 << tile
    off = (y // bh) * gobs * (512 << tile) + (x // 64) * (512 << tile) + ((y % bh) // 8) * 512
    xg, yg = x % 64, y % 8
    off = off + ((xg & 32) << 3 | (yg & 6) << 5 | (xg & 16) << 1 | (yg & 1) << 4 | (xg & 15))
    a = np.frombuffer(data, np.uint8)
    return np.where(off < len(a), a[np.minimum(off, len(a) - 1)], 0).astype(np.uint8).tobytes()


def read_index(dump: Path) -> dict[str, dict]:
    r = {}
    for l in (dump / 'index.tsv').read_text().splitlines():
        k, w, h, f, lv, n, th, go, mf, ser = l.split('\t')
        r[k] = dict(w=int(w), h=int(h), fmt=int(f, 0), levels=int(lv), tile=int(th), gob_order=int(go), mtl=int(mf), serial=int(ser))
    return r


def decode_bc(name: str, raw: bytes, w: int, h: int) -> np.ndarray:
    """Rows of blocks -> H x W x 4. The decoder gives every BC1 texel alpha 255; its see-through texels (third colour code of a block
    whose first colour is not the larger one) are put back here: drawn solid, cut-out plaster and flowers stood in black boxes."""
    import texture2ddecoder as t2d
    a = np.frombuffer(getattr(t2d, 'decode_' + name)(raw, w, h), np.uint8).reshape(h, w, 4)[..., [2, 1, 0, 3]].copy()
    if name == 'bc1':
        b = np.frombuffer(raw, np.dtype([('c0', '<u2'), ('c1', '<u2'), ('i', '<u4')]))[:-(-w // 4) * -(-h // 4)].reshape(-(-h // 4), -(-w // 4))
        code = (b['i'][..., None, None] >> (2 * np.arange(16, dtype=np.uint32).reshape(4, 4))) & 3
        clear = (code == 3) & (b['c0'] <= b['c1'])[..., None, None]
        a[clear.transpose(0, 2, 1, 3).reshape(b.shape[0] * 4, b.shape[1] * 4)[:h, :w]] = 0
    return a


def decode(dump: Path, k: str, e: dict) -> np.ndarray:
    if e['gob_order']:
        raise ValueError('Switch 2 block order is not handled')
    bpb, name, _ = BC[e['mtl']]
    raw = deswizzle((dump / f'{k}.bin').read_bytes(), (e['w'] + 3) // 4, (e['h'] + 3) // 4, bpb, e['tile'])
    return decode_bc(name, raw, e['w'], e['h'])


def cmd_decode(a):
    a.out.mkdir(parents=True, exist_ok=True)
    ix = read_index(a.dump)

    def one(kv):
        k, e = kv
        if e['mtl'] not in COLOUR or min(e['w'], e['h']) < a.min:
            return
        p = decode(a.dump, k, e)
        Image.fromarray(p).save(a.out / f'{k}.png', compress_level=1)
        f = p.astype(np.float32)
        e.update(mean=[round(float(x), 1) for x in f.reshape(-1, 4).mean(0)], sat=round(float((f[..., :3].max(-1) - f[..., :3].min(-1)).mean()), 1))
        return k
    with ThreadPoolExecutor(8) as ex:
        done = [k for k in ex.map(one, ix.items()) if k]
    (a.out / 'index.json').write_text(json.dumps({k: ix[k] for k in done}, indent=0))
    print(f'{len(done)} of {len(ix)} decoded')


def cmd_sheet(a):
    from PIL import ImageDraw
    ix = json.loads((a.out / 'index.json').read_text())
    ks = [k for k in (a.keys or ix) if k in ix and min(ix[k]['w'], ix[k]['h']) >= a.min]
    ks = ks[a.skip:a.skip + a.count]
    c, rows = a.cols, math.ceil(len(ks) / a.cols)
    s = a.cell
    o = Image.new('RGB', (c * s, rows * (s + 14)), 'black')
    d = ImageDraw.Draw(o)
    for i, k in enumerate(ks):
        im = Image.open(a.out / f'{k}.png').convert('RGB')
        im.thumbnail((s - 4, s - 4))
        x, y = i % c * s, i // c * (s + 14)
        o.paste(im, (x, y + 12))
        d.text((x + 1, y), f"{k[:8]} {ix[k]['w']}x{ix[k]['h']}", fill='yellow')
    o.save(a.sheet, quality=88)
    print(len(ks), 'shown')


def write_pack(path: Path, entries: list[tuple]):
    """entries: (key, src dict, metal format, w, h, levels). levels: [level bytes], or the Path of a file that holds them in a
    row; entries with the same Path share one copy."""
    entries = sorted(entries, key=lambda e: e[0])
    off = (HEAD.size + ENT.size * len(entries) + 63) // 64 * 64
    ents, blobs, at = b'', [], {}
    for k, s, mf, w, h, lv in entries:
        shared = isinstance(lv, Path)
        b = lv if shared else b''.join(lv)
        n = b.stat().st_size if shared else len(b)
        o = at.get(b, off) if shared else off
        ents += ENT.pack(k, s['w'], s['h'], s['fmt'], s['levels'], mf, w, h, max(w, h).bit_length() if shared else len(lv), o, n)
        if o == off:
            blobs.append(b)
            off += n
            if shared:
                at[b] = o
    tmp = path.with_suffix('.part')
    with open(tmp, 'wb') as f:
        head = HEAD.pack(MAGIC, VERSION, len(entries), 0) + ents
        f.write(head + b'\0' * ((-len(head)) % 64))
        for b in blobs:
            f.write(b.read_bytes() if isinstance(b, Path) else b)
    tmp.replace(path)


def encode(img: np.ndarray, srgb: int, quality: str = 'fast', block: int = 4) -> list[bytes]:
    """ASTC (block x block texels) with a full mip chain. Colour is averaged in linear light, not weighted by alpha, which is data in many games."""
    import astc_encoder as A
    P = A.ASTCProfile.LDR_SRGB if srgb else A.ASTCProfile.LDR
    cfg = A.ASTCConfig(P, block, block, quality={'fast': 10, 'medium': 60}[quality])
    lin = img.astype(np.float32) / 255
    lin[..., :3] = lin[..., :3] ** 2.2
    out = []
    while True:
        h, w = lin.shape[:2]
        u = lin.copy()
        u[..., :3] = np.clip(u[..., :3], 0, 1) ** (1 / 2.2)
        u = (np.clip(u, 0, 1) * 255 + .5).astype(np.uint8)
        pw, ph = -(-w // block) * block, -(-h // block) * block
        if (pw, ph) != (w, h):
            u = np.pad(u, ((0, ph - h), (0, pw - w), (0, 0)), 'edge')
        out.append(A.ASTCContext(cfg).compress(A.ASTCImage(A.ASTCType.U8, pw, ph, 1, u.tobytes()), A.ASTCSwizzle.from_str('RGBA')))
        if w == 1 and h == 1:
            return out
        nw, nh = max(w // 2, 1), max(h // 2, 1)
        lin = lin[:nh * (2 if h > 1 else 1), :nw * (2 if w > 1 else 1)].reshape(nh, 2 if h > 1 else 1, nw, 2 if w > 1 else 1, 4).mean((1, 3))


def _rs(a, w, h, f):
    return np.dstack([np.asarray(Image.fromarray(a[..., c]).resize((max(w, 1), max(h, 1)), f)) for c in range(a.shape[2])])


def _low(a, r):
    h, w = a.shape[:2]
    return _rs(_rs(a, w // r, h // r, Image.BOX), w, h, Image.BICUBIC)


SOFT, PAD = .62, 32


def softness(a: np.ndarray) -> float:
    """Strength of the finest octave over the next one. Blurred or once enlarged pictures score about 0.5, crisp ones above 0.8."""
    g = a[..., :3].mean(-1, keepdims=True).astype(np.float32)
    h, w = g.shape[:2]
    a1 = _rs(g, w // 2, h // 2, Image.BOX)
    a2 = _rs(a1, w // 4, h // 4, Image.BOX)
    return float((g - _rs(a1, w, h, Image.BICUBIC)).std() / max((a1 - _rs(a2, w // 2, h // 2, Image.BICUBIC)).std(), 1e-4))


def keep_grain(u: np.ndarray, src: np.ndarray) -> np.ndarray:
    """The network paints over fine even grain (cast metal, felt). Where u has less fine contrast than the source, the missing
    share of the source's comes back; edges and lines the network sharpened stay as they are. Both H x W x 3, same size."""
    h, w = u.shape[:2]
    fu, fs = u - _low(u, 4), src - _low(src, 4)
    def dev(x):
        return np.sqrt(np.maximum(_low((x ** 2).mean(-1, keepdims=True), 16), 1e-10))
    return u + fs * (1 - dev(fu) / np.maximum(dev(fs), 1e-5)).clip(0, 1)


def same_when_small(u: np.ndarray, src: np.ndarray, rounds: int = 3) -> np.ndarray:
    """u, changed until it shrinks back to src: the drawing network wipes off a faint blush and draws a soft groove as a dark hairline.
    Only what lies between the source's pixels stays the network's."""
    H, W = u.shape[:2]
    h, w = src.shape[:2]
    for _ in range(rounds):
        u = (u + _rs(src - _rs(u, w, h, Image.BOX), W, H, Image.BICUBIC)).clip(0, 1)
    return u


def upscale2(run, a: np.ndarray, halve: bool = True, times: int = 2, same: bool = False) -> np.ndarray:
    """a: float RGBA. A soft picture is halved first, so the network rebuilds its finest detail instead of keeping the blur.
    run: a 4x upscaler of float RGB. Edges wrap; colours in the large are the source's."""
    h, w = a.shape[:2]
    p, W, H = PAD, times * w, times * h
    half = halve and softness(a) < SOFT
    pad = np.pad(a[..., :3], ((p, p), (p, p), (0, 0)), 'wrap')
    if half:
        pad = _rs(pad, (w + 2 * p) // 2, (h + 2 * p) // 2, Image.LANCZOS).clip(0, 1)
    u = np.asarray(run(pad.astype(np.float32)), np.float32)
    if half and times != 2:
        raise ValueError('a halved picture can only be made twice as large')
    if not half and times == 2:
        u = _rs(u, u.shape[1] // 2, u.shape[0] // 2, Image.BOX)
    u = u[times * p:-times * p, times * p:-times * p]
    b = _rs(a[..., :3], W, H, Image.BICUBIC)
    u = keep_grain(u + _low(b, 8 * times) - _low(u, 8 * times), b)
    if same:
        u = same_when_small(u.astype(np.float32), a[..., :3])
    al = np.asarray(Image.fromarray(a[..., 3]).resize((W, H), Image.BICUBIC))
    return np.dstack([u, al]).clip(0, 1)


def enlarge(todo: list[tuple], load, out: Path, anime: bool = True, same: bool = False):
    """A whole game's pictures. todo: (key, name, times larger, sRGB); load(key) -> the picture as H x W x 4 bytes. Writes out/<key>.bin,
    ASTC 6x6 with all its levels, for write_pack; pictures already there are skipped, so it can be stopped at any time."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import esrgan, torch
    out.mkdir(parents=True, exist_ok=True)
    todo = [x for x in todo if not (out / f'{x[0]}.bin').exists()]
    print(len(todo), 'to do', flush=True)
    if not todo:
        return
    net = esrgan.load_model('x4plus_anime_6B' if anime else 'x4plus', 'mps')[0].half()

    def run(x):   # half precision, in tiles: a 1024 picture at once takes 12 GB, and a Mac that swaps is ten times slower
        n, o, (h, w) = 256, 24, x.shape[:2]
        big = np.empty((h * 4, w * 4, 3), np.float32)
        with torch.inference_mode():
            for y in range(0, h, n):
                for c in range(0, w, n):
                    t, l, y1, c1 = max(y - o, 0), max(c - o, 0), min(y + n, h), min(c + n, w)
                    r = net(torch.from_numpy(x[t:y1 + o, l:c1 + o].copy()).permute(2, 0, 1)[None].half().to('mps'))
                    r = r[0].clamp(0, 1).float().cpu().numpy().transpose(1, 2, 0)
                    big[y * 4:y1 * 4, c * 4:c1 * 4] = r[(y - t) * 4:(y1 - t) * 4, (c - l) * 4:(c1 - l) * 4]
        return big

    def save(k, src, big, f, srgb):
        u = (upscale2(lambda _: big, src, False, f, same) * 255 + .5).astype(np.uint8)
        tmp = out / f'{k}.part'
        tmp.write_bytes(b''.join(encode(u, srgb, 'medium', 6)))
        tmp.replace(out / f'{k}.bin')
    with ThreadPoolExecutor(4) as ex:
        waiting = []
        for i, (k, name, f, srgb) in enumerate(todo):
            src = load(k).astype(np.float32) / 255
            waiting.append(ex.submit(save, k, src, run(np.pad(src[..., :3], ((PAD, PAD), (PAD, PAD), (0, 0)), 'wrap')), f, int(srgb)))
            while len(waiting) > 4:
                waiting.pop(0).result()
            if i % 50 == 0:
                torch.mps.empty_cache()
                print(i, name, flush=True)
        for w in waiting:
            w.result()
    print('done', flush=True)


def cmd_up(a):
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import esrgan
    net = esrgan.load_model('x4plus_anime_6B' if a.anime else 'x4plus', 'mps')[0]
    a.pngs.mkdir(parents=True, exist_ok=True)
    for k in json.loads((a.out / 'index.json').read_text()):
        if a.keys and not any(k.startswith(p) for p in a.keys) or (a.pngs / f'{k}.png').exists():
            continue
        src = np.asarray(Image.open(a.out / f'{k}.png').convert('RGBA'), np.float32) / 255
        r = upscale2(lambda x: esrgan.run_tiled(net, x, device='mps', tile=256), src, not a.anime)
        Image.fromarray((r * 255 + .5).astype(np.uint8)).save(a.pngs / f'{k}.png', compress_level=1)
        print(k, src.shape[1], 'x', src.shape[0], 'softness', round(softness(src), 2), flush=True)


def find_pairs(pics: dict[str, np.ndarray]) -> dict[str, str]:
    """{small key: key of the largest picture that is the same one}"""
    small = {k: np.asarray(Image.fromarray(p).resize((32, 32), Image.BOX), np.float32) for k, p in pics.items()}
    r = {}
    for k, p in pics.items():
        h, w = p.shape[:2]
        best = None
        for q, o in pics.items():
            if o.shape[1] <= w or o.shape[1] * h != o.shape[0] * w:
                continue
            e = float(np.abs(small[k] - small[q]).mean())
            if e < 2 and small[k][..., :3].std((0, 1)).mean() > 1.2 and (best is None or (o.shape[1], -e) > best[:2]):
                best = (o.shape[1], -e, q)
        if best:
            r[k] = best[2]
    return r


def cmd_pairs(a):
    import shutil
    ix = json.loads((a.out / 'index.json').read_text())
    n = 0
    for k, q in find_pairs({k: np.asarray(Image.open(a.out / f'{k}.png').convert('RGBA')) for k in ix}).items():
        if (a.pngs / f'{q}.png').exists():
            shutil.copyfile(a.pngs / f'{q}.png', a.pngs / f'{k}.png')
            n += 1
    print(n, 'small copies covered')


def cmd_names(a):
    import colorsys
    from PIL import ImageDraw, ImageFont
    a.pngs.mkdir(parents=True, exist_ok=True)
    font = ImageFont.load_default(76)
    for i, (k, e) in enumerate(json.loads((a.out / 'index.json').read_text()).items()):
        if e['mean'][2] > 200 and abs(e['mean'][0] - e['mean'][1]) < 25:
            continue   # a normal map: the shapes stay readable
        W, H = 512, max(128, 512 * e['h'] // e['w'])
        im = Image.new('RGB', (W, H), tuple(int(255 * x) for x in colorsys.hsv_to_rgb(i * .618 % 1, .75, .55)))
        d = ImageDraw.Draw(im)
        for y in range(0, H, 128):
            d.text((20 + y // 128 % 2 * 60, y + 14), f'{k[:4]} {k[:4]}', font=font, fill='white')
        im.putalpha(Image.open(a.out / f'{k}.png').convert('RGBA').getchannel('A').resize((W, H)))
        im.save(a.pngs / f'{k}.png', compress_level=1)


def cmd_pack(a):
    ix = read_index(a.dump)
    ps = [p for p in sorted(a.pngs.glob('*.png')) if p.stem in ix]

    def one(p):
        e = ix[p.stem]
        im = np.asarray(Image.open(p).convert('RGBA'))
        srgb = BC[e['mtl']][2]
        return int(p.stem, 16), e, ASTC4[srgb], im.shape[1], im.shape[0], encode(im, srgb, a.quality)
    with ThreadPoolExecutor(6) as ex:
        ents = list(ex.map(one, ps))
    write_pack(a.pack, ents)
    print(f'{len(ents)} pictures, {a.pack.stat().st_size / 1e6:.0f} MB: {a.pack}')


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(required=True)
    p = sp.add_parser('decode'); p.add_argument('dump', type=Path); p.add_argument('out', type=Path); p.add_argument('--min', type=int, default=64); p.set_defaults(f=cmd_decode)
    p = sp.add_parser('sheet'); p.add_argument('out', type=Path); p.add_argument('sheet', type=Path); p.add_argument('keys', nargs='*')
    for n, v in (('min', 256), ('skip', 0), ('count', 120), ('cols', 12), ('cell', 150)):
        p.add_argument('--' + n, type=int, default=v)
    p.set_defaults(f=cmd_sheet)
    for n, f in (('names', cmd_names), ('up', cmd_up), ('pairs', cmd_pairs)):
        p = sp.add_parser(n); p.add_argument('out', type=Path); p.add_argument('pngs', type=Path); p.set_defaults(f=f)
        if n == 'up':
            p.add_argument('keys', nargs='*')
            p.add_argument('--anime', action='store_true', help='for painted characters: the drawing model, and no halving')
    p = sp.add_parser('pack'); p.add_argument('dump', type=Path); p.add_argument('pngs', type=Path); p.add_argument('pack', type=Path); p.add_argument('--quality', default='fast'); p.set_defaults(f=cmd_pack)
    a = ap.parse_args(argv)
    return a.f(a)


if __name__ == '__main__':
    sys.exit(main())
