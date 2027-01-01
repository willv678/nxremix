"""Added passes: effects of ours that run inside a game's frame as passes of their own (nxnative DM_NVN_STEPS).

A shader patch (core/shader_patcher) changes one pass of the game and sees only what that pass has bound. An added pass
runs between two of the game's passes, at a size of its own, and can read anything the game's draws had bound in this frame:
the finished picture, the distances, the sun's shadow map, the camera's numbers.

A recipe lists them in `passes.json` (game.json `shaders.passes`), and a look takes them by id (`shaders.set_passes`):

  {"watch": {"<name>": {"texture": <slot>, "keys": [<fragment shader>, ...]},
             "<name>": {"block": <slot>, "offset": <bytes>, "bytes": <bytes>, "keys_of": "<patch id>"},
             "<name>": {"any": [<watch>, <watch>, ...]}},
   "passes": [{"id": "...", "module": "air_light.metal", "before": "<fragment shader>", "defines": {"NXR_X": 1},
               "steps": [{"name": "...", "kernel": "...", "size": 2, "format": "rgba16f", "in": ["<watch or step>", ...]},
                         {"name": "...", "fragment": "...", "onto": "<texture watch>", "in": [...]}]}]}

`keys_of` takes the shader list of a patch in shader_patches.json; `program` takes every fragment shader of a program by the
name of its file in the game (nxnative's shader_map.tsv), such as "alDeferredShading.sharcb". `before` can be a list too.
In a Vulkan game a slot is text, "<set>.<binding>" (or "push" for a block), and `crop` takes only the part of a buffer a draw drew to. What the parts mean is in docs/added_passes.md.

`"idle": true` in a pass: the host leaves out all its steps in frames where the module's own rules say that it adds nothing.
"""
import json
import re
from pathlib import Path

MODULES = Path(__file__).resolve().parent / 'passes'
FORMATS = ('rgba16f', 'r16f', 'rg16f', 'r8', 'rg11b10f', 'r32f')
KEY, NAME = re.compile(r'[0-9a-f]{16}'), re.compile(r'[a-z][a-z0-9_]{0,22}')
VK_SLOT = re.compile(r'[0-7]\.\d{1,3}(\.\d{1,4})?')                              # set.binding[.element], as nxnative's Vulkan pass dump prints it
LIMITS = {'watches': 48, 'steps': 48, 'inputs': 12, 'keys': 8192, 'idle': 4}      # nxnative dm/gfx/nvn/nvn_steps_core.inc


class PassError(ValueError):
    pass


def _need(ok, what):
    if not ok: raise PassError(what)


def program_keys(shader_map: dict, program: str) -> list:
    """The fragment shaders of a program, from core/nxn.py `read_shader_map`."""
    return sorted(k for k, v in shader_map.items() if v['stage'] == 'pixel' and v['source'].split('#')[0].rpartition('/')[2] == program)


def watch_keys(name, w, patches, shader_map=None) -> list:
    if 'program' in w:
        if shader_map is None: return ['0' * 16]                         # a recipe checked without the game
        m, names = shader_map() if callable(shader_map) else shader_map, w['program'] if isinstance(w['program'], list) else [w['program']]
        found = {n: program_keys(m, n) for n in names}
        _need(all(found.values()), f'watch `{name}`: this game has no shader program {", ".join(n for n in names if not found[n])}')
        keys = sorted({k for v in found.values() for k in v})
    elif 'keys_of' in w:
        p = next((p for p in patches if p['id'] == w['keys_of']), None)
        _need(p and p['select'].get('keys'), f'watch `{name}`: keys_of names `{w["keys_of"]}`, which is no patch with a list of shaders')
        keys = p['select']['keys']
    else: keys = w.get('keys') or []
    _need(keys and len(keys) <= LIMITS['keys'] and all(KEY.fullmatch(k) for k in keys), f'watch `{name}`: 1 to {LIMITS["keys"]} shader keys of 16 hex digits')
    return keys


def slot(name, w, kind):
    """Where a watched texture or block is bound: a number in an NVN game, "<set>.<binding>" or "push" in a Vulkan one."""
    s = w[kind]
    _need(type(s) is int and s >= 0 or isinstance(s, str) and (VK_SLOT.fullmatch(s) or kind == 'block' and s == 'push'),
          f'watch `{name}`: `{kind}` is a slot number, or in a Vulkan game "<set>.<binding>"' + (' or "push"' if kind == 'block' else ''))
    return s


def crop(doc, name, of) -> str:
    """The part of a buffer to take: `draw`, what the watched draw itself drew to, or a watch whose draw says it."""
    w = doc['watch'].get(of, {}) if isinstance(of, str) else {}
    _need(of == 'draw' or 'texture' in w or w.get('depth'), f'{name}: `crop` is "draw" or a watch of a texture or depth')
    return f'crop {of}'


def watch_pieces(name, w) -> list:
    """A watch, or the watches of its `any`: one thing that different shaders have in different slots. The host takes the one drawn last."""
    if 'any' not in w: return [w]
    of = w['any']
    _need(set(w) == {'any'} and isinstance(of, list) and of and all('any' not in x for x in of), f'watch `{name}`: `any` is a list of watches and stands alone')
    _need(len({'texture' in x or bool(x.get('depth')) for x in of}) == 1 and len({x.get('bytes') for x in of}) == 1, f'watch `{name}`: `any` holds textures only, or blocks of one size')
    return of


def module_defines(text) -> set:
    return set(re.findall(r'^#ifndef (NXR_\w+)', text, re.M))


def module_text(p) -> str:
    f = MODULES / p['module']
    _need(f.is_file(), f'pass `{p["id"]}`: core/passes has no {p["module"]}')
    text, defines = f.read_text(), p.get('defines', {})
    unknown = sorted(set(defines) - module_defines(text))
    _need(not unknown, f'pass `{p["id"]}`: {p["module"]} has no setting {", ".join(unknown)}')
    return ''.join(f'#define {k} {v}\n' for k, v in sorted(defines.items())) + text


IDLE = re.compile(r'^// idle(?: with ([^:]+))?: (.+?) <= (.+)$', re.M)
SIDE = re.compile(r'(?:([\d.]+)\*)?(\w+)\[(\w+)\]\.([xyzw]+)')


def idle_rules(p, text, watch) -> list:
    """The module's `// idle` lines as the host's words, for the pass's settings: [<a><=<b>, ...]. Lines whose `with` settings are others do not count."""
    given = p.get('defines', {})

    def setting(name):
        if name in given: return given[name]
        m = re.search(rf'^#ifndef {name}\n#define {name}[ \t]+(\S+)', text, re.M)
        _need(m, f'pass `{p["id"]}`: {p["module"]} has an idle rule with {name}, which is no setting')
        return m[1]

    def side(s):
        if re.fullmatch(r'[\d.]+', s): return s
        m = SIDE.fullmatch(s); _need(m, f'{p["module"]}: `{s}` in an idle rule is not understood')
        factor, block, row, parts = m.groups(); w = watch.get(block, {})
        _need('block' in w, f'pass `{p["id"]}`: its idle rule needs a number block called `{block}` under `watch`')
        at = [4 * int(setting(row)) + 'xyzw'.index(c) for c in parts]
        _need(4 * max(at) < w.get('bytes', 0), f'pass `{p["id"]}`: watch `{block}` ends before {row}, which its idle rule reads')
        return (f'{factor}*' if factor else '') + f'{block}:{",".join(map(str, at))}'

    if any(re.fullmatch(r'NXR_\w+_SHOW', k) and float(v) for k, v in given.items()): return []      # a tuning view is looked at in any weather
    rules = [f'{side(a)}<={side(b)}' for only, a, b in IDLE.findall(text) if all(float(setting(n)) == float(v) for n, v in (c.split() for c in only.split(',') if c.strip()))]
    _need(rules, f'pass `{p["id"]}`: `idle`, but with these settings {p["module"]} always has something to do')
    _need(len(rules) <= LIMITS['idle'], f'pass `{p["id"]}`: too many idle rules')
    return rules


def heights(doc, ids) -> list:
    """The picture heights from which the passes `ids` are others: a pass may say `from_height`, for what only a large picture at a lower frame rate has room for."""
    return sorted({p['from_height'] for p in doc['passes'] if p['id'] in ids and p.get('from_height')})


def at_height(doc, ids, height) -> list:
    """The passes of `ids` a picture this high gets: without those it is too low for, and without those that one of the rest stands in for (`replaces`)."""
    by_id = {p['id']: p for p in doc['passes']}; ids = [i for i in ids if i not in by_id or by_id[i].get('from_height', 0) <= height]
    return [i for i in ids if not any(i in by_id[j].get('replaces', ()) for j in ids if j in by_id)]


def steps_file(doc, ids, patches=(), shader_map=None) -> tuple[str, dict]:
    """The host's file for the passes `ids`, in the order of passes.json, and {file name: Metal source}. Raises PassError."""
    by_id = {p['id']: p for p in doc['passes']}
    _need(len(by_id) == len(doc['passes']), 'a pass id is there twice')
    missing = [i for i in ids if i not in by_id]
    _need(not missing, f'passes.json has no pass {", ".join(missing)}')
    use, steps, files, lines = [], set(), {}, []

    def source(pid, s, name):
        n = name.removeprefix('prev:')
        if name == 'target': return name
        if name in doc['watch']: use.append(n) if n not in use else None
        else: _need(n in steps or (n != name and n in all_steps), f'pass `{pid}`, step `{s["name"]}`: `{name}` is neither a watch nor an earlier step')
        return name

    chosen = [p for p in doc['passes'] if p['id'] in ids]
    all_steps = {s['name'] for p in chosen for s in p['steps']}; shaken = []
    for p in chosen:
        place = 'after' if 'after' in p else 'before'; at = p.get(place) or ''
        _need(not ('after' in p and 'before' in p), f'pass `{p["id"]}`: `before` or `after`, not both')
        if isinstance(at, dict): at = watch_keys(p['id'], at, patches, shader_map)
        at = [at] if isinstance(at, str) else at
        _need(at and all(KEY.fullmatch(k) for k in at), f'pass `{p["id"]}`: `{place}` is a shader key of 16 hex digits, several, or {{"program": ...}}')
        files[f'{p["id"]}.metal'] = text = module_text(p)
        idle = idle_rules(p, text, doc['watch']) if p.get('idle') else []
        for s in p['steps']:
            _need(NAME.fullmatch(s['name']) and s['name'] not in steps and s['name'] not in doc['watch'], f'pass `{p["id"]}`: step name `{s["name"]}` is taken or not a plain word')
            _need(s.get('in') and len(s['in']) <= LIMITS['inputs'], f'step `{s["name"]}`: 1 to {LIMITS["inputs"]} inputs')
            draw = 'fragment' in s; fn = s['fragment' if draw else 'kernel']
            _need(re.search(rf'\b{"fragment float4" if draw else "kernel void"} {fn}\(', text), f'step `{s["name"]}`: {p["module"]} has no {"fragment" if draw else "kernel"} function {fn}')
            line = f'{"draw" if draw else "step"} {s["name"]} {place} {",".join(at)} {p["id"]}.metal {fn}'
            if draw:
                w = doc['watch'].get(s.get('onto'))
                _need(s.get('onto') == 'target' or w and all('texture' in x for x in watch_pieces(s['onto'], w)), f'step `{s["name"]}`: `onto` names no texture watch')
                _need(s['onto'] not in s['in'], f'step `{s["name"]}` reads the texture it draws onto')
                line += f' onto {source(p["id"], s, s["onto"])}'
                _need(s.get('mix', 'add') in ('add', 'mul'), f'step `{s["name"]}`: mix is add or mul')
                if s.get('mix') == 'mul': line += ' mix mul'
            else:
                size, fmt = s.get('size', 1), s.get('format', 'rgba16f')
                _need(size in range(1, 17), f'step `{s["name"]}`: size is 1 to 16'); _need(fmt in FORMATS, f'step `{s["name"]}`: format is one of {", ".join(FORMATS)}')
                most = s.get('most'); _need(most is None or isinstance(most, int) and most >= 16, f'step `{s["name"]}`: most is a height in pixels')
                line += f' size {size}' + (f' most {most}' if most else '') + f' fmt {fmt}'
            for rule in idle:
                line += f' idle {rule}'
                for n in re.findall(r'(\w+):', rule): source(p['id'], s, n)
            where = f' {place} {",".join(at)} '   # an `early` pass looks at the picture before the draws of this place: they then follow each other and cost one pass over the picture, not one each
            first = next((i for i, l in enumerate(lines) if l.startswith('draw ') and where in l), len(lines)) if p.get('early') and not draw else len(lines)
            lines.insert(first, line + ' in ' + ' '.join(source(p['id'], s, i) for i in s['in'])); steps.add(s['name'])
            if s.get('jitter'): _need(not draw and not shaken, f'step `{s["name"]}`: `jitter` is for one kernel'); shaken.append(s['name'])
    _need(len(steps) <= LIMITS['steps'], 'too many steps')
    head = ['# written by tools/nxremix.py apply from the recipe\'s passes.json']
    if 'view' in doc:
        _need(isinstance(doc['view'], int) and doc['view'] > 0, '`view` is a width in pixels')
        head.append(f'view {doc["view"]}')
    if 'crop' in doc:
        head.append(crop(doc, 'the target', doc['crop']))
        if doc['crop'] != 'draw' and doc['crop'] not in use: use.append(doc['crop'])
    for n in use:                                                             # grows while a `crop` names a watch no step reads
        of = doc['watch'][n].get('crop')
        if of and of != 'draw' and of in doc['watch'] and of not in use: use.append(of)
    pieces = [(n, w) for n in use for w in watch_pieces(n, doc['watch'][n])]
    _need(len(pieces) <= LIMITS['watches'], 'too many watches')
    for n, w in pieces:
        keys = ','.join(watch_keys(n, w, patches, shader_map))
        _need(NAME.fullmatch(n), f'watch `{n}` is not a plain word')
        part = ' ' + crop(doc, f'watch `{n}`', w['crop']) if 'crop' in w else ''
        _need(not part or 'block' not in w, f'watch `{n}`: a block has no `crop`')
        if 'texture' in w: head.append(f'watch {n} tex {keys} {slot(n, w, "texture")}{part}')
        elif w.get('depth'): head.append(f'watch {n} depth {keys}{part}')
        else:
            off, size = w.get('offset', 0), w.get('bytes', 0)
            _need(0 < size <= 1024 and not (size | off) & 15, f'watch `{n}`: a block piece is 16 to 1024 bytes, in steps of 16')
            _need(w.get('stage', 'pixel') in ('pixel', 'vertex'), f'watch `{n}`: stage is pixel or vertex')
            head.append(f'watch {n} {"cbv" if w.get("stage") == "vertex" else "cb"} {keys} {slot(n, w, "block")} {off} {size}')
    lines += [f'jitter {n}' for n in shaken]
    return '\n'.join(head + lines) + '\n', files


# Words of a steps file that some hosts do not know yet, by what a host that does says about them (nvn_steps.inc). A host that meets an unknown one drops the whole file
HOST_SAYS = {'after': b'before|after', 'cbv': b'cb|cbv', 'depth': b'watch <name> depth', 'view': b'expected view', 'most': b'most is a height in pixels', 'idle': b'idle is <a><=<b>', 'jitter': b'expected jitter'}
ONLY_SPEED = ('most', 'idle', 'jitter')       # the picture is the same without them, or finer; without jitter the frames still join, with less to gain


def host_lacks(host: bytes, steps: str) -> list:
    """What a host (the bytes of its program) cannot read in a steps file: [] when it draws all of it."""
    if b'DM_NVN_STEPS' not in host: return ['added passes']
    used = set()
    for a in (l.split('#')[0].split() for l in steps.splitlines()):
        if not a: continue
        used |= {a[0]} if a[0] in ('view', 'jitter') else {a[2]} if a[0] == 'watch' else {a[2], *a[6:a.index('in', 6):2]}
    return [w for w, says in HOST_SAYS.items() if w in used and says not in host]


def for_host(host: bytes, steps: str) -> tuple[str, list]:
    """The steps file as this host can read it, without words that only save time, and what it still lacks."""
    lacks = host_lacks(host, steps)
    for w in lacks:
        if w in ONLY_SPEED: steps = re.sub(rf'^{w} \S+\n| {w} \S+', '', steps, flags=re.M)
    return steps, [w for w in lacks if w not in ONLY_SPEED]


def load(path) -> dict:
    doc = json.loads(Path(path).read_text())
    _need(isinstance(doc.get('watch'), dict) and isinstance(doc.get('passes'), list), f'{path}: needs `watch` and `passes`')
    return doc
