#!/usr/bin/env python3
"""nxremix new-game: write a starter recipe folder for a game nxnative has built.

  nxremix_init.py new-game --title <title id> --app <Game.app> --shaders <shader dump>
                           [--name "Game Name"] [--slug game-name] [--binary <main.patched.bin>]
                           [--build <id>_build] [--work <work folder>] [--nxnative <checkout>] [--host <dmhost>]
                           [--passdump <file>]... [--base WxH] [--min-confidence 0.6] [--jobs 4]
                           [--recipes <folder>] [--dry-run]

<shader dump> is a built shader library with MSL sources (<build>/shader/cache/b-<chain> or its
.img; read through nxnative's own reader), or a plain folder of `<key>_b.metal` files (with
`<key>_b.json` beside them when there is one), which needs nothing but this repository.

What it writes, all inside recipes/<slug>/ (a folder that must not exist yet):

  game.json            what tools/nxremix.py reads: paths, chain, binary name, shader sets (`stock` only)
  shader_roles.json    draft roles for every shader, with a confidence (core/scanner/shader_classifier.py)
  shader_patches.json  draft patches: the scanner's pick of shaders for each patcher, by key, to be completed
  res_candidates.tsv   candidate render-size, shadow-map and pool sites (core/scanner/binary_probe.py)
  res_profile.py       a resolution profile with no sites yet: the binary reads as stock until sites are confirmed
  shadow_patches.py    a shadow-map table with no sites yet
  texture_rules.yaml   empty texture rules (hash → class), in the form core/assets reads
  ui_masks.json        a UI mask file with one empty scene, in the form core/critic/compare.py reads
  critic_rubric.txt    the generic art-direction rubric, to be rewritten for the game
  README.md            what is a draft, and the order to confirm things in

The result loads in tools/nxremix.py at once: `status` and `run --dry-run` work, `apply --shaders stock`
works, and nothing else changes anything until a person has confirmed sites and completed a patch.

Only reads the app, the shader dump and nxnative's profile. Everything written holds shader keys,
offsets, 4- or 8-byte words and labels: no shader code and no game data, so the folder is shareable
in the same sense as the first recipe.

Hook-up in tools/nxremix.py (three lines): see docs/v1_platform_handoff.md.
"""
from __future__ import annotations
import argparse, json, re, shutil, sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path: sys.path.insert(0, str(REPO))
from core.scanner import binary_probe, msl_features, shader_classifier        # noqa: E402

FILES = ('game.json', 'findings.json', 'shader_roles.json', 'shader_patches.json', 'res_candidates.tsv', 'res_profile.py', 'shadow_patches.py',
         'texture_rules.yaml', 'ui_masks.json', 'critic_rubric.txt', 'README.md')
TEXTURE_CLASSES = ('UI_FONT', 'ANIME_CHAR', 'ENV_PBR', 'SKYBOX')


class InitError(Exception):
    """The scaffold was not written. Nothing was changed."""


def slugify(name):
    s = re.sub(r'[^a-z0-9]+', '-', name.lower()).strip('-')
    if not s: raise InitError(f'cannot make a folder name from `{name}`: pass --slug')
    return s


def chain_of(shaders: Path):
    """The chain version in a library's name (b-<chain> or b-<chain>.img), or None for a plain dump folder."""
    m = re.fullmatch(r'b-([0-9a-f]{6,16})(?:\.img)?', shaders.name)
    return m[1] if m else None


def read_dump_folder(folder: Path):
    """A plain folder of <key>_b.metal (+ optional <key>_b.json) → ({key: features}, {key: source})."""
    feats, sources = {}, {}
    for f in sorted(folder.glob('*_b.metal')):
        key = f.name[:-len('_b.metal')]
        j = f.with_suffix('.json')
        try: refl = json.loads(j.read_text()) if j.is_file() else {}
        except ValueError: refl = {}
        feats[key] = msl_features.extract(f.read_text(errors='replace'), refl)
        sources[key] = shader_classifier.source_of(refl)
    return feats, sources


def read_shaders(shaders: Path, jobs=1, shader_map: Path | None = None):
    if shaders.is_dir() and any(shaders.glob('*_b.metal')): return read_dump_folder(shaders)
    if not shaders.exists(): raise InitError(f'no shader dump at {shaders}')
    try: return shader_classifier.extract_library(str(shaders), jobs=jobs, shader_map=shader_map)
    except (ImportError, OSError) as e:
        raise InitError(f'cannot read {shaders} as a shader library ({e}): pass a b-<chain> library of a Mac build, or a folder of <key>_b.metal files') from None


def nxnative_profile(nxnative: Path, title: str) -> dict:
    """The keys of nxnative's game.tsv for a title ({} when there is none). Read only."""
    f = nxnative / 'dm/games' / title / 'game.tsv'
    out = {}
    if f.is_file():
        for line in f.read_text(errors='replace').splitlines():
            if line.startswith('#') or '\t' not in line: continue
            k, v = line.split('\t')[:2]
            out.setdefault(k.strip(), v.strip())
    return out


def main_build_id(app: Path) -> str:
    """The build ID of the game's main module ('' when the app has no table that says)."""
    f = app / 'Contents/Resources/dm/main.fixups.tsv'
    m = re.search(r'^#\s*BUILD_ID\t([0-9a-f]+)', f.read_text(errors='replace'), re.M) if f.is_file() else None
    return m[1] if m else ''


def find_binary(app: Path, given=None):
    if given: return Path(given).expanduser()
    for name in ('main.patched.bin', 'patched/main.patched.bin'):
        p = app / 'Contents/Resources/dm' / name
        if p.is_file(): return p
    return None


# ---- file bodies ---------------------------------------------------------------------------------
def is_vulkan_dir(shaders: Path) -> bool:
    """True when `shaders` holds nxnative's Vulkan shader table/metallib instead of NVN b-<chain> MSL."""
    return shaders.is_dir() and ((shaders / 'vk_shaders.tsv').is_file() or (shaders / 'vk_shaders.metallib').is_file())


def count_vulkan_shaders(shaders: Path) -> int:
    tsv = shaders / 'vk_shaders.tsv'
    if not tsv.is_file():
        return 0
    return sum(1 for line in tsv.read_text(errors='replace').splitlines() if line.strip() and not line.startswith('#'))


def game_json(a, slug, chain, binary_rel, backend='nvn'):
    home = str(Path.home())
    def tilde(p): return str(p).replace(home, '~', 1) if str(p).startswith(home) else str(p)
    build = Path(a.build).expanduser() if a.build else Path(a.app).expanduser().parent / f'{a.title}_build'
    work = Path(a.work).expanduser() if a.work else build.parent / f'{a.title}-work/nxremix'
    nxn = Path(a.nxnative).expanduser()
    if a.host:
        host = Path(a.host).expanduser()
    else:
        std_host = nxn / 'dm/host/gen' / a.title / 'dmhost'
        build_host = build / 'tools/dmhost'
        host = std_host if std_host.is_file() or not build_host.is_file() else build_host
    env = {'DM_NVN_ANISO': '16'} if backend == 'nvn' else {}
    out = {
        'how_to_read': 'Written by tools/nxremix_init.py new-game. What tools/nxremix.py needs to know about this game: where its app, build and work folder '
                       'are, which files in this recipe folder patch the binary and the shaders, and what the host is started with. Check every path. Nothing here is game data.',
        'draft': True,
        'status': 'draft',
        'engine': getattr(a, 'engine', None) or 'unknown',
        'game_version': getattr(a, 'version', None) or '',
        'features': [],
        'name': a.name or a.title, 'title_id': a.title, 'build_id': main_build_id(Path(a.app).expanduser()),
        'app': tilde(Path(a.app).expanduser()), 'work': tilde(work), 'build': tilde(build),
        'extract': 'extract', 'chain': chain or (backend if backend != 'nvn' else 'UNKNOWN'),
        'nxnative': tilde(nxn), 'host': tilde(host),
        'binary': binary_rel,
        'res_profile': 'res_profile.py',
        'shadows': {'module': 'shadow_patches.py', 'group': 'shadow', 'stock': a.shadow_stock, 'sizes': [a.shadow_stock]},
        'shaders': {'roles': 'shader_roles.json', 'patches': 'shader_patches.json', 'sets': {'stock': []}},
        'env': env,
        'pbr_cache': 'pbr-cache',
    }
    if backend == 'nvn':                                                   # the host can draw any NVN game larger (nxnative DM_TARGET_SCALE): sharper before anything is patched
        out['target_scale'] = {'Original': 1, '1.5x': 1.5, '2x': 2, '3x': 3}
        out['launcher'] = {**out.get('launcher', {}), 'recommended': {'res': '1.5x'}}
    if backend != 'nvn':
        out['backend'] = backend
    return out


RES_PROFILE = '''"""{name} ({title}): resolution profile. DRAFT written by tools/nxremix_init.py: no site is confirmed yet.

With no sites the binary reads as stock and `nxremix.py apply --res` writes nothing. To make it real:
  1. open res_candidates.tsv (core/scanner/binary_probe.py found them; they are places to look, not patches)
  2. confirm a site on a work-folder clone (change one, run, look), then add it to SITES as a
     core.res_scaler.patcher.Site with its kind, stock word and note
  3. measure the pools at one higher resolution and fill MEMORY (stock sizes, growth at `ref`)
recipes/fire-emblem-three-houses/fe3h_120.py is a finished example. Offsets and words only: no game code here.
"""
from core.res_scaler.patcher import Profile, Site      # noqa: F401  (Site: for the rows you add)
from core.res_scaler.tiers import MB, MemoryModel

BASE = ({bw}, {bh})

MEMORY = MemoryModel(
    base=BASE,
    ref=({rw}, {rh}),
    stock={{}},                    # name → bytes at BASE, for each `size32` / `u64` site
    ref_growth={{}},               # pool name → bytes added at `ref`, measured live
    containers={{}},               # heap or region name → the pools it holds
    step=16 * MB,
    app_pool_stock_mb={pool_mb},{pool_note}
    app_pool_headroom_mb=256,
    app_pool_step_mb=256,
    app_pool_verified_mb={{}},     # (w, h) → a DM_APP_POOL_MB value that was run live
)

GROUPS = {{
    'res': 'the game\\'s own render size',
}}

SITES = ()

PROFILE = Profile(
    name='{name} {binary}',
    file_size={size},
    memory=MEMORY,
    sites=SITES,
    groups=GROUPS,
    default_groups=('res',),
)
'''

SHADOW_PATCHES = '''"""{name} ({title}): shadow-map size table. DRAFT written by tools/nxremix_init.py: no site is confirmed yet.

Same interface as recipes/fire-emblem-three-houses/patch_binary.py (GROUPS, state, plan), which is what
tools/nxremix.py calls. Fill SHADOW from the `shadow` rows of res_candidates.tsv once a site is confirmed:
  offset: (what, stock bytes as hex, {{'2048': bytes as hex, '4096': ...}})
and add the sizes to game.json `shadows.sizes`. A shadow map is rarely one word: FE3H needed the target
size, a second fixed object and the caster's scissor rectangle (docs/phase1.md).
"""
SIZE = {size}

SHADOW = {{}}
GROUPS = {{'shadow': SHADOW}}


def word(data, off, stock): return data[off:off + len(stock) // 2].hex()


def state(data, table):
    """→ {{offset: 'stock' | <choice> | None (unknown bytes)}}. With no sites yet the map reads as stock."""
    if not table: return {{'no sites yet': 'stock'}}
    out = {{}}
    for off, (_, stock, choices) in table.items():
        w = word(data, off, stock)
        out[off] = 'stock' if w == stock else next((c for c, v in choices.items() if v == w), None)
    return out


def plan(data, wanted):
    """wanted: {{group: choice or 'stock'}} → ([(offset, new bytes)], [problems]). Nothing is written here."""
    writes, problems = [], []
    if len(data) != SIZE: problems.append(f'file is {{len(data)}} bytes, expected {{SIZE}}')
    for group, choice in wanted.items():
        table = GROUPS[group]
        if not table and choice != 'stock': problems.append('no shadow-map site is confirmed for this game yet (shadow_patches.py)'); continue
        for off, st in state(data, table).items() if table else ():
            what, stock, choices = table[off]
            if st is None: problems.append(f'{{off:#x}} ({{what}}): unknown bytes {{word(data, off, stock)}}, expected {{stock}}'); continue
            new = stock if choice == 'stock' else choices.get(choice)
            if new is None: problems.append(f'{{off:#x}}: no `{{choice}}` word in group {{group}}'); continue
            if word(data, off, stock) != new: writes.append((off, bytes.fromhex(new)))
    return writes, problems
'''


def texture_rules(title):
    return ('# NXRemix texture rules: texture hash -> class, for core/assets/build_pbr_cache.py.\n'
            '# Hash = xxHash64 of the texture\'s level 0 as nxnative\'s DM_TEX_DUMP_DIR names it.\n'
            '# Holds hashes and labels only, never pixels. Set `source: manual` on an entry to keep it on rerun.\n'
            '# Fill it by dumping a scene (DM_CTL `texdump_scene`) and running core/assets/classify_mlx.py on the dump.\n'
            f'# Classes: {", ".join(TEXTURE_CLASSES)}.\n'
            'version: 1\n'
            f'game: "{title}"\n'
            'classifier: {backend: mlx, model: mlx-community/Qwen2.5-VL-7B-Instruct-4bit}\n'
            f'counts: {{{", ".join(f"{c}: 0" for c in TEXTURE_CLASSES)}}}\n'
            'textures: {}\n')


def ui_masks(title):
    return {'version': 1, 'game': title, 'units': 'norm',
            'note': 'UI boxes for core/critic/compare.py, as fractions of frame width and height so one set serves every render size. A box marks screen area the UI '
                    'draws on in that scene state; the strict UI gate expects those pixels to be byte-identical between stock and candidate. Coordinates only, no game pixels.',
            'default_scene': 'scene_1',
            'scenes': {'scene_1': {'note': 'TEMPLATE. Capture a stock frame of the first test scene, draw one box per HUD element (padded outward), then set verified to true '
                                           'after a stock-vs-stock strict run reports 0 changed pixels.',
                                   'verified': False, 'boxes': []}}}


def readme(a, slug, counts, probe_counts, chain, binary, n_shaders, backend='nvn'):
    rows = '\n'.join(f'| `{r}` | {n} |' for r, n in counts if n) or ('| `(no NVN shaders, so no roles)` | 0 |' if backend != 'nvn' else '')
    probe = ('\n'.join(f'| {g} | {n[0]} | {n[1]} |' for g, n in probe_counts.items()) if probe_counts
             else '| (no binary was found: run core/scanner/binary_probe.py on the game\'s `main.patched.bin`) | | |')
    vk_note = ('\n> **Backend: Vulkan.** This build ships SPIR-V shaders translated to `shader/vk/vk_shaders.metallib` '
               '(`vk_shaders.tsv`) rather than NVN `b-<chain>` MSL libraries, so NVN shader patching and MetalFX '
               'upscaling are disabled by default. Binary resolution/shadow probing still applies.\n'
               if backend == 'vulkan' else '')
    return f'''# {a.name or a.title} ({a.title}): starter recipe

Written by `tools/nxremix_init.py new-game`. Everything here is a draft. Nothing in this folder was
run against the game, and nothing is game data: shader keys (hashes), offsets, 4- or 8-byte words and
labels only.
{vk_note}
## What was read

- backend: `{backend}`
- shader dump: {n_shaders} shaders{f", chain `{chain}`" if chain else ""}
- binary: {f"`{binary}`" if binary else "not found"}

## Draft roles (`shader_roles.json`)

| role | shaders |
|---|---|
{rows}

Roles come from shader structure (`core/scanner/shader_classifier.py`), each with a confidence and a
runner-up. G-buffer writers, deferred lighting, the tone-curve composite and ramp-lit characters are
the reliable ones; `BLOOM_CHAIN`, `SHADOW_CAST` and `SKYBOX` are candidates that a pass dump should
confirm (`--passdump` on a rerun of the scanner).

## Candidate binary sites (`res_candidates.tsv`)

| group | candidates | at score >= 0.6 |
|---|---|---|
{probe}

Candidates are places to look. A size in a table can be a UI design size that must not change.

## Order of work

1. Check every path in `game.json` (`app`, `build`, `work`, `nxnative`, `host`, `chain`, `binary`).
   `python3 tools/nxremix.py status --game {slug}` must print no PROBLEM line.
2. One repeatable scene: a seed save in the work folder, a scene script, a stock capture with
   `DM_DETCLOCK`. Take a pass dump of the arrival frame and rerun the scanner with `--passdump`.
3. Draw the HUD boxes of that scene into `ui_masks.json`; a stock-vs-stock strict run must report 0.
4. Complete one patch in `shader_patches.json` (start with `agx_hdr`: one composite, easiest to judge):
   fill in what its `todo` names, add a set to `game.json` `shaders.sets`, then
   `python3 tools/nxremix.py apply --game {slug} --shaders <set>`.
5. Confirm render-size sites one at a time on the work-folder clone and move them into `res_profile.py`.
6. Dump the scene's textures, classify them into `texture_rules.yaml`, build the PBR cache.

Rules that hold for every game: never save in the game, never write to the real save folder, never
commit anything dumped or captured from the game.
'''


def plan_files(a):
    """Read the inputs and build every file's text → (slug, {file name: text}, summary dict). Nothing is written."""
    if not re.fullmatch(r'[0-9A-Fa-f]{16}', a.title): raise InitError(f'title id `{a.title}`: 16 hex digits')
    a.title = a.title.upper()
    slug = a.slug or slugify(a.name or a.title)
    if not re.fullmatch(r'[a-z0-9][a-z0-9-]*', slug): raise InitError(f'slug `{slug}`: lower-case letters, digits and hyphens')
    app = Path(a.app).expanduser()
    shaders = Path(a.shaders).expanduser()
    app_smap = Path(a.app).expanduser() / 'Contents/Resources/dm/shader_map.tsv'
    nxn_smap = Path(a.nxnative).expanduser() / 'dm/games' / a.title / 'shader_map.tsv'
    smap = app_smap if app_smap.is_file() else (nxn_smap if nxn_smap.is_file() else None)
    backend = 'nvn'
    if (is_vulkan_dir(shaders) or (shaders / 'gl_shaders.tsv').is_file()) and not any(shaders.glob('*_b.metal')):
        backend = 'vulkan' if is_vulkan_dir(shaders) else 'gl'
        vk_count = count_vulkan_shaders(shaders) if backend == 'vulkan' else sum(1 for l in (shaders / 'gl_shaders.tsv').read_text().splitlines() if l and l[0] != '#')
        results = {}
        passes = []
        chain = None
    else:
        feats, sources = read_shaders(shaders, a.jobs, shader_map=smap)
        if not feats: raise InitError(f'no shader with MSL source in {shaders}')
        passes = []
        if a.passdump:
            from core.shader_classify import passdump
            passes = [passdump.parse(p) for p in a.passdump]
        results = shader_classifier.classify(feats, sources, passes)
        chain = chain_of(shaders)
        vk_count = len(results)
    binary = find_binary(app, a.binary)
    base = tuple(int(v) for v in a.base.lower().split('x')) if a.base else None
    groups, size, binary_rel = None, 0, 'main.patched.bin'
    if binary and binary.is_file():
        data = binary.read_bytes(); size = len(data)
        groups = binary_probe.probe(data, binary_probe.RESOLUTIONS + ((base,) if base and base not in binary_probe.RESOLUTIONS else ()), include_aspect=True)
        dm = app / 'Contents/Resources/dm'
        binary_rel = str(binary.relative_to(dm)) if dm in binary.parents else binary.name
        if base is None:
            best = next((c for c in groups['res'] if c['kind'] in ('pair_lo', 'u32', 'mov32') and 'x' in c['note']), None)
            if best: base = tuple(int(v) for v in re.match(r'(\d+)x(\d+)', best['note']).groups())
    base = base or (1920, 1080)
    prof = nxnative_profile(Path(a.nxnative).expanduser(), a.title)
    pool_mb = int(prof['app_pool'], 0) // (1 << 20) if prof.get('app_pool') else 0
    pool_note = '     # nxnative\'s profile: app_pool ' + prof['app_pool'] if pool_mb else '     # not found in nxnative\'s profile: fill it in'
    ref = (3840, 2160) if base[0] < 3840 else (base[0] * 2, base[1] * 2)
    name = a.name or a.title
    from collections import Counter
    counts = Counter(r['role'] for r in results.values())
    probe_counts = {g: (len(rows), sum(1 for c in rows if c['score'] >= 0.6)) for g, rows in groups.items()} if groups else {}
    roles_doc = (
        {'game': a.title, 'backend': backend, 'source': shaders.name,
         'note': 'Not an NVN game: NVN MSL shader role classification is not applicable.',
         'shaders': {}}
        if backend != 'nvn'
        else shader_classifier.draft_roles(results, a.title, shaders.name)
    )
    patches_doc = (
        {'game': f'{name} ({a.title})', 'backend': backend, 'patches': []}
        if backend != 'nvn'
        else shader_classifier.draft_patches(results, f'{name} ({a.title})', a.min_confidence)
    )
    files = {
        'game.json': json.dumps(game_json(a, slug, chain, binary_rel, backend=backend), indent=1) + '\n',
        'findings.json': json.dumps({'summary': '', 'ladder': {}, 'findings': []}, indent=1) + '\n',
        'shader_roles.json': json.dumps(roles_doc, indent=1) + '\n',
        'shader_patches.json': json.dumps(patches_doc, indent=1) + '\n',
        'res_candidates.tsv': binary_probe.draft_table(groups) if groups else '# No binary was found. Run: python3 -m core.scanner.binary_probe <main.patched.bin> --tsv res_candidates.tsv\noffset\tkind\twas\tgroup\tscore\tnote\n',
        'res_profile.py': RES_PROFILE.format(name=name, title=a.title, bw=base[0], bh=base[1], rw=ref[0], rh=ref[1], pool_mb=pool_mb, pool_note=pool_note,
                                             binary=binary_rel, size=size),
        'shadow_patches.py': SHADOW_PATCHES.format(name=name, title=a.title, size=size),
        'texture_rules.yaml': texture_rules(a.title),
        'ui_masks.json': json.dumps(ui_masks(a.title), indent=1) + '\n',
        'critic_rubric.txt': (REPO / 'core/critic/rubric_default.txt').read_text(),
        'README.md': readme(a, slug, [(r, counts.get(r, 0)) for r in shader_classifier.ROLES], probe_counts, chain, binary_rel if groups else None, vk_count, backend=backend),
    }
    summary = {'slug': slug, 'backend': backend, 'shaders': vk_count, 'roles': dict(counts), 'chain': chain, 'binary': str(binary) if groups else None,
               'base': list(base), 'probe': probe_counts, 'pass_dumps': len(passes)}
    return slug, files, summary


def new_game(a):
    """Write recipes/<slug>/ → (folder, summary). Refuses a folder that exists. With dry_run nothing is written."""
    slug, files, summary = plan_files(a)
    root = Path(a.recipes).expanduser() if a.recipes else REPO / 'recipes'
    out = root / slug
    if out.exists(): raise InitError(f'{out} exists: new-game only writes a new folder (pick another --slug, or remove it yourself)')
    if not a.dry_run:
        tmp = root / f'.{slug}.new'
        if tmp.exists(): shutil.rmtree(tmp)
        tmp.mkdir(parents=True)
        try:
            for name, text in files.items(): (tmp / name).write_text(text)
            tmp.rename(out)
        except BaseException:
            shutil.rmtree(tmp, ignore_errors=True); raise
    return out, summary


def cmd_new_game(a) -> int:
    try: out, s = new_game(a)
    except InitError as e:
        print(f'nxremix new-game: {e}', file=sys.stderr); return 1
    print(('dry run: would write ' if a.dry_run else 'wrote ') + f'{out}/ ({", ".join(FILES)})')
    print(f'shaders  {s["shaders"]}' + (f', chain {s["chain"]}' if s['chain'] else '') + (f', {s["pass_dumps"]} pass dump(s)' if s['pass_dumps'] else ''))
    print('roles    ' + ', '.join(f'{r} {s["roles"][r]}' for r in shader_classifier.ROLES if s['roles'].get(r)))
    if s['probe']: print(f'binary   {s["binary"]}: base {s["base"][0]}x{s["base"][1]}; ' + ', '.join(f'{g} {n[1]} of {n[0]} candidates at score >= 0.6' for g, n in s['probe'].items()))
    else: print('binary   not found: res_candidates.tsv is empty (pass --binary)')
    print(f'next     read {out}/README.md, then: python3 tools/nxremix.py status --game {s["slug"]}')
    return 0


def add_arguments(s):
    s.add_argument('--title', required=True, help='title id, 16 hex digits')
    s.add_argument('--app', required=True, help='the installed .app nxnative built')
    s.add_argument('--shaders', required=True, help='shader dump: b-<chain> library (or .img) with MSL sources, or a folder of <key>_b.metal')
    s.add_argument('--name'); s.add_argument('--slug'); s.add_argument('--binary'); s.add_argument('--build'); s.add_argument('--work')
    s.add_argument('--engine'); s.add_argument('--version', help='game version string (e.g. 1.2.0)')
    s.add_argument('--nxnative', default='~/dev/nxnative'); s.add_argument('--host')
    s.add_argument('--passdump', action='append', default=[]); s.add_argument('--base', help='the game\'s own render size, WxH (default: read from the binary)')
    s.add_argument('--shadow-stock', type=int, default=1024, help='the stock shadow-map size, when known (default 1024)')
    s.add_argument('--min-confidence', type=float, default=0.6); s.add_argument('--jobs', type=int, default=4)
    s.add_argument('--recipes', help='where recipe folders live (default: this repository\'s recipes/)')
    s.add_argument('--dry-run', action='store_true')
    s.set_defaults(f=cmd_new_game)
    return s


def add_subcommand(subparsers):
    """Plug `new-game` into another argparse front end (tools/nxremix.py)."""
    return add_arguments(subparsers.add_parser('new-game', help='write a starter recipe folder for a new game'))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    add_subcommand(ap.add_subparsers(dest='cmd', required=True))
    a = ap.parse_args(argv)
    return a.f(a)


if __name__ == '__main__':
    sys.exit(main())
