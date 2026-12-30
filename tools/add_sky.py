"""add-sky: gives a recipe the sky of the showcase look: real clouds, a graded sky and glow, clouds in open water.

    nxremix.py add-sky --game <recipe>                 what it would add, and what is missing
    nxremix.py add-sky --game <recipe> --write         puts it in passes.json and game.json as the look `showcase`

It needs a recipe whose passes.json watches `camera`, `sun`, `distance` and `scene` (the finished picture before the tone map); docs/added_passes.md says how to find them.
Rows of the number blocks, units and the like are taken from the passes the recipe has. The look is a proposal until it was seen by day, in the evening, at night, in rain and in a room.
"""
import copy, json, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT)]
from core import added_passes as ap

NEEDS = {'camera': 'the camera block', 'sun': 'the block with the way and the light of the sun', 'distance': 'the picture of distances', 'scene': 'the finished picture before the tone map'}
IDS = ('show_clouds', 'show_air', 'water_clouds')
CLOUDS = [{'name': 'heap_camera', 'kernel': 'cl_camera', 'size': 16, 'format': 'r32f', 'in': ['distance', 'camera']},
          {'name': 'heap_board', 'kernel': 'cl_board', 'size': 1, 'in': ['distance', 'prev:heap_board'], 'most': 1100},
          {'name': 'heap_march', 'kernel': 'cl_march', 'size': 3, 'most': 400, 'in': ['distance', 'heap_board', 'camera', 'sun']},
          {'name': 'heap_keep', 'kernel': 'cl_keep', 'in': ['heap_march', 'prev:heap_keep', 'prev:heap_camera', 'camera']}]
AIR = [{'name': 'show_small', 'kernel': 'sh_small', 'size': 4, 'most': 540, 'format': 'rg11b10f', 'in': ['scene', 'camera', 'sun']},
       {'name': 'show_near', 'kernel': 'sh_wide', 'format': 'rg11b10f', 'in': ['show_small']},
       {'name': 'show_far', 'kernel': 'sh_wide', 'size': 4, 'format': 'rg11b10f', 'in': ['show_near']},
       {'name': 'show_finish', 'fragment': 'sh_finish', 'onto': 'scene', 'in': ['show_near', 'show_far', 'distance', 'heap_keep', 'camera', 'sun']}]


class SkyError(Exception):
    pass


def shared(doc, module) -> dict:
    """What the recipe's passes say about the game itself (rows, units, what counts as night), as far as the module asks for it"""
    known, out = ap.module_defines((ap.MODULES / module).read_text()), {}
    for p in doc['passes']:
        for k, v in p.get('defines', {}).items():
            if k in known and (k.startswith(('NXR_CAM_', 'NXR_SUN_')) or k in ('NXR_UNIT', 'NXR_TONE')): out.setdefault(k, v)
    return out


def add(doc, game, before=None) -> tuple[dict, dict, list]:
    """-> passes.json and game.json with the look, and what was done in plain words. Both given ones stay as they are"""
    doc, game = copy.deepcopy(doc), copy.deepcopy(game); have = {p['id']: p for p in doc['passes']}; said = []
    lost = [f'`{n}` ({what})' for n, what in NEEDS.items() if n not in doc['watch']]
    if lost: raise SkyError('passes.json does not name ' + ', '.join(lost) + '. docs/added_passes.md, "Finding the inputs in a new game"')
    if [i for i in IDS if i in have]: raise SkyError('the recipe has this look already')
    if not before:
        onto = [p for p in doc['passes'] if any(s.get('onto') == 'scene' for s in p['steps']) and 'before' in p]
        w = doc['watch']['scene']; before = onto[0]['before'] if onto else w['keys'][0] if len(w.get('keys', [])) == 1 else {'program': w['program']} if isinstance(w.get('program'), str) else None
        if not before: raise SkyError('which draw reads the finished picture? Name its shader with --before')
    air = {**shared(doc, 'showcase.metal'), 'NXR_SH_CLOUD_PIC': 1}; steps = copy.deepcopy(AIR)
    if 'air_left' in doc['watch']: steps[-1]['in'].insert(3, 'air_left')
    else: air['NXR_SH_AIR_PIC'] = 0; air['NXR_SH_HAZE_LAND'] = '4000.0, 26000.0'; said.append('no picture of what haze leaves (`air_left`): far land is graded by its distance')
    clouds = {'id': 'show_clouds', 'module': 'clouds.metal', 'before': before, 'steps': copy.deepcopy(CLOUDS)}
    if (d := shared(doc, 'clouds.metal')): clouds['defines'] = d
    sets = game['shaders'].setdefault('set_passes', {}); base = 'remastered' if 'remastered' in sets else next(iter(sets), None)
    look = list(sets.get(base, [])) if base else []
    if 'water_light' in have:
        w = copy.deepcopy(have['water_light']); w['id'] = 'water_clouds'; w.setdefault('defines', {})['NXR_WL_CLOUDS'] = 1; t = next(s for s in w['steps'] if s.get('kernel') == 'wl_trace'); t['in'].insert(3, 'prev:heap_keep')
        doc['passes'].insert(next(i for i, p in enumerate(doc['passes']) if p['id'] == 'water_light') + 1, w); look = ['water_clouds' if i == 'water_light' else i for i in look]; said.append('open water shows the clouds')
    doc['passes'] += [clouds, {'id': 'show_air', 'module': 'showcase.metal', 'before': before, 'defines': air, 'steps': steps}]
    game['shaders']['sets']['showcase'] = list(game['shaders']['sets'].get(base, [])); sets['showcase'] = look + ['show_clouds', 'show_air']
    names = game['shaders'].setdefault('labels', {'stock': 'Original', **({'remastered': 'Remastered'} if base == 'remastered' else {})}); names['showcase'] = 'Showcase'
    said.append(f'look `showcase`: {base or "nothing"} and the sky'); return doc, game, said


def add_args(s):
    s.add_argument('--before', help='the fragment shader that reads the finished picture, when the recipe does not say')
    s.add_argument('--write', action='store_true')


def cmd(g, a) -> int:
    folder = Path(g.dir); p, q = folder / 'passes.json', folder / 'game.json'
    if not p.exists(): print('PROBLEM: no passes.json: start with draft-light'); return 1
    try: doc, game, said = add(json.loads(p.read_text()), json.loads(q.read_text()), a.before)
    except SkyError as e: print(f'PROBLEM: {e}'); return 1
    print('\n'.join(said))
    if not a.write: print('nothing written: add --write'); return 0
    for f, d in ((p, doc), (q, game)): f.write_text(json.dumps(d, indent=1, ensure_ascii=False) + '\n')
    print(f'written. Now: apply --game {g.name} --shaders showcase, and look at a clear day, an evening, a night, rain and a room'); return 0
