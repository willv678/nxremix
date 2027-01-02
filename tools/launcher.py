#!/usr/bin/env python3
"""The older launcher window, and what the Mac app calls (--dump-state, --cli-action).

  python3 tools/launcher.py [--game fire-emblem-three-houses]

Presents a small window to choose shader preset, resolution, shadow map, MetalFX upscale,
Metal FPS HUD, audio, and shell grass, then applies changes (only when needed) and runs
or stops the game safely using the sandbox copy of the seed save. Never writes inside the
installed .app, real save folder, or this repository.
"""
from __future__ import annotations

import argparse
import contextlib
import inspect
import json
import os
import plistlib
import re
import shlex
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / 'tools'))

import nxremix  # noqa: E402
import player_app  # noqa: E402
import game_settings  # noqa: E402
import host_profile  # noqa: E402
import panel  # noqa: E402
import setup_mac  # noqa: E402
import stoppable  # noqa: E402

PRIORITY_SETS = (
    'phase6_fast_1440p',
    'phase6_fast',
    'phase6',
    'phase6_1440p',
    'phase6g_fast',
    'phase6_live',
    'phase5',
    'stock',
)
CURATED_PROFILES: tuple[tuple[str, str], ...] = (
    ('phase6_fast_1440p', 'Remastered (Recommended)'),
    ('phase6g_fast', 'Remastered + Shell Grass'),
    ('stock', 'Original (Stock)'),
)
SHADOW_CHOICES = ('4096', '2048', '1024')
_BOOL_PREF_KEYS = ('clouds', 'grass_dist', 'upscale', 'fps', 'audio', 'grass', 'lighting', 'tall', 'far', 'hdr', 'cap30', 'auto_res')
_UNBUILT_SUFFIX = ' [unbuilt — needs Metal Toolchain]'
_TRAILING_VERSION_RE = re.compile(r'\s+\d+(?:\.\d+)+$')


def discover_games(recipes_dir: Path | None = None) -> list[str]:
    """Return recipe directory names under recipes/ that contain game.json."""
    root = Path(recipes_dir or REPO / 'recipes')
    if not root.is_dir():
        return []
    return sorted(p.parent.name for p in root.glob('*/game.json') if p.is_file())


def ordered_sets(sets: dict) -> list[str]:
    """Return shader set names with flagship presets first, preserving recipe order for the rest."""
    head = [name for name in PRIORITY_SETS if name in sets]
    tail = [name for name in sets if name not in PRIORITY_SETS]
    return head + tail


def is_set_built(g: nxremix.Game, set_name: str) -> bool:
    """Return True if a shader set needs no build (stock) or has a prebuilt .metallib cache."""
    sdir = g.set_dir(set_name)
    if g.set_passes(set_name) and not (sdir / 'passes/steps.txt').is_file():
        return False
    if not g.sets.get(set_name):
        return True
    if not (sdir / 'built.json').is_file():
        return False
    msl_dir = sdir / 'msl' / f'b-{g.chain}'
    return msl_dir.is_dir() and any(msl_dir.glob('*.metallib'))


def target_scales(g: nxremix.Game) -> dict[str, float]:
    """Picture size → how many times larger the host draws the game's own targets (game.json `target_scale`), for a game whose code stays at its own size."""
    return g.cfg.get('target_scale') or {}


def _game_res_choices(g: nxremix.Game) -> list[str]:
    if target_scales(g):
        return list(target_scales(g))
    if getattr(g.profile, 'sites', ()):
        return [r for r in nxremix.RES_CHOICES if not live_res(g) or r != '1152p']
    return ['stock']


LIVE_SCALE = {'1080p': 0.5, '1152p': 1152 / 2160, '1440p': 1440 / 2160, '1800p': 1800 / 2160, '4k': 1}       # share of 4K, the size such a game is started with
LIVE_MIN_MEMORY = 17 << 30


def _memory() -> int:
    try: return os.sysconf('SC_PAGE_SIZE') * os.sysconf('SC_PHYS_PAGES')
    except (ValueError, OSError): return 0


def live_res(g: nxremix.Game) -> bool:
    """The resolution changes while the game runs (game.json `launcher.live_res`): it starts with room for 4K and draws its 3D views at a share of it.
    That room takes about 1.5 GB more, so a Mac with 16 GB or less keeps the old way: one size per start."""
    return bool((g.cfg.get('launcher') or {}).get('live_res')) and _memory() >= LIVE_MIN_MEMORY


def live_scale(g: nxremix.Game) -> float | None:
    """The factor at which the host's larger targets reach 4K, for a game that is started there and drawn at a share of it, changed while it runs (`target_scale`, and `launcher.live_scale` once it was seen to work in the game)."""
    return target_scales(g).get('4k') if (g.cfg.get('launcher') or {}).get('live_scale') and panel.offered(g) and _memory() >= LIVE_MIN_MEMORY else None


def room_res(g: nxremix.Game, res: str) -> str:
    """The size the game's own code is set to for this choice of resolution."""
    return '4k' if live_res(g) and res in LIVE_SCALE else res


def own_tall(g: nxremix.Game) -> bool:
    """16:10 is a patch of the game's code in the recipe, not the host's."""
    return bool(getattr(g.profile, 'shape_group', None))


def fps120_live(g: nxremix.Game) -> bool:
    """Up to 120 fps at the game's own speed, whatever rate the Mac reaches (game.json `launcher.fps120`: "free"): the host steps the game by real time."""
    return (g.cfg.get('launcher') or {}).get('fps120') == 'free'


def has_fps120(g: nxremix.Game) -> bool:
    """120 fps is offered only when the recipe says the game keeps its speed there: raw 120 Hz runs fixed-step games at 2x."""
    return (fps120_live(g) or 'fps_unlock' in (g.cfg.get('features') or []) or fps120_testing(g)) and fps120_ready(g) != 'no'


def fps120_ready(g: nxremix.Game, shaders: str | None = None) -> str:
    """Would the program that runs this game go to 120? 'yes'; 'build' when it was built without the recipe's settings and can be built
    again, which choosing 120 then does; 'no' when it cannot (tools/host_profile.py)."""
    host = g.set_host(shaders or g.state()['shaders'])
    if not host_profile.refuses_120(g.cfg, host): return 'yes'
    return 'build' if host_profile.tree_of(host, g.title) else 'no'


def fps120_testing(g: nxremix.Game) -> bool:
    """The recipe has 120 fps at the right speed, but not every part of the game was checked: offered, and called that."""
    return (g.cfg.get('launcher') or {}).get('fps120') == 'testing' and 'fps' in g.shadow_mod.GROUPS


def _game_shadow_choices(g: nxremix.Game) -> list[str]:
    sizes = g.cfg.get('shadows', {}).get('sizes') or [g.cfg['shadows']['stock']]
    return sorted({str(int(s)) for s in sizes}, key=lambda v: -int(v))


def _shader_choice_items(
    g: nxremix.Game,
    include_dev: bool = False,
    current: str | None = None,
) -> list[tuple[str, str]]:
    """Return [(set_id, clean_label), ...] without unbuilt status suffixes."""
    custom_labels = g.cfg.get('shaders', {}).get('labels') or {}
    if isinstance(custom_labels, dict) and custom_labels:
        curated = [(sid, str(custom_labels[sid])) for sid in ordered_sets(g.sets) if sid in custom_labels]
    else:
        known = list(CURATED_PROFILES) + [('remastered', 'Remastered (Recommended)')]
        seen = set()
        curated = []
        for sid, label in known:
            if sid in g.sets and sid not in seen:
                curated.append((sid, label)); seen.add(sid)
    if include_dev:
        curated_ids = {sid for sid, _ in curated}
        return curated + [(s, s) for s in ordered_sets(g.sets) if s not in curated_ids]
    items = list(curated)
    if current and current in g.sets and all(sid != current for sid, _ in items):
        items.append((current, f'{current} (Active custom preset)'))
    if not items:
        return [(s, s) for s in ordered_sets(g.sets)]
    return items


def visible_shader_choices(
    g: nxremix.Game,
    include_dev: bool = False,
    current: str | None = None,
) -> list[tuple[str, str]]:
    """Return [(set_id, display_label), ...] filtered to curated presets unless include_dev is True."""
    return [
        (sid, label if is_set_built(g, sid) else f'{label}{_UNBUILT_SUFFIX}')
        for sid, label in _shader_choice_items(g, include_dev=include_dev, current=current)
    ]


def _read_app_plist(app_dir: Path | None) -> dict:
    if not app_dir:
        return {}
    plist_path = app_dir / 'Contents' / 'Info.plist'
    if not plist_path.is_file():
        return {}
    try:
        with open(plist_path, 'rb') as f:
            doc = plistlib.load(f)
        return doc if isinstance(doc, dict) else {}
    except Exception:
        return {}


def display_title(g: nxremix.Game) -> str:
    """Return a clean human-readable game title without trailing version numbers."""
    app_dir = g.app.expanduser() if getattr(g, 'app', None) else None
    if (not app_dir or not (app_dir / 'Contents' / 'Info.plist').is_file()) and g.cfg.get('app'):
        app_dir = Path(str(g.cfg['app'])).expanduser()
    plist = _read_app_plist(app_dir)
    raw = g.cfg.get('name') or plist.get('CFBundleDisplayName') or plist.get('CFBundleName') or g.name
    title = str(raw).strip()
    ver = str(plist.get('CFBundleShortVersionString') or '').strip()
    if ver and title.endswith(f' {ver}'):
        title = title[: -len(ver) - 1].rstrip()
    return _TRAILING_VERSION_RE.sub('', title).strip()


def app_icon_path(g: nxremix.Game) -> str | None:
    """Return resolved path to the game .app bundle's .icns icon if it exists on disk."""
    raw_app = g.cfg.get('app', '')
    if not raw_app:
        return None
    app_dir = Path(str(raw_app)).expanduser()
    plist = _read_app_plist(app_dir)
    icon_file = str(plist.get('CFBundleIconFile') or 'AppIcon').strip() or 'AppIcon'
    if not icon_file.lower().endswith('.icns'):
        icon_file = f'{icon_file}.icns'
    res_dir = app_dir / 'Contents' / 'Resources'
    for candidate in (res_dir / icon_file, res_dir / 'AppIcon.icns'):
        if candidate.is_file():
            return str(candidate.resolve())
    return None


def _res_label(res) -> str:
    if not res:
        return '1080p'
    tup = tuple(res)
    for choice in nxremix.RES_CHOICES:
        if nxremix.NAMED[choice] == tup or nxremix.tall_size(*nxremix.NAMED[choice]) == tup:
            return choice
    return '1080p'


def _own_res(g: nxremix.Game, status: dict) -> str:
    """The picture size in use: read from the patched game, or, when the host makes it larger, the recommended one."""
    scales = target_scales(g)
    if not scales and live_res(g):
        return load_prefs(g).get('res') or _res_label(status.get('res'))
    if not scales:
        return _res_label(status.get('res'))
    want = ((g.cfg.get('launcher') or {}).get('recommended') or {}).get('res')
    return want if want in scales else next(iter(scales))


def normalize_prefs(g: nxremix.Game, raw: dict, fallback: dict) -> dict:
    """Validate raw launcher preferences against recipe options and fallback defaults."""
    if player_app.spec(g):
        return {'options': player_app.normalize(g, raw.get('options') if isinstance(raw, dict) else None)}
    out = dict(fallback)
    if not isinstance(raw, dict):
        return out
    sh = raw.get('shaders')
    if isinstance(sh, str) and sh in g.sets:
        out['shaders'] = sh
    res = raw.get('res')
    if isinstance(res, str) and res in _game_res_choices(g):
        out['res'] = res
    shadows = raw.get('shadows')
    if isinstance(shadows, str) and shadows in _game_shadow_choices(g):
        out['shadows'] = shadows
    fg = raw.get('frame_gen')
    if fg == 'off' or (fg == 'native120' and has_fps120(g)):
        out['frame_gen'] = fg
    for k in _BOOL_PREF_KEYS:
        v = raw.get(k)
        if isinstance(v, bool) and (k != 'lighting' or game_settings.light_env(g)) and (k != 'tall' or game_settings.has_tall(g)) and (k != 'far' or game_settings.has_far(g)) and (k != 'hdr' or game_settings.has_hdr(g)) and (k != 'cap30' or game_settings.has_30(g)):
            out[k] = v
    return out


def default_prefs(g: nxremix.Game) -> dict:
    """Initial launcher preferences from saved prefs or current applied state."""
    st = g.status()
    set_name = st['shaders'] if st['shaders'] in g.sets else ordered_sets(g.sets)[0]
    set_env = g.set_env(set_name)
    has_clouds = 'clouds' in g.shadow_mod.GROUPS
    has_grass_dist = 'grass' in g.shadow_mod.GROUPS
    base = {
        'shaders': set_name,
        'res': _own_res(g, st),
        'shadows': str(st['shadows'] or g.cfg['shadows']['stock']),
        'frame_gen': 'off',
        'clouds': (st.get('clouds') == 2048) if st.get('clouds') is not None else False,
        'grass_dist': (st.get('grass_dist') == 'far') if st.get('grass_dist') is not None else has_grass_dist,
        'upscale': set_env.get('DM_PRESENT_UPSCALE') == 'metalfx',
        'fps': False,
        'audio': True,
        'grass': False,
    }
    return normalize_prefs(g, load_prefs(g), base)


def prefs_path(g: nxremix.Game) -> Path:
    return g.work / 'launcher_prefs.json'


def load_prefs(g: nxremix.Game) -> dict:
    p = prefs_path(g)
    if not p.is_file():
        return {}
    try:
        doc = json.loads(p.read_text())
        return doc if isinstance(doc, dict) else {}
    except (OSError, ValueError):
        return {}


def save_prefs(g: nxremix.Game, prefs: dict):
    target = g.guard(prefs_path(g))
    target.parent.mkdir(parents=True, exist_ok=True)
    nxremix.write_atomic(target, (json.dumps(prefs, indent=1, sort_keys=True) + '\n').encode())


def profiles_path(g: nxremix.Game) -> Path:
    """Return path to per-game saved profiles inside the game's work directory."""
    return g.work / 'launcher_profiles.json'


def _pick_recommended_set(g: nxremix.Game) -> str:
    """The recipe's own choice (game.json `launcher.recommended.shaders`), or its original shaders. Never what happens to be built here: on a new Mac nothing is."""
    want = ((g.cfg.get('launcher') or {}).get('recommended') or {}).get('shaders')
    if want in g.sets: return want
    return 'stock' if 'stock' in g.sets else ordered_sets(g.sets)[0]


def recommended_profile(g: nxremix.Game) -> dict:
    """Return normalized default settings favoring 1080p + MetalFX upscale for 60 FPS."""
    if player_app.spec(g):
        return normalize_prefs(g, {}, {})
    set_name = _pick_recommended_set(g)                                     # from the recipe only, never from what this copy holds now
    groups = g.shadow_mod.GROUPS
    res_choices = _game_res_choices(g)
    sh_choices = _game_shadow_choices(g)
    stock_shadow = str(g.cfg['shadows']['stock'])
    default_res = '1080p' if '1080p' in res_choices else res_choices[0]
    default_sh = stock_shadow if stock_shadow in sh_choices else sh_choices[0]
    raw = {
        'shaders': set_name,
        'res': default_res,
        'shadows': default_sh,
        'frame_gen': 'off',
        'clouds': False,
        'grass_dist': 'grass' in groups,
        'upscale': g.cfg.get('backend', 'nvn') == 'nvn',
        'fps': False,
        'audio': True,
        'grass': False,
        **({'lighting': True} if game_settings.light_env(g) else {}),
        **({'tall': False} if game_settings.has_tall(g) else {}),
        **({'hdr': False} if game_settings.has_hdr(g) else {}),
        **({'cap30': False} if game_settings.has_30(g) else {}),
        **({'far': False} if game_settings.has_far(g) else {}),
    }
    raw.update((g.cfg.get('launcher') or {}).get('recommended') or {})
    return normalize_prefs(g, raw, raw)


def builtin_profiles(g: nxremix.Game) -> dict[str, dict]:
    """Profiles every player has. They cannot be changed or deleted."""
    out = {'Recommended': recommended_profile(g)}
    if player_app.spec(g):
        out['Original Look'] = {'options': player_app.original_look(g)}
    return out


def _write_profiles_doc(g: nxremix.Game, active: str, profiles: dict[str, dict]) -> dict:
    target = g.guard(profiles_path(g))
    target.parent.mkdir(parents=True, exist_ok=True)
    doc = {'active': active, 'profiles': profiles}
    nxremix.write_atomic(target, (json.dumps(doc, indent=1, sort_keys=True) + '\n').encode())
    return doc


def load_profiles(g: nxremix.Game) -> tuple[str, dict[str, dict]]:
    """Load per-game named profiles, seeding and normalizing 'Recommended'."""
    fixed = builtin_profiles(g)
    rec = fixed['Recommended']
    p = profiles_path(g)
    raw_doc: dict = {}
    if p.is_file():
        try:
            loaded = json.loads(p.read_text())
            if isinstance(loaded, dict):
                raw_doc = loaded
        except (OSError, ValueError):
            raw_doc = {}

    raw_profiles = raw_doc.get('profiles') if isinstance(raw_doc.get('profiles'), dict) else {}
    profiles: dict[str, dict] = dict(fixed)
    for name, val in raw_profiles.items():
        if isinstance(name, str) and name.strip() and isinstance(val, dict):
            profiles[name.strip()] = normalize_prefs(g, val, rec)

    profiles.update(fixed)                                                  # an older saved copy never hides what the recipe recommends now
    active = raw_doc.get('active')
    if not isinstance(active, str) or active not in profiles:
        active = 'Recommended'
    return active, profiles


def save_profile(g: nxremix.Game, name: str, prefs: dict, active: bool = True) -> dict:
    """Save or update a named profile in <work>/launcher_profiles.json."""
    clean = name.strip()
    if not clean:
        raise nxremix.RemixError('profile name cannot be empty')
    if player_app.spec(g) and clean in builtin_profiles(g):
        raise nxremix.RemixError(f"'{clean}' is built in: choose another name")
    g.guard(profiles_path(g))
    cur_active, profiles = load_profiles(g)
    profiles[clean] = normalize_prefs(g, prefs, recommended_profile(g))
    return _write_profiles_doc(g, clean if active else cur_active, profiles)


def delete_profile(g: nxremix.Game, name: str) -> dict:
    """Delete a saved profile by name, refusing to delete 'Recommended'."""
    clean = name.strip()
    if clean in builtin_profiles(g):
        raise nxremix.RemixError(f"cannot delete the '{clean}' profile")
    g.guard(profiles_path(g))
    cur_active, profiles = load_profiles(g)
    profiles.pop(clean, None)
    next_active = cur_active if cur_active in profiles else 'Recommended'
    return _write_profiles_doc(g, next_active, profiles)


def set_active_profile(g: nxremix.Game, name: str) -> dict:
    """Set the active profile name in <work>/launcher_profiles.json if it exists."""
    g.guard(profiles_path(g))
    cur_active, profiles = load_profiles(g)
    next_active = name if name in profiles else cur_active
    return _write_profiles_doc(g, next_active, profiles)


def needs_apply(status: dict, want: dict, game: nxremix.Game | None = None) -> dict[str, bool]:
    """Compare desired launcher settings against Game.status() -> {'binary', 'shaders'}."""
    cur_res = _res_label(status.get('res'))
    room = want['res'] if game is None else room_res(game, want['res'])
    cur_shadows = str(status.get('shadows') or '')
    has_res = game is None or bool(getattr(game.profile, 'sites', ()))
    has_sh = game is None or bool(game.shadow_mod.GROUPS.get('shadow'))
    binary_dirty = (not status.get('clone_made')) or (has_res and cur_res != room) or (has_sh and cur_shadows != str(want['shadows']))
    if game is None or 'clouds' in game.shadow_mod.GROUPS:
        want_clouds = 2048 if want.get('clouds', True) else 768
        if status.get('clouds') is not None and status.get('clouds') != want_clouds:
            binary_dirty = True
    if game is None or 'grass' in game.shadow_mod.GROUPS:
        want_gd = 'far' if want.get('grass_dist', True) else 'stock'
        if status.get('grass_dist') is not None and status.get('grass_dist') != want_gd:
            binary_dirty = True
    if game is not None and 'fps' in game.shadow_mod.GROUPS and status.get('fps') != ('120' if want.get('frame_gen') == 'native120' else 'stock'):
        binary_dirty = True
    if game is not None and own_tall(game) and bool(status.get('res') and nxremix.is_tall(*status['res'])) != bool(want.get('tall')):
        binary_dirty = True
    if game is not None and game_settings.has_far(game) and status.get('draw_dist') != ('far' if want.get('far') else 'stock'):
        binary_dirty = True
    binary_dirty = binary_dirty or any((status.get('outdated') or {}).get(k) for k in ('binary', 'code'))                  # the recipe was updated since
    shaders_dirty = status.get('shaders') != want['shaders'] or bool((status.get('outdated') or {}).get('shaders'))
    if not shaders_dirty and (status.get('shader_patches') and not status.get('shaders_built') or not status.get('passes_built', True)):
        shaders_dirty = True
    # A look with surface relief is built for one render size: another size needs it built again.
    if game is not None and has_res and game.sets.get(want['shaders']):
        built_for = game.set_viewport(want['shaders'])
        size = tuple(nxremix.parse_resolution(room)) if room in nxremix.RES_CHOICES else None
        if size and own_tall(game) and want.get('tall'): size = nxremix.tall_size(*size)
        if built_for and room in nxremix.RES_CHOICES and tuple(built_for) != size:
            shaders_dirty = True
    return {'binary': binary_dirty, 'shaders': shaders_dirty}


def build_run_kwargs(g: nxremix.Game, want: dict) -> dict:
    """Convert launcher preferences into Game.run / Game.run_plan keyword arguments."""
    shaders = want['shaders']
    upscale = 'metalfx' if want.get('upscale') else 'off'
    extra_env = [f'DM_PRESENT_UPSCALE={upscale}']
    fg = str(want.get('frame_gen') or 'off').lower()
    if fg == 'native120' and fps120_ready(g, shaders) != 'yes': fg = 'off'         # never asked of a host that would refuse it
    if fg == 'native120' and has_fps120(g) and not fps120_live(g):
        # with its own patch the host picks 120 or 60 as the scene allows, and the game's speed with it
        extra_env.extend(['DM_FPS_TARGET=120', 'DM_PRESENT_LINK=2'] if 'fps' in g.shadow_mod.GROUPS else ['DM_PRESENT_INTERVAL=display', 'DM_PRESENT_HZ=120', 'DM_PRESENT_LINK=2'])
    if target_scales(g):
        live = live_scale(g) if want.get('res') in LIVE_SCALE else None
        extra_env.append(f'DM_TARGET_SCALE={live or target_scales(g).get(want.get("res"), 1):g}')
    look_env = game_settings.light_env(g)
    if look_env and not want.get('lighting', True):
        extra_env.append(f'{look_env}=0')
    if game_settings.has_30(g) or fps120_live(g): extra_env.append(f"DM_FPS_TARGET={30 if want.get('cap30') else 120 if fg == 'native120' and fps120_live(g) else 60}")
    if game_settings.has_hdr(g):
        # the picture as it is, with only its bright parts brighter; nxnative's own curve lifts everything, menus included.
        # Also with HDR off: control-command-H turns it on while the game runs
        extra_env.extend([f"DM_HDR={1 if want.get('hdr') else 0}", 'DM_HDR_GLOW=3'])
    if want.get('tall') and game_settings.has_tall(g) and not own_tall(g):
        extra_env.extend(['DM_SCREEN_ASPECT=1.6', f'DM_SCREEN_WIDTH={max(1920, nxremix.parse_resolution(room_res(g, want["res"]))[0])}'])
    if panel.offered(g): extra_env.extend(panel.env(g, want, sys.modules[__name__]))
    return {
        'window': True,
        'fps': bool(want.get('fps')) and not panel.offered(g),              # the panel's host has its own small counter
        'mute': not bool(want.get('audio', True)),
        'grass': bool(want.get('grass')) and g.set_has_grass(shaders),
        'extra_env': extra_env,
    }


def running_pid(g: nxremix.Game, run_name: str = 'nxremix') -> int | None:
    """Return PID of an active nxremix run, or None if not running."""
    if player_app.spec(g):
        return player_app.running(g)
    return nxremix.run_pid(g.run_dir(run_name))


def _notify_progress(progress_cb, message: str, fraction: float | None = None) -> None:
    """Invoke a 1-arg or 2-arg progress callback cleanly."""
    if not progress_cb:
        return
    try:
        n = len(inspect.signature(progress_cb).parameters)
    except (TypeError, ValueError):
        n = 1
    if n >= 2:
        progress_cb(message, fraction)
    else:
        progress_cb(message)


def _apply_and_maybe_launch(
    g: nxremix.Game,
    want: dict,
    prof_name: str | None,
    launch_after: bool,
    progress_cb=None,
) -> dict:
    """Persist prefs/profile, apply dirty binary or shader changes, and optionally start the game."""
    if player_app.spec(g):
        return _play_app(g, want, prof_name, launch_after)
    if launch_after and running_pid(g):                                     # before anything of the running game is changed
        raise nxremix.RemixError('The game is already running.')
    clean_want = normalize_prefs(g, want, recommended_profile(g))
    save_prefs(g, clean_want)
    updated_profiles = None
    if isinstance(prof_name, str) and prof_name.strip() and prof_name.strip() != 'Recommended':
        updated_profiles = save_profile(g, prof_name.strip(), clean_want, active=True)['profiles']

    if clean_want.get('frame_gen') == 'native120' and fps120_ready(g, clean_want['shaders']) == 'build':
        _notify_progress(progress_cb, 'Building the game\'s player again for 120 fps. This takes a few minutes, once…', 0.0)
        if nxremix.rebuild_host(g, clean_want['shaders']): raise nxremix.RemixError('The game\'s player could not be built again for 120 fps. Choose 60 fps to play.')
    st = g.status()
    if st.get('problems') and g.repair(): st = g.status()
    need = needs_apply(st, clean_want, g)
    if need['binary']:
        if g.code_outdated():
            _notify_progress(progress_cb, 'Updating the game. This takes about a minute, once…', 0.0)
            g.update_code()
        room = room_res(g, clean_want['res'])
        res_arg = room if (getattr(g.profile, 'sites', ()) and room in nxremix.RES_CHOICES) else None
        sh_arg = int(clean_want['shadows']) if g.shadow_mod.GROUPS.get('shadow') else None
        _notify_progress(progress_cb, 'Setting up the picture…')
        clouds_arg = (2048 if clean_want['clouds'] else 768) if 'clouds' in g.shadow_mod.GROUPS else None
        gd_arg = ('far' if clean_want['grass_dist'] else 'stock') if 'grass' in g.shadow_mod.GROUPS else None
        far_arg = {'draw_dist': 'far' if clean_want.get('far') else 'stock'} if game_settings.has_far(g) else {}
        if own_tall(g): far_arg['tall'] = bool(clean_want.get('tall'))
        if 'fps' in g.shadow_mod.GROUPS: far_arg['fps'] = '120' if clean_want.get('frame_gen') == 'native120' else 'stock'
        g.apply_binary(res_arg, sh_arg, clouds=clouds_arg, grass_dist=gd_arg, **far_arg)
    if need['shaders']:
        sh_name = clean_want['shaders']
        if is_set_built(g, sh_name):
            _notify_progress(progress_cb, 'Switching the look…')
        else:
            _notify_progress(
                progress_cb,
                'Preparing the new look. This takes about a minute, once…',
                0.0,
            )
        if 'progress_cb' in inspect.signature(g.apply_shaders).parameters:
            g.apply_shaders(sh_name, progress_cb=lambda msg, frac=None: _notify_progress(progress_cb, msg, frac))
        else:
            g.apply_shaders(sh_name)
    if not need['binary'] and not need['shaders']:
        _notify_progress(progress_cb, 'Starting…')

    if launch_after:
        _notify_progress(progress_cb, f'Starting {display_title(g)}…')
        first = not (g.pipelines(clean_want['shaders']) / 'pso_archive').is_dir()   # this look has never run: the game prepares its graphics behind a bar
        pid = g.run(name='nxremix', keep_save=True, **build_run_kwargs(g, clean_want))
        mark_played(g)
        if panel.offered(g): panel.start_watch(g, pid)
        return {
            'ok': True,
            'pid': pid,
            'message': f'{display_title(g)} is starting.' + (' The first time can take up to ten minutes.' if first else ''),
            'profiles': updated_profiles,
        }
    return {
        'ok': True,
        'message': 'Settings are ready.',
        'profiles': updated_profiles,
    }


def _play_app(g: nxremix.Game, want: dict, prof_name: str | None, launch_after: bool) -> dict:
    """The same for a game that is one finished app (tools/player_app.py): save its choices and open it."""
    if running_pid(g):
        raise nxremix.RemixError('The game is running. Close it first.')
    clean = normalize_prefs(g, want, {})
    updated = None
    if isinstance(prof_name, str) and prof_name.strip() and prof_name.strip() not in (*builtin_profiles(g), 'Current'):
        updated = save_profile(g, prof_name.strip(), clean, active=True)['profiles']
    text = player_app.summary(g, player_app.write_choices(g, clean['options']))
    if not launch_after:
        return {'ok': True, 'message': f'Saved: {text}.', 'profiles': updated}
    pid = player_app.start(g)
    mark_played(g)
    return {'ok': True, 'pid': pid, 'message': f'{display_title(g)} is starting.', 'profiles': updated}


def ai_prompt(g: nxremix.Game) -> str:
    """What a player gives their own AI to remaster this game, or make its remaster better. The skill holds the how."""
    what = 'Remaster' if g.cfg.get('status') == 'draft' and not game_settings.looks(g, sys.modules[__name__]) else 'Improve the remaster of'
    return (f'{what} {display_title(g)} with NXRemaster, on this Mac.\n\n'
            f'Work in {REPO}. Read skills/nxremaster/SKILL.md first and follow it; the game is recipes/{g.name}.\n'
            'Never change my real saves or the installed game, and never put game files in git.\n'
            'Test every change in the running game, keep only what looks or runs better, and tell me in plain words what changed.\n'
            'Finish with the modes (Quality, Normal, Performance) this game can really hold.\n')


def played_path(g: nxremix.Game) -> Path:
    return g.work / 'launcher_played'


def mark_played(g: nxremix.Game) -> None:
    """Remember that the game was started from here, for the order of the shelf."""
    target = g.guard(played_path(g))
    target.parent.mkdir(parents=True, exist_ok=True)
    target.touch()


def hero_path(g: nxremix.Game) -> str | None:
    """A picture of this game running on this Mac, for the top of the launcher. Never part of a recipe."""
    p = g.work / 'hero.jpg'
    return str(p) if p.is_file() else None


def set_picture(g: nxremix.Game, source: Path) -> None:
    """Use the player's own picture at the top of the launcher."""
    target = g.guard(g.work / 'hero.jpg')
    target.parent.mkdir(parents=True, exist_ok=True)
    r = subprocess.run(['sips', '-s', 'format', 'jpeg', '-Z', '3200', str(source), '--out', str(target)], capture_output=True, text=True)
    if r.returncode or not target.is_file(): raise nxremix.RemixError('That file is not a picture this Mac can read.')


def _shelf(g: nxremix.Game) -> dict:
    """What the home screen says about a game."""
    words = g.cfg.get('launcher') or {}
    p = played_path(g)
    line = words.get('tagline') if g.cache.is_dir() or 'tagline_no_textures' not in words else words['tagline_no_textures']       # redrawn textures are not shipped: do not promise them
    return {'hero_path': hero_path(g), 'tagline': line or ('Not tried by us yet. It may run well, partly or not at all.' if g.cfg.get('draft') else 'Runs natively on your Mac.'), 'last_played': p.stat().st_mtime if p.is_file() else 0,
            'save_note': ''}                                                    # an app built before 28 December 2026 does not start without it


def set_options(g: nxremix.Game, chosen: dict, reset: bool = False) -> dict:
    """Save the player's choices; the next start uses them. `reset`: they are the defaults again, and the player's own mix goes."""
    if player_app.spec(g):
        before = player_app.read_choices(g)
        after = player_app.write_choices(g, {**before, **chosen})
        (game_settings.reset_custom if reset else game_settings.keep_custom)(g, player_app.modes(g), before, after)
        return {'ok': True}
    active, have = load_profiles(g)
    prefs = normalize_prefs(g, game_settings.prefs(g, chosen, have[active], sys.modules[__name__]), have[active])
    me = sys.modules[__name__]
    (game_settings.reset_custom if reset else game_settings.keep_custom)(g, game_settings.modes(g, me), game_settings.values(g, have[active], me), game_settings.values(g, prefs, me))
    if prefs == have['Recommended']: set_active_profile(g, 'Recommended')
    else: save_profile(g, 'Current', prefs, active=True)
    return {'ok': True}


ADD_AGAIN = 'Add the game again to repair it. Your saves are kept.'
REPLACE = 'Move the game to the Trash, then add it again. Your saves are kept.'


def why_not(g: nxremix.Game, problems: list[str], host: str | None = None) -> dict:
    """Why a game cannot start and what to do about it, in the player's words (`why`), the button for that (`fix`: `add` or `replace`), and `details`:
    the same for whoever helps, which the app only copies. `host`: the program it starts with, when that is not there."""
    out = {'why': '', 'fix': '', 'details': '\n'.join([display_title(g), *problems, *([f'no program at {host}'] if host else [])])}
    if player_app.spec(g):
        if not problems: return {**out, 'details': ''}
        why = 'A part of this game is missing.' if player_app.missing(player_app.bundle(g)) else 'This game was made for an older NXRemaster.'
        return {**out, 'why': f'{why} {REPLACE}', 'fix': 'replace'}
    if problems:
        code, needs = g.res / 'dm' / g.cfg['binary'], g.cfg.get('game_version')
        other = code.is_file() and nxremix.nxremix_init.main_build_id(g.app) not in ('', g.cfg.get('build_id'))
        if other: why = 'This is another version of the game than the remaster is for. ' + (f'Add version {needs}: ' + ('only the game itself, without its update.' if setup_mac.without_update(needs) else 'the game and that update, in one folder.') if needs else 'Add the version it is for.')
        else: why = f'Some of this game\'s files are damaged or missing. {ADD_AGAIN}'
        return {**out, 'why': why, 'fix': 'add'}
    if host: return {**out, 'why': f'The part that runs this game is missing. {ADD_AGAIN}', 'fix': 'add'}
    return {**out, 'details': ''}


def _player_state(g: nxremix.Game) -> dict:
    """dump_state_json for such a game. `Current` is what the next start uses, also when it was set in the game's own window."""
    cur = player_app.read_choices(g)
    active, profiles = load_profiles(g)
    if profiles[active]['options'] != cur:
        same = [n for n, p in profiles.items() if p['options'] == cur]
        if same: active = same[0]
        else: active, profiles['Current'] = 'Current', {'options': cur}
    probs, have_rec = player_app.problems(g), normalize_prefs(g, {}, {})['options']
    found = player_app.bundle(g).is_dir()
    return {
        'slug': g.name, 'title': display_title(g), 'raw_name': g.cfg.get('name') or g.name, 'title_id': g.cfg.get('title_id') or '',
        'engine': g.cfg.get('engine') or '', 'recipe_status': g.cfg.get('status') or 'playable',
        'app': str(player_app.bundle(g)), 'app_found': found, 'icon_path': app_icon_path(g), 'work': str(g.work),
        'running_pid': running_pid(g), 'active_profile': active, 'profiles': profiles,
        'curated_choices': [], 'dev_choices': [], 'res_choices': [], 'shadow_choices': [],
        'has_clouds': False, 'has_grass_dist': False, 'has_grass': False, 'has_upscale': False, 'has_fps120': False,
        'options': game_settings.grouped([{'id': o['env'], 'label': o['label'], 'note': o.get('note', ''), 'advanced': bool(o.get('advanced')),
                     'choices': [{'id': v, 'label': t} for v, t in o['options']]} for o in player_app.offered(g)]),
        'summary': player_app.summary(g, cur), **_shelf(g), 'values': cur, 'modes': game_settings.with_custom(g, player_app.modes(g), cur), 'recommended': have_rec, 'original': player_app.original_look(g),
        'status': {'res': '', 'shadows': '', 'host_found': found, 'clone_made': True, 'problems': probs, **why_not(g, probs)},
    }


def _choice_dicts(g: nxremix.Game, include_dev: bool) -> list[dict]:
    return [
        {
            'id': sid,
            'label': label,
            'built': is_set_built(g, sid),
            'has_grass': g.set_has_grass(sid),
        }
        for sid, label in _shader_choice_items(g, include_dev=include_dev)
    ]


def _game_state(slug: str) -> dict:
    """One game for dump_state_json."""
    me = sys.modules[__name__]
    g = nxremix.Game(slug)
    if player_app.spec(g):
        return _player_state(g)
    st = g.status()
    probs = [] if (st.get('outdated') or {}).get('binary') or not st.get('problems') or g.good_source() else list(st['problems'])     # Play makes the copy again
    active_name, profiles = load_profiles(g)
    found = game_settings.modes(g, me)
    app_path = g.app.expanduser() if getattr(g, 'app', None) else Path(str(g.cfg.get('app', ''))).expanduser()
    return {
        'slug': slug,
        'title': display_title(g),
        'raw_name': g.cfg.get('name') or slug,
        'title_id': g.cfg.get('title_id') or '',
        'engine': g.cfg.get('engine') or '',
        'recipe_status': g.cfg.get('status') or ('draft' if g.cfg.get('draft') else 'playable'),
        'app': str(app_path),
        'app_found': bool(st.get('app_found')) if 'app_found' in st else app_path.exists(),
        'icon_path': app_icon_path(g),
        'work': str(g.work),
        'running_pid': running_pid(g),
        'active_profile': active_name,
        'profiles': profiles,
        'curated_choices': _choice_dicts(g, include_dev=False),
        'dev_choices': _choice_dicts(g, include_dev=True),
        'res_choices': _game_res_choices(g),
        'shadow_choices': _game_shadow_choices(g),
        'has_clouds': 'clouds' in g.shadow_mod.GROUPS,
        'has_grass_dist': 'grass' in g.shadow_mod.GROUPS,
        'has_grass': any(g.set_has_grass(s) for s in g.sets),
        'has_upscale': g.cfg.get('backend', 'nvn') == 'nvn',
        'has_fps120': has_fps120(g),
        'options': game_settings.grouped(game_settings.folded(game_settings.options(g, me), found)), 'modes': game_settings.with_custom(g, found, game_settings.values(g, profiles[active_name], me)), 'values': game_settings.values(g, profiles[active_name], me), **_shelf(g),
        'recommended': game_settings.values(g, profiles['Recommended'], me), 'original': game_settings.original(g, me),
        'status': {
            'res': _own_res(g, st),
            'shadows': str(st.get('shadows') or ''),
            'clouds': st.get('clouds'),
            'grass_dist': st.get('grass_dist'),
            'shaders': st.get('shaders'),
            'shaders_built': st.get('shaders_built', 0),
            'passes_built': st.get('passes_built', True),
            'cache_overrides': st.get('cache', {}).get('files', {}).get('albedo', 0),
            'host_found': bool(st.get('host_found')),
            'clone_made': bool(st.get('clone_made')),
            'host_wrong': st.get('host_wrong') or [],                                                    # it can still be played at 60, so this is no problem that stops it
            'problems': probs, **why_not(g, probs, None if st.get('host_found') else str(st.get('host') or '')),
        },
    }


def _broken_state(slug: str, error: Exception) -> dict:
    """A game whose state could not be read: still on the shelf, with the reason."""
    try: cfg = json.loads((REPO / 'recipes' / slug / 'game.json').read_text())
    except (OSError, ValueError): cfg = {}
    app = Path(str(cfg.get('app') or '/')).expanduser()
    return {'slug': slug, 'title': cfg.get('name') or slug, 'recipe_status': cfg.get('status') or 'draft', 'app': str(app), 'app_found': bool(cfg.get('app')) and app.exists(),
            'icon_path': None, 'hero_path': None, 'running_pid': None, 'tagline': '', 'save_note': '', 'last_played': 0,
            'options': [], 'modes': [], 'values': {}, 'recommended': {}, 'original': {}, 'status': {
                'host_found': True, 'problems': [str(error) or type(error).__name__], 'fix': '', 'details': f'{slug}\n{type(error).__name__}: {error}',
                'why': 'NXRemaster cannot read this game. Press Copy Details and report it on GitHub, from the Help menu.'}}


def dump_state_json(game_filter: str | None = None) -> dict:
    """Return full JSON-serializable state for discovered games and their launcher settings."""
    slugs = discover_games()
    if game_filter is not None:
        slugs = [s for s in slugs if s == game_filter]
    entries = []
    for slug in slugs:
        try: entries.append(_game_state(slug))
        except Exception as e:                                               # one broken recipe or game must not hide the others
            print(f'{slug}: {type(e).__name__}: {e}', file=sys.stderr)
            entries.append(_broken_state(slug, e))
    return {'repo': str(REPO), 'games': entries}


def _studio_listening(host: str = '127.0.0.1', port: int = 8765, timeout: float = 0.15) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _require_str(payload: dict, key: str) -> str:
    val = payload.get(key)
    if not isinstance(val, str) or not val.strip():
        raise nxremix.RemixError(f'missing {key}')
    return val


_BUILD_LINE = re.compile(r'^\[[\d:]+\] \[(\d+)/(\d+)\] ([^·…]+?) *(?:·|…|$)(.*)')


_BUILD_STEPS = (('extract', 'unpacking the game'), ('check', 'checking the files'), ('rewrite', 'adapting the game to your Mac'), ('shader', 'reading the graphics'),
                ('mac shaders', 'rebuilding the graphics'), ('mac host', 'building the player'), ('pipeline', 'making it start fast'),
                ('prewarm', 'making it start fast'), ('mac app', 'putting it together'))


def import_progress(line: str) -> tuple[str, float] | None:
    """(what to show, how far) from a progress line of nxnative's build script, or None for any other line."""
    if line.startswith(player_app.STEP):
        return f'Last step: {line[len(player_app.STEP):].strip()}', 0.99
    m = _BUILD_LINE.match(line)
    if not m:
        return None
    step, steps, what, rest = int(m[1]), int(m[2]), m[3].strip(), m[4]
    pct = re.search(r'(\d+)%', rest)
    done = (step - 1 + (int(pct[1]) / 100 if pct else 0)) / max(1, steps)
    words = next((w for k, w in _BUILD_STEPS if what.lower().startswith(k)), what)
    return f'Step {step} of {steps}: {words}…', min(done, 0.99)


NO_METAL = 'This macOS cannot prepare the game\'s graphics.\n\nUpdate macOS in System Settings, then try again.'      # the app that brought its own tools: macOS is the compiler


def start_problem(title: str, error: Exception) -> str:
    """Why a game did not start: what to do where that is known, else the reason as the tools gave it, under a plain first line."""
    text = str(error)
    if 'metal toolchain' in text.lower() or 'MetalToolchain' in text or 'this macOS does not' in text:
        return NO_METAL if setup_mac.bundle() else 'A part of Xcode is missing.\n\nChoose Set Up This Mac in the NXRemaster menu, then try again.'
    if text.startswith('The game is') and '\n' not in text: return text
    return f'{title} could not start.\n\n{text or type(error).__name__}'


def import_problem(lines: list[str]) -> str:
    """Why an import failed, in words that say what to do."""
    text = '\n'.join(lines)
    low = text.lower()
    last_step = next((l[len(player_app.FAILED):].strip() for l in reversed(lines) if l.startswith(player_app.FAILED)), None)
    if last_step and 'no space left' not in low:
        return last_step
    if m := re.search(r'less than (\d+) gb free', low):
        return f'Your Mac does not have enough free space for this game. It needs {m[1]} GB. Free some space and try again.'
    if not last_step and ('header key is incorrect' in low or 'prod.keys has no ' in low or 'no title key for' in low):
        return ('Your key file does not open this game, or the game file is damaged.\n\n'
                'Copy prod.keys from your Switch again, from the console the game is on, and choose it in Add Game. If that does not help, copy the game again.')
    if 'no game file in' in low:
        return 'There is no game in that folder.\n\nUse an .nsp, .xci or .nup file, or a folder with them.'
    if 'more than one game in the folder' in low:
        return 'There is more than one game in that folder.\n\nPut one game, its update and its DLC in a folder of their own.'
    if 'no base game nsp found' in low:
        return 'That is only an update or DLC.\n\nPut it in one folder with the game itself, and add the folder.'
    if 'no game package with a readable' in low or 'not a folder or a nup file' in low:
        return 'That is not a game file, or it is damaged. Copy it from your Switch again.'
    if not last_step and ('prod.keys' in low or 'no keys' in low or 'keyset' in low):
        return 'This game file is locked. It needs the key file (prod.keys) from your own Switch. Choose it in Add Game.'
    if 'no space left' in low or 'not enough space' in low or 'free space' in low:
        return 'Your Mac does not have enough free space for this game. Free some space and try again.'
    if 'metal toolchain' in low or 'metaltoolchain' in low or 'this macos does not' in low:
        return NO_METAL if setup_mac.bundle() else 'Xcode\'s Metal Toolchain is missing. In Terminal, run: xcodebuild -downloadComponent MetalToolchain'
    last = [l.strip() for l in lines if l.strip()][-3:]
    return 'The game could not be added.\n\n' + '\n'.join(last)


def _import_with_progress(cmd: list[str], progress_cb=None) -> str | None:
    """Run an import; its output stays out of ours, which is one JSON result. → what it says when it left a game as it was."""
    _notify_progress(progress_cb, 'Checking the files…', 0.0)
    tail: list[str] = []
    mine: list[subprocess.Popen] = []
    with stoppable.catching():                                              # Cancel in the app asks this program to end
        try:
            # in a group of its own: the Mac app's signal goes to this program's whole group, and a second one makes nxnative's script cut its tidying up short
            proc = stoppable.start(cmd, mine, cwd=REPO, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors='replace', start_new_session=True)
            for line in proc.stdout:
                tail = (tail + [line.rstrip()])[-60:]
                step = import_progress(line)
                if step: _notify_progress(progress_cb, *step)
            rc = proc.wait()
        except BaseException:                                               # also when the app itself is gone and nobody reads the progress
            if mine: stoppable.stop(mine[0], 3 * stoppable.GRACE)
            raise
    if rc != 0:
        raise nxremix.RemixError(import_problem(tail))
    _notify_progress(progress_cb, 'Done.', 1.0)
    return next((l[len(player_app.KEPT):].strip() for l in tail if l.startswith(player_app.KEPT)), None)


def _make_ready(slug: str, progress_cb=None) -> None:
    """After a game was added: its picture, its look and its graphics for this Mac, so that the first Play starts like every other.
    The game is there already: what fails here, or is cancelled, the first Play makes up for."""
    with stoppable.catching():
        try:
            g = nxremix.Game(slug)
            active, have = load_profiles(g)
            _apply_and_maybe_launch(g, have[active], None, launch_after=False, progress_cb=progress_cb)
            say = lambda done: _notify_progress(progress_cb, 'Last step: getting the graphics ready for your Mac…', done)
            say(0.0); g.prepare_pipelines(say)
        except stoppable.Stopped: pass
        except Exception as e: print(f'not made ready: {e}', file=sys.stderr)


def run_cli_action(payload: dict, progress_cb=None) -> dict:
    """Execute a launcher JSON action against a game recipe and return a JSON result dict."""
    if not isinstance(payload, dict):
        raise nxremix.RemixError('action payload must be a JSON object')
    op = payload.get('op')
    if not isinstance(op, str):
        raise nxremix.RemixError(f'unsupported action op: {op!r}')

    if op == 'import_game':
        source = _require_str(payload, 'source')
        src_path = Path(source).expanduser()
        if not src_path.exists():
            raise nxremix.RemixError(f'source not found: {src_path}')
        known = setup_mac.recipe_for(src_path)
        if known and not player_app.target(known[1]):                    # it may be on the shelf already: its app is replaced at the end
            g = nxremix.Game(known[0])
            if running_pid(g): raise nxremix.RemixError(f'{display_title(g)} is open.\n\nClose it first, then add it again.')
            print('NXR_STATUS: ' + json.dumps({'message': 'Checking the files…', 'game': g.name}), file=sys.stderr, flush=True)
        if known and setup_mac.without_update(known[1].get('game_version')) and setup_mac.has_update(src_path, known[1]['title_id']):
            raise nxremix.RemixError(f"This remaster is for {known[1]['game_version']}, the game without its update.\n\nAdd only the file of the game itself.")
        if known and setup_mac.lacks_update(src_path, known[1]):
            raise nxremix.RemixError(f"This remaster needs the game's {known[1]['game_version']} update.\n\nPut the update in the same folder as the game, then add the game again.")
        cmd = ['/usr/bin/nice', '-n', '10', sys.executable, str(REPO / 'tools/nxremix.py'), 'import-nsp', str(src_path)]
        name = payload.get('name')
        if isinstance(name, str) and name.strip():
            cmd += ['--name', name.strip()]
        slug = payload.get('slug')
        if isinstance(slug, str) and slug.strip():
            cmd += ['--slug', slug.strip()]
        if payload.get('dry_run'):
            cmd.append('--dry-run')
        kept = _import_with_progress(cmd, progress_cb)
        if known and not kept and not payload.get('dry_run') and not player_app.target(known[1]): _make_ready(known[0], progress_cb)
        return {'ok': True, 'message': kept or 'Game added.'}

    if op == 'open_setup':                                              # in Terminal: it asks before it installs, and Homebrew may want a password
        script = Path(tempfile.mkdtemp(prefix='nxremaster-')) / 'NXRemaster Setup.command'
        script.write_text(f'#!/bin/zsh\nclear\ncd {shlex.quote(str(REPO))}\n{shlex.quote(sys.executable)} tools/nxremix.py setup\necho; echo "You can close this window."\n')
        script.chmod(0o755); subprocess.run(['open', '-a', 'Terminal', str(script)], check=True)
        return {'ok': True, 'message': 'Setup is open in Terminal.'}
    if op == 'set_keys':
        try: setup_mac.take_keys(Path(_require_str(payload, 'source')))
        except (ValueError, OSError) as e: raise nxremix.RemixError(str(e))
        return {'ok': True, 'message': 'Key file added.'}

    g = nxremix.Game(_require_str(payload, 'game'))

    if op == 'build_host':
        pool_mb = int(payload.get('app_pool_mb', 6144))
        dry_run = bool(payload.get('dry_run', False))
        cmd = [sys.executable, str(REPO / 'tools/nxremix.py'), 'build-host', '--game', g.name, '--app-pool-mb', str(pool_mb)]
        if dry_run:
            cmd.append('--dry-run')
        if progress_cb:
            progress_cb(f'Rebuilding {pool_mb} MiB host for {g.name}…', 0.2)
        rc = subprocess.run(cmd, cwd=REPO).returncode
        if rc != 0:
            raise nxremix.RemixError(f'build-host exited with status {rc}')
        if progress_cb:
            progress_cb('Host rebuilt.', 1.0)
        return {'ok': True, 'message': f'Built {pool_mb} MiB dmhost for {g.name}.'}

    if op == 'set_options':
        chosen = payload.get('options')
        if not isinstance(chosen, dict): raise nxremix.RemixError('missing options')
        return set_options(g, chosen, bool(payload.get('reset')))
    if op == 'start':                                                   # play with the saved choices
        if player_app.spec(g): want = {'options': player_app.read_choices(g)}
        else: active, have = load_profiles(g); want = have[active]
        try: res = _apply_and_maybe_launch(g, want, None, launch_after=True, progress_cb=progress_cb)
        except Exception as e: raise nxremix.RemixError(start_problem(display_title(g), e)) from e
        res.pop('profiles', None)
        return res
    if op in ('apply', 'play'):
        want = payload.get('want')
        if not isinstance(want, dict):
            raise nxremix.RemixError('missing want settings')
        res = _apply_and_maybe_launch(g, want, payload.get('profile'), launch_after=(op == 'play'), progress_cb=progress_cb)
        res.pop('profiles', None)
        return res
    if op == 'stop':
        stopped = player_app.stop(g) if player_app.spec(g) else g.stop('nxremix')
        return {'ok': True, 'stopped': bool(stopped), 'message': 'Game closed.' if stopped else 'Game is not running.'}
    if op == 'save_profile':
        name = _require_str(payload, 'name') if 'name' in payload else ''
        want = payload.get('want')
        if not isinstance(want, dict):
            raise nxremix.RemixError('missing want settings')
        doc = save_profile(g, name, want, active=True)
        return {'ok': True, 'active': doc['active'], 'profiles': doc['profiles'], 'message': f"Saved profile \"{doc['active']}\"."}
    if op == 'delete_profile':
        name = _require_str(payload, 'name')
        doc = delete_profile(g, name)
        return {'ok': True, 'active': doc['active'], 'profiles': doc['profiles'], 'message': f'Deleted profile "{name.strip()}".'}
    if op == 'set_profile':
        name = _require_str(payload, 'name')
        if player_app.spec(g):
            _, have = load_profiles(g)
            if name in have: player_app.write_choices(g, have[name]['options'])
        doc = set_active_profile(g, name)
        return {'ok': True, 'active': doc['active'], 'profiles': doc['profiles'], 'message': f"Switched to profile \"{doc['active']}\"."}
    if op == 'open_work':
        if not g.work.exists():
            raise nxremix.RemixError(f'work folder does not exist yet: {g.work}')
        subprocess.Popen(['open', str(g.work)])
        return {'ok': True, 'message': f'Opened {g.work}'}
    if op == 'set_picture':
        set_picture(g, Path(_require_str(payload, 'source')).expanduser())
        return {'ok': True}
    if op == 'ai_prompt':
        return {'ok': True, 'text': ai_prompt(g)}
    if op == 'open_studio':
        if not _studio_listening():
            subprocess.Popen(
                [sys.executable, str(REPO / 'tools' / 'studio' / 'server.py'), '--game', g.name],
                cwd=REPO,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            deadline = time.monotonic() + 1.5
            while time.monotonic() < deadline and not _studio_listening():
                time.sleep(0.1)
        url = f'http://127.0.0.1:8765/#game={g.name}'
        if payload.get('open_browser', True):
            subprocess.Popen(['open', url])
        return {'ok': True, 'url': url, 'message': f'Opened NXRemaster Studio for {g.name}'}
    raise nxremix.RemixError(f'unsupported action op: {op!r}')


def run_gui(initial_game: str = 'fire-emblem-three-houses') -> int:
    """Start the Tkinter launcher window."""
    import tkinter as tk
    from tkinter import messagebox, simpledialog, ttk

    games = [s for s in discover_games() if not player_app.spec(nxremix.Game(s))]   # those have their choices in the Mac app
    if not games:
        print('No game recipes found under recipes/', file=sys.stderr)
        return 1
    if initial_game not in games:
        initial_game = games[0]

    game_labels: list[str] = []
    for slug in games:
        try:
            game_labels.append(display_title(nxremix.Game(slug)))
        except nxremix.RemixError:
            game_labels.append(slug)

    root = tk.Tk()
    root.title('NXRemaster')
    root.geometry('760x690')
    root.minsize(700, 650)

    style = ttk.Style()
    try:
        if 'aqua' in style.theme_names():
            style.theme_use('aqua')
    except tk.TclError:
        pass

    state: dict = {
        'game': None,
        'busy': False,
        'studio_proc': None,
        'profiles': {},
        'label_to_id': {},
        'id_to_label': {},
    }

    shell = ttk.Frame(root, padding=14)
    shell.pack(fill='both', expand=True)

    # Left Games sidebar
    sidebar = ttk.Frame(shell, width=210)
    sidebar.pack(side='left', fill='y', padx=(0, 14))
    sidebar.pack_propagate(False)

    ttk.Label(sidebar, text='Games', font=('Helvetica', 13, 'bold')).pack(anchor='w', pady=(0, 6))
    lb_games = tk.Listbox(sidebar, exportselection=False, activestyle='none', highlightthickness=1)
    for label in game_labels:
        lb_games.insert('end', label)
    init_idx = games.index(initial_game)
    lb_games.selection_set(init_idx)
    lb_games.activate(init_idx)
    lb_games.see(init_idx)
    lb_games.pack(fill='both', expand=True, pady=(0, 10))

    b_studio = ttk.Button(sidebar, text='Open Texture Studio')
    b_studio.pack(fill='x', pady=(0, 6))
    b_folder = ttk.Button(sidebar, text='Open Work Folder')
    b_folder.pack(fill='x', pady=(0, 8))
    ttk.Label(
        sidebar,
        text='Sandbox-safe: never touches real saves.',
        foreground='#666666',
        font=('Helvetica', 11),
        wraplength=196,
    ).pack(anchor='w')

    # Right Play & Customize pane
    right = ttk.Frame(shell)
    right.pack(side='left', fill='both', expand=True)

    v_game = tk.StringVar(value=initial_game)
    v_game_title = tk.StringVar(value=game_labels[init_idx])
    hdr = ttk.Frame(right)
    hdr.pack(fill='x', pady=(0, 10))
    ttk.Label(hdr, textvariable=v_game_title, font=('Helvetica', 18, 'bold')).pack(side='left')
    run_badge = ttk.Label(hdr, text='● Stopped', foreground='#888888', font=('Helvetica', 12, 'bold'))
    run_badge.pack(side='right')

    status_box = ttk.LabelFrame(right, text='Current Setup', padding=10)
    status_box.pack(fill='x', pady=(0, 10))
    v_status = tk.StringVar(value='Loading...')
    ttk.Label(status_box, textvariable=v_status, justify='left', wraplength=480).pack(anchor='w')

    prof_box = ttk.LabelFrame(right, text='Saved Profile', padding=10)
    prof_box.pack(fill='x', pady=(0, 10))
    v_profile = tk.StringVar(value='Recommended')
    c_profile = ttk.Combobox(prof_box, textvariable=v_profile, state='readonly')
    c_profile.pack(side='left', fill='x', expand=True, padx=(0, 6))
    b_save_profile = ttk.Button(prof_box, text='Save As...')
    b_save_profile.pack(side='left', padx=(0, 6))
    b_del_profile = ttk.Button(prof_box, text='Delete')
    b_del_profile.pack(side='left')

    cfg_box = ttk.LabelFrame(right, text='Graphics & Customization', padding=10)
    cfg_box.pack(fill='x', pady=(0, 12))

    v_shaders = tk.StringVar()
    v_shader_label = tk.StringVar()
    v_res = tk.StringVar()
    v_shadows = tk.StringVar()
    v_clouds = tk.BooleanVar(value=True)
    v_grass_dist = tk.BooleanVar(value=True)
    v_upscale = tk.BooleanVar()
    v_fps = tk.BooleanVar()
    v_audio = tk.BooleanVar(value=True)
    v_grass = tk.BooleanVar(value=False)
    v_dev = tk.BooleanVar(value=False)

    def add_combo(label: str, var: tk.StringVar) -> ttk.Combobox:
        row = ttk.Frame(cfg_box)
        row.pack(fill='x', pady=4)
        ttk.Label(row, text=label, width=16).pack(side='left')
        cb = ttk.Combobox(row, textvariable=var, state='readonly')
        cb.pack(side='left', fill='x', expand=True)
        return cb

    c_shaders = add_combo('Graphics Profile:', v_shader_label)
    c_res = add_combo('Render Res:', v_res)
    c_res['values'] = nxremix.RES_CHOICES
    c_shadows = add_combo('Shadow Map:', v_shadows)
    c_shadows['values'] = SHADOW_CHOICES

    chk_clouds = ttk.Checkbutton(cfg_box, text='HD Clouds (2048x2048 render target)', variable=v_clouds)
    chk_clouds.pack(anchor='w', pady=(8, 2))
    chk_grass_dist = ttk.Checkbutton(cfg_box, text='Extended Grass Draw Distance (~100m, 4x chunks)', variable=v_grass_dist)
    chk_grass_dist.pack(anchor='w', pady=2)
    chk_upscale = ttk.Checkbutton(cfg_box, text='MetalFX Upscale to 4K', variable=v_upscale)
    chk_upscale.pack(anchor='w', pady=2)
    chk_grass = ttk.Checkbutton(cfg_box, text='Experimental Shell Grass (grass presets only)', variable=v_grass)
    chk_grass.pack(anchor='w', pady=2)
    chk_fps = ttk.Checkbutton(cfg_box, text='Show Metal FPS & GPU HUD (--fps)', variable=v_fps)
    chk_fps.pack(anchor='w', pady=2)
    chk_audio = ttk.Checkbutton(cfg_box, text='Enable macOS Audio', variable=v_audio)
    chk_audio.pack(anchor='w', pady=2)
    chk_dev = ttk.Checkbutton(cfg_box, text='Show all dev presets (Advanced)', variable=v_dev)
    chk_dev.pack(anchor='w', pady=(6, 0))

    btns = ttk.Frame(right)
    btns.pack(fill='x', pady=(0, 8))
    b_play = ttk.Button(btns, text='Apply & Play')
    b_play.pack(side='left', fill='x', expand=True, padx=(0, 6))
    b_apply = ttk.Button(btns, text='Apply Only')
    b_apply.pack(side='left', padx=(0, 6))
    b_stop = ttk.Button(btns, text='Stop')
    b_stop.pack(side='left')

    v_msg = tk.StringVar(value='Ready.')
    ttk.Label(right, textvariable=v_msg, foreground='#444444', wraplength=500).pack(anchor='w', pady=(4, 0))

    def current_want() -> dict:
        return {
            'shaders': v_shaders.get(),
            'res': v_res.get(),
            'shadows': v_shadows.get(),
            'clouds': bool(v_clouds.get()),
            'grass_dist': bool(v_grass_dist.get()),
            'upscale': bool(v_upscale.get()),
            'fps': bool(v_fps.get()),
            'audio': bool(v_audio.get()),
            'grass': bool(v_grass.get()),
        }

    def profile_names_list(profiles: dict[str, dict]) -> list[str]:
        return ['Recommended'] + sorted(k for k in profiles if k != 'Recommended')

    def sync_profile_buttons():
        if state['busy'] or v_profile.get() == 'Recommended':
            b_del_profile.state(['disabled'])
        else:
            b_del_profile.state(['!disabled'])

    def sync_set_controls(*_):
        g = state['game']
        if not g:
            return
        chk_clouds.state(['!disabled'] if 'clouds' in g.shadow_mod.GROUPS else ['disabled'])
        chk_grass_dist.state(['!disabled'] if 'grass' in g.shadow_mod.GROUPS else ['disabled'])
        sh = v_shaders.get()
        if not sh:
            return
        if g.set_has_grass(sh):
            chk_grass.state(['!disabled'])
        else:
            v_grass.set(False)
            chk_grass.state(['disabled'])

    def rebuild_shader_choices(*_):
        g = state['game']
        if not g:
            return
        cur = v_shaders.get() or None
        choices = visible_shader_choices(g, include_dev=bool(v_dev.get()), current=cur)
        state['label_to_id'] = {label: sid for sid, label in choices}
        state['id_to_label'] = {sid: label for sid, label in choices}
        c_shaders['values'] = [label for _, label in choices]
        if cur and cur in state['id_to_label']:
            v_shader_label.set(state['id_to_label'][cur])
        elif choices:
            v_shaders.set(choices[0][0])
            v_shader_label.set(choices[0][1])

    def apply_prefs_to_form(g: nxremix.Game, prefs: dict):
        v_shaders.set(prefs['shaders'])
        rebuild_shader_choices()
        v_res.set(prefs['res'])
        v_shadows.set(prefs['shadows'])
        v_clouds.set(prefs['clouds'])
        v_grass_dist.set(prefs['grass_dist'])
        v_upscale.set(prefs['upscale'])
        v_fps.set(prefs['fps'])
        v_audio.set(prefs['audio'])
        v_grass.set(prefs['grass'])
        sync_set_controls()

    def on_shader_selected(*_):
        g = state['game']
        sh = state['label_to_id'].get(v_shader_label.get()) or v_shaders.get()
        v_shaders.set(sh)
        if g and sh:
            v_upscale.set(g.set_env(sh).get('DM_PRESENT_UPSCALE') == 'metalfx')
            sync_set_controls()

    def refresh_status():
        g = state['game']
        if not g:
            return
        st = g.status()
        res_txt = nxremix.tier_name(st['res'])
        cache = st['cache']
        cache_txt = f"{cache['files'].get('albedo', 0)} overrides" if cache['exists'] else 'none'
        extras = []
        if st.get('clouds') is not None:
            extras.append(f"Clouds: {st['clouds']}")
        if st.get('grass_dist') is not None:
            extras.append(f"Grass Dist: {st['grass_dist']}")
        extra_line = f"  •  {'  •  '.join(extras)}" if extras else ''
        lines = [
            f"{st['game']}",
            f"Binary: {res_txt}  •  Shadows: {st['shadows']}{extra_line}  •  Cache: {cache_txt}",
            f"Shaders: {st['shaders']} ({st['shaders_built']} built)",
        ]
        if st['problems']:
            lines.append(f"Warning: {st['problems'][0]}")
        v_status.set('\n'.join(lines))

        pid = running_pid(g)
        if pid:
            run_badge.configure(text=f'● Running (PID {pid})', foreground='#228B22')
            b_stop.state(['!disabled'])
        else:
            run_badge.configure(text='● Stopped', foreground='#888888')
            b_stop.state(['disabled'])

    def load_selected_game(*_):
        name = v_game.get()
        try:
            g = nxremix.Game(name)
        except nxremix.RemixError as e:
            messagebox.showerror('NXRemaster Error', str(e))
            return
        state['game'] = g
        title = display_title(g)
        v_game_title.set(title)
        active_name, profiles = load_profiles(g)
        state['profiles'] = profiles
        c_profile['values'] = profile_names_list(profiles)
        v_profile.set(active_name)
        apply_prefs_to_form(g, profiles[active_name])
        sync_profile_buttons()
        refresh_status()
        v_msg.set(f'Loaded {title} ({active_name}).')

    def on_game_list_select(*_):
        sel = lb_games.curselection()
        if not sel:
            return
        picked = games[sel[0]]
        if state['busy']:
            cur_name = v_game.get()
            if cur_name in games:
                lb_games.selection_clear(0, 'end')
                lb_games.selection_set(games.index(cur_name))
            return
        if picked != v_game.get() or state['game'] is None:
            v_game.set(picked)
            load_selected_game()

    def on_profile_selected(*_):
        g = state['game']
        name = v_profile.get()
        if not g or name not in state['profiles']:
            return
        try:
            set_active_profile(g, name)
        except nxremix.RemixError as exc:
            messagebox.showerror('Profile Error', str(exc))
            return
        apply_prefs_to_form(g, state['profiles'][name])
        sync_profile_buttons()
        v_msg.set(f'Switched to profile "{name}".')

    def on_save_profile_as():
        g = state['game']
        if state['busy'] or not g:
            return
        name = simpledialog.askstring('Save Profile', 'Enter profile name:', parent=root)
        if name is None:
            return
        try:
            doc = save_profile(g, name, current_want(), active=True)
        except nxremix.RemixError as exc:
            messagebox.showerror('Save Profile', str(exc))
            return
        state['profiles'] = doc['profiles']
        c_profile['values'] = profile_names_list(doc['profiles'])
        v_profile.set(doc['active'])
        sync_profile_buttons()
        v_msg.set(f"Saved profile \"{doc['active']}\".")

    def on_delete_profile():
        g = state['game']
        name = v_profile.get()
        if state['busy'] or not g or name == 'Recommended':
            return
        try:
            doc = delete_profile(g, name)
        except nxremix.RemixError as exc:
            messagebox.showerror('Delete Profile', str(exc))
            return
        state['profiles'] = doc['profiles']
        c_profile['values'] = profile_names_list(doc['profiles'])
        v_profile.set(doc['active'])
        apply_prefs_to_form(g, doc['profiles'][doc['active']])
        sync_profile_buttons()
        v_msg.set(f'Deleted profile "{name}".')

    def set_busy(flag: bool, text: str):
        state['busy'] = flag
        for w in (b_play, b_apply, c_profile, b_save_profile, c_shaders, c_res, c_shadows, chk_dev):
            w.state(['disabled'] if flag else ['!disabled'])
        lb_games.configure(state='disabled' if flag else 'normal')
        sync_profile_buttons()
        v_msg.set(text)

    def run_worker(launch_after: bool, want: dict, prof_name: str):
        g = state['game']
        try:
            res = _apply_and_maybe_launch(
                g,
                want,
                prof_name,
                launch_after=launch_after,
                progress_cb=lambda text: root.after(0, lambda t=text: v_msg.set(t)),
            )
            msg = res['message']
            updated_profiles = res.get('profiles')

            def finish():
                if updated_profiles is not None:
                    state['profiles'] = updated_profiles
                set_busy(False, msg)
                refresh_status()

            root.after(0, finish)
        except Exception as exc:
            err = str(exc)
            root.after(0, lambda: (set_busy(False, f'Error: {err}'), refresh_status(), messagebox.showerror('NXRemaster', err)))

    def on_play():
        if state['busy'] or not state['game']:
            return
        want = current_want()
        prof = v_profile.get()
        set_busy(True, 'Preparing launch...')
        threading.Thread(target=run_worker, args=(True, want, prof), daemon=True).start()

    def on_apply():
        if state['busy'] or not state['game']:
            return
        want = current_want()
        prof = v_profile.get()
        set_busy(True, 'Applying setup...')
        threading.Thread(target=run_worker, args=(False, want, prof), daemon=True).start()

    def on_stop():
        g = state['game']
        if not g:
            return
        stopped = g.stop('nxremix')
        v_msg.set('Stopped game cleanly.' if stopped else 'Game is not running.')
        refresh_status()

    def on_studio():
        g = state['game']
        if not g:
            return
        p = state['studio_proc']
        if p and p.poll() is None:
            subprocess.Popen(['open', 'http://127.0.0.1:8765/'])
            v_msg.set('Opened Texture Studio in browser.')
            return
        state['studio_proc'] = subprocess.Popen(
            [sys.executable, str(REPO / 'tools' / 'studio' / 'server.py'), '--game', g.name, '--open'],
            cwd=REPO,
        )
        v_msg.set('Started NXRemaster Studio on http://127.0.0.1:8765/')

    def on_open_work():
        g = state['game']
        if g and g.work.exists():
            subprocess.Popen(['open', str(g.work)])

    def poll():
        if state['game'] and not state['busy']:
            refresh_status()
        root.after(1500, poll)

    lb_games.bind('<<ListboxSelect>>', on_game_list_select)
    c_profile.bind('<<ComboboxSelected>>', on_profile_selected)
    b_save_profile.configure(command=on_save_profile_as)
    b_del_profile.configure(command=on_delete_profile)
    c_shaders.bind('<<ComboboxSelected>>', on_shader_selected)
    chk_dev.configure(command=rebuild_shader_choices)
    b_play.configure(command=on_play)
    b_apply.configure(command=on_apply)
    b_stop.configure(command=on_stop)
    b_studio.configure(command=on_studio)
    b_folder.configure(command=on_open_work)

    load_selected_game()
    root.after(1500, poll)
    root.mainloop()
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--game', default='fire-emblem-three-houses', help='initial recipe name')
    ap.add_argument('--dump-state', action='store_true', help='print JSON launcher state and exit')
    ap.add_argument('--cli-action', help='execute JSON launcher action and print JSON response')
    a = ap.parse_args(argv)
    setup_mac.add_brew_to_path()                                        # Play compiles shaders: with the tools the app brought, never macOS's own stand-ins for Xcode's
    if a.dump_state:
        print(json.dumps(dump_state_json()))
        return 0
    if a.cli_action is not None:
        real_stdout = sys.stdout
        def emit_progress(message: str, fraction: float | None = None) -> None:
            event: dict[str, object] = {'message': message}
            if fraction is not None:
                event['fraction'] = max(0.0, min(1.0, float(fraction)))
            print('NXR_STATUS: ' + json.dumps(event), file=sys.stderr, flush=True)
        try:
            payload = json.loads(a.cli_action)
            with contextlib.redirect_stdout(sys.stderr):
                result = run_cli_action(payload, progress_cb=emit_progress)
            print(json.dumps(result), file=real_stdout, flush=True)
            return 0
        except stoppable.Stopped:
            print(json.dumps({'ok': False, 'cancelled': True}), file=real_stdout, flush=True)
            return 1
        except Exception as exc:
            known = isinstance(exc, nxremix.RemixError) and str(exc)         # anything else was not written for a player
            print(json.dumps({'ok': False, 'error': known or f'That did not work.\n\n{type(exc).__name__}: {exc}'}), file=real_stdout, flush=True)
            return 1
    return run_gui(a.game)


if __name__ == '__main__':
    sys.exit(main())
