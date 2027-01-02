#!/usr/bin/env python3
"""Rebuild one pixel shader's Metal libraries from (edited) MSL, the way nxnative's dmsh_build.py does.

  psrebuild.py <key> <msl> <out dir> [--stock <library, b-<chain> without .img>]

Writes <out dir>/<key>_b.metallib and, as the shader's reflection asks, _bx (alpha test / logic op /
typed output entry points) and _bf (readable-tile entry point), cut from one compile: the same steps
as dmsh_build.py ps_libraries, through nxnative's own modules (imported, not copied). Put the out dir
as <DM_MSL_DIR>/b-<chain>/ beside a copy of the stock b-<chain>.img: the host reads each file from
the folder first.

With --stock, also compares each output with the stock library's file of the same name: given the
unedited MSL, every file must be byte-identical (the Metal compiler is deterministic), which shows this
rebuild path matches nxnative's build.
"""
import argparse, hashlib, json, os, re, subprocess, sys, tempfile
from pathlib import Path

NXN = Path(os.environ.get('NXNATIVE', Path.home() / 'dev/nxnative'))
sys.path[:0] = [str(NXN / 'dm/gfx/tools'), str(NXN / 'dm/tools')]
import dmsh_chain, dmsh_fetch, dmsh_pch, dmsh_side, shader_lib   # noqa: E402

GAME = os.environ.get('DM_GAME', '010055D009F78000')
METAL_DEPTH = ['-fbracket-depth=1024']   # dmsh_build.py METAL_DEPTH


def xcrun(*a): return subprocess.run(['xcrun', '-sdk', 'macosx', *a], capture_output=True, text=True, check=True).stdout.strip()


def bf_want():
    f = NXN / 'dm/games' / GAME / 'bf_want.tsv'
    return {l.strip() for l in f.open() if l.strip() and not l.lstrip().startswith('#')} if f.exists() else set()


def build(key, full, bindings, out: Path, work: Path):
    run = [xcrun('-f', 'metal'), '-isysroot', xcrun('--show-sdk-path'), *dmsh_chain.MAC_METAL[4:]] + METAL_DEPTH
    link = [xcrun('-f', 'metallib')]

    def compile_lib(msl, lib):
        air = work / 'unit.air'
        dmsh_pch.compile(run, str(msl), str(air))
        subprocess.run([*link, str(air), '-o', str(lib)], check=True)

    want = bf_want()
    src, info = dmsh_side.unit(full)
    typed = {'main0_u'} if re.search(r'\bfragment\s+main0_out_u\s+main0_u\s*\(', full) else set()
    side = (set(info['alpha'] + info['logic']) if src else set()) | typed
    folded, fmeta = dmsh_fetch.fold(src or full, bindings, om_only_ok='*' in want or key in want)
    for unit, fetch in ([(folded, fmeta)] if folded else []) + ([(src or full, None)] if src or typed else []):
        names = ['_b'] + (['_bx'] if side else []) + (['_bf'] if fetch else [])
        groups = ([side] if side else []) + ([{'main0_f'}] if fetch else [])
        u = work / f'{key}_bu.metal'; u.write_text(unit)
        whole = work / 'whole.metallib'
        try:
            compile_lib(u, whole)
            pieces = dmsh_side.cut(whole.read_bytes(), *groups)
        except (subprocess.CalledProcessError, ValueError) as e:
            print(f'variant set {names} did not build: {str(e)[:200]}', file=sys.stderr)
            continue
        if len(pieces) != len(names): sys.exit(f'the cut gave {len(pieces)} libraries, not {len(names)}')
        for n, data in zip(names, pieces): (out / f'{key}{n}.metallib').write_bytes(data)
        return names
    m = work / f'{key}_b.metal'; m.write_text(full)
    compile_lib(m, out / f'{key}_b.metallib')
    return ['_b']


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('key'); ap.add_argument('msl'); ap.add_argument('out'); ap.add_argument('--stock')
    ap.add_argument('--reflection', help='the shader\'s <key>_b.json (default: from --stock)')
    a = ap.parse_args()
    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    if a.reflection: refl = json.loads(Path(a.reflection).read_text())
    elif a.stock: refl = json.loads((shader_lib.view(a.stock) / f'{a.key}_b.json').read_bytes())
    else: sys.exit('need --reflection or --stock')
    if refl.get('stage') not in ('ps', 'cs'): sys.exit(f'{a.key} is a {refl.get("stage")} shader; only pixel and compute shaders are handled')
    with tempfile.TemporaryDirectory() as w:
        names = build(a.key, Path(a.msl).read_text(), refl['bindings'], out, Path(w))
    print(f'built {", ".join(a.key + n for n in names)} → {out}')
    if a.stock:
        lib = shader_lib.view(a.stock); same = True
        for n in names:
            mine = (out / f'{a.key}{n}.metallib').read_bytes()
            try: theirs = (lib / f'{a.key}{n}.metallib').read_bytes()
            except OSError: print(f'  {n}: not in the stock library'); same = False; continue
            eq = mine == theirs; same &= eq
            print(f'  {n}: {"identical" if eq else "differs"} ({len(mine)} / {len(theirs)} bytes, sha256 {hashlib.sha256(mine).hexdigest()[:12]} / {hashlib.sha256(theirs).hexdigest()[:12]})')
        stock_names = {p.name for p in lib.glob(f'{a.key}*.metallib')}
        extra = stock_names - {f'{a.key}{n}.metallib' for n in names}
        if extra: print(f'  stock also has {sorted(extra)}'); same = False
        return 0 if same else 2


if __name__ == '__main__':
    sys.exit(main())
