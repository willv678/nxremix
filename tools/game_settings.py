"""One list of settings for every game, in words a player knows.

A recipe that is one finished app has its own list (`settings.json`, tools/player_app.py). For a game that runs in the
sandbox the list is made here from what the recipe can really do, and turned back into the launcher's preferences.
The app shows this list as it is: nothing about shaders, presets or binaries reaches the screen.
"""
from __future__ import annotations

import json

SHADOW_NAMES = ('Original', 'High', 'Highest', 'Extreme')


def _option(id_, label, choices, note='', advanced=False) -> dict:
    return {'id': id_, 'label': label, 'note': note, 'advanced': advanced, 'choices': [{'id': i, 'label': t} for i, t in choices]}


def _switch(id_, label, note='', advanced=False, off='Off', on='On') -> dict:
    return _option(id_, label, (('off', off), ('on', on)), note, advanced)


def looks(g, launcher) -> list[tuple[str, str]]:
    """(choice, label) of the looks a player picks from: a shader set, or `light:on` / `light:off` for a look the host adds."""
    if light_env(g): return [('light:off', 'Original'), ('light:on', 'Remastered')]
    names = {i: t for i, t in launcher._shader_choice_items(g)}
    if len(names) < 2: return []
    out = [('stock', 'Original')] if 'stock' in names else []
    for i, t in names.items():
        if i != 'stock': out.append((i, 'Remastered + 3D grass (early)' if g.set_has_grass(i) else t.split(' (')[0]))
    return out


LOOK_NOTES = {'Original': 'As the game came.', 'Remastered': 'The same game, cleaned up. Close to the original colours.', 'Showcase': 'The boldest one: new light, air and surfaces.'}


def look_note(g, label: str) -> str:
    """The line under the look a player has chosen; a recipe can say its own (game.json `launcher.look_notes`, by label)."""
    return {**LOOK_NOTES, **((g.cfg.get('launcher') or {}).get('look_notes') or {})}.get(label, '')


def light_env(g) -> str | None:
    """The host switch that is the whole remastered look of a game without shader sets (game.json `launcher.look_env`)."""
    return (g.cfg.get('launcher') or {}).get('look_env')


def has_tall(g) -> bool:
    """The game can draw a 16:10 picture (game.json `launcher.tall`): the host's screen-shape stubs exist for this build."""
    return bool((g.cfg.get('launcher') or {}).get('tall'))


def has_far(g) -> bool:
    """The game can show people and things from further away (game.json `launcher.far` and a `draw` group of sites)."""
    return bool((g.cfg.get('launcher') or {}).get('far')) and 'draw' in g.shadow_mod.GROUPS


def has_30(g) -> bool:
    """The host steps this game's time, so it can run at 30 as well as 60 (game.json `launcher.fps30`): DM_FPS_TARGET."""
    return bool((g.cfg.get('launcher') or {}).get('fps30'))


def has_hdr(g) -> bool:
    """The recipe's host can present for an HDR screen (game.json `launcher.hdr`): nxnative's DM_HDR."""
    return bool((g.cfg.get('launcher') or {}).get('hdr'))


def shadow_labels(sizes, stock) -> list[tuple[str, str]]:
    """Shadow map sizes, smallest first, named from the game's own size upwards."""
    up = sorted((int(s) for s in sizes if int(s) >= int(stock)))
    return [(str(s), SHADOW_NAMES[min(i, len(SHADOW_NAMES) - 1)]) for i, s in enumerate(up)]


def options(g, launcher) -> list[dict]:
    out, groups = [], g.shadow_mod.GROUPS
    look = looks(g, launcher)
    if look:
        out.append(_option('look', 'Look', look))
        for c in out[-1]['choices']: c['note'] = look_note(g, c['label'])
    res = launcher._game_res_choices(g)
    if len(res) > 1: out.append(_option('res', 'Resolution', [(r, '4K' if r == '4k' else r) for r in res]))
    if has_tall(g): out.append(_option('tall', 'Screen shape', (('off', '16:9'), ('on', '16:10 (MacBook)'))))
    if has_hdr(g): out.append(_switch('hdr', 'HDR'))
    later = ', needs a rebuild' if launcher.has_fps120(g) and launcher.fps120_ready(g) == 'build' else ''     # choosing it builds the host again
    if has_30(g): out.append(_option('frame_rate', 'Frame rate', (('30', '30 fps'), ('60', '60 fps')) + ((('120', 'Up to 120 fps' + later),) if launcher.fps120_live(g) and launcher.has_fps120(g) else ())))
    elif launcher.has_fps120(g): out.append(_option('frame_rate', 'Frame rate', (('60', '60 fps'), ('120', ('120 fps (testing)' if launcher.fps120_testing(g) else '120 fps') + later))))
    if launcher.panel.stops(g, launcher): out.append(_switch('auto_res', 'Lower resolution when busy'))
    shadows = shadow_labels(launcher._game_shadow_choices(g), g.cfg['shadows']['stock'])
    if len(shadows) > 1: out.append(_option('shadows', 'Shadows', shadows))
    if has_far(g): out.append(_option('far', 'People and creatures', (('off', 'Original'), ('on', 'Far (slower)'))))
    if 'grass' in groups:                                                   # a recipe whose patch makes grass thicker, not farther, says so
        thick = (g.cfg.get('launcher') or {}).get('grass') == 'thicker'
        out.append(_option('grass_dist', 'Grass' if thick else 'Grass and plants', (('off', 'Original'), ('on', 'Thicker' if thick else 'Far'))))
    if 'clouds' in groups: out.append(_option('clouds', 'Clouds', (('off', 'Original'), ('on', 'Sharper'))))
    if g.cfg.get('backend', 'nvn') == 'nvn' and not launcher.live_res(g):       # such a game scales its 3D views up to 4K itself
        out.append(_switch('upscale', 'Upscaling', advanced=True))
    out.append(_switch('fps', 'Show frame rate', advanced=True))
    out.append(_option('audio', 'Sound', (('on', 'On'), ('off', 'Muted')), advanced=True))
    return out


def values(g, prefs: dict, launcher) -> dict[str, str]:
    """The choice of every option, from launcher preferences."""
    onoff = lambda k: 'on' if prefs.get(k) else 'off'
    have = {'look': (f"light:{'on' if prefs.get('lighting', True) else 'off'}" if light_env(g) else prefs.get('shaders')), 'res': prefs.get('res'),
            'frame_rate': '30' if prefs.get('cap30') else '120' if prefs.get('frame_gen') == 'native120' else '60', 'shadows': str(prefs.get('shadows')),
            'tall': onoff('tall'), 'hdr': onoff('hdr'), 'far': onoff('far'), 'grass_dist': onoff('grass_dist'), 'clouds': onoff('clouds'), 'upscale': onoff('upscale'), 'fps': onoff('fps'), 'audio': onoff('audio'), 'auto_res': 'on' if prefs.get('auto_res', True) else 'off'}
    out = {}
    for o in options(g, launcher):
        ids = [c['id'] for c in o['choices']]
        out[o['id']] = have[o['id']] if have[o['id']] in ids else ids[0]
    return out


def prefs(g, chosen: dict, base: dict, launcher) -> dict:
    """Launcher preferences for these choices; anything not chosen, or not offered, stays as in `base`."""
    out = dict(base)
    offered = {o['id']: {c['id'] for c in o['choices']} for o in options(g, launcher)}
    for k, v in (chosen or {}).items():
        if v not in offered.get(k, ()): continue
        if k == 'look' and light_env(g): out['lighting'] = v == 'light:on'
        elif k == 'look': out['shaders'] = v; out['grass'] = g.set_has_grass(v)
        elif k == 'frame_rate' and has_30(g): out['cap30'] = v == '30'; out['frame_gen'] = 'native120' if v == '120' else 'off'
        elif k == 'frame_rate': out['frame_gen'] = 'native120' if v == '120' else 'off'
        elif k in ('res', 'shadows'): out[k] = v
        else: out[k] = v == 'on'
    return out


MODES = (('quality', 'Quality'), ('normal', 'Normal'), ('performance', 'Performance'))
MODE_KEYS = ('look', 'res', 'shadows', 'frame_rate', 'far', 'grass_dist', 'clouds', 'upscale')      # what a mode decides; HDR, sound and screen shape stay the player's


def modes(g, launcher) -> list[dict]:
    """The three modes a player picks from, as choices of `options`. Normal is the recommended profile; the recipe says how the
    others differ from it (game.json `launcher.modes`: {"quality": {...}, "performance": {...}}). A mode the recipe does not name,
    or that would be the same as another, is left out: a button that changes nothing is a lie."""
    offered = {o['id']: {c['id'] for c in o['choices']} for o in options(g, launcher)}
    base = {k: v for k, v in values(g, launcher.recommended_profile(g), launcher).items() if k in MODE_KEYS}
    own = (g.cfg.get('launcher') or {}).get('modes') or {}
    return distinct({'normal': base, **{m: {**base, **{k: v for k, v in own[m].items() if k in base and v in offered[k]}} for m in ('quality', 'performance') if m in own}})


def distinct(found: dict[str, dict]) -> list[dict]:
    """The modes in order, without one that equals Normal; none at all when only Normal is left."""
    out = [{'id': i, 'label': t, 'values': found[i]} for i, t in MODES if i in found and (i == 'normal' or found[i] != found['normal'])]
    return out if len(out) > 1 else []


def with_custom(g, found: list[dict], now: dict) -> list[dict]:
    """The modes and, last, the player's own mix: what is chosen now when no mode has it, else the one they made before."""
    if not found: return []
    kept = _read_custom(g)
    mine = {k: now[k] for k in found[0]['values'] if k in now}
    if any(m['values'] == mine for m in found): mine = kept.get('values')
    if not isinstance(mine, dict) or set(mine) != set(found[0]['values']) or any(m['values'] == mine for m in found): return found
    base = kept.get('base') if kept.get('base') in [m['id'] for m in found] else 'normal'
    return found + [{'id': 'custom', 'label': 'Custom', 'values': mine, 'base': base}]


def keep_custom(g, found: list[dict], before: dict, after: dict) -> None:
    """Remember the player's own mix, and the mode it started from, when a change leaves the modes or goes back to one."""
    if not found: return
    pick = lambda v: {k: v.get(k) for k in found[0]['values']}
    named = lambda v: any(m['values'] == pick(v) for m in found)
    mine = after if not named(after) else before                          # `before`: a mix from a version that did not remember it
    if named(mine): return
    base = next((m['id'] for m in found if m['values'] == pick(before)), None) or _read_custom(g).get('base') or 'normal'
    p = g.guard(custom_path(g)); p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({'base': base, 'values': pick(mine)}, indent=1) + '\n')


def forget_custom(g) -> None:
    """Reset to Default: the modes alone again, without a mix nobody wants any more."""
    if custom_path(g).is_file(): g.guard(custom_path(g)).unlink()


def reset_custom(g, found: list[dict], before: dict, after: dict) -> None:
    """Reset to Default. A change made in the same moment is a new mix, which starts from the mode the reset went to."""
    base = next((m for m in found if all(before.get(k) == v for k, v in m['values'].items())), None) \
        or next((m for m in found if m['id'] == _read_custom(g).get('base')), None) or next((m for m in found if m['id'] == 'normal'), None)
    forget_custom(g)
    if base: keep_custom(g, found, base['values'], after)


def custom_path(g): return g.work / 'launcher_custom.json'


def _read_custom(g) -> dict:
    try: doc = json.loads(custom_path(g).read_text())
    except (OSError, ValueError): return {}
    return doc if isinstance(doc, dict) else {}


DISPLAY = {'tall', 'hdr', 'fps', 'audio', 'DM_PRESENT_SHAPE', 'DM_FULLSCREEN', 'DM_HDR', 'DM_METAL_HUD', 'DM_AUDIO_MUTE'}


def grouped(opts: list[dict]) -> list[dict]:
    """The options as the app shows them: how the game looks, then how it is shown and heard."""
    out = [{**o, 'group': 'Display and sound' if o['id'] in DISPLAY else 'Graphics'} for o in opts]
    return sorted(out, key=lambda o: o['group'] != 'Graphics')


def folded(opts: list[dict], found: list[dict]) -> list[dict]:
    """The options with everything the modes decide under Advanced; the look stays in sight."""
    keys = {k for m in found for k in m['values']} - {'look'}
    return [{**o, 'advanced': o['advanced'] or o['id'] in keys} for o in opts]


def original(g, launcher) -> dict[str, str]:
    """Every choice as the game came, as far as the recipe offers it."""
    own = next((r for r, k in launcher.target_scales(g).items() if k == 1), '1080p')
    return {o['id']: next((c['id'] for c in o['choices'] if c['label'] == 'Original'), {'res': own, 'tall': 'off', 'far': 'off', 'frame_rate': '60', 'upscale': 'off', 'audio': 'on'}.get(o['id'], o['choices'][0]['id']))
            for o in options(g, launcher)}
