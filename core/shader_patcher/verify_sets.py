#!/usr/bin/env python3
"""Check whole shader sets offline: patch every shader of a set as `tools/nxremix.py apply` would, then check each result.

    python3 -m core.shader_patcher.verify_sets [--game fire-emblem-three-houses] [--sets phase6 phase6g ...]
        [--res 4k] [--no-compile] [--jobs 2] [--json FILE] [--out DIR]

Nothing is started and nothing is written (with --out the patched MSL goes to DIR, which must be outside the
repository: it is game-derived). The game's build folder is only read. For each set:

  patch     every patch of the set, in the recipe file's order, on the stock MSL of the build's library, with the parallax
            viewport of --res. A patch that selects nothing, patches nothing or skips a shader is an error.
  slots     the entry point of every patched shader: no two parameters on one texture or buffer index; every parameter
            the patches added is one the slot contract names (SLOTS below, from core/shaders/slots.json, nxnative's
            docs/nxremix_hooks_proposal.md and docs/phase6_host_handoff.md), on its own index, with its own type.
  host      what the set's slots ask of the host against what the recipe starts it with (game.json `env` and
            `shaders.set_env`): slot 4 needs DM_EXPOSE_SCENE_GBUF, slot 5 needs DM_HALF_RES_AO or the half kernel,
            slot 6 DM_HALF_RES_TEMPORAL, slot 7 DM_HALF_RES_SSGI, buffer 26 DM_CAMERA_BLOCK with its table, buffer 27 a grass patch; the host's
            own rules between its switches hold; and a patch with slots must carry `needs_host`.
  symbols   inside one shader, across the modules the patches put there: no function, struct, sampler or constant
            defined by two modules (a second definition with other arguments would compile as an overload), and no
            tunable (`#ifndef X` / `#define X`) that two modules give different defaults to (the second module would
            silently run with the first one's value; the same default in both is a value they share on purpose).
  compile   `xcrun metal` with the chain's flags (apply.METAL) and macro redefinition as an error, once per distinct
            text. About 0.25 s a shader on one core.

Exit status 0 when every set is clean.
"""
import argparse, hashlib, json, os, re, sys
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
if __package__ in (None, ''): sys.path.insert(0, str(REPO))

MARK = '// nxr:'
# index → (type, name) the patches may declare there, and the host switch that makes the slot exist.
SLOTS = {
    ('texture', 1): [('depth2d<float>', 'nxr_scene_depth')],
    ('texture', 2): [('texture2d<float>', 'nxr_normal')],
    ('texture', 3): [('texture2d<float>', 'nxr_rough')],
    ('texture', 4): [('texture2d<float>', 'nxr_scene_gbuf')],
    ('texture', 5): [('texture2d<float>', 'nxr_half_ao'), ('texture2d<float>', 'nxr_half')],   # DM_HALF_RES_AO / DM_NXR_HALF_KERNEL
    ('texture', 6): [('texture2d<float>', 'nxr_half_prev')],                                  # DM_HALF_RES_TEMPORAL
    ('texture', 7): [('texture2d<float>', 'nxr_half_gi')],                                    # DM_HALF_RES_SSGI
    ('buffer', 26): [('constant nxr_camera&', 'nxr_cam')],                                    # DM_CAMERA_BLOCK
    ('buffer', 27): [('constant nxr_grass_params&', 'nxr_grass_c')],                            # DM_SHELL_GRASS
}
HALF_PASSES = ('DM_HALF_RES_AO', 'DM_CAMERA_BLOCK', 'DM_HALF_RES_TEMPORAL', 'DM_HALF_RES_SSGI')        # the host's own half-size passes
_ATTR = re.compile(r'\[\[(texture|buffer|sampler)\((\d+)\)\]\]')
_FUNC = re.compile(r'^(?:static\s+)?(?:inline\s+)?(?:constexpr\s+)?[A-Za-z_][\w:<>,\s\*&]*?\b(nxr_\w+)\s*\(', re.M)
_STRUCT = re.compile(r'^\s*struct\s+(\w+)', re.M)
_GLOBAL = re.compile(r'^(?:static\s+)?(?:constexpr|const)\s+[\w:<>]+\s+(\w+)\s*(?:\(|=|\[)', re.M)
_IFNDEF = re.compile(r'^\s*#\s*ifndef\s+(\w+)\s*\n\s*#\s*define\s+\1\b([^\n]*)', re.M)


def has_half_passes(host):
    """By its path: the one engine, whose host is the same program for every game (dm/host/gen/dmhost), or Three Houses' own before it."""
    return str(host).endswith('/dm/host/gen/dmhost') or 'nxremix-p6-' in str(host)


def split_params(sig):
    """The parameters of an entry point's signature line, split at top-level commas."""
    inner = sig[sig.index('(') + 1:sig.rindex(')')]
    out, depth, cur = [], 0, ''
    for ch in inner:
        if ch in '(<[': depth += 1
        elif ch in ')>]': depth -= 1
        if ch == ',' and depth == 0: out.append(cur.strip()); cur = ''
        else: cur += ch
    if cur.strip(): out.append(cur.strip())
    return out


def entry_slots(text):
    """→ [(kind, index, type, name)] for every [[texture(n)]] / [[buffer(n)]] / [[sampler(n)]] parameter of the entry points."""
    out = []
    for l in text.splitlines():
        if not l.startswith(('fragment ', 'vertex ', 'kernel ')) or '(' not in l: continue
        for p in split_params(l):
            m = _ATTR.search(p)
            if not m: continue
            decl = p[:m.start()].strip()
            typ, _, name = decl.rpartition(' ')
            out.append((m[1], int(m[2]), typ.strip(), name))
    return out


def modules(text):
    """→ {module name: its text} for the modules the patchers put in a shader."""
    out, name, buf = {}, None, []
    for l in text.splitlines():
        if l.startswith(MARK + 'module '): name, buf = l[len(MARK + 'module '):].strip(), []
        elif l.startswith(MARK + 'end ') and name is not None: out[name] = '\n'.join(buf); name = None
        elif name is not None: buf.append(l)
    return out


def check_slots(text, stock):
    """Problems with one patched shader's entry-point slots (stock: the same shader before any patch)."""
    problems, seen = [], {}
    before = {(k, i, n) for k, i, _, n in entry_slots(stock)}
    for kind, idx, typ, name in entry_slots(text):
        if (kind, idx) in seen and seen[(kind, idx)] != name:
            problems.append(f'{kind}({idx}) is declared twice: `{seen[(kind, idx)]}` and `{name}`')
        seen[(kind, idx)] = name
        if (kind, idx, name) in before: continue                                   # the game's own parameter
        want = SLOTS.get((kind, idx))
        if not want: problems.append(f'`{name}` on {kind}({idx}): not a slot of the contract')
        elif (typ, name) not in want: problems.append(f'{kind}({idx}) holds `{typ} {name}`, the contract says {" or ".join(f"`{t} {n}`" for t, n in want)}')
    names = Counter(n for _, _, _, n in entry_slots(text))
    problems += [f'parameter `{n}` is declared on {c} slots' for n, c in names.items() if c > len([1 for l in text.splitlines() if l.startswith(('fragment ', 'vertex '))])]
    return problems


def check_symbols(text):
    """Problems between the modules of one patched shader: a name two modules define, a tunable two modules default."""
    problems, owner, tun = [], {}, {}
    for mod, code in modules(text).items():
        names = set(_FUNC.findall(code)) | set(_STRUCT.findall(code)) | set(_GLOBAL.findall(code))
        for n in sorted(names):
            if n in owner and owner[n] != mod: problems.append(f'`{n}` is defined by module {owner[n]} and by module {mod}')
            owner.setdefault(n, mod)
        for n, v in _IFNDEF.findall(code):
            v = v.split('//')[0].strip()
            if n in tun and tun[n][0] != mod and tun[n][1] != v:      # the same default in both is a tunable the two share on purpose
                problems.append(f'tunable `{n}` defaults to `{tun[n][1]}` in module {tun[n][0]} and to `{v}` in module {mod}: the second runs with the first one\'s value')
            tun.setdefault(n, (mod, v))
    return problems


def metal_strict(text):
    from core.shader_patcher import apply as A
    import subprocess, tempfile
    with tempfile.TemporaryDirectory() as w:
        src = Path(w) / 'u.metal'; src.write_text(text)
        r = subprocess.run(['xcrun', '-sdk', 'macosx', 'metal', *A.METAL, '-Werror=macro-redefined', '-mmacosx-version-min=26.0', str(src), '-o', str(Path(w) / 'u.air')],
                           capture_output=True, text=True)
    return '' if r.returncode == 0 else '\n'.join(l for l in r.stderr.splitlines() if 'error' in l)[:600] or r.stderr[:600]


def verify(game='fire-emblem-three-houses', sets=None, res='4k', compile_=True, jobs=2, out=None, recipes=None, cache=None, log=print,
           compile_keys=None):
    """→ {set: {'patches': {id: [selected, patched]}, 'shaders': n, 'slots': {'texture(1) nxr_scene_depth': n, ...},
    'modules': {name: n}, 'compiled': n, 'problems': [...]}}. `cache`: {sha of text: compile error} shared between calls.
    compile_keys: compile only these shaders (a quick check; the default is every one)."""
    from core.shader_patcher import apply as A
    from core import nxn
    from core.res_scaler.tiers import parse_resolution
    rdir = Path(recipes or REPO / 'recipes') / game
    cfg = json.loads((rdir / 'game.json').read_text())
    os.environ.setdefault('NXNATIVE', str(Path(cfg['nxnative']).expanduser())); os.environ.setdefault('DM_GAME', cfg['title_id'])
    build = Path(cfg['build']).expanduser()
    libp = build / f'shader/cache/b-{cfg["chain"]}'
    roles = json.loads((rdir / cfg['shaders']['roles']).read_text())
    patches = json.loads((rdir / cfg['shaders']['patches']).read_text())
    w, h = parse_resolution(res)
    for p in patches['patches']:
        if 'viewport' in p.get('params', {}): p['params']['viewport'] = [w, h]
    by_id = {p['id']: p for p in patches['patches']}
    lib = nxn.Library(libp)
    cache = {} if cache is None else cache
    results = {}
    for name in sets or [s for s in cfg['shaders']['sets'] if s.startswith('phase6')]:
        ids = cfg['shaders']['sets'][name]
        r = results[name] = {'patches': {}, 'shaders': 0, 'slots': Counter(), 'modules': Counter(), 'compiled': 0, 'problems': []}
        bad = r['problems']
        bad += [f'set names patch `{i}`, which the recipe does not have' for i in ids if i not in by_id]
        bad += [f'patch `{i}` is in the set twice' for i, c in Counter(ids).items() if c > 1]
        if bad: continue
        report, texts = A.run(cfg['title_id'], build / cfg['extract'], libp, roles, patches, only=list(ids), out=Path(out) / name if out else None)
        for pid in ids:
            rep = report[pid]
            r['patches'][pid] = [rep['selected'], rep['patched']]
            if not rep['selected']: bad.append(f'patch `{pid}` selects no shader')
            for why, n in rep['skipped'].items(): bad.append(f'patch `{pid}` skipped {n} shader(s): {why}')
        owners = defaultdict(list)
        for pid in ids:
            for k in report[pid]['keys']: owners[k].append(pid)
        r['shaders'] = len(texts)
        env = {**cfg.get('env', {}), **cfg['shaders'].get('set_env', {}).get(name, {})}
        grass = any(by_id[i].get('params', {}).get('grass') for i in ids)
        half_kernel = any('half_slot' in by_id[i].get('params', {}) for i in ids)
        used = set()
        for key in sorted(texts):
            text = texts[key]
            for p in check_slots(text, lib.msl(key)) + check_symbols(text): bad.append(f'{key} ({", ".join(owners[key])}): {p}')
            for kind, idx, typ, nm in entry_slots(text):
                if (kind, idx) in SLOTS:
                    r['slots'][f'{kind}({idx}) {typ} {nm}'] += 1; used.add((kind, idx, nm))
                    if not any(by_id[i].get('needs_host') for i in owners[key]):
                        bad.append(f'{key}: declares {kind}({idx}) but none of its patches ({", ".join(owners[key])}) says `needs_host`')
            for m in modules(text): r['modules'][m] += 1
        slots_used = {(k, i) for k, i, _ in used}
        if len({n for k, i, n in used if (k, i) == ('texture', 5)}) > 1: bad.append('texture(5) holds two different textures in this set (nxr_half_ao and nxr_half are two hosts\' passes)')
        if any(s[0] == 'texture' for s in slots_used) and not (env.get('DM_EXPOSE_SCENE_DEPTH') == '1' or env.get('DM_EXPOSE_SCENE_GBUF')):
            bad.append('the set declares hook texture slots but the recipe starts the host with no hook switch')
        if ('texture', 1) in slots_used and env.get('DM_EXPOSE_SCENE_DEPTH') != '1': bad.append('texture(1) is declared but DM_EXPOSE_SCENE_DEPTH=1 is not in the set\'s environment')
        if ('texture', 4) in slots_used and not (env.get('DM_EXPOSE_SCENE_GBUF') or env.get('DM_HALF_RES_AO') == '1'):
            bad.append('texture(4) is declared but neither DM_EXPOSE_SCENE_GBUF nor DM_HALF_RES_AO is in the set\'s environment')
        if ('texture', 5, 'nxr_half_ao') in used:
            if env.get('DM_HALF_RES_AO') != '1': bad.append('texture(5) nxr_half_ao is declared but DM_HALF_RES_AO=1 is not in the set\'s environment (game.json shaders.set_env)')
            readers = sorted(k for k, t in texts.items() if any(n == 'nxr_half_ao' for _, _, _, n in entry_slots(t)))
            named = sorted(x for x in env.get('DM_HALF_RES_AO_FS', '').split(',') if x)
            if named != readers: bad.append(f'DM_HALF_RES_AO_FS names {named or "nothing"}, the shaders that read slot 5 are {readers}')
        elif env.get('DM_HALF_RES_AO'): bad.append('DM_HALF_RES_AO is set for this set but no shader reads slot 5')
        if ('texture', 5, 'nxr_half') in used and not half_kernel: bad.append('texture(5) nxr_half is declared but no patch has half_slot (no half_kernel.metal would be written)')
        if ('buffer', 27) in slots_used and not grass: bad.append('buffer(27) is declared but no patch of the set has params.grass (run --experimental-grass would refuse)')
        if ('buffer', 26) in slots_used and env.get('DM_CAMERA_BLOCK') != '1': bad.append('buffer(26) nxr_cam is declared but DM_CAMERA_BLOCK=1 is not in the set\'s environment')
        if ('texture', 6) in slots_used and env.get('DM_HALF_RES_TEMPORAL') != '1': bad.append('texture(6) nxr_half_prev is declared but DM_HALF_RES_TEMPORAL=1 is not in the set\'s environment')
        if ('texture', 7) in slots_used:
            if env.get('DM_HALF_RES_SSGI') != '1': bad.append('texture(7) nxr_half_gi is declared but DM_HALF_RES_SSGI=1 is not in the set\'s environment')
            readers = sorted(k for k, t in texts.items() if any(n == 'nxr_half_gi' for _, _, _, n in entry_slots(t)))
            named = sorted(x for x in env.get('DM_HALF_RES_AO_FS', '').split(',') if x)
            if not set(readers) <= set(named): bad.append(f'DM_HALF_RES_AO_FS names {named or "nothing"}, the shaders that read slot 7 are {readers}: the bounce would run before every pass')
        elif env.get('DM_HALF_RES_SSGI') == '1': bad.append('DM_HALF_RES_SSGI=1 is set for this set but no shader reads slot 7')
        if env.get('DM_HALF_RES_SSGI') == '1' and not (env.get('DM_HALF_RES_AO') == '1' and env.get('DM_CAMERA_BLOCK') == '1'):
            bad.append('DM_HALF_RES_SSGI=1 needs DM_HALF_RES_AO=1 and DM_CAMERA_BLOCK=1')
        # the host's own rules between its switches (nxnative docs/env_switches.tsv at 48b3fabc)
        if env.get('DM_HALF_RES_TEMPORAL') == '1' and not (env.get('DM_HALF_RES_AO') == '1' and env.get('DM_CAMERA_BLOCK') == '1'):
            bad.append('DM_HALF_RES_TEMPORAL=1 needs DM_HALF_RES_AO=1 and DM_CAMERA_BLOCK=1')
        if env.get('DM_CAMERA_BLOCK') == '1':
            table = str(env.get('DM_CAMERA_BLOCK_TABLE', '')).replace('{recipe}', str(rdir))
            if env.get('DM_EXPOSE_SCENE_DEPTH') != '1': bad.append('DM_CAMERA_BLOCK=1 needs DM_EXPOSE_SCENE_DEPTH=1')
            if not table or not Path(table).is_file(): bad.append(f'DM_CAMERA_BLOCK=1 needs its table: DM_CAMERA_BLOCK_TABLE is {table or "not set"}')
            elif not any(len(r.split('\t')) >= 5 and r.split('\t')[4].strip() == 'mW2P' for r in Path(table).read_text().splitlines() if not r.startswith('#')):
                bad.append(f'{table} has no mW2P row (<shader key> <vs|ps> <uniform block> <byte offset> <mW2P|mP2W|vEye>)')
        host = str(cfg['shaders'].get('set_host', {}).get(name) or cfg.get('host', ''))
        if (('texture', 5, 'nxr_half_ao') in used or any(k in env for k in HALF_PASSES)) and not has_half_passes(host):
            bad.append(f'the set needs the host\'s half-size passes, which the host game.json starts it on does not have: {host or "none named"}')
        if compile_:
            todo = {}
            for key, text in texts.items():
                if compile_keys is None or key in compile_keys: todo.setdefault(hashlib.sha256(text.encode()).hexdigest(), (key, text))
            new = {d: kt for d, kt in todo.items() if d not in cache}
            with ThreadPoolExecutor(max(1, jobs)) as ex:
                for d, err in zip(new, ex.map(lambda kt: metal_strict(kt[1]), new.values())): cache[d] = err
            for d, (key, _) in todo.items():
                if cache[d]: bad.append(f'{key} ({", ".join(owners[key])}): Metal: {cache[d]}')
            r['compiled'] = len(todo)
        log(f'{name}: {len(ids)} patches, {r["shaders"]} shaders' + (f', {r["compiled"]} compiled' if compile_ else '') + f', {len(bad)} problem(s)')
    return results


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--game', default='fire-emblem-three-houses'); ap.add_argument('--sets', nargs='*')
    ap.add_argument('--res', default='4k'); ap.add_argument('--no-compile', action='store_true'); ap.add_argument('--jobs', type=int, default=2)
    ap.add_argument('--json', type=Path); ap.add_argument('--out', type=Path)
    a = ap.parse_args(argv)
    res = verify(a.game, a.sets, a.res, not a.no_compile, a.jobs, a.out)
    bad = 0
    for name, r in res.items():
        print(f'\n== {name}: {r["shaders"]} shaders' + ('' if a.no_compile else f', {r["compiled"]} distinct texts compiled'))
        for pid, (sel, done) in r['patches'].items(): print(f'   {pid}: {done} of {sel}')
        for s, n in sorted(r['slots'].items()): print(f"   slot {s}: {n} entry point(s)")
        print('   modules: ' + ', '.join(f'{m} {n}' for m, n in sorted(r['modules'].items())))
        for p in r['problems']: print(f'   PROBLEM {p}')
        bad += len(r['problems'])
    if a.json: a.json.write_text(json.dumps(res, indent=1, sort_keys=True) + '\n')
    print(f'\n{len(res)} set(s), {bad} problem(s)')
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
