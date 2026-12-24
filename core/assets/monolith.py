#!/usr/bin/env python3
"""Every character texture of a Monolith Soft game (Xenoblade Chronicles DE; .wismt "MSRD" files) from your own game's romfs image,
redrawn larger for DM_NVN_TEXPACK. No playing through the game: the pack's keys are worked out from the files.

  monolith.py scan --romfs <romfs or add-on .img> --work <folder>              textures.json: name, size, format, keys
  monolith.py up   --romfs <.img> --work <folder> [--kinds np,en,wp,pc]         the network, then ASTC 6x6; stops and resumes anywhere
  monolith.py pack --work <folder> <out.nxtp>

A picture up to 512 becomes 4 times as large, up to 1024 twice; larger ones stay the game's. Normal maps, masks and glow maps
(known by the names the files give them) stay the game's too. Run up with a Python that has torch, astc_encoder and zstandard."""
from __future__ import annotations
import argparse, ctypes, json, mmap, re, struct, subprocess, sys, zlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent)); sys.path.insert(1, str(Path(__file__).resolve().parents[2]))
import texpack as T

FMT = {37: (4, 1, None), 66: (8, 4, 'bc1'), 68: (16, 4, 'bc3'), 77: (16, 4, 'bc7')}   # NVN format: bytes a block, texels a side, decoder
DATA = re.compile(r'(NRM|ALP|VEL|MTL|SHY|SPM|GLO|_AO|RGH|MSK|MASK|EMI|LUM|SPC|_REF|TOON|GRAD|_SSS|_DIR|_MET(?=$|_))|^temp|dummy', re.I)


class Romfs:
    def __init__(self, img: Path):
        from core.nxn import nxn_import
        self.ix = nxn_import('romfs_image').read_index(str(img))
        self.f = open(img, 'rb')
        self.m = mmap.mmap(self.f.fileno(), 0, access=mmap.ACCESS_READ)

    def read(self, k: str) -> bytes:
        _, off, n = self.ix[k]
        return self.m[off:off + n]


def xbc1(b: bytes, o: int) -> bytes:
    if b[o:o + 4] != b'xbc1':
        raise ValueError('not an xbc1 stream')
    how, size, n = struct.unpack_from('<3I', b, o + 4)
    d = b[o + 0x30:o + 0x30 + n]
    if how == 1:
        d = zlib.decompress(d)
    elif how == 3:
        import zstandard
        d = zstandard.ZstdDecompressor().decompress(d, max_output_size=size)
    elif how:
        raise ValueError(f'xbc1 compression {how}')
    if len(d) != size:
        raise ValueError('xbc1 stream of another length')
    return d


def tile(rows: int) -> int:
    """log2 of the GOBs in a block's height, for level 0 of rows (of blocks) rows"""
    t = 0
    while t < 4 and (8 << t) < rows:
        t += 1
    return t


def level0_size(w: int, h: int, fmt: int) -> int:
    bpb, side, _ = FMT[fmt]
    row, rows = (-(-w // side) * bpb + 63) // 64 * 64, -(-h // side)
    bh = 8 << tile(rows)
    return row * (-(-rows // bh) * bh)


def textures(b: bytes) -> list[dict]:
    """The textures of one .wismt: name, w, h, fmt, levels, and small / large: the level 0 bytes of the two copies as the console
    keeps them. The large copy (twice the size, or None) is streamed in up close."""
    if b[:4] != b'DRSM' or struct.unpack_from('<I', b, 16)[0] != 0x1001:
        return []
    B, h = 16, struct.unpack_from('<30I', b, 16)
    streams = [struct.unpack_from('<3I', b, B + h[5] + 12 * i)[2] for i in range(h[4])]
    low = xbc1(b, streams[h[10]])
    n = h[12]
    order = struct.unpack_from(f'<{n}H', b, B + h[14])
    o = B + h[15]
    count, names, _, _ = struct.unpack_from('<4I', b, o)
    r = []
    for j in range(n):
        off, size, large = struct.unpack_from('<IIH', b, B + h[3] + 20 * (h[11] + j))
        m = low[off:off + size]
        _, _, w, hh, depth, view, fmt, levels, _, magic = struct.unpack_from('<9I4s', m, len(m) - 40)
        if magic != b'LBIM':
            raise ValueError('no texture footer')
        p = o + struct.unpack_from('<I', b, o + names + 16 * order[j] + 12)[0]
        if fmt not in FMT or depth != 1 or view != 1:
            continue
        r.append(dict(name=b[p:b.index(b'\0', p)].decode('ascii', 'replace'), index=j, w=w, h=hh, fmt=fmt, levels=levels,
                      small=m[:level0_size(w, hh, fmt)], large=xbc1(b, streams[large - 1]) if large else None))
    return r


def picture(level0: bytes, w: int, h: int, fmt: int) -> np.ndarray:
    bpb, side, name = FMT[fmt]
    rows = -(-h // side)
    raw = T.deswizzle(level0, -(-w // side), rows, bpb, tile(rows))
    if not name:
        return np.frombuffer(raw, np.uint8).reshape(h, w, 4).copy()
    import texture2ddecoder as t2d
    return np.frombuffer(getattr(t2d, 'decode_' + name)(raw, w, h), np.uint8).reshape(h, w, 4)[..., [2, 1, 0, 3]].copy()


def factor(w: int, h: int) -> int:
    return 4 if max(w, h) <= 512 else 2 if max(w, h) <= 1024 else 1


def compiled_key(work: Path):
    """T.key, compiled: gigabytes go through it. Without clang, T.key itself (slow)."""
    src, lib = work / 'key.c', work / 'key.dylib'
    src.write_text("""#include <stdint.h>
#include <string.h>
uint64_t key(const uint8_t *s, uint64_t n) {
    const uint64_t P = 0x9e3779b185ebca87ull, Q = 0xc2b2ae3d27d4eb4full; uint64_t v[4] = {P, Q, ~P, ~Q}, i = 0;
    for (; i + 32 <= n; i += 32) for (int k = 0; k < 4; k++) { uint64_t x; memcpy(&x, s + i + 8 * k, 8); x = v[k] + x * Q; v[k] = (x << 31 | x >> 33) * P; }
    uint64_t h = n; for (int k = 0; k < 4; k++) { h ^= v[k]; h = (h << 27 | h >> 37) * P + Q; }
    for (; i < n; i++) { h ^= s[i] * Q; h = (h << 11 | h >> 53) * P; }
    h ^= h >> 33; h *= Q; return h ^ h >> 29;
}""")
    try:
        subprocess.run(['clang', '-O3', '-shared', '-o', str(lib), str(src)], check=True, capture_output=True)
        f = ctypes.CDLL(str(lib.resolve())).key
    except (OSError, subprocess.CalledProcessError):
        return T.key
    f.restype, f.argtypes = ctypes.c_uint64, [ctypes.c_char_p, ctypes.c_uint64]
    return lambda b: f(b, len(b))


def cmd_scan(a):
    a.work.mkdir(parents=True, exist_ok=True)
    fs, tex, bad, key = Romfs(a.romfs), {}, 0, compiled_key(a.work)
    files = sorted(k for k in fs.ix if k.startswith('chr/') and k.endswith('.wismt'))

    def one(k):
        try:
            return k, [(t, f"{key(t['small']):016x}", t['large'] and f"{key(t['large']):016x}") for t in textures(fs.read(k)) if not DATA.search(t['name'])]
        except (ValueError, struct.error) as e:
            return k, str(e)
    for k, r in ThreadPoolExecutor(6).map(one, files):
        if isinstance(r, str):
            bad += 1
            print(k, r)
            continue
        for t, s, l in r:
            m = 2 if l else 1
            e = tex.setdefault(l or s, dict(name=t['name'], file=k, index=t['index'], w=t['w'] * m, h=t['h'] * m, fmt=t['fmt'], kinds=[], keys={}))
            e['keys'][s] = [t['w'], t['h'], t['levels']]
            if l:
                e['keys'][l] = [t['w'] * 2, t['h'] * 2, t['levels'] + 1]
            if k.split('/')[1] not in e['kinds']:
                e['kinds'].append(k.split('/')[1])
    (a.work / 'textures.json').write_text(json.dumps(tex, indent=0))
    print(len(files), 'files,', len(tex), 'painted textures,', bad, 'files not read')


def cmd_up(a):
    import esrgan
    tex, fs = json.loads((a.work / 'textures.json').read_text()), Romfs(a.romfs)
    out = a.work / 'astc'
    out.mkdir(exist_ok=True)
    todo = [(k, e) for d in a.kinds.split(',') for k, e in tex.items() if d in e['kinds'] and factor(e['w'], e['h']) > 1 and min(e['w'], e['h']) >= 32]
    todo = [x for x in dict(todo).items() if not (out / f'{x[0]}.bin').exists()]
    print(len(todo), 'to do', flush=True)
    import torch
    net = esrgan.load_model('x4plus_anime_6B', 'mps')[0].half()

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

    def save(k, src, big, f):
        u = (T.upscale2(lambda _: big, src, False, f) * 255 + .5).astype(np.uint8)
        tmp = out / f'{k}.part'
        tmp.write_bytes(b''.join(T.encode(u, 0, 'medium', 6)))
        tmp.replace(out / f'{k}.bin')
    with ThreadPoolExecutor(4) as ex:
        waiting = []
        for i, (k, e) in enumerate(todo):
            t = next(t for t in textures(fs.read(e['file'])) if t['index'] == e['index'])
            src = picture(t['large'] or t['small'], e['w'], e['h'], e['fmt']).astype(np.float32) / 255
            waiting.append(ex.submit(save, k, src, run(np.pad(src[..., :3], ((T.PAD, T.PAD), (T.PAD, T.PAD), (0, 0)), 'wrap')), factor(e['w'], e['h'])))
            while len(waiting) > 4:
                waiting.pop(0).result()
            if i % 50 == 0:
                torch.mps.empty_cache()
                print(i, e['name'], flush=True)
        for w in waiting:
            w.result()
    print('done', flush=True)


def cmd_pack(a):
    tex, ent, seen = json.loads((a.work / 'textures.json').read_text()), [], set()
    for k, e in tex.items():
        p = a.work / 'astc' / f'{k}.bin'
        if not p.exists():
            continue
        f = factor(e['w'], e['h'])
        for s, (w, h, lv) in e['keys'].items():
            if s in seen:   # two large pictures with one small copy
                continue
            seen.add(s)
            ent.append((int(s, 16), dict(w=w, h=h, fmt=e['fmt'], levels=lv), T.ASTC6[0], e['w'] * f, e['h'] * f, p))
    T.write_pack(a.pack, ent)
    print(len({x[5] for x in ent}), 'pictures for', len(ent), 'textures,', round(a.pack.stat().st_size / 1e6), 'MB')


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    s = ap.add_subparsers(dest='cmd', required=True)
    for n in ('scan', 'up', 'pack'):
        p = s.add_parser(n)
        p.add_argument('--work', type=Path, required=True)
        if n != 'pack':
            p.add_argument('--romfs', type=Path, required=True)
        else:
            p.add_argument('pack', type=Path)
        if n == 'up':
            p.add_argument('--kinds', default='np,en,wp,pc')
    a = ap.parse_args()
    {'scan': cmd_scan, 'up': cmd_up, 'pack': cmd_pack}[a.cmd](a)
    return 0


if __name__ == '__main__': sys.exit(main())
