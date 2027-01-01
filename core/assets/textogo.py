#!/usr/bin/env python3
"""The textures of a Nintendo game that keeps them in romfs/TexToGo (.txtg files: Tears of the Kingdom) from your own game's romfs
image, redrawn larger for DM_NVN_TEXPACK. No playing through the game: the pack's keys are worked out from the files.

  textogo.py scan --romfs <romfs .img> --work <folder> [--dump <a DM_NVN_TEXPACK_DUMP folder>]   textures.json; how many of the dump it names
  textogo.py gain --work <folder> <out.nxtp>    a test pack: red wherever a picture of twice the size would show, grey where the game's is enough. Run with it first
  textogo.py codes --work <folder> <out folder>   nine test packs, code0.nxtp to code8.nxtp: each texture has its own row of nine colours
  textogo.py seen  --work <folder> <nine pictures, one a pack, same view>   which textures fill the screen there, largest first
  textogo.py export --romfs <img> --work <folder> <out> NAME..   the game's own pictures, for tools/remake_textures.py split
  textogo.py kind --romfs <img> --work <folder> wood <out>   all small pictures of one kind, with materials.json, for paint_local.py
  textogo.py up   --romfs <.img> --work <folder> [--set people] [--names REGEX] [--dump ..: only its textures]   the network, then ASTC 6x6; stops and resumes anywhere
  textogo.py look --romfs <.img> --work <folder> --names REGEX <sheet.png>      before and after, side by side
  textogo.py pack --work <folder> [--painted <folder of repainted <key>.png>] <out.nxtp>

Only painted colour (_Alb) is redrawn, and only flat pictures: a pack cannot hold layered ones (the ground). Bumps, masks and glow stay
the game's. Run it with a Python that has torch, astc_encoder, texture2ddecoder and zstandard (setup_venv.sh)."""
from __future__ import annotations
import argparse, json, re, struct, sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent)); sys.path.insert(1, str(Path(__file__).resolve().parents[2]))
import texpack as T
from monolith import Romfs, compiled_key, tile

# the file's format number -> bytes a block, decoder, NVN format without and with sRGB
FMT = {1: (16, 'astc', 0x79, 0x87), 2: (8, 'bc1', 0x42, 0x46), 3: (8, 'bc1', 0x42, 0x46), 5: (16, 'bc3', 0x44, 0x48), 6: (8, 'bc4', 0x49, 0x49), 7: (16, 'bc5', 0x4b, 0x4b)}
PEOPLE = r'(Armor|Npc|UMii|Link|Weapon|Enemy|Horse|Item|Mannequin|Fishing|Bokoblin|Keese|Lynel|Moriblin|Lizalfos|Lash)_'
SETS = {'world': rf'(?!RBake|Far|{PEOPLE})', 'people': PEOPLE}
DRAWN = r'(Armor|Npc|UMii|Link|Weapon|Enemy|Horse|Mannequin|Bokoblin|Keese|Lynel|Moriblin|Lizalfos)_'   # flat paint: the drawing model


def header(b: bytes) -> dict:
    size, _, magic, w, h, depth, levels = struct.unpack_from('<HH4sHHHB', b, 0)
    if magic != b'6PK0':
        raise ValueError('not a .txtg file')
    return dict(size=size, w=w, h=h, depth=depth, levels=levels, fmt=b[0x3d], srgb=b[0x4d] in (3, 7))


def level0(b: bytes) -> bytes:
    """Level 0 of the first layer, in the console's block order: what the running game hands to the graphics chip"""
    import zstandard
    e = header(b)
    n, o = e['levels'] * e['depth'], e['size']
    sizes = [struct.unpack_from('<I', b, o + 4 * n + 8 * i)[0] for i in range(n)]
    at = o + 12 * n
    for i in range(n):
        layer, level = struct.unpack_from('<HB', b, o + 4 * i)
        if (layer, level) == (0, 0):
            return zstandard.ZstdDecompressor().decompress(b[at:at + sizes[i]], max_output_size=1 << 28)
        at += sizes[i]
    raise ValueError('no level 0')


def picture(raw: bytes, w: int, h: int, fmt: int) -> np.ndarray:
    bpb, name, _, _ = FMT[fmt]
    rows = -(-h // 4)
    d = T.deswizzle(raw, -(-w // 4), rows, bpb, tile(rows))
    if name != 'astc':
        return T.decode_bc(name, d, w, h)
    import texture2ddecoder as t2d
    return np.frombuffer(t2d.decode_astc(d, w, h, 4, 4), np.uint8).reshape(h, w, 4)[..., [2, 1, 0, 3]].copy()


def factor(name: str, w: int, h: int) -> int:
    """Small pictures and faces, which the camera comes close to, 4 times as large; others twice. 2048 stays."""
    m = max(w, h)
    return 4 if m <= 256 or m <= 512 and re.search('Face|Head|Hair|Eye', name) else 2 if m <= 1024 else 1


def cmd_scan(a):
    a.work.mkdir(parents=True, exist_ok=True)
    fs, key = Romfs(a.romfs), compiled_key(a.work)
    files = sorted(k for k in fs.ix if k.startswith('TexToGo/') and k.endswith('.txtg') and re.search(r'_Alb(\.|_)', k))

    def one(k):
        b = fs.read(k)
        e = header(b)
        return k, e, f'{key(level0(b)):016x}' if e['depth'] == 1 and e['fmt'] in FMT else None
    tex, layered = {}, 0
    for k, e, q in ThreadPoolExecutor(8).map(one, files):
        layered += q is None
        if q:
            tex.setdefault(q, dict(name=k[8:-5], file=k, w=e['w'], h=e['h'], levels=e['levels'], fmt=e['fmt'], srgb=e['srgb']))
    (a.work / 'textures.json').write_text(json.dumps(tex, indent=0))
    print(len(files), 'colour files,', len(tex), 'different pictures,', layered, 'layered or of another format')
    if a.dump:
        ix = T.read_index(a.dump)
        both = [k for k in ix if k in tex]
        wrong = [k for k in both if (ix[k]['w'], ix[k]['h'], ix[k]['levels'], ix[k]['fmt']) != (tex[k]['w'], tex[k]['h'], tex[k]['levels'], FMT[tex[k]['fmt']][2 + tex[k]['srgb']])
                 or ix[k]['tile'] != tile(-(-tex[k]['h'] // 4))]
        print(len(both), 'of them in the dump;', len(wrong), 'described otherwise there', wrong[:5])


def chosen(a, tex):
    seen = T.read_index(a.dump) if a.dump else tex
    return [(k, e) for k, e in tex.items() if re.match(SETS[a.set], e['name']) and re.search(a.names, e['name']) and k in seen
            and factor(e['name'], e['w'], e['h']) > 1 and min(e['w'], e['h']) >= 32]


def load(fs, e):
    return picture(level0(fs.read(e['file'])), e['w'], e['h'], e['fmt'])


def cmd_up(a):
    tex, fs = json.loads((a.work / 'textures.json').read_text()), Romfs(a.romfs)
    todo = chosen(a, tex)
    for anime in (True, False):
        T.enlarge([(k, e['name'], factor(e['name'], e['w'], e['h']), e['srgb']) for k, e in todo if bool(re.match(DRAWN, e['name'])) == anime],
                  lambda k: load(fs, tex[k]), a.work / 'astc', anime, anime)


def cmd_look(a):
    from PIL import Image
    import texture2ddecoder as t2d
    tex, fs, rows = json.loads((a.work / 'textures.json').read_text()), Romfs(a.romfs), []
    for k, e in chosen(a, tex):
        p = a.work / 'astc' / f'{k}.bin'
        if p.exists() and len(rows) < 8:
            f = factor(e['name'], e['w'], e['h'])
            W, H = e['w'] * f, e['h'] * f
            new = np.frombuffer(t2d.decode_astc(p.read_bytes()[:-(-W // 6) * -(-H // 6) * 16], W, H, 6, 6), np.uint8).reshape(H, W, 4)[..., [2, 1, 0]]
            rows.append(np.hstack([np.asarray(Image.fromarray(x).resize((900, 900), Image.NEAREST)) for x in (load(fs, e)[..., :3], new)]))
            print(e['name'], e['w'], 'x', e['h'], 'to', W, 'x', H)
    Image.fromarray(np.vstack(rows)).save(a.sheet)


RGB, RUNS = ((235, 15, 15), (15, 235, 15), (15, 15, 235)), 9


def block(rgb):
    """One ASTC block of a single colour (void extent)"""
    return bytes([0xfc, 0xfd]) + b'\xff' * 6 + struct.pack('<4H', *(c * 257 for c in rgb), 65535)


def code_of(keys) -> dict:
    """A number for each texture, spread over all that nine colours can say: a wrong reading mostly hits an unused one."""
    n = 3 ** RUNS
    return {k: i * 7919 % n for i, k in enumerate(sorted(keys))}


def flat(a, sizes, rgb, name):
    (a.work / 'gain').mkdir(exist_ok=True)
    r = {}
    for w, h in sizes:
        r[w, h] = p = a.work / 'gain' / f'{name}_{w}x{h}.bin'
        p.write_bytes(block(rgb) * sum(-(-max(w >> i, 1) // 6) * -(-max(h >> i, 1) // 6) for i in range(max(w, h).bit_length())))
    return r


def cmd_codes(a):
    tex = json.loads((a.work / 'textures.json').read_text())
    a.out.mkdir(parents=True, exist_ok=True)
    num, sizes = code_of(tex), {(e['w'], e['h']) for e in tex.values()}
    made = [flat(a, sizes, c, 'rgb'[i]) for i, c in enumerate(RGB)]
    for r in range(RUNS):
        T.write_pack(a.out / f'code{r}.nxtp', [(int(k, 16), dict(w=e['w'], h=e['h'], fmt=FMT[e['fmt']][2 + e['srgb']], levels=e['levels']), T.ASTC6[int(e['srgb'])], e['w'], e['h'],
                                               made[num[k] // 3 ** r % 3][e['w'], e['h']]) for k, e in tex.items()])
    print(RUNS, 'packs in', a.out)


def read_codes(pics) -> np.ndarray:
    """Nine pictures H x W x 3 -> the number at each pixel, -1 where a colour is not clear in one of them"""
    n, ok = 0, True
    for r, p in enumerate(pics):
        p = p.astype(np.float32)
        s = np.sort(p, -1)
        ok = ok & (s[..., 2] > 24) & (s[..., 2] > 1.5 * s[..., 1])
        n = n + p.argmax(-1) * 3 ** r
    return np.where(ok, n, -1)


def cmd_seen(a):
    from PIL import Image
    tex = json.loads((a.work / 'textures.json').read_text())
    back = {n: k for k, n in code_of(tex).items()}
    n = read_codes([np.asarray(Image.open(p).convert('RGB').resize((1280, 720), Image.NEAREST)) for p in a.pictures])
    v, c = np.unique(n[n >= 0], return_counts=True)
    for share, k in sorted(((x / n.size, back[i]) for i, x in zip(v.tolist(), c.tolist()) if i in back), reverse=True)[:40]:
        if share > .001:
            print(f"{share * 100:5.1f} %  {k}  {tex[k]['w']}x{tex[k]['h']}  {tex[k]['name']}")


def cmd_gain(a):
    """Twice the game's size, with a plain colour a level: the chip picks the level, so the screen shows which textures are too small for it."""
    tex, ent, made = json.loads((a.work / 'textures.json').read_text()), [], {}
    (a.work / 'gain').mkdir(exist_ok=True)
    for k, e in tex.items():
        w, h = e['w'] * 2, e['h'] * 2
        if (w, h) not in made:
            p = made[w, h] = a.work / 'gain' / f'{w}x{h}.bin'
            n = [-(-max(w >> i, 1) // 6) * -(-max(h >> i, 1) // 6) for i in range(max(w, h).bit_length())]
            p.write_bytes(b''.join(block((230, 20, 20) if i == 0 else (120, 120, 120)) * c for i, c in enumerate(n)))
        ent.append((int(k, 16), entry(e), T.ASTC6[int(e['srgb'])], w, h, made[w, h]))
    T.write_pack(a.pack, ent)
    print(len(ent), 'pictures,', round(a.pack.stat().st_size / 1e6), 'MB')


def cmd_export(a):
    """The game's own pictures by exact name or key, as <key>.png: what tools/remake_textures.py split starts from"""
    from PIL import Image
    tex, fs, want, got = json.loads((a.work / 'textures.json').read_text()), Romfs(a.romfs), set(a.pictures), set()
    a.out.mkdir(parents=True, exist_ok=True)
    for k, e in tex.items():
        if want & {k, e['name']}:
            got |= want & {k, e['name']}
            Image.fromarray(load(fs, e)).save(a.out / f'{k}.png')
            print(k, f"{e['w']}x{e['h']}", e['name'])
    if want - got:
        raise SystemExit('not among the textures: ' + ', '.join(sorted(want - got)))


# what a name says the picture is -> (words for the painter, strength). Kinds that came out well when looked at; the rest need words of their own
KINDS = {'wood': (r'(^|_)Wood', 'old natural wood, fine grain and fibres, worn surface', .35),
         'stone': (r'(^|_)(Rock|Stone|Wall|Floor|Brick|Pillar)', 'weathered natural stone, fine mineral grain, small pits', .3),
         'metal': (r'(^|_)(Metal|Iron)', 'old worn metal, fine scratches, slight tarnish', .3)}


def cmd_kind(a):
    """Every small picture of one kind, with its words: originals and materials.json for paint_local.py"""
    from PIL import Image
    tex, fs, (names, words, strength) = json.loads((a.work / 'textures.json').read_text()), Romfs(a.romfs), KINDS[a.kind]
    a.out.mkdir(parents=True, exist_ok=True)
    m = {}
    for k, e in tex.items():
        if re.match(SETS['world'], e['name']) and re.search(names, e['name']) and min(e['w'], e['h']) >= 64 and max(e['w'], e['h']) <= 512:
            px = load(fs, e)
            if px[..., :3].std() < 2:                                           # one flat colour: nothing to paint
                continue
            Image.fromarray(px).save(a.out / f'{k}.png')
            m[k] = dict(name=e['name'], material=words, **(dict(strength=.2, size=4) if max(e['w'], e['h']) <= 128 else dict(strength=strength, size=2)))   # tiny and four times as large: a bold hand invents shapes
    (a.out / 'materials.json').write_text(json.dumps(m, indent=1))
    print(len(m), 'pictures')


def painted(a, tex):
    """Pack entries of a folder of repainted <key>.png"""
    from PIL import Image

    def one(p):
        e, im = tex[p.stem], np.asarray(Image.open(p).convert('RGBA'))
        h, w = im.shape[:2]
        if w * e['h'] != h * e['w'] or w < e['w']:
            raise SystemExit(f"{p}: {w}x{h} does not fit the game's {e['w']}x{e['h']}")
        return int(p.stem, 16), entry(e), T.ASTC4[e['srgb']], w, h, T.encode(im, e['srgb'], 'medium')
    ps = sorted(a.painted.glob('*.png'))
    strange = [p.name for p in ps if p.stem not in tex]
    if strange:
        raise SystemExit('not among the textures: ' + ', '.join(strange))
    return list(ThreadPoolExecutor(4).map(one, ps))


def entry(e) -> dict:
    return dict(w=e['w'], h=e['h'], fmt=FMT[e['fmt']][2 + e['srgb']], levels=e['levels'])


def cmd_pack(a):
    tex, ent = json.loads((a.work / 'textures.json').read_text()), []
    if a.painted:
        ent, tex = painted(a, tex), {}
    for k, e in tex.items():
        p, f = a.work / 'astc' / f'{k}.bin', factor(e['name'], e['w'], e['h'])
        if p.exists():
            ent.append((int(k, 16), dict(w=e['w'], h=e['h'], fmt=FMT[e['fmt']][2 + e['srgb']], levels=e['levels']), T.ASTC6[int(e['srgb'])], e['w'] * f, e['h'] * f, p))
    T.write_pack(a.pack, ent)
    print(len(ent), 'pictures,', round(a.pack.stat().st_size / 1e6), 'MB')


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    s = ap.add_subparsers(dest='cmd', required=True)
    for n in ('scan', 'gain', 'codes', 'seen', 'export', 'kind', 'up', 'look', 'pack'):
        p = s.add_parser(n)
        p.add_argument('--work', type=Path, required=True)
        if n == 'codes':
            p.add_argument('out', type=Path)
        if n == 'seen':
            p.add_argument('pictures', type=Path, nargs=RUNS)
        if n in ('codes', 'seen'):
            continue
        if n in ('gain', 'pack'):
            p.add_argument('pack', type=Path)
            if n == 'pack':
                p.add_argument('--painted', type=Path, help='a folder of repainted <key>.png: pack these, not the enlarged ones')
            continue
        p.add_argument('--romfs', type=Path, required=True)
        if n == 'kind':
            p.add_argument('kind', choices=KINDS)
            p.add_argument('out', type=Path)
            continue
        if n == 'export':
            p.add_argument('out', type=Path)
            p.add_argument('pictures', nargs='+', help='names or keys')
            continue
        p.add_argument('--dump', type=Path)
        if n == 'scan':
            continue
        p.add_argument('--set', choices=SETS, default='world')
        p.add_argument('--names', default='')
        if n == 'look':
            p.add_argument('sheet', type=Path)
    a = ap.parse_args()
    {'scan': cmd_scan, 'gain': cmd_gain, 'codes': cmd_codes, 'seen': cmd_seen, 'export': cmd_export, 'kind': cmd_kind, 'up': cmd_up, 'look': cmd_look, 'pack': cmd_pack}[a.cmd](a)
    return 0


if __name__ == '__main__': sys.exit(main())
