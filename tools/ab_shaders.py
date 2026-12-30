#!/usr/bin/env python3
"""Put two looks into one shader library, to switch between them while the game runs.

    python3 tools/ab_shaders.py <old folder> <new folder> <out folder> [shader library]

The folders hold patched `<key>_b.metal` files, as `core.shader_patcher.apply --out` writes them for two sets on one shader chain.
With a library (nxnative's b-*.img, without the ending) a shader that only one look changes is the game's own in the other.
A shader both folders have alike is copied. One that differs gets both bodies: it draws the new look, and the old one while the
camera block's eye.w is 2, which nxnative's DM_CAMERA_BLOCK_AB=1 makes it (read every frame: DM_CTL `env DM_CAMERA_BLOCK_AB=1`).
So only a host with that switch and DM_CAMERA_BLOCK=1 can show the old look. For looking and comparing, not for playing: a pixel
costs what one look costs, but the shaders are twice the size. The output is game-derived: keep it outside the repository.
"""
import re, sys
from pathlib import Path

BODY = re.compile(r'^static __attribute__\(\(always_inline\)\) main0_out dm_body_main0\((.*)\)\n\{\n', re.M)
AB = 'constant float4* nxr_ab'


def split(text):
    """→ (before the added modules, the modules, the game's own structs and helpers, parameters, body, entry points)"""
    m = BODY.search(text)
    if not m: raise ValueError('no dm_body_main0: not a shader of nxnative\'s chain with one body')
    out = text.index('struct main0_out\n')
    first = re.search(r'^#(?:define|ifndef) NXR_|^// (?:nxr|NXRemix|NXRemaster)\b|^struct nxr_|^static .*\bnxr_', text[:out], re.M)
    end = text.index('\n}\n', m.end()) + 3
    mod = first.start() if first else out
    return text[:mod], text[mod:out], text[out:m.start()], m[1], text[m.end():end], text[end:]


def names(params):
    """Parameter list → {name: declaration}, in order."""
    parts, depth, cur = [], 0, ''
    for c in params:
        depth += (c in '<([') - (c in '>)]')
        if c == ',' and depth == 0: parts.append(cur.strip()); cur = ''
        else: cur += c
    return {re.search(r'(\w+)$', p)[1]: p for p in [*parts, cur.strip()]}


def stock(x): return x.decode() if isinstance(x, bytes) else x


def merge(old, new):
    a, b = split(old), split(new); pa, pb = names(a[3]), names(b[3])
    if a[0] != b[0] or a[2] != b[2]: raise ValueError('the two shaders differ outside the added code')
    if any(pb.get(k) != v for k, v in pa.items()): raise ValueError(f'the two shaders take different inputs: {sorted(set(pa) ^ set(pb))}')
    if '[[buffer(26)]]' in new: raise ValueError('the shader uses the camera block itself')
    macros = sorted(set(re.findall(r'^\s*#\s*define\s+(\w+)', b[1], re.M)) | set(re.findall(r'^\s*#\s*define\s+(\w+)', a[1], re.M)))
    head = 'static __attribute__((always_inline)) main0_out '
    call, was = ', '.join(pb), ', '.join(pa)                       # the new look may take an input more, such as the pixel's place
    entries, n = re.subn(r'^(fragment \w+ \w+\(.*)\)$', rf'\1, {AB} [[buffer(26)]])', b[5], flags=re.M)
    entries, m = re.subn(r'\bdm_body_main0\((.*)\);', r'dm_body_main0(\1, nxr_ab);', entries)
    if not n or n != m: raise ValueError(f'{n} entry points and {m} calls of the body')
    return (b[0] + b[1] + b[2] + f'{head}nxr_now_body({b[3]})\n{{\n{b[4]}' + ''.join(f'#undef {x}\n' for x in macros)
            + f'namespace nxr_was {{\n{a[1]}{head}body({a[3]})\n{{\n{a[4]}}}\n'
            + f'{head}dm_body_main0({b[3]}, {AB})\n{{\n    if (nxr_ab[7].w > 1.5) return nxr_was::body({was});\n    return nxr_now_body({call});\n}}\n' + entries)


def main():
    if len(sys.argv) not in (4, 5): print(__doc__); return 2
    old, new, out = (Path(p).expanduser().resolve() for p in sys.argv[1:4]); repo = Path(__file__).resolve().parents[1]
    if out == repo or repo in out.parents: raise SystemExit(f'{out} is inside the repository: patched shaders are game-derived')
    out.mkdir(parents=True, exist_ok=True); same = both = 0; bad = []
    ko, kn = ({f.name for f in d.glob('*_b.metal')} for d in (old, new))
    own = None
    if len(sys.argv) == 5: sys.path.insert(0, str(repo)); from core import nxn; own = nxn.Library(sys.argv[4]); ko = kn = ko | kn
    if ko != kn: raise SystemExit(f'the two looks change different shaders ({len(ko - kn)} only in the old one, {len(kn - ko)} only in the new one)')
    for f in sorted(kn):
        a, b = ((d / f).read_text() if (d / f).is_file() else stock(own.msl(f.removesuffix('_b.metal'))) for d in (old, new))
        if a == b: text = b; same += 1
        else:
            try: text = merge(a, b); both += 1
            except ValueError as e: bad.append(f'{f}: {e}'); continue
        (out / f).write_text(text)
    print(f'{both} shaders hold both looks, {same} are the same in both' + ''.join(f'\n[RED] {x}' for x in bad)); return 1 if bad or not both else 0


if __name__ == '__main__': sys.exit(main())
