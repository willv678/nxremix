"""Are a recipe's own numbers (game.json `profile` and `profile_set`) in the program that runs the game?

nxnative's host takes a game's numbers (the highest frame rate, memory sizes) from a profile, `game.tsv`. There are two kinds:

- **built**: the numbers are compiled in, from the profile the build found. A plain `make GAME=<id>` finds nxnative's own profile in
  `dm/games`, without the recipe's values, and writes the host over the right one. Only a build with DM_GAMES_DIR and DM_GAMES_FIRST=1
  *in the environment* takes the recipe's: given as arguments of make, the part of the Makefile that picks the folder does not see them.
- **reads**: a newer host reads `DM_GAME_PROFILE` at every start. nxremix.py writes that file with the recipe's values in it, so they cannot get lost.

What a built host holds is in `game_profile.h` beside it. A host that was moved has only its own words: one that stops at 60 says so
in a message that a host with fps_max 120 does not contain.
"""
from __future__ import annotations

import functools
import os
import shutil
from pathlib import Path

READS = b'DM_GAME_PROFILE\0'
STOPS_AT_60 = b'120 fps is not checked (profile fps_max)'
OTHER_NAMES = {'present_interval': 'PRESENT_DISPLAY', 'game_args': 'ARGS', 'game_env': 'ENV'}            # the rest: DM_GAME_<KEY>
WORDS = {'on': 1, 'off': 0, 'display': 1, 'ttf': 1}
NAMES = {'fps_max': 'highest frame rate', 'fps_target': 'usual frame rate', 'app_pool': 'memory for the game', 'mem_reserve': 'memory set aside'}


def wanted(cfg: dict) -> dict[str, str]:
    return {**(cfg.get('profile') or {}), **(cfg.get('profile_set') or {})}


def _value(v):
    v = str(v).strip().strip('"')
    if v in WORDS: return WORDS[v]
    try: return int(v.removesuffix('ull'), 0)
    except ValueError: return v


@functools.lru_cache(maxsize=64)
def _words(path: str, mtime: int, size: int) -> tuple[bool, bool]:
    data = Path(path).read_bytes()
    return READS in data, STOPS_AT_60 in data


def reads_profile(host: Path) -> bool:
    s = host.stat(); return _words(str(host), s.st_mtime_ns, s.st_size)[0]


def built_with(host: Path) -> dict[str, object] | None:
    """The numbers compiled into a host, by the names in game_profile.h; None when nothing tells."""
    s = host.stat(); _, stops = _words(str(host), s.st_mtime_ns, s.st_size)
    h, out = host.parent / 'game_profile.h', {}
    # a header written after the host belongs to a build that did not finish
    if h.is_file() and h.stat().st_mtime_ns <= s.st_mtime_ns:
        for l in h.read_text(errors='replace').splitlines():
            p = l.split(None, 2)
            if len(p) == 3 and p[0] == '#define' and p[1].startswith('DM_GAME_'): out[p[1][8:]] = _value(p[2])
    if stops and int(out.get('FPS_MAX', 120)) >= 120: out['FPS_MAX'] = 60                                # what the program itself says counts
    return out or None


def differences(cfg: dict, host: Path) -> list[tuple[str, str, str]]:
    """[(key, the recipe's value, the host's)]. Empty when they agree, when the host reads them at the start, or when nothing tells."""
    want = wanted(cfg)
    if not want or not host.is_file() or reads_profile(host): return []
    have = built_with(host) or {}; out = []
    for k, v in want.items():
        name = OTHER_NAMES.get(k, k.upper())
        if name in have and _value(v) != have[name]: out.append((k, str(v), str(have[name])))
        elif 'ID' in have and name not in have: out.append((k, str(v), 'not set'))                       # the header is there and does not name it
    return out


def refuses_120(cfg: dict, host: Path) -> bool:
    return any(k == 'fps_max' and _value(v) >= 120 for k, v, _ in differences(cfg, host))


def tree_of(host: Path, title: str) -> Path | None:
    """The nxnative checkout a host was built in and can be built in again: <tree>/dm/host/gen/<title>/dmhost."""
    p = host.parts
    if len(p) < 6 or p[-5:] != ('dm', 'host', 'gen', title, 'dmhost'): return None
    tree = Path(*p[:-5])
    return tree if (tree / 'dm/host/Makefile').is_file() else None


def words(cfg: dict, host: Path, name: str) -> list[str]:
    """What is wrong and what to do, one sentence each; nothing when nothing is wrong."""
    diff = differences(cfg, host)
    if not diff: return []
    said = '; '.join(f'{NAMES.get(k, k)} ({k}) is {have}, the recipe needs {want}' for k, want, have in diff)
    out = [f'The program that runs this game was built without this recipe\'s settings: {said}.']
    if refuses_120(cfg, host): out.append('It stays at 60 fps when 120 is chosen.')
    if tree_of(host, cfg['title_id']): out.append(f'Build it again with the right ones: python3 tools/nxremix.py build-host --game {name} --recipe-profile')
    else: out.append('Add the game again to build it with the right ones (import-nsp).')
    return out


# ---- building ----------------------------------------------------------------------------------
def make_host(tree: Path, title: str, root: Path | None, args=()) -> tuple[list[str], dict[str, str]]:
    """The command that builds a game's host and its environment. root: the folder with the profile to use (<root>/<title>/game.tsv)."""
    env = {k: v for k, v in os.environ.items() if k not in ('DM_GAMES_DIR', 'DM_GAMES_FIRST')}
    if root: env.update(DM_GAMES_DIR=str(root), DM_GAMES_FIRST='1')
    return ['make', '-C', str(tree / 'dm/host'), f'GAME={title}', *args, 'dmhost'], env


def merge(text: str, values: dict) -> str:
    """A game profile with these keys set: its line changed where it has one, a line added where not."""
    left, out = dict(values), []
    for l in text.splitlines():
        k = l.split('\t')[0]
        out.append(f'{k}\t{left.pop(k)}' if k in left else l)
    return '\n'.join(out + [f'{k}\t{v}' for k, v in left.items()]) + '\n'


def source_of(cfg: dict, build: Path, tree: Path) -> Path | None:
    """The profile a game was built from: the one its own build wrote, else nxnative's."""
    return next((d for d in (build / 'profile' / cfg['title_id'], tree / 'dm/games' / cfg['title_id']) if (d / 'game.tsv').is_file()), None)


def write_copy(source: Path, root: Path, title: str, values: dict) -> Path:
    """<root>/<title>: the profile with the recipe's values in it. The source is not changed. → root"""
    out = root / title
    if out.exists(): shutil.rmtree(out)
    shutil.copytree(source, out)
    f = out / 'game.tsv'; f.write_text(merge(f.read_text(), values))
    return root
