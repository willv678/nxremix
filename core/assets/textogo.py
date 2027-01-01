#!/usr/bin/env python3
"""The textures of a Nintendo game that keeps them in romfs/TexToGo (.txtg files: Tears of the Kingdom) from your own game's romfs
image, redrawn larger for DM_NVN_TEXPACK. No playing through the game: the pack's keys are worked out from the files.

  textogo.py scan --romfs <romfs .img> --work <folder> [--dump <a DM_NVN_TEXPACK_DUMP folder>]   textures.json; how many of the dump it names
  textogo.py gain --work <folder> <out.nxtp>    a test pack: red wherever a picture of twice the size would show, grey where the game's is enough. Run with it first
  textogo.py up   --romfs <.img> --work <folder> [--set people] [--names REGEX] [--dump ..: only its textures]   the network, then ASTC 6x6; stops and resumes anywhere
  textogo.py look --romfs <.img> --work <folder> --names REGEX <sheet.png>      before and after, side by side
  textogo.py pack --work <folder> <out.nxtp>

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
    import texture2ddecoder as t2d
    bpb, name, _, _ = FMT[fmt]
    rows = -(-h // 4)
    d = T.deswizzle(raw, -(-w // 4), rows, bpb, tile(rows))
    a = t2d.decode_astc(d, w, h, 4, 4) if name == 'astc' else getattr(t2d, 'decode_' + name)(d, w, h)
    return np.frombuffer(a, np.uint8).reshape(h, w, 4)[..., [2, 1, 0, 3]].copy()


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


def cmd_gain(a):
    """Twice the game's size, with a plain colour a level: the chip picks the level, so the screen shows which textures are too small for it."""
    tex, ent, made = json.loads((a.work / 'textures.json').read_text()), [], {}
    (a.work / 'gain').mkdir(exist_ok=True)
    def block(rgb):   # an ASTC block of one colour (void extent)
        return bytes([0xfc, 0xfd]) + b'\xff' * 6 + struct.pack('<4H', *(c * 257 for c in rgb), 65535)
    for k, e in tex.items():
        w, h = e['w'] * 2, e['h'] * 2
        if (w, h) not in made:
            p = made[w, h] = a.work / 'gain' / f'{w}x{h}.bin'
            n = [-(-max(w >> i, 1) // 6) * -(-max(h >> i, 1) // 6) for i in range(max(w, h).bit_length())]
            p.write_bytes(b''.join(block((230, 20, 20) if i == 0 else (120, 120, 120)) * c for i, c in enumerate(n)))
        ent.append((int(k, 16), dict(w=e['w'], h=e['h'], fmt=FMT[e['fmt']][2 + e['srgb']], levels=e['levels']), T.ASTC6[int(e['srgb'])], w, h, made[w, h]))
    T.write_pack(a.pack, ent)
    print(len(ent), 'pictures,', round(a.pack.stat().st_size / 1e6), 'MB')


def cmd_pack(a):
    tex, ent = json.loads((a.work / 'textures.json').read_text()), []
    for k, e in tex.items():
        p, f = a.work / 'astc' / f'{k}.bin', factor(e['name'], e['w'], e['h'])
        if p.exists():
            ent.append((int(k, 16), dict(w=e['w'], h=e['h'], fmt=FMT[e['fmt']][2 + e['srgb']], levels=e['levels']), T.ASTC6[int(e['srgb'])], e['w'] * f, e['h'] * f, p))
    T.write_pack(a.pack, ent)
    print(len(ent), 'pictures,', round(a.pack.stat().st_size / 1e6), 'MB')


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    s = ap.add_subparsers(dest='cmd', required=True)
    for n in ('scan', 'gain', 'up', 'look', 'pack'):
        p = s.add_parser(n)
        p.add_argument('--work', type=Path, required=True)
        if n in ('gain', 'pack'):
            p.add_argument('pack', type=Path)
            continue
        p.add_argument('--romfs', type=Path, required=True)
        p.add_argument('--dump', type=Path)
        if n == 'scan':
            continue
        p.add_argument('--set', choices=SETS, default='world')
        p.add_argument('--names', default='')
        if n == 'look':
            p.add_argument('sheet', type=Path)
    a = ap.parse_args()
    {'scan': cmd_scan, 'gain': cmd_gain, 'up': cmd_up, 'look': cmd_look, 'pack': cmd_pack}[a.cmd](a)
    return 0


if __name__ == '__main__': sys.exit(main())
