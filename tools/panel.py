"""The settings panel a player opens while a game runs (nxnative's DM_PANEL), and what they changed in it.

The host changes the frame rate, HDR and the frame rate counter at once and writes them to a small file. A mode needs a restart: the
host writes it down, closes the game, and `watch` (one small process per game started, asleep until the game ends) saves the choices
the way the launcher does and starts the game again. It does not need the NXRemaster window.
"""
from __future__ import annotations

import os
import select
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
KEYS = {'frame_rate': ('30', '60'), 'hdr': ('0', '1'), 'fps': ('0', '1')}


def offered(g) -> bool:
    """The recipe's host has the panel (game.json `launcher.panel`)."""
    return bool((g.cfg.get('launcher') or {}).get('panel'))


def out_path(g) -> Path: return g.run_dir('nxremix') / 'panel.txt'


def detail(mode: dict, options: list[dict]) -> str:
    """'4K@30', as under the launcher's own mode button."""
    names = {o['id']: {c['id']: c['label'] for c in o['choices']} for o in options}
    v = mode['values']; rate = ''.join(c for c in names.get('frame_rate', {}).get(v.get('frame_rate'), '') if c.isdigit())
    return '@'.join(x for x in (names.get('res', {}).get(v.get('res')), rate) if x)


def env(g, want: dict, launcher) -> list[str]:
    """What the host needs to show the panel for these preferences."""
    gs = launcher.game_settings
    now, opts = gs.values(g, want, launcher), gs.options(g, launcher)
    modes = gs.with_custom(g, gs.modes(g, launcher), now)
    chosen = next((m['id'] for m in modes if m['values'] == {k: now.get(k) for k in m['values']}), '')
    return ['DM_PANEL=1', f'DM_PANEL_OUT={out_path(g)}', 'DM_PANEL_MODES=' + '|'.join(f"{m['id']}:{m['label']}:{detail(m, opts)}" for m in modes),
            f'DM_PANEL_MODE={chosen}', f"DM_FPS_COUNTER={int(bool(want.get('fps')))}"]


def read(text: str) -> dict[str, str]:
    """The host's file: only keys and values the panel can write."""
    found = dict(l.split('=', 1) for l in text.splitlines() if '=' in l)
    return {k: v for k, v in found.items() if v in KEYS.get(k, ()) or k == 'mode' or (k, v) == ('restart', '1')}


def choices(g, found: dict[str, str], launcher) -> dict[str, str]:
    """The launcher options those changes stand for; a mode is all of its settings."""
    gs = launcher.game_settings; now = gs.values(g, launcher.load_profiles(g)[1][launcher.load_profiles(g)[0]], launcher)
    out = next((dict(m['values']) for m in gs.with_custom(g, gs.modes(g, launcher), now) if m['id'] == found.get('mode')), {})
    if not out and 'frame_rate' in found: out['frame_rate'] = found['frame_rate']
    return out | {k: 'on' if found[k] == '1' else 'off' for k in ('hdr', 'fps') if k in found}


def start_watch(g, pid: int) -> None:
    subprocess.Popen([sys.executable, str(Path(__file__).resolve()), g.name, str(pid)], cwd=REPO, start_new_session=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def wait_exit(pid: int) -> None:
    q = select.kqueue()
    try: q.control([select.kevent(pid, select.KQ_FILTER_PROC, select.KQ_EV_ADD | select.KQ_EV_ONESHOT, select.KQ_NOTE_EXIT)], 1, None)
    except ProcessLookupError: pass                                         # it has ended already
    finally: q.close()


def finish(g, launcher) -> bool:
    """After the game has ended: keep what the player changed. Returns whether they asked for a restart."""
    try: found = read(out_path(g).read_text())
    except OSError: return False
    out_path(g).unlink(missing_ok=True)
    want = choices(g, found, launcher)
    if want: launcher.set_options(g, want)
    return 'restart' in found


def main(argv: list[str]) -> int:
    sys.path[:0] = [str(REPO), str(REPO / 'tools')]
    import launcher, nxremix
    g = nxremix.Game(argv[0]); wait_exit(int(argv[1]))
    if not finish(g, launcher): return 0
    try: launcher.run_cli_action({'op': 'start', 'game': g.name})
    except Exception as e:
        subprocess.run(['osascript', '-e', 'on run a', '-e', 'display alert "The game could not start again" message (item 1 of a)', '-e', 'end run', str(e) or type(e).__name__], check=False)
        return 1
    return 0


if __name__ == '__main__': raise SystemExit(main(sys.argv[1:]))
