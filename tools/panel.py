"""The settings panel a player opens while a game runs (nxnative's DM_PANEL), and what they changed in it.

The host changes the resolution, the frame rate and the frame rate counter at once and writes them to a small file. When the game has
ended, `watch` (one small process per game started, asleep until then) saves them the way the launcher does, so the next start and the
launcher's settings show the same. It does not need the NXRemaster window.
"""
from __future__ import annotations

import os
import re
import select
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
KEYS = {'frame_rate': ('30', '60', '120'), 'fps': ('0', '1', '2'), 'auto_res': ('0', '1')}


def offered(g) -> bool:
    """Every game on the shared engine has the panel; a recipe with a host of its own says `"panel": false` (game.json `launcher`)."""
    return bool((g.cfg.get('launcher') or {}).get('panel', True))


def out_path(g) -> Path: return g.run_dir('nxremix') / 'panel.txt'


def stops(g, launcher) -> list[tuple[str, str, float]]:
    """(choice, label, share of the start size) of the sizes the panel offers; none when the game cannot change size while it runs."""
    if not launcher.live_res(g) and not launcher.live_scale(g): return []
    have = launcher._game_res_choices(g)
    return sorted(((r, '4K' if r == '4k' else r, s) for r, s in launcher.LIVE_SCALE.items() if r in have), key=lambda x: x[2])


def env(g, want: dict, launcher) -> list[str]:
    """What the host needs to show the panel for these preferences."""
    out = ['DM_PANEL=1', f'DM_PANEL_OUT={out_path(g)}', f"DM_FPS_COUNTER={int(bool(want.get('fps')))}"]
    sizes = stops(g, launcher) if launcher.live_res(g) or want.get('res') in launcher.LIVE_SCALE else []
    height = 2160 if sizes else nxremix_height(want.get('res'))
    if height: out.append(f'DM_PANEL_HEIGHT={height}')
    if sizes: out.append('DM_RENDER_SCALE_MIN=' + ('0.5' if want.get('auto_res', True) else '1'))       # the size gives way to the frame rate
    if sizes: out += ['DM_PANEL_RES=' + '|'.join(f'{label}:{share:.4f}' for _, label, share in sizes),
                      'DM_PANEL_RES_NOW=' + next((label for r, label, _ in sizes if r == want.get('res')), '')]
    return out


def nxremix_height(res) -> int:
    return 2160 if res == '4k' else int(res[:-1]) if re.fullmatch(r'\d+p', str(res)) else 0


def read(text: str) -> dict[str, str]:
    """The host's file: only keys and values the panel can write."""
    found = dict(l.split('=', 1) for l in text.splitlines() if '=' in l)
    return {k: v for k, v in found.items() if v in KEYS.get(k, ()) or k == 'res'}


def choices(g, found: dict[str, str], launcher) -> dict[str, str]:
    """The launcher options those changes stand for."""
    out = {k: found[k] for k in ('frame_rate',) if k in found}
    size = next((r for r, label, _ in stops(g, launcher) if label == found.get('res')), None)
    if size: out['res'] = size
    if 'fps' in found: out['fps'] = 'off' if found['fps'] == '0' else 'on'
    if 'auto_res' in found: out['auto_res'] = 'on' if found['auto_res'] == '1' else 'off'
    return out


def start_watch(g, pid: int) -> None:
    subprocess.Popen([sys.executable, str(Path(__file__).resolve()), g.name, str(pid)], cwd=REPO, start_new_session=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def wait_exit(pid: int) -> None:
    q = select.kqueue()
    try: q.control([select.kevent(pid, select.KQ_FILTER_PROC, select.KQ_EV_ADD | select.KQ_EV_ONESHOT, select.KQ_NOTE_EXIT)], 1, None)
    except ProcessLookupError: pass                                         # it has ended already
    finally: q.close()


def finish(g, launcher) -> None:
    """After the game has ended: keep what the player changed."""
    try: found = read(out_path(g).read_text())
    except OSError: return
    out_path(g).unlink(missing_ok=True)
    want = choices(g, found, launcher)
    if want: launcher.set_options(g, want)


def main(argv: list[str]) -> int:
    sys.path[:0] = [str(REPO), str(REPO / 'tools')]
    import launcher, nxremix
    g = nxremix.Game(argv[0]); wait_exit(int(argv[1])); finish(g, launcher)
    return 0


if __name__ == '__main__': raise SystemExit(main(sys.argv[1:]))
