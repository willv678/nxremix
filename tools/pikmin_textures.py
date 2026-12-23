#!/usr/bin/env python3
"""Pikmin 1 world textures: get them out, put remade ones in. Nothing in the game's own files changes.

  pikmin_textures.py export <level> <folder>    every texture of courses/.../<level>.mod as <level>_<n>_<id>.png
  pikmin_textures.py pack <folder> <overlay>    PNGs named ..._<id>.png -> an overlay with the shipped set kept

`nxremix.py run --game pikmin-1` uses the overlay in <work>/texture-overlay, or another one with
--env DM_ROMFS_OVERLAY=<overlay>. A PNG over 3.5 MB hangs the game, so pack saves larger ones with 256 colours;
2048x2048 is about the most that fits.

Levels: practice (Impact Site), forest, cave, yakusima, garden. Folders must lie outside this repository.
Give a PNG only if it was remade: every one in the folder is decoded when the game starts.
"""
from __future__ import annotations
import argparse, json, re, sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
RECIPE = REPO / 'recipes/pikmin-1/game.json'
PAIR = 'data/texture_replace/other'


class RomFS:
    def __init__(self, img: Path, nxnative: Path):
        sys.path.insert(0, str(nxnative / 'dm/tools'))
        import romfs_image
        self.index, self.f = romfs_image.read_index(img), open(img, 'rb')

    def read(self, name: str) -> bytes:
        _, at, n = self.index[name]
        self.f.seek(at)
        return self.f.read(n)


def outside(p: str) -> Path:
    q = Path(p).expanduser().resolve()
    if q == REPO or REPO in q.parents: raise SystemExit(f'{q} is inside the repository: game images stay out of git')
    return q


def ids_in(folder: Path) -> dict[int, Path]:
    out: dict[int, Path] = {}
    for p in sorted(folder.glob('*.png')):
        m = re.search(r'(?:^|_)([0-9a-f]{16})$', p.stem)
        if not m: raise SystemExit(f'{p.name}: the name must end in the 16 digit texture ID')
        if int(m[1], 16) in out: raise SystemExit(f'{p.name}: a second PNG for the same ID')
        out[int(m[1], 16)] = p
    return out


def export(rom, level: str, out: Path) -> int:
    from PIL import Image
    from core.assets import hagi_hash, hagi_textures as T
    names = [k for k in rom.index if k.endswith(f'/{level}.mod')]
    if len(names) != 1: raise SystemExit(f'{level}: {len(names)} models with that name')
    out.mkdir(parents=True, exist_ok=True); n = 0
    for i, w, h, fmt, mips, data in T.mods(rom.read(names[0])):
        tid = hagi_hash.texture_id(T.mip_chain(data, fmt, w, h, mips))
        Image.fromarray(T.decode(data, fmt, w, h)).save(out / f'{level}_{i:02}_{tid:016x}.png'); n += 1
    print(f'{n} textures -> {out}')
    return 0


def pack(rom, folder: Path, out: Path) -> int:
    from core.assets import hagi_textures as T
    from PIL import Image
    new = {}
    for h, p in ids_in(folder).items():
        d = p.read_bytes()
        if d[:8] != b'\x89PNG\r\n\x1a\n': raise SystemExit(f'{p.name}: not a PNG')
        if len(d) > T.MAX_PNG:
            im = Image.open(p); alpha = im.mode in ('RGBA', 'LA') and im.getchannel('A').getextrema()[0] < 255
            d = T.fit_png(im.convert('RGBA' if alpha else 'RGB'))
            if d is None: raise SystemExit(f'{p.name}: over 3.5 MB as a PNG, which hangs the game. Make it smaller')
            print(f'{p.name}: saved smaller to fit ({len(d) / 2 ** 20:.1f} MB)')
        new[h] = d
    if not new: raise SystemExit(f'no PNGs in {folder}')
    entries = T.merge(T.read_pair(rom.read(PAIR + '.hix'), rom.read(PAIR + '.har')), new)
    if len(entries) > T.MAX_ENTRIES: raise SystemExit(f'{len(entries)} textures: the game reads at most {T.MAX_ENTRIES}')
    hix, har = T.write_pair(entries)
    dst = out / PAIR
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.with_suffix('.hix').write_bytes(hix); dst.with_suffix('.har').write_bytes(har)
    print(f'{len(new)} textures packed, {len(har) >> 20} MB with the shipped set -> {out}')
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--romfs', help='default: the RomFS.img of the recipe\'s build folder')
    sp = ap.add_subparsers(dest='cmd', required=True)
    e = sp.add_parser('export'); e.add_argument('level'); e.add_argument('out')
    p = sp.add_parser('pack'); p.add_argument('folder'); p.add_argument('out')
    a = ap.parse_args(argv); g = json.loads(RECIPE.read_text())
    out = outside(a.out)
    rom = RomFS(Path(a.romfs or Path(g['build']).expanduser() / 'extract/v0/RomFS.img'), Path(g['nxnative']).expanduser())
    return export(rom, a.level, out) if a.cmd == 'export' else pack(rom, Path(a.folder).expanduser(), out)


if __name__ == '__main__':
    sys.exit(main())
