#!/usr/bin/env python3
"""Apply a recipe's shader patches across every matching shader permutation.

  python3 -m core.shader_patcher.apply --title <id> --extract <build>/extract/<version> \\
      --library <build>/shader/cache/b-<chain> --roles recipes/<game>/shader_roles.json \\
      --patches recipes/<game>/shader_patches.json [--only <patch id>]... [--compile] [--out <dir>]

For each patch the recipe selects shaders by role (shader_roles.json) and by the sampler names
they must have, resolves those names to argument-buffer members through the engine reflection,
and runs the patcher on the shader's stock MSL (read from the library in place). Patches chain:
a shader two patches select gets both.

--compile checks every patched shader with the Metal compiler, one at a time on one core.
--out writes the patched `<key>_b.metal` files there; they are game-derived, so the folder must
be outside this repository (the game's work folder). Without --out nothing is written at all.
Building libraries from them is tools/psrebuild.py's job.
"""
import argparse, json, subprocess, sys, tempfile
from collections import Counter
from pathlib import Path

if __package__ in (None, ''): sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from core import nxn                                                    # noqa: E402
from core.shader_classify import ktgl_reflect                           # noqa: E402
from core.shader_patcher import patchers                                # noqa: E402
from core.shader_patcher.msl import PatchError                          # noqa: E402

REPO = Path(__file__).resolve().parents[2]
METAL = ['-c', '-O1', '-fpreserve-invariance', '-fwrapv', '-fmetal-math-mode=relaxed', '-fbracket-depth=1024', '-Wno-unused-function']


def selected(sel, key, role, samplers):
    def one_of(v, x): return x in v if isinstance(v, list) else x == v
    if 'keys' in sel and key not in sel['keys']: return False
    if 'role' in sel and not one_of(sel['role'], role['role']): return False
    if 'sub' in sel and not one_of(sel['sub'], role.get('sub')): return False
    if 'stage' in sel and not one_of(sel['stage'], role['stage']): return False
    if 'technique_regex' in sel:
        import re
        if not re.search(sel['technique_regex'], role.get('technique') or ''): return False
    if not set(sel.get('has_samplers', [])) <= set(samplers): return False
    if 'has_samplers_any' in sel and not set(sel['has_samplers_any']) & set(samplers): return False
    return True


def _has_filmic(text):
    from core.shader_patcher.msl import Msl
    try: return patchers.find_filmic(Msl(text)) is not None
    except PatchError: return False


def resolve(members, samplers):
    """Recipe member spec ({'ramp': 'sRamp', 'spec_mask': ['sGBuf0', 'w']}) → patcher keyword arguments."""
    out = {}
    for arg, name in (members or {}).items():
        if isinstance(name, list):
            out[arg] = (ktgl_reflect.texture_member(samplers[name[0]]), name[1]) if name[0] in samplers else None
        else: out[arg] = ktgl_reflect.texture_member(samplers[name]) if name in samplers else None
    return out


def metal_check(text, min_os='26.0'):
    """Compile one shader's MSL → '' or the compiler's first error lines."""
    with tempfile.TemporaryDirectory() as w:
        src = Path(w) / 'u.metal'; src.write_text(text)
        r = subprocess.run(['xcrun', '-sdk', 'macosx', 'metal', *METAL, f'-mmacosx-version-min={min_os}', str(src), '-o', str(Path(w) / 'u.air')], capture_output=True, text=True)
        return '' if r.returncode == 0 else '\n'.join(l for l in r.stderr.splitlines() if 'error' in l)[:600] or r.stderr[:600]


def run(title, extract, library, roles, patches, main_bin=None, only=None, compile_=False, out=None, progress=None, shader_map=None):
    """→ {patch id: {'selected', 'patched', 'skipped': {reason: n}, 'notes': {note: n}, 'compile_errors': {key: text}, 'keys': [...],
    'grass_keys': [shaders that got the shell-grass hook]}} and {key: patched text}."""
    lib = nxn.Library(library)
    src = ktgl_reflect.Sources(extract, main_bin)
    smap = nxn.read_shader_map(title, path=shader_map)
    texts, report = {}, {}
    for patch in patches['patches']:
        if only and patch['id'] not in only: continue
        rep = report[patch['id']] = {'selected': 0, 'patched': 0, 'skipped': Counter(), 'compile_errors': {}, 'keys': [], 'hooks': Counter(), 'notes': Counter(), 'grass_keys': []}
        needs_reflect = bool(patch.get('members')) or any('samplers' in k for k in patch['select'])
        wants_reflect = patchers.takes(patch['patcher'], 'uniforms')       # looks uniforms up by itself; other engines' files have no names
        for key, role in roles['shaders'].items():
            sel = patch['select']
            if not selected({k: v for k, v in sel.items() if 'samplers' not in k}, key, role, {}): continue
            if needs_reflect:
                desc = src.describe(smap[key]['source'])
                samplers = desc['samplers']
                uniforms = desc['uniforms']
            else:
                samplers, uniforms = {}, {}
                if wants_reflect:
                    try: uniforms = src.describe(smap[key]['source'])['uniforms']
                    except (KeyError, OSError): pass
            if not selected(sel, key, role, samplers) or not lib.has_msl(key): continue
            stock = lib.msl(key)
            if sel.get('has_filmic_curve') and not _has_filmic(stock): continue
            rep['selected'] += 1
            try:
                text, r = patchers.apply(texts.get(key) or stock, patch['id'], patch['patcher'],
                                         defines=patch.get('defines'), uniforms=uniforms, **resolve(patch.get('members'), samplers), **patch.get('params', {}))
            except PatchError as e:
                rep['skipped'][str(e)] += 1; continue
            texts[key] = text; rep['patched'] += 1; rep['keys'].append(key)
            if r.get('grass'): rep['grass_keys'].append(key)
            for k, v in r.items():
                if isinstance(v, (bool, int)): rep['hooks'][k] += int(v)
                elif isinstance(v, str): rep['notes'][f'{k}: {v}'] += 1     # why a patcher left an optional part out
            if progress: progress(patch['id'], key)
    if compile_:
        owner = {k: pid for pid, rep in report.items() for k in rep['keys']}
        for key, text in texts.items():
            err = metal_check(text)
            if err: report[owner[key]]['compile_errors'][key] = err
    if out:
        out = Path(out).expanduser().resolve()
        if REPO == out or REPO in out.parents: raise SystemExit(f'{out} is inside the repository: patched MSL is game-derived and stays outside git')
        out.mkdir(parents=True, exist_ok=True)
        for key, text in texts.items(): (out / f'{key}_b.metal').write_text(text)
    return report, texts


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for a in ('--title', '--extract', '--library', '--roles', '--patches'): ap.add_argument(a, required=True)
    ap.add_argument('--main-bin'); ap.add_argument('--only', action='append'); ap.add_argument('--compile', action='store_true'); ap.add_argument('--out')
    a = ap.parse_args()
    report, texts = run(a.title, a.extract, a.library, json.loads(Path(a.roles).read_text()), json.loads(Path(a.patches).read_text()),
                        a.main_bin, a.only, a.compile, a.out)
    bad = 0
    for pid, r in report.items():
        print(f'{pid}: selected {r["selected"]}, patched {r["patched"]}, hooks {dict(r["hooks"])}' + (f', compile errors {len(r["compile_errors"])}' if a.compile else ''))
        for why, n in r['skipped'].most_common(): print(f'    skipped {n}: {why}')
        for why, n in r['notes'].most_common(): print(f'    {n} with {why}')
        for key, err in list(r['compile_errors'].items())[:3]: print(f'    {key}: {err}')
        bad += len(r['compile_errors'])
    print(f'{len(texts)} shader(s) patched' + (f', written to {a.out}' if a.out else ', nothing written (no --out)') + (f'; all compile' if a.compile and not bad else ''))
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
