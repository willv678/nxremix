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
SHADOW_CHOICES = ('4096', '2048', '1024')
APP_NAME = 'NXRemix Launcher.app'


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


def _res_label(res) -> str:
    if not res:
        return '1080p'
    name = nxremix.tier_name(res)
    if name in nxremix.RES_CHOICES:
        return name
    if tuple(res) == (1920, 1080):
        return '1080p'
    return '1440p'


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
    saved = load_prefs(g)
    for k, v in saved.items():
        if k in base and type(v) is type(base[k]):
            if k == 'shaders' and v not in g.sets:
                continue
            if k == 'res' and v not in nxremix.RES_CHOICES:
                continue
            if k == 'shadows' and v not in SHADOW_CHOICES:
                continue
            base[k] = v
    return base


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
    from tkinter import messagebox, ttk

    games = discover_games()
    if not games:
        print('No game recipes found under recipes/', file=sys.stderr)
        return 1
    if initial_game not in games:
        initial_game = games[0]

    root = tk.Tk()
    root.title('NXRemix Launcher')
    root.geometry('490x665')
    root.minsize(460, 650)

    style = ttk.Style()
    try:
        if 'aqua' in style.theme_names():
            style.theme_use('aqua')
    except tk.TclError:
        pass

    state: dict = {'game': None, 'busy': False, 'studio_proc': None}

    main = ttk.Frame(root, padding=16)
    main.pack(fill='both', expand=True)

    # Header
    hdr = ttk.Frame(main)
    hdr.pack(fill='x', pady=(0, 10))
    ttk.Label(hdr, text='NXRemix Launcher', font=('Helvetica', 18, 'bold')).pack(side='left')
    run_badge = ttk.Label(hdr, text='● Stopped', foreground='#888888', font=('Helvetica', 12, 'bold'))
    run_badge.pack(side='right')

    # Game picker
    game_row = ttk.Frame(main)
    game_row.pack(fill='x', pady=(0, 10))
    ttk.Label(game_row, text='Game:', width=14).pack(side='left')
    v_game = tk.StringVar(value=initial_game)
    c_game = ttk.Combobox(game_row, textvariable=v_game, values=games, state='readonly')
    c_game.pack(side='left', fill='x', expand=True)

    # Active status card
    status_box = ttk.LabelFrame(main, text='Current Setup', padding=10)
    status_box.pack(fill='x', pady=(0, 10))
    v_status = tk.StringVar(value='Loading...')
    ttk.Label(status_box, textvariable=v_status, justify='left', wraplength=420).pack(anchor='w')

    # Settings card
    cfg_box = ttk.LabelFrame(main, text='Launch Settings', padding=10)
    cfg_box.pack(fill='x', pady=(0, 12))

    v_shaders = tk.StringVar()
    v_res = tk.StringVar()
    v_shadows = tk.StringVar()
    v_clouds = tk.BooleanVar(value=True)
    v_grass_dist = tk.BooleanVar(value=True)
    v_upscale = tk.BooleanVar()
    v_fps = tk.BooleanVar()
    v_audio = tk.BooleanVar(value=True)
    v_grass = tk.BooleanVar(value=False)

    def add_combo(label: str, var: tk.StringVar):
        row = ttk.Frame(cfg_box)
        row.pack(fill='x', pady=4)
        ttk.Label(row, text=label, width=16).pack(side='left')
        cb = ttk.Combobox(row, textvariable=var, state='readonly')
        cb.pack(side='left', fill='x', expand=True)
        return cb

    c_shaders = add_combo('Shader Preset:', v_shaders)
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
    chk_fps = ttk.Checkbutton(cfg_box, text='Show Metal FPS & GPU HUD (--fps)', variable=v_fps)
    chk_fps.pack(anchor='w', pady=2)
    chk_audio = ttk.Checkbutton(cfg_box, text='Enable macOS Audio', variable=v_audio)
    chk_audio.pack(anchor='w', pady=2)
    chk_grass = ttk.Checkbutton(cfg_box, text='Experimental Shell Grass (grass presets only)', variable=v_grass)
    chk_grass.pack(anchor='w', pady=2)

    ttk.Label(
        cfg_box,
        text='Uses sandbox seed save copy — never modifies your real save.',
        foreground='#666666',
        font=('Helvetica', 11),
    ).pack(anchor='w', pady=(6, 0))

    # Action buttons
    btns = ttk.Frame(main)
    btns.pack(fill='x', pady=(0, 10))
    b_play = ttk.Button(btns, text='Apply & Play')
    b_play.pack(side='left', fill='x', expand=True, padx=(0, 6))
    b_apply = ttk.Button(btns, text='Apply Only')
    b_apply.pack(side='left', padx=(0, 6))
    b_stop = ttk.Button(btns, text='Stop')
    b_stop.pack(side='left')

    tools_row = ttk.Frame(main)
    tools_row.pack(fill='x', pady=(0, 8))
    b_studio = ttk.Button(tools_row, text='Open Texture Studio')
    b_studio.pack(side='left', fill='x', expand=True, padx=(0, 6))
    b_folder = ttk.Button(tools_row, text='Open Work Folder')
    b_folder.pack(side='left', fill='x', expand=True)

    v_msg = tk.StringVar(value='Ready.')
    ttk.Label(main, textvariable=v_msg, foreground='#444444', wraplength=440).pack(anchor='w', pady=(4, 0))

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

    def on_shader_selected(*_):
        g = state['game']
        sh = v_shaders.get()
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
        try:
            g = nxremix.Game(v_game.get())
        except nxremix.RemixError as e:
            messagebox.showerror('NXRemix Error', str(e))
            return
        state['game'] = g
        c_shaders['values'] = ordered_sets(g.sets)
        prefs = default_prefs(g)
        v_shaders.set(prefs['shaders'])
        v_res.set(prefs['res'])
        v_shadows.set(prefs['shadows'])
        v_clouds.set(prefs['clouds'])
        v_grass_dist.set(prefs['grass_dist'])
        v_upscale.set(prefs['upscale'])
        v_fps.set(prefs['fps'])
        v_audio.set(prefs['audio'])
        v_grass.set(prefs['grass'])
        sync_set_controls()
        refresh_status()
        v_msg.set(f'Loaded {v_game.get()}.')

    def set_busy(flag: bool, text: str):
        state['busy'] = flag
        for w in (b_play, b_apply, c_game, c_shaders, c_res, c_shadows):
            w.state(['disabled'] if flag else ['!disabled'])
        v_msg.set(text)

    def run_worker(launch_after: bool):
        g = state['game']
        want = current_want()
        try:
            save_prefs(g, want)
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
            root.after(0, lambda: (set_busy(False, msg), refresh_status()))
        except Exception as exc:
            err = str(exc)
            root.after(0, lambda: (set_busy(False, f'Error: {err}'), refresh_status(), messagebox.showerror('NXRemix', err)))

    def on_play():
        if state['busy'] or not state['game']:
            return
        set_busy(True, 'Preparing launch...')
        threading.Thread(target=run_worker, args=(True,), daemon=True).start()

    def on_apply():
        if state['busy'] or not state['game']:
            return
        set_busy(True, 'Applying setup...')
        threading.Thread(target=run_worker, args=(False,), daemon=True).start()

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

    c_game.bind('<<ComboboxSelected>>', load_selected_game)
    c_shaders.bind('<<ComboboxSelected>>', on_shader_selected)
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
