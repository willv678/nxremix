"""What NXRemix Studio reads and writes. Standard library only; no game is started from here, ever.

Read: a recipe folder (game.json, texture_rules.yaml, shader_patches.json), the module sources (core/shaders), and the
game's work folder (texture dump folders, pbr-cache* folders, report/, runs/*/log.txt).
Written, all under the stage folder (default <work>/studio, never inside this repository, the app, nxnative's build or
the real save folder):
    texture_rules.edits.json     the staged texture edits, by hash
    texture_rules.staged.yaml    the recipe's rules with those edits applied (rebuilt from the recipe's file each time)
    texture_rules.staged.diff    the same as a unified diff, for `git apply` from the repository root
    presets/<name>/              shader_patches.json (the recipe's, with the slider changes), .diff, preset.json
    thumbs/, replay/             cached thumbnails and offline replay pictures
"""
import difflib, hashlib, json, os, re, struct, subprocess, sys, threading, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO / 'tools/metal_replay'))
import bench                                                      # noqa: E402
import tunables                                                   # noqa: E402

REAL_DATA = Path.home() / 'Library/Application Support/nxnative'
HASH = re.compile(r'[0-9a-f]{16}')
ENTRY = re.compile(r'^(\s*)"([0-9a-f]{16})":\s*\{(.*)\}\s*$')
ROLES = ('albedo', 'normal', 'rough')
THUMB_KINDS = {'stock': None, 'albedo': ('albedo', 'rgb'), 'normal': ('normal', 'rgb'), 'rough': ('rough', 'r'), 'height': ('normal', 'a')}
# The sliders the studio pins first, by the define they move.
FEATURED = {'NXR_AGX_EXPOSURE': 'exposure', 'NXR_SUN_GAIN': 'sun_mult', 'NXR_SUN_HAZE_START': 'haze_start', 'NXR_BB_THRESHOLD': 'bloom_threshold',
            'NXR_SUN_BLOOM_THRESHOLD': 'bloom_threshold (sun bloom)', 'NXR_PL_SSR_STRENGTH': 'ssr_strength', 'NXR_POM_SCALE': 'pom_scale',
            'NXR_NPR_RIM_STRENGTH': 'rim_strength'}
# Rule keys the studio may set on a texture, with their type: the ones core/assets/build_pbr_cache.py reads. `relief` is the
# per-texture parallax depth (it scales the height stored in the normal map's alpha; 1.0 = as generated, 0 = flat).
RULE_KEYS = {'class': 'class', 'skip': 'bool', 'relief': (0.0, 4.0), 'normal_strength': (0.0, 8.0), 'rough_base': (0.0, 1.0),
             'height': 'bool', 'note': 'text', 'tag': 'class'}
MSL_VALUE = re.compile(r'[-+]?(\d+\.?\d*|\.\d+)([eE][-+]?\d+)?|float[234]\(\s*[-+0-9.eE]+(\s*,\s*[-+0-9.eE]+){1,3}\s*\)')
NAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,63}')


class StudioError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message); self.status = status


def sha256_text(t: str) -> str: return hashlib.sha256(t.encode()).hexdigest()


def write_atomic(path: Path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + '.tmp'); tmp.write_text(text); os.replace(tmp, path)


# ---- the rules file: one flow mapping per line ----------------------------------------------------------------------
def parse_scalar(t: str):
    t = t.strip()
    if t in ('true', 'false'): return t == 'true'
    if len(t) >= 2 and t[0] == t[-1] and t[0] in '"\'': return t[1:-1]
    try: return int(t)
    except ValueError: pass
    try: return float(t)
    except ValueError: return t


def parse_flow(body: str) -> dict:
    """`class: ENV_PBR, source: manual, skip: true, note: cutout or mask` -> a dict, keys in order."""
    out, parts, cur, quote, depth = {}, [], '', None, 0
    for c in body:
        if quote: cur += c; quote = None if c == quote else quote; continue
        if c in '"\'': quote = c; cur += c; continue
        if c in '[{': depth += 1
        if c in ']}': depth -= 1
        if c == ',' and depth == 0: parts.append(cur); cur = ''; continue
        cur += c
    parts.append(cur)
    for p in parts:
        k, sep, v = p.partition(':')
        if sep and k.strip(): out[k.strip()] = parse_scalar(v)
    return out


def format_scalar(v) -> str:
    if isinstance(v, bool): return 'true' if v else 'false'
    if isinstance(v, int): return str(v)
    if isinstance(v, float): return f'{v:.6g}' if v != int(v) or abs(v) >= 1e15 else f'{v:.1f}'
    s = str(v)
    plain = re.fullmatch(r'[A-Za-z_][A-Za-z0-9_ .@+/()-]*', s) and s == s.strip() and s not in ('true', 'false', 'null', 'yes', 'no')
    return s if plain else json.dumps(s, ensure_ascii=False)


def format_flow(d: dict) -> str:
    return ', '.join(f'{k}: {format_scalar(v)}' for k, v in d.items())


class Rules:
    """texture_rules.yaml as lines: every line that is not a texture entry is kept as it is."""

    def __init__(self, text: str):
        self.lines = text.split('\n')
        self.at, self.entries = {}, {}
        for i, line in enumerate(self.lines):
            m = ENTRY.match(line)
            if m: self.at[m[2]] = i; self.entries[m[2]] = parse_flow(m[3])
        self.indent = next((ENTRY.match(self.lines[i])[1] for i in self.at.values()), '  ')

    def text(self) -> str: return '\n'.join(self.lines)

    def classes(self) -> list:
        m = next((re.match(r'^counts:\s*\{(.*)\}\s*$', l) for l in self.lines if l.startswith('counts:')), None)
        out = list(parse_flow(m[1])) if m else []
        for e in self.entries.values():
            if e.get('class') and e['class'] not in out: out.append(e['class'])
        return out

    def apply(self, h: str, set_: dict, unset=()):
        """Change one texture's entry (made when the file has none). Only that line changes, and `counts:` when a class does."""
        e = dict(self.entries.get(h, {}))
        was = e.get('class')
        for k in unset: e.pop(k, None)
        for k, v in set_.items(): e[k] = v
        if 'class' not in e: raise StudioError(f'{h}: an entry needs a class')
        if 'source' in e: e['source'] = 'manual'
        else: e = {'class': e.pop('class'), 'source': 'manual', **e}
        if e.get('skip') is False: e.pop('skip')
        line = f'{self.indent}"{h}": {{{format_flow(e)}}}'
        if h in self.at: self.lines[self.at[h]] = line
        else:
            after = [x for x in self.at if x < h]
            pos = self.at[max(after)] + 1 if after else (min(self.at.values()) if self.at else len(self.lines))
            self.lines.insert(pos, line)
            self.at = {k: (v + 1 if v >= pos else v) for k, v in self.at.items()}; self.at[h] = pos
        self.entries[h] = e
        if was != e['class']: self._recount(was, e['class'])

    def _recount(self, was, now):
        """The header's `counts:` line follows a class change by one each way (it is not recomputed: it may count otherwise)."""
        for i, l in enumerate(self.lines):
            m = re.match(r'^counts:\s*\{(.*)\}\s*$', l)
            if not m: continue
            counts = parse_flow(m[1])
            if was in counts and isinstance(counts[was], int): counts[was] -= 1
            if isinstance(counts.get(now, 0), int): counts[now] = counts.get(now, 0) + 1
            self.lines[i] = 'counts: {' + ', '.join(f'{k}: {v}' for k, v in counts.items()) + '}'
            return


def png_size(path: Path):
    try:
        with open(path, 'rb') as f: head = f.read(24)
        if head[:8] == b'\x89PNG\r\n\x1a\n': return list(struct.unpack('>II', head[16:24]))
    except OSError: pass
    return None


def ktx2_info(path: Path):
    try:
        with open(path, 'rb') as f: head = f.read(48)
        if len(head) == 48 and head[:4] == b'\xabKTX':
            vk, _, w, h, _, _, _, levels, _ = struct.unpack('<9I', head[12:48])
            return {'vk_format': vk, 'size': [w, h], 'levels': levels}
    except OSError: pass
    return None


def md_tables(text: str) -> list:
    """Markdown tables of a document, each with the nearest heading above it: [{'title', 'header', 'rows'}]."""
    out, title, lines, i = [], '', text.split('\n'), 0
    cells = lambda l: [c.strip() for c in l.strip().strip('|').split('|')]
    while i < len(lines):
        l = lines[i]
        if l.startswith('#'): title = l.lstrip('#').strip()
        if l.lstrip().startswith('|') and i + 1 < len(lines) and re.match(r'^\s*\|?[\s:|-]+\|[\s:|-]*$', lines[i + 1]) and '-' in lines[i + 1]:
            header, rows, i = cells(l), [], i + 2
            while i < len(lines) and lines[i].lstrip().startswith('|'): rows.append(cells(lines[i])); i += 1
            out.append({'title': title, 'header': header, 'rows': rows}); continue
        i += 1
    return out


GPUPROF_PASS = re.compile(r'\[gpuprof\] F(\d+)\s+(\d+)\s+([\d.]+) us (render pass|compute / copy after pass) \d+(?: (\d+x\d+) colors (\d+) depth (\d+) loads \d+ draws (\d+))?.*?(?: fmt (\S+))?$')
GPUPROF_FRAME = re.compile(r'\[gpuprof\] frame (\d+): render ([\d.]+) ms, compute / copy ([\d.]+) ms over (\d+) encoders.*first start to last end ([\d.]+) ms')


def median(v):
    v = sorted(v); n = len(v)
    return None if not n else v[n // 2] if n & 1 else (v[n // 2 - 1] + v[n // 2]) / 2


def draw_count(by_frame, keep):
    m = median([v for f, v in by_frame.items() if f in keep])
    return None if m is None else int(m) if m == int(m) else m


def parse_gpuprof(text: str, top=14) -> dict:
    """DM_NVN_GPUPROF lines of a host log -> per-frame totals and the costliest passes (median over the profiled frames).
    A pass is told apart by its target size, attachments and formats, and by its order among the passes of that shape."""
    frames, passes, draws, nth = [], {}, {}, {}
    for line in text.split('\n'):
        if '[gpuprof]' not in line: continue
        m = GPUPROF_FRAME.search(line)
        if m:
            frames.append({'frame': int(m[1]), 'render_ms': float(m[2]), 'compute_ms': float(m[3]), 'encoders': int(m[4]), 'span_ms': float(m[5])}); continue
        m = GPUPROF_PASS.search(line)
        if m:
            kind = 'render' if m[4] == 'render pass' else 'compute / copy'
            shape = (kind, m[5] or '', m[6] or '', m[7] or '', m[9] or '')
            n = nth[(int(m[1]), shape)] = nth.get((int(m[1]), shape), 0) + 1          # the n-th pass of this shape in its frame
            key = shape + (n,)
            passes.setdefault(key, {}).setdefault(int(m[1]), []).append(float(m[3]))
            if m[8]: draws.setdefault(key, {})[int(m[1])] = int(m[8])
    steady = frames[len(frames) // 2:] or frames                      # the later half: after loading, in the scene
    keep = {f['frame'] for f in steady}
    rows = []
    for key, by_frame in passes.items():
        kind, size, colors, depth, fmt, n = key
        per_frame = [sum(v) for f, v in by_frame.items() if f in keep]
        if not per_frame: continue
        rows.append({'kind': kind, 'size': size, 'colors': colors, 'depth': depth, 'draws': draw_count(draws.get(key, {}), keep), 'fmt': fmt, 'nth': n,
                     'ms': round(median(per_frame) / 1000.0, 3), 'in_frames': len(per_frame)})
    rows.sort(key=lambda r: -r['ms'])
    return {'frames': len(frames), 'steady_frames': len(steady),
            'render_ms': median([f['render_ms'] for f in steady]), 'compute_ms': median([f['compute_ms'] for f in steady]),
            'span_ms': median([f['span_ms'] for f in steady]), 'passes': rows[:top], 'other_passes': max(len(rows) - top, 0)}


class Game:
    """One recipe and its work folder, as the studio sees them."""

    def __init__(self, name, recipes: Path, work=None, stage=None, replay_build=None):
        self.name, self.dir = name, Path(recipes) / name
        if not NAME.fullmatch(name) or not (self.dir / 'game.json').is_file(): raise StudioError(f'no recipe `{name}`', 404)
        self.cfg = json.loads((self.dir / 'game.json').read_text())
        self.work = Path(work or os.environ.get('NXREMIX_WORK') or self.cfg['work']).expanduser()
        self.stage = Path(stage).expanduser() if stage else self.work / 'studio'
        self.rules_path = self.dir / self.cfg.get('grass', {}).get('rules', 'texture_rules.yaml')
        self.patches_path = self.dir / self.cfg['shaders']['patches']
        self.replay_build = replay_build
        self._lock, self._cache = threading.RLock(), {}
        self._gpu = threading.Semaphore(2)
        self._replay = threading.Lock()

    # ---- guards --------------------------------------------------------------------------------------------------
    def guard(self, path: Path) -> Path:
        p = Path(path).expanduser().resolve()
        bad = [(REPO, 'this repository'), (REAL_DATA.resolve(), 'the real save folder')]
        for key, why in (('app', 'the installed app'), ('build', "nxnative's build folder")):
            if self.cfg.get(key): bad.append((Path(self.cfg[key]).expanduser().resolve(), why))
        for b, why in bad:
            if p == b or b in p.parents: raise StudioError(f'refusing to write {p}: inside {why}', 403)
        return p

    def in_work(self, rel: str) -> Path:
        """A path inside the work folder (or the stage folder), for reading. Nothing above them can be named."""
        for root in (self.work, self.stage):
            p = (root / rel).resolve()
            if p == root.resolve() or root.resolve() in p.parents:
                if p.exists(): return p
        raise StudioError(f'no such file in the work folder: {rel}', 404)

    def cached(self, key, stamp, make):
        with self._lock:
            hit = self._cache.get(key)
            if hit and hit[0] == stamp: return hit[1]
        v = make()
        with self._lock: self._cache[key] = (stamp, v)
        return v

    def summary(self) -> dict:
        c = self.cfg
        return {'name': self.name, 'title': c.get('name', self.name), 'title_id': c.get('title_id'), 'recipe': str(self.dir), 'work': str(self.work),
                'work_found': self.work.is_dir(), 'stage': str(self.stage), 'sets': list(c['shaders']['sets']), 'pbr_cache': c.get('pbr_cache', 'pbr-cache'),
                'caches': list(self.caches()), 'dump_folders': [d.name for d in self.dump_dirs()], 'rules': self.rules_path.is_file(),
                'native': self.native() is not None}

    # ---- texture dumps and caches --------------------------------------------------------------------------------
    def dump_dirs(self) -> list:
        if not self.work.is_dir(): return []
        ds = [d for d in self.work.iterdir() if d.is_dir() and d.name.startswith('texdump')]
        return sorted(ds, key=lambda d: (d.name != 'texdump_scene', d.name))

    def dumps(self) -> dict:
        """{hash: {'path', 'folders': [...], 'size', 'srgb', 'levels'}}: the first folder that has the texture wins."""
        dirs = self.dump_dirs()
        stamp = tuple((d.name, d.stat().st_mtime_ns) for d in dirs)

        def make():
            out = {}
            for d in dirs:
                man = {}
                if (d / 'manifest.tsv').is_file():
                    rows = [l.split('\t') for l in (d / 'manifest.tsv').read_text().split('\n') if l.strip()]
                    if rows:
                        head = rows[0]
                        man = {r[0]: dict(zip(head, r)) for r in rows[1:] if len(r) == len(head)}
                for f in sorted(d.iterdir()):
                    if f.suffix != '.png' or not HASH.fullmatch(f.stem): continue
                    e = out.get(f.stem)
                    if e: e['folders'].append(d.name); continue
                    m = man.get(f.stem, {})
                    size = [int(m['width']), int(m['height'])] if m.get('width', '').isdigit() and m.get('height', '').isdigit() else None
                    out[f.stem] = {'path': f, 'folders': [d.name], 'size': size, 'srgb': m.get('srgb'), 'levels': m.get('levels')}
            return out
        return self.cached('dumps', stamp, make)

    def caches(self) -> dict:
        """{cache folder name: {hash: [roles]}} for every pbr-cache* folder of the work folder that holds KTX2 files."""
        if not self.work.is_dir(): return {}
        dirs = sorted(d for d in self.work.iterdir() if d.is_dir() and d.name.startswith('pbr-cache'))
        stamp = tuple((d.name, d.stat().st_mtime_ns) for d in dirs)

        def make():
            out = {}
            for d in dirs:
                have = {}
                for f in os.listdir(d):
                    m = re.fullmatch(r'([0-9a-f]{16})_(albedo|normal|rough)\.ktx2', f)
                    if m: have.setdefault(m[1], []).append(m[2])
                if have: out[d.name] = {h: sorted(r) for h, r in have.items()}
            return out
        return self.cached('caches', stamp, make)

    def cache_manifest(self, cache: str) -> dict:
        f = self.work / cache / 'cache_manifest.json'
        if not f.is_file(): return {}
        def make():
            try: return json.loads(f.read_text()).get('textures', {})
            except ValueError: return {}
        return self.cached(('manifest', cache), f.stat().st_mtime_ns, make)

    # ---- rules ---------------------------------------------------------------------------------------------------
    @property
    def edits_path(self): return self.stage / 'texture_rules.edits.json'
    @property
    def staged_path(self): return self.stage / 'texture_rules.staged.yaml'
    @property
    def diff_path(self): return self.stage / 'texture_rules.staged.diff'

    def base_rules_text(self) -> str:
        return self.rules_path.read_text() if self.rules_path.is_file() else f'version: 1\ngame: "{self.cfg.get("title_id", "")}"\ntextures:\n'

    def edits(self) -> dict:
        try: return json.loads(self.edits_path.read_text()).get('edits', {})
        except (OSError, ValueError): return {}

    def staged_rules(self, edits=None) -> Rules:
        r = Rules(self.base_rules_text())
        for h, e in sorted((self.edits() if edits is None else edits).items()):
            r.apply(h, e.get('set', {}), e.get('unset', []))
        return r

    def rules_diff(self, staged_text=None) -> str:
        base = self.base_rules_text()
        staged = self.staged_rules().text() if staged_text is None else staged_text
        try: rel = self.rules_path.resolve().relative_to(REPO).as_posix()
        except ValueError: rel = self.rules_path.name
        return ''.join(difflib.unified_diff(base.splitlines(True), staged.splitlines(True), f'a/{rel}', f'b/{rel}', n=2))

    def _save_edits(self, edits: dict) -> dict:
        self.guard(self.stage)
        staged = self.staged_rules(edits).text()                     # raises before anything is written when an edit does not apply
        if edits:
            write_atomic(self.edits_path, json.dumps({'game': self.name, 'rules': str(self.rules_path), 'base_sha256': sha256_text(self.base_rules_text()),
                                                      'edits': edits}, indent=1, sort_keys=True) + '\n')
            write_atomic(self.staged_path, staged)
            write_atomic(self.diff_path, self.rules_diff(staged))
        else:
            for f in (self.edits_path, self.staged_path, self.diff_path): f.unlink(missing_ok=True)
        return self.staged_info()

    def staged_info(self) -> dict:
        edits = self.edits()
        diff = self.rules_diff() if edits else ''
        return {'count': len(edits), 'hashes': sorted(edits), 'diff': diff, 'staged': str(self.staged_path), 'diff_file': str(self.diff_path),
                'rules': str(self.rules_path), 'apply': f'git apply "{self.diff_path}"' if edits else None}

    @staticmethod
    def check_rule_value(key, value):
        kind = RULE_KEYS.get(key)
        if kind is None: raise StudioError(f'`{key}` is not a rule the studio sets (one of {", ".join(RULE_KEYS)})')
        if kind == 'bool':
            if not isinstance(value, bool): raise StudioError(f'{key}: true or false')
            return value
        if kind == 'class':
            if not isinstance(value, str) or not re.fullmatch(r'[A-Z][A-Z0-9_]{1,31}', value): raise StudioError(f'{key}: a class name like ENV_PBR')
            return value
        if kind == 'text':
            if not isinstance(value, str) or len(value) > 200 or '\n' in value or '}' in value or '{' in value: raise StudioError(f'{key}: one line of text, no braces')
            return value.strip()
        lo, hi = kind
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not lo <= float(value) <= hi: raise StudioError(f'{key}: a number from {lo} to {hi}')
        return round(float(value), 6)

    def edit_rule(self, h: str, set_=None, unset=()) -> dict:
        if not HASH.fullmatch(h or ''): raise StudioError('hash: 16 hex digits')
        set_ = {k: self.check_rule_value(k, v) for k, v in (set_ or {}).items()}
        for k in unset:
            if k not in RULE_KEYS or k == 'class': raise StudioError(f'cannot unset `{k}`')
        with self._lock:
            edits = self.edits()
            e = edits.get(h, {'set': {}, 'unset': []})
            for k in unset:
                e['set'].pop(k, None)
                if k not in e['unset']: e['unset'].append(k)
            for k, v in set_.items():
                e['set'][k] = v
                if k in e['unset']: e['unset'].remove(k)
            base = Rules(self.base_rules_text()).entries.get(h, {})
            # an edit that says what the recipe already says is no edit
            e['set'] = {k: v for k, v in e['set'].items() if base.get(k, False if RULE_KEYS[k] == 'bool' and k == 'skip' else None) != v}
            e['unset'] = [k for k in e['unset'] if k in base]
            if e['set'] or e['unset']: edits[h] = e
            else: edits.pop(h, None)
            return self._save_edits(edits)

    def revert_rule(self, h=None) -> dict:
        with self._lock:
            edits = {} if h is None else {k: v for k, v in self.edits().items() if k != h}
            return self._save_edits(edits)

    def textures(self, cls=None, skip=None, q=None, cache=None, staged=None, folder=None, has_maps=None) -> dict:
        base, edits = Rules(self.base_rules_text()), self.edits()
        rules = self.staged_rules(edits)
        dumps, caches = self.dumps(), self.caches()
        cache = cache if cache in caches else (self.cfg.get('pbr_cache') if self.cfg.get('pbr_cache') in caches else next(iter(caches), None))
        have, man = caches.get(cache, {}), self.cache_manifest(cache) if cache else {}
        items = []
        for h in sorted(set(rules.entries) | set(dumps)):
            e, d, m = rules.entries.get(h), dumps.get(h), man.get(h, {})
            item = {'hash': h, 'class': e.get('class') if e else None, 'source': e.get('source') if e else None, 'skip': bool(e and e.get('skip')),
                    'rule': {k: v for k, v in (e or {}).items() if k not in ('class', 'source', 'skip')},
                    'size': (d or {}).get('size') or m.get('src_size'), 'dump': bool(d), 'folders': (d or {}).get('folders', []),
                    'maps': have.get(h, []), 'out_size': m.get('out_size'), 'pbr': m.get('pbr'), 'staged': h in edits}
            if h in edits: item['base'] = base.entries.get(h)
            items.append(item)
        facets = {'classes': {}, 'skip': 0, 'staged': len(edits), 'unclassified': 0, 'with_maps': 0, 'total': len(items)}
        for it in items:
            if it['class']: facets['classes'][it['class']] = facets['classes'].get(it['class'], 0) + 1
            else: facets['unclassified'] += 1
            facets['skip'] += it['skip']; facets['with_maps'] += bool(it['maps'])
        def keep(it):
            if cls == 'UNCLASSIFIED' and it['class']: return False
            if cls and cls != 'UNCLASSIFIED' and it['class'] != cls: return False
            if skip is not None and it['skip'] != skip: return False
            if staged is not None and it['staged'] != staged: return False
            if has_maps is not None and bool(it['maps']) != has_maps: return False
            if folder and folder not in it['folders']: return False
            if q:
                text = ' '.join([it['hash'], it['class'] or '', it['source'] or '', json.dumps(it['rule'])]).lower()
                if not all(w in text for w in q.lower().split()): return False
            return True
        shown = [it for it in items if keep(it)]
        return {'textures': shown, 'facets': facets, 'cache': cache, 'caches': list(caches), 'classes': rules.classes(),
                'folders': [d.name for d in self.dump_dirs()], 'rule_keys': {k: (list(v) if isinstance(v, tuple) else v) for k, v in RULE_KEYS.items()}}

    def texture(self, h: str) -> dict:
        if not HASH.fullmatch(h or ''): raise StudioError('hash: 16 hex digits')
        t = next((x for x in self.textures()['textures'] if x['hash'] == h), None)
        if not t: raise StudioError(f'no texture {h}', 404)
        d = self.dumps().get(h)
        if d and not t['size']: t['size'] = png_size(d['path'])
        t['caches'] = {}
        for name, have in self.caches().items():
            if h in have:
                m = self.cache_manifest(name).get(h, {})
                t['caches'][name] = {'maps': have[h], 'out_size': m.get('out_size') or (ktx2_info(self.work / name / f'{h}_{have[h][0]}.ktx2') or {}).get('size'),
                                     'pbr': m.get('pbr'), 'upscaler': m.get('upscaler')}
        return t

    def upscale_anime_char(self, max_size=2048, model='realesr-animevideov3', alpha_filter='lanczos',
                           dry_run=False, force=False, limit=None, cache=None) -> dict:
        import upscale_anime_char
        if int(max_size) not in (1024, 2048) and not (256 <= int(max_size) <= 4096):
            raise StudioError('max_size: 256..4096')
        if model not in upscale_anime_char.MODELS:
            raise StudioError(f'model: one of {", ".join(upscale_anime_char.MODELS)}')
        if alpha_filter not in ('lanczos', 'bilinear'):
            raise StudioError('alpha_filter: lanczos or bilinear')
        target_cache = self.work / (cache or self.cfg.get('pbr_cache', 'pbr-cache-p5'))
        try:
            import astc_encoder  # noqa: F401
        except ImportError:
            for sp in (upscale_anime_char.CACHE_DIR / 'venv' / 'lib').glob('python*/site-packages'):
                if str(sp) not in sys.path:
                    sys.path.insert(0, str(sp))
        rep = upscale_anime_char.upscale_anime_char(
            game_name=self.name,
            recipes_dir=self.dir.parent,
            work_dir=self.work,
            cache_dir=target_cache,
            max_size=int(max_size),
            model_name=model,
            alpha_filter=alpha_filter,
            dry_run=dry_run,
            force=force,
            limit=int(limit) if limit is not None else None,
        )
        with self._lock:
            self._cache.pop('caches', None)
            self._cache.pop(('manifest', target_cache.name), None)
        return rep

    # ---- thumbnails ----------------------------------------------------------------------------------------------
    def native(self):
        """The metal_replay binary, or None where it cannot be built (no macOS, no compiler)."""
        with self._lock:
            if '_native' not in self.__dict__:
                try: self._native = bench.binary(self.replay_build)
                except (bench.BenchError, OSError): self._native = None
            return self._native

    def thumb(self, h: str, kind='stock', cache=None, size=256) -> Path:
        """A PNG of a texture's dump or of one of its replacement maps. The stock dump itself when it is small enough
        or when the native tool is missing."""
        if not HASH.fullmatch(h or ''): raise StudioError('hash: 16 hex digits')
        if kind not in THUMB_KINDS: raise StudioError(f'kind: one of {", ".join(THUMB_KINDS)}')
        size = max(16, min(int(size), 2048))
        if kind == 'stock':
            d = self.dumps().get(h)
            if not d: raise StudioError(f'no dump of {h}', 404)
            src, channel, tag = d['path'], 'rgb', 'stock'
        else:
            role, channel = THUMB_KINDS[kind]
            caches = self.caches()
            cache = cache or self.cfg.get('pbr_cache')
            if cache not in caches or role not in caches[cache].get(h, []): raise StudioError(f'no {role} map of {h} in {cache}', 404)
            src, tag = self.work / cache / f'{h}_{role}.ktx2', f'{cache}-{kind}'
        exe = self.native()
        if exe is None:
            if kind == 'stock': return src
            raise StudioError('KTX2 previews need the native tool (tools/metal_replay/build.sh, macOS)', 501)
        out = self.guard(self.stage / 'thumbs' / f'{tag}-{size}' / f'{h}.png')
        if out.is_file() and out.stat().st_mtime >= src.stat().st_mtime: return out
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_name(f'{out.stem}.{threading.get_ident()}.tmp.png')
        with self._gpu:
            r = subprocess.run([str(exe), 'thumb', str(src), str(tmp), '--max', str(size), '--channel', channel], capture_output=True, text=True, timeout=60)
        if r.returncode != 0 or not tmp.is_file():
            tmp.unlink(missing_ok=True)
            raise StudioError(f'preview failed: {r.stderr.strip()[-300:]}', 500)
        os.replace(tmp, out)
        return out

    # ---- shaders -------------------------------------------------------------------------------------------------
    def patches(self) -> dict: return json.loads(self.patches_path.read_text())

    def shaders(self) -> dict:
        doc, sets = self.patches(), self.cfg['shaders']['sets']
        out = []
        for p in doc['patches']:
            current, mods, tun, seen = tunables.patch_defines(p), tunables.patch_modules(p), [], set()
            param_of = {v: k for k, v in tunables.PARAM_DEFINES.items()}
            param_of.update({k: 'pom_lod' for k in tunables.POM_LOD})
            for m in mods:
                f = tunables.SHADERS / m
                if not f.is_file(): continue
                for d in tunables.module_defines(f):
                    if d['name'] in seen: continue
                    seen.add(d['name'])
                    text = current.get(d['name'], d['default'])
                    kind, value = tunables.parse_value(text)
                    t = {'define': d['name'], 'module': m, 'default': d['default'], 'value': text, 'kind': kind, 'number': value if kind != 'other' else None,
                         'comment': d['comment'], 'set_by_recipe': d['name'] in current, 'label': FEATURED.get(d['name']), 'param': param_of.get(d['name'])}
                    if kind == 'number':
                        lo, hi, step = tunables.slider_range(max(abs(value), abs(d['value'] or 0)) if d['kind'] == 'number' else value, d['name'])
                        if value < 0 or (d['kind'] == 'number' and d['value'] < 0): lo = -hi
                        t.update(min=lo, max=hi, step=step, integer=bool(re.fullmatch(r'[-+]?\d+', d['default'])))
                    tun.append(t)
            for k, v in current.items():                               # a define the recipe sets that no module declares
                if k not in seen:
                    kind, value = tunables.parse_value(v)
                    t = {'define': k, 'module': None, 'default': None, 'value': v, 'kind': kind, 'number': value if kind != 'other' else None, 'comment': '',
                         'set_by_recipe': True, 'label': FEATURED.get(k), 'param': param_of.get(k)}
                    if kind == 'number':
                        lo, hi, step = tunables.slider_range(value, k); t.update(min=lo, max=hi, step=step, integer=False)
                    tun.append(t)
            out.append({'id': p['id'], 'patcher': p.get('patcher'), 'what': p.get('what', ''), 'status': p.get('status', ''), 'needs_host': p.get('needs_host', ''),
                        'modules': mods, 'tunables': tun, 'in_sets': [s for s, ids in sets.items() if p['id'] in ids]})
        harnesses = {n: {'what': h['what'], 'patchers': h.get('patchers', []), 'capture': bool(h.get('capture'))} for n, h in bench.manifest().items()}
        return {'sets': sets, 'patches': out, 'featured': FEATURED, 'harnesses': harnesses, 'patches_file': str(self.patches_path)}

    def _check_changes(self, changes) -> dict:
        """{patch id: {define: MSL value text}} -> the same, checked: known patches, plain numbers or floatN(...) only."""
        by_id = {p['id'] for p in self.patches()['patches']}
        out = {}
        if not isinstance(changes, dict): raise StudioError('changes: {patch id: {DEFINE: value}}')
        for pid, defs in changes.items():
            if pid not in by_id: raise StudioError(f'no patch `{pid}` in the recipe')
            if not isinstance(defs, dict): raise StudioError(f'{pid}: {{DEFINE: value}}')
            for k, v in defs.items():
                if not re.fullmatch(r'[A-Z][A-Z0-9_]{2,63}', str(k)): raise StudioError(f'{pid}: `{k}` is not a define name')
                if isinstance(v, bool) or not isinstance(v, (str, int, float)) or not MSL_VALUE.fullmatch(str(v).strip()):
                    raise StudioError(f'{pid}.{k}: a number or floatN(...) of numbers, got {v!r}')
                out.setdefault(pid, {})[k] = str(v).strip()
        return out

    def patched_doc(self, changes: dict) -> dict:
        """The recipe's shader_patches.json with slider changes merged in: into `params` where the patcher takes the value
        from there (pom_scale, pom_steps, pom_lod), into `defines` otherwise."""
        doc = self.patches()
        param_of = {v: k for k, v in tunables.PARAM_DEFINES.items()}
        for p in doc['patches']:
            for k, v in changes.get(p['id'], {}).items():
                params = p.get('params', {})
                if p.get('patcher') == 'env_pbr' and k in param_of and k not in p.get('defines', {}):
                    name = param_of[k]
                    p.setdefault('params', {})[name] = int(float(v)) if name == 'pom_steps' else float(v)
                elif p.get('patcher') == 'env_pbr' and k in tunables.POM_LOD and k not in p.get('defines', {}) and params.get('pom_lod'):
                    lod = list(params['pom_lod']); i = tunables.POM_LOD.index(k)
                    while len(lod) <= i: lod.append(lod[1] if len(lod) > 1 else float(v))
                    lod[i] = float(v); p['params']['pom_lod'] = lod
                else: p.setdefault('defines', {})[k] = v
        return doc

    def presets(self) -> list:
        d, out = self.stage / 'presets', []
        if d.is_dir():
            for f in sorted(d.glob('*/preset.json')):
                try: out.append(json.loads(f.read_text()))
                except ValueError: pass
        return out

    def export_preset(self, name: str, shader_set: str, changes) -> dict:
        if not NAME.fullmatch(name or ''): raise StudioError('preset name: letters, digits, `_`, `-`, `.` (at most 64)')
        sets = self.cfg['shaders']['sets']
        if shader_set not in sets: raise StudioError(f'no shader set `{shader_set}`')
        changes = self._check_changes(changes)
        doc = self.patched_doc(changes)
        text = json.dumps(doc, indent=1, ensure_ascii=False) + '\n'
        base = self.patches_path.read_text()
        d = self.guard(self.stage / 'presets' / name)
        try: rel = self.patches_path.resolve().relative_to(REPO).as_posix()
        except ValueError: rel = self.patches_path.name
        diff = ''.join(difflib.unified_diff(base.splitlines(True), text.splitlines(True), f'a/{rel}', f'b/{rel}', n=2))
        before = {p['id']: tunables.patch_defines(p) for p in self.patches()['patches']}
        after = {p['id']: tunables.patch_defines(p) for p in doc['patches']}
        meta = {'name': name, 'game': self.name, 'set': shader_set, 'created': time.strftime('%Y-%m-%d %H:%M:%S'), 'changes': changes,
                'effective': {pid: {k: {'from': before[pid].get(k), 'to': after[pid].get(k)} for k in defs} for pid, defs in changes.items()},
                'touches_set': sorted(pid for pid in changes if pid in sets[shader_set]), 'not_in_set': sorted(pid for pid in changes if pid not in sets[shader_set]),
                'base_sha256': sha256_text(base), 'folder': str(d), 'patches': str(d / 'shader_patches.json'), 'diff': str(d / 'shader_patches.diff'),
                'apply': [f'git apply "{d / "shader_patches.diff"}"', f'python3 tools/nxremix.py apply --game {self.name} --shaders {shader_set}'],
                'revert': [f'git apply -R "{d / "shader_patches.diff"}"']}
        write_atomic(d / 'shader_patches.json', text)
        write_atomic(d / 'shader_patches.diff', diff)
        write_atomic(d / 'preset.json', json.dumps(meta, indent=1, sort_keys=True) + '\n')
        return {**meta, 'diff_text': diff}

    def captures(self) -> list:
        """PNG frames under <work>/captures, as paths relative to the work folder. They are only ever read."""
        d = self.work / 'captures'
        if not d.is_dir(): return []
        return [{'path': f.relative_to(self.work).as_posix(), 'size': png_size(f)} for f in sorted(d.rglob('*.png')) if f.is_file()]

    def replay(self, harness: str, shader_set: str, changes=None, size='1440p', capture=None, curve='agx') -> dict:
        """The offline replayer on one harness: the set's recipe values against the same with the slider changes.
        One size, a few frames, one run at a time. capture: a PNG under <work>/captures as the scene (read only), taken
        back to HDR with the set's own AgX values (curve `agx`) or as it is (`linear`, for a stock frame)."""
        sets = self.cfg['shaders']['sets']
        if harness not in bench.manifest(): raise StudioError(f'no harness `{harness}`')
        if shader_set not in sets: raise StudioError(f'no shader set `{shader_set}`')
        if size not in bench.NAMED: raise StudioError(f'size: one of {", ".join(bench.NAMED)}')
        changes = self._check_changes(changes or {})
        h = bench.harness(harness)
        def defines(doc):
            out = {}
            for pid in sets[shader_set]:
                p = next((x for x in doc['patches'] if x['id'] == pid), {})
                if p.get('patcher') in h.get('patchers', []): out.update(tunables.patch_defines(p))
            out.pop('NXR_POM_VIEWPORT', None)
            return out
        base, new = defines(self.patches()), defines(self.patched_doc(changes))
        delta = {k: v for k, v in new.items() if base.get(k) != v}
        variants = [('recipe', {})] + ([('edited', delta)] if delta else [])
        cap = None
        if capture:
            f = self.in_work(str(capture))
            if (self.work / 'captures').resolve() not in f.parents or f.suffix.lower() != '.png': raise StudioError('capture: a PNG under the work folder\'s captures/')
            if curve not in ('agx', 'linear'): raise StudioError('curve: agx or linear')
            if not h.get('capture'): raise StudioError(f'harness `{harness}` does not take a captured frame')
            cap = dict(path=str(f), curve=curve, look=bench.frame_look({**h.get('defines', {}), **base}, h), depth='none')
        out = self.guard(self.stage / 'replay' / harness)
        if not self._replay.acquire(timeout=30): raise StudioError('another replay is running', 409)
        try:
            res = bench.replay(harness, base, variants, [size], out, frames=4, budget_ms=300, build_dir=self.replay_build, capture=cap)
        except bench.BenchError as e: raise StudioError(str(e), 422)
        finally: self._replay.release()
        for r in res['results']:
            r['file'] = f'/api/games/{self.name}/file?path=' + Path(r['png']).resolve().relative_to(self.stage.resolve()).as_posix() + f'&t={time.time_ns()}'
        return {'harness': harness, 'set': shader_set, 'size': size, 'device': res['device'], 'delta': delta, 'results': res['results'], 'wall_s': res['wall_s'],
                'input': {**res['input'], 'png': capture} if res.get('input') else None,
                'note': None if delta else 'no change reaches this harness: showing the recipe\'s values'}

    def stage_file(self, rel: str) -> Path:
        p = (self.stage / rel).resolve()
        if self.stage.resolve() not in p.parents or not p.is_file(): raise StudioError('no such file', 404)
        return p

    # ---- reports -------------------------------------------------------------------------------------------------
    def reports(self, docs=None) -> dict:
        rep = self.work / 'report'
        galleries, critics = [], []
        if rep.is_dir():
            for f in sorted(rep.rglob('index.html')):
                rel = f.relative_to(self.work).as_posix()
                head = f.read_text(errors='replace')[:4000]
                m = re.search(r'<title>(.*?)</title>', head, re.S | re.I)
                imgs = f.parent / 'img'
                galleries.append({'name': f.parent.name, 'path': rel, 'url': f'/work/{self.name}/{rel}', 'title': (m[1].strip() if m else f.parent.name),
                                  'images': len(list(imgs.iterdir())) if imgs.is_dir() else 0, 'mtime': f.stat().st_mtime})
            for f in sorted(rep.rglob('*.json')):
                c = self.critic(f)
                if c: critics.append(c)
        galleries.sort(key=lambda g: -g['mtime'])
        strict = [c for c in critics if c['strict_ui']]
        summary = {'critics': len(critics), 'pass': sum(c['verdict'] == 'PASS' for c in critics), 'fail': sum(c['verdict'] == 'FAIL' for c in critics),
                   'strict': len(strict), 'strict_zero': sum(c['ui_changed_pixels'] == 0 for c in strict), 'galleries': len(galleries)}
        perf = []
        for f in docs or []:
            f = Path(f)
            if not f.is_file(): continue
            for t in md_tables(f.read_text()):
                blob = ' '.join(t['header'] + [t['title']]).lower()
                if any(w in blob for w in (' ms', 'fps', 'gpu', 'performance')) and len(t['header']) >= 2: perf.append({**t, 'source': f.name})
        replays = []
        for f in sorted((self.stage / 'replay').glob('*/result.json')) if (self.stage / 'replay').is_dir() else []:
            try: r = json.loads(f.read_text())
            except ValueError: continue
            page = f.parent / 'index.html'
            under = self.work.resolve() in page.resolve().parents and page.is_file()
            replays.append({'harness': r.get('harness'), 'name': f.parent.name, 'device': r.get('device'),
                            'page': f'/work/{self.name}/{page.resolve().relative_to(self.work.resolve()).as_posix()}' if under else None,
                            'rows': [{'variant': x['variant'], 'size': f'{x["width"]}x{x["height"]}', 'min_ms': x['gpu_ms']['min'], 'median_ms': x['gpu_ms']['median']} for x in r.get('results', [])]})
        return {'summary': summary, 'galleries': galleries, 'critics': critics, 'perf': perf, 'replays': replays, 'gpuprof_runs': self.gpuprof_runs()}

    def critic(self, f: Path):
        def make():
            try: j = json.loads(f.read_text())
            except (OSError, ValueError): return None
            if not isinstance(j, dict) or not isinstance(j.get('gate'), dict) or 'scene_3d' not in j: return None
            ui, s3, tone, gate = j.get('ui') or {}, j.get('scene_3d') or {}, j.get('tone') or {}, j['gate']
            rel = f.relative_to(self.work).as_posix()
            sheet = f.with_suffix('.png')
            return {'path': rel, 'group': f.parent.relative_to(self.work).as_posix(), 'name': f.stem, 'verdict': gate.get('verdict'), 'reasons': gate.get('reasons', []),
                    'strict_ui': bool(gate.get('strict_ui')), 'ui_tolerance': gate.get('ui_tolerance'), 'ui_changed_pixels': ui.get('changed_pixels'),
                    'ui_max_diff': ui.get('max_diff'), 'ui_pixels': ui.get('pixels'),
                    'ui_boxes': [{'name': b.get('name'), 'changed_pixels': b.get('changed_pixels'), 'max_diff': b.get('max_diff')} for b in ui.get('boxes', []) if isinstance(b, dict)],
                    'psnr_db': s3.get('psnr_db'), 'mean_diff': s3.get('mean_diff'), 'changed_pct': s3.get('changed_pct'), 'mean_luma_delta': s3.get('mean_luma_delta'),
                    'hf_ratio': (j.get('detail') or {}).get('hf_ratio'), 'hist_emd': tone.get('hist_emd_levels'), 'hist16': tone.get('hist16_pct'),
                    'tone': {k: tone.get(k) for k in ('stock', 'candidate', 'delta') if isinstance(tone.get(k), dict)},
                    'compared_at': j.get('compared_at'), 'identical': j.get('identical'),
                    'inputs': {k: (v or {}).get('name') for k, v in (j.get('inputs') or {}).items() if isinstance(v, dict)},
                    'sheet': f'/work/{self.name}/{sheet.relative_to(self.work).as_posix()}' if sheet.is_file() else None, 'mtime': f.stat().st_mtime}
        try: stamp = f.stat().st_mtime_ns
        except OSError: return None
        return self.cached(('critic', str(f)), stamp, make)

    def gpuprof_runs(self) -> list:
        """Runs started with DM_NVN_GPUPROF (their env.txt says so). The logs are parsed only when one is asked for."""
        runs = self.work / 'runs'
        if not runs.is_dir(): return []
        out = []
        for d in sorted(runs.iterdir()):
            env = d / 'env.txt'
            try:
                if env.is_file() and 'DM_NVN_GPUPROF=' in env.read_text(errors='replace') and (d / 'log.txt').is_file(): out.append(d.name)
            except OSError: pass
        return out

    def gpuprof(self, run: str) -> dict:
        if not NAME.fullmatch(run or ''): raise StudioError('run: a folder name under runs/')
        log = self.work / 'runs' / run / 'log.txt'
        if not log.is_file(): raise StudioError(f'no log for run `{run}`', 404)
        def make():
            r = parse_gpuprof(log.read_text(errors='replace'))
            env = {}
            try:
                for line in (log.parent / 'env.txt').read_text(errors='replace').split('\n'):
                    k, sep, v = line.partition('=')
                    if sep and k in ('DM_MSL_DIR', 'DM_APP_POOL_MB', 'DM_TEX_OVERRIDE_DIR', 'DM_NVN_GPUPROF', 'DM_PRESENT_UPSCALE'): env[k] = v
            except OSError: pass
            return {'run': run, 'env': env, **r}
        return self.cached(('gpuprof', run), log.stat().st_mtime_ns, make)


class Studio:
    def __init__(self, recipes=None, work=None, stage=None, docs=None, replay_build=None):
        self.recipes = Path(recipes or REPO / 'recipes')
        self.work, self.stage, self.replay_build = work, stage, replay_build
        self.docs = [Path(d) for d in docs] if docs is not None else [REPO / 'docs/history/MORNING_BRIEF.md', *sorted((REPO / 'docs').glob('phase*.md'))]
        self._games, self._lock = {}, threading.Lock()

    def names(self) -> list:
        return sorted(p.parent.name for p in self.recipes.glob('*/game.json'))

    def game(self, name) -> Game:
        with self._lock:
            if name not in self._games: self._games[name] = Game(name, self.recipes, self.work, self.stage, self.replay_build)
            return self._games[name]

    def games(self) -> list:
        out = []
        for n in self.names():
            try: out.append(self.game(n).summary())
            except (StudioError, ValueError, KeyError) as e: out.append({'name': n, 'error': str(e)})
        return out
