#!/usr/bin/env python3
"""Tiny desktop launcher UI for NXRemix (and macOS .app shortcut builder).

  python3 tools/launcher.py [--game fire-emblem-three-houses]
  python3 tools/launcher.py --install-app [--app-dir ~/Applications]

Presents a small window to choose shader preset, resolution, shadow map, MetalFX upscale,
Metal FPS HUD, audio, and shell grass, then applies changes (only when needed) and runs
or stops the game safely using the sandbox copy of the seed save. Never writes inside the
installed .app, real save folder, or this repository.
"""
from __future__ import annotations

import argparse
import json
import os
import plistlib
import shlex
import subprocess
import sys
import threading
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / 'tools'))

import nxremix  # noqa: E402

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
    ('phase6_fast_1440p', 'Remastered — Recommended (Fast 1440p)'),
    ('phase6h', 'Remastered — High Quality GI'),
    ('phase6_fast_water', 'Remastered — Water & Sky'),
    ('phase6g_fast', 'Remastered — Shell Grass (Phase 6G Fast)'),
    ('phase5g', 'Remastered — Shell Grass (Phase 5G)'),
    ('phase5', 'Remastered — Balanced (Lighter GPU)'),
    ('stock', 'Original (Stock Switch Look)'),
)
SHADOW_CHOICES = ('4096', '2048', '1024')
APP_NAME = 'NXRemix Launcher.app'
_BOOL_PREF_KEYS = ('clouds', 'grass_dist', 'upscale', 'fps', 'audio', 'grass')
_UNBUILT_SUFFIX = ' [unbuilt — needs Metal Toolchain]'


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
    if not g.sets.get(set_name):
        return True
    sdir = g.set_dir(set_name)
    if not (sdir / 'built.json').is_file():
        return False
    msl_dir = sdir / 'msl' / f'b-{g.chain}'
    return msl_dir.is_dir() and any(msl_dir.glob('*.metallib'))


def visible_shader_choices(
    g: nxremix.Game,
    include_dev: bool = False,
    current: str | None = None,
) -> list[tuple[str, str]]:
    """Return [(set_id, display_label), ...] filtered to curated presets unless include_dev is True."""
    curated = [(sid, label) for sid, label in CURATED_PROFILES if sid in g.sets]
    if include_dev:
        curated_ids = {sid for sid, _ in curated}
        items = curated + [(s, s) for s in ordered_sets(g.sets) if s not in curated_ids]
    else:
        items = list(curated)
        if current and current in g.sets and all(sid != current for sid, _ in items):
            items.append((current, f'{current} (Active custom preset)'))
        if not items:
            items = [(s, s) for s in ordered_sets(g.sets)]
    return [
        (sid, label if is_set_built(g, sid) else f'{label}{_UNBUILT_SUFFIX}')
        for sid, label in items
    ]


def _res_label(res) -> str:
    if not res:
        return '1080p'
    name = nxremix.tier_name(res)
    if name in nxremix.RES_CHOICES:
        return name
    if tuple(res) == (1920, 1080):
        return '1080p'
    return '1440p'


def normalize_prefs(g: nxremix.Game, raw: dict, fallback: dict) -> dict:
    """Validate raw launcher preferences against recipe options and fallback defaults."""
    out = dict(fallback)
    if not isinstance(raw, dict):
        return out
    sh = raw.get('shaders')
    if isinstance(sh, str) and sh in g.sets:
        out['shaders'] = sh
    res = raw.get('res')
    if isinstance(res, str) and res in nxremix.RES_CHOICES:
        out['res'] = res
    shadows = raw.get('shadows')
    if isinstance(shadows, str) and shadows in SHADOW_CHOICES:
        out['shadows'] = shadows
    for k in _BOOL_PREF_KEYS:
        v = raw.get(k)
        if isinstance(v, bool):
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
        'res': _res_label(st['res']),
        'shadows': str(st['shadows'] or g.cfg['shadows']['stock']),
        'clouds': (st.get('clouds') == 2048) if st.get('clouds') is not None else has_clouds,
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
    candidates = [sid for sid, _ in CURATED_PROFILES if sid in g.sets] + ordered_sets(g.sets)
    for sid in candidates:
        if g.sets.get(sid) and is_set_built(g, sid):
            return sid
    if 'phase6_fast_1440p' in g.sets:
        return 'phase6_fast_1440p'
    return ordered_sets(g.sets)[0]


def recommended_profile(g: nxremix.Game) -> dict:
    """Return normalized default settings favoring the recommended built preset."""
    st = g.status()
    set_name = _pick_recommended_set(g)
    set_env = g.set_env(set_name)
    groups = g.shadow_mod.GROUPS
    stock_shadow = str(g.cfg['shadows']['stock'])
    raw = {
        'shaders': set_name,
        'res': _res_label(st.get('res')),
        'shadows': str(st.get('shadows') or stock_shadow),
        'clouds': ('clouds' in groups) and (st.get('clouds') != 768),
        'grass_dist': ('grass' in groups) and (st.get('grass_dist') != 'stock'),
        'upscale': set_env.get('DM_PRESENT_UPSCALE') == 'metalfx',
        'fps': False,
        'audio': True,
        'grass': False,
    }
    fallback = {**raw, 'shadows': stock_shadow if stock_shadow in SHADOW_CHOICES else SHADOW_CHOICES[0]}
    return normalize_prefs(g, raw, fallback)


def _write_profiles_doc(g: nxremix.Game, active: str, profiles: dict[str, dict]) -> dict:
    target = g.guard(profiles_path(g))
    target.parent.mkdir(parents=True, exist_ok=True)
    doc = {'active': active, 'profiles': profiles}
    nxremix.write_atomic(target, (json.dumps(doc, indent=1, sort_keys=True) + '\n').encode())
    return doc


def load_profiles(g: nxremix.Game) -> tuple[str, dict[str, dict]]:
    """Load per-game named profiles, seeding and normalizing 'Recommended'."""
    rec = recommended_profile(g)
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
    profiles: dict[str, dict] = {'Recommended': rec}
    for name, val in raw_profiles.items():
        if isinstance(name, str) and name.strip() and isinstance(val, dict):
            profiles[name.strip()] = normalize_prefs(g, val, rec)

    active = raw_doc.get('active')
    if not isinstance(active, str) or active not in profiles:
        active = 'Recommended'
    return active, profiles


def save_profile(g: nxremix.Game, name: str, prefs: dict, active: bool = True) -> dict:
    """Save or update a named profile in <work>/launcher_profiles.json."""
    clean = name.strip()
    if not clean:
        raise nxremix.RemixError('profile name cannot be empty')
    g.guard(profiles_path(g))
    cur_active, profiles = load_profiles(g)
    profiles[clean] = normalize_prefs(g, prefs, recommended_profile(g))
    return _write_profiles_doc(g, clean if active else cur_active, profiles)


def delete_profile(g: nxremix.Game, name: str) -> dict:
    """Delete a saved profile by name, refusing to delete 'Recommended'."""
    clean = name.strip()
    if clean == 'Recommended':
        raise nxremix.RemixError("cannot delete the 'Recommended' profile")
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
    cur_shadows = str(status.get('shadows') or '')
    binary_dirty = (not status.get('clone_made')) or cur_res != want['res'] or cur_shadows != str(want['shadows'])
    if game is None or 'clouds' in game.shadow_mod.GROUPS:
        want_clouds = 2048 if want.get('clouds', True) else 768
        if status.get('clouds') is not None and status.get('clouds') != want_clouds:
            binary_dirty = True
    if game is None or 'grass' in game.shadow_mod.GROUPS:
        want_gd = 'far' if want.get('grass_dist', True) else 'stock'
        if status.get('grass_dist') is not None and status.get('grass_dist') != want_gd:
            binary_dirty = True
    shaders_dirty = status.get('shaders') != want['shaders']
    if not shaders_dirty and status.get('shader_patches') and not status.get('shaders_built'):
        shaders_dirty = True
    return {'binary': binary_dirty, 'shaders': shaders_dirty}


def build_run_kwargs(g: nxremix.Game, want: dict) -> dict:
    """Convert launcher preferences into Game.run / Game.run_plan keyword arguments."""
    shaders = want['shaders']
    upscale = 'metalfx' if want.get('upscale') else 'off'
    return {
        'window': True,
        'fps': bool(want.get('fps')),
        'mute': not bool(want.get('audio', True)),
        'grass': bool(want.get('grass')) and g.set_has_grass(shaders),
        'extra_env': [f'DM_PRESENT_UPSCALE={upscale}'],
    }


def running_pid(g: nxremix.Game, run_name: str = 'nxremix') -> int | None:
    """Return PID of an active nxremix run, or None if not running."""
    pid_file = g.run_dir(run_name) / 'pid'
    if not pid_file.is_file():
        return None
    try:
        pid = int(pid_file.read_text().strip())
    except ValueError:
        return None
    return pid if nxremix.alive(pid) else None


def install_app_bundle(app_dir: Path | None = None, python_exe: Path | None = None,
                       game: str = 'fire-emblem-three-houses') -> Path:
    """Create a double-clickable macOS .app bundle outside the repo that launches tools/launcher.py."""
    base = Path(app_dir or Path.home() / 'Applications').expanduser().resolve()
    if base == REPO or REPO in base.parents:
        raise nxremix.RemixError(f'refusing to create app bundle inside repository: {base}')
    real_data = nxremix.REAL_DATA.resolve()
    if base == real_data or real_data in base.parents:
        raise nxremix.RemixError(f'refusing to create app bundle inside real save directory: {base}')
    py = Path(python_exe or sys.executable).resolve()
    bundle = base / APP_NAME
    macos_dir = bundle / 'Contents' / 'MacOS'
    res_dir = bundle / 'Contents' / 'Resources'
    macos_dir.mkdir(parents=True, exist_ok=True)
    res_dir.mkdir(parents=True, exist_ok=True)

    plist = {
        'CFBundleDevelopmentRegion': 'en',
        'CFBundleExecutable': 'NXRemixLauncher',
        'CFBundleIdentifier': 'com.nxremix.launcher',
        'CFBundleInfoDictionaryVersion': '6.0',
        'CFBundleName': 'NXRemix Launcher',
        'CFBundleDisplayName': 'NXRemix Launcher',
        'CFBundlePackageType': 'APPL',
        'CFBundleShortVersionString': '1.0',
        'CFBundleVersion': '1',
        'LSMinimumSystemVersion': '13.0',
        'NSHighResolutionCapable': True,
    }
    with open(bundle / 'Contents' / 'Info.plist', 'wb') as f:
        plistlib.dump(plist, f)

    script = (
        '#!/bin/zsh\n'
        'export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"\n'
        f'cd {shlex.quote(str(REPO))}\n'
        f'exec {shlex.quote(str(py))} {shlex.quote(str(REPO / "tools" / "launcher.py"))} '
        f'--game {shlex.quote(game)} "$@"\n'
    )
    exe = macos_dir / 'NXRemixLauncher'
    exe.write_text(script)
    exe.chmod(0o755)
    return bundle


def run_gui(initial_game: str = 'fire-emblem-three-houses') -> int:
    """Start the Tkinter launcher window."""
    import tkinter as tk
    from tkinter import messagebox, simpledialog, ttk

    games = discover_games()
    if not games:
        print('No game recipes found under recipes/', file=sys.stderr)
        return 1
    if initial_game not in games:
        initial_game = games[0]

    root = tk.Tk()
    root.title('NXRemix Launcher')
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
    for name in games:
        lb_games.insert('end', name)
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
    hdr = ttk.Frame(right)
    hdr.pack(fill='x', pady=(0, 10))
    ttk.Label(hdr, textvariable=v_game, font=('Helvetica', 18, 'bold')).pack(side='left')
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
            messagebox.showerror('NXRemix Error', str(e))
            return
        state['game'] = g
        active_name, profiles = load_profiles(g)
        state['profiles'] = profiles
        c_profile['values'] = profile_names_list(profiles)
        v_profile.set(active_name)
        apply_prefs_to_form(g, profiles[active_name])
        sync_profile_buttons()
        refresh_status()
        v_msg.set(f'Loaded {name} ({active_name}).')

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
            save_prefs(g, want)
            updated_profiles = None
            if prof_name and prof_name != 'Recommended':
                updated_profiles = save_profile(g, prof_name, want, active=True)['profiles']
            need = needs_apply(g.status(), want, g)
            if need['binary']:
                root.after(0, lambda: v_msg.set(f"Applying {want['res']} / shadows {want['shadows']}..."))
                clouds_arg = (2048 if want['clouds'] else 768) if 'clouds' in g.shadow_mod.GROUPS else None
                gd_arg = ('far' if want['grass_dist'] else 'stock') if 'grass' in g.shadow_mod.GROUPS else None
                g.apply_binary(want['res'], int(want['shadows']), clouds=clouds_arg, grass_dist=gd_arg)
            if need['shaders']:
                root.after(0, lambda: v_msg.set(f"Building/applying shader set `{want['shaders']}`..."))
                g.apply_shaders(want['shaders'])
            if launch_after:
                if running_pid(g):
                    raise nxremix.RemixError('Game is already running (use Stop first).')
                root.after(0, lambda: v_msg.set(f"Starting {g.name}..."))
                pid = g.run(name='nxremix', **build_run_kwargs(g, want))
                msg = f"Started PID {pid} ({want['shaders']}, {want['res']})."
            else:
                msg = f"Applied `{want['shaders']}` at {want['res']} (shadows {want['shadows']})."

            def finish():
                if updated_profiles is not None:
                    state['profiles'] = updated_profiles
                set_busy(False, msg)
                refresh_status()

            root.after(0, finish)
        except Exception as exc:
            err = str(exc)
            root.after(0, lambda: (set_busy(False, f'Error: {err}'), refresh_status(), messagebox.showerror('NXRemix', err)))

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
        v_msg.set('Started NXRemix Studio on http://127.0.0.1:8765/')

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
    ap.add_argument('--install-app', action='store_true', help='create ~/Applications/NXRemix Launcher.app')
    ap.add_argument('--app-dir', type=Path, help='target folder for --install-app (default ~/Applications)')
    a = ap.parse_args(argv)
    if a.install_app:
        bundle = install_app_bundle(a.app_dir, game=a.game)
        print(f'installed {bundle}')
        return 0
    return run_gui(a.game)


if __name__ == '__main__':
    sys.exit(main())
