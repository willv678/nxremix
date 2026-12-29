"""Added passes: effects of ours that run inside a game's frame as passes of their own (nxnative DM_NVN_STEPS).

A shader patch (core/shader_patcher) changes one pass of the game and sees only what that pass has bound. An added pass
runs between two of the game's passes, at a size of its own, and can read anything the game's draws had bound in this frame:
the finished picture, the distances, the sun's shadow map, the camera's numbers.

A recipe lists them in `passes.json` (game.json `shaders.passes`), and a look takes them by id (`shaders.set_passes`):

  {"watch": {"<name>": {"texture": <slot>, "keys": [<fragment shader>, ...]},
             "<name>": {"block": <slot>, "offset": <bytes>, "bytes": <bytes>, "keys_of": "<patch id>"}},
   "passes": [{"id": "...", "module": "air_light.metal", "before": "<fragment shader>", "defines": {"NXR_X": 1},
               "steps": [{"name": "...", "kernel": "...", "size": 2, "format": "rgba16f", "in": ["<watch or step>", ...]},
                         {"name": "...", "fragment": "...", "onto": "<texture watch>", "in": [...]}]}]}

`keys_of` takes the shader list of a patch in shader_patches.json; `program` takes every fragment shader of a program by the
name of its file in the game (nxnative's shader_map.tsv), such as "alDeferredShading.sharcb". `before` can be a list too.
In a Vulkan game a slot is text, "<set>.<binding>" (or "push" for a block), and `crop` takes only the part of a buffer a draw drew to. What the parts mean is in docs/added_passes.md.
"""
import json
import re
from pathlib import Path

MODULES = Path(__file__).resolve().parent / 'passes'
FORMATS = ('rgba16f', 'r16f', 'rg16f', 'r8', 'rg11b10f', 'r32f')
KEY, NAME = re.compile(r'[0-9a-f]{16}'), re.compile(r'[a-z][a-z0-9_]{0,22}')
VK_SLOT = re.compile(r'[0-7]\.\d{1,3}(\.\d{1,4})?')                              # set.binding[.element], as nxnative's Vulkan pass dump prints it
LIMITS = {'watches': 48, 'steps': 24, 'inputs': 12, 'keys': 8192}      # nxnative dm/gfx/nvn/nvn_steps_core.inc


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


def module_defines(text) -> set:
    return set(re.findall(r'^#ifndef (NXR_\w+)', text, re.M))


def module_text(p) -> str:
    f = MODULES / p['module']
    _need(f.is_file(), f'pass `{p["id"]}`: core/passes has no {p["module"]}')
    text, defines = f.read_text(), p.get('defines', {})
    unknown = sorted(set(defines) - module_defines(text))
    _need(not unknown, f'pass `{p["id"]}`: {p["module"]} has no setting {", ".join(unknown)}')
    return ''.join(f'#define {k} {v}\n' for k, v in sorted(defines.items())) + text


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
    all_steps = {s['name'] for p in chosen for s in p['steps']}
    for p in chosen:
        place = 'after' if 'after' in p else 'before'; at = p.get(place) or ''
        _need(not ('after' in p and 'before' in p), f'pass `{p["id"]}`: `before` or `after`, not both')
        if isinstance(at, dict): at = watch_keys(p['id'], at, patches, shader_map)
        at = [at] if isinstance(at, str) else at
        _need(at and all(KEY.fullmatch(k) for k in at), f'pass `{p["id"]}`: `{place}` is a shader key of 16 hex digits, several, or {{"program": ...}}')
        files[f'{p["id"]}.metal'] = text = module_text(p)
        for s in p['steps']:
            _need(NAME.fullmatch(s['name']) and s['name'] not in steps and s['name'] not in doc['watch'], f'pass `{p["id"]}`: step name `{s["name"]}` is taken or not a plain word')
            _need(s.get('in') and len(s['in']) <= LIMITS['inputs'], f'step `{s["name"]}`: 1 to {LIMITS["inputs"]} inputs')
            draw = 'fragment' in s; fn = s['fragment' if draw else 'kernel']
            _need(re.search(rf'\b{"fragment float4" if draw else "kernel void"} {fn}\(', text), f'step `{s["name"]}`: {p["module"]} has no {"fragment" if draw else "kernel"} function {fn}')
            line = f'{"draw" if draw else "step"} {s["name"]} {place} {",".join(at)} {p["id"]}.metal {fn}'
            if draw:
                w = doc['watch'].get(s.get('onto'))
                _need(s.get('onto') == 'target' or w and 'texture' in w, f'step `{s["name"]}`: `onto` names no texture watch')
                _need(s['onto'] not in s['in'], f'step `{s["name"]}` reads the texture it draws onto')
                line += f' onto {source(p["id"], s, s["onto"])}'
                _need(s.get('mix', 'add') in ('add', 'mul'), f'step `{s["name"]}`: mix is add or mul')
                if s.get('mix') == 'mul': line += ' mix mul'
            else:
                size, fmt = s.get('size', 1), s.get('format', 'rgba16f')
                _need(size in range(1, 17), f'step `{s["name"]}`: size is 1 to 16'); _need(fmt in FORMATS, f'step `{s["name"]}`: format is one of {", ".join(FORMATS)}')
                most = s.get('most'); _need(most is None or isinstance(most, int) and most >= 16, f'step `{s["name"]}`: most is a height in pixels')
                line += f' size {size}' + (f' most {most}' if most else '') + f' fmt {fmt}'
            where = f' {place} {",".join(at)} '   # an `early` pass looks at the picture before the draws of this place: they then follow each other and cost one pass over the picture, not one each
            first = next((i for i, l in enumerate(lines) if l.startswith('draw ') and where in l), len(lines)) if p.get('early') and not draw else len(lines)
            lines.insert(first, line + ' in ' + ' '.join(source(p['id'], s, i) for i in s['in'])); steps.add(s['name'])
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
    _need(len(use) <= LIMITS['watches'], 'too many watches')
    for n in use:
        w = doc['watch'][n]; keys = ','.join(watch_keys(n, w, patches, shader_map))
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
    return '\n'.join(head + lines) + '\n', files


def load(path) -> dict:
    doc = json.loads(Path(path).read_text())
    _need(isinstance(doc.get('watch'), dict) and isinstance(doc.get('passes'), list), f'{path}: needs `watch` and `passes`')
    return doc
