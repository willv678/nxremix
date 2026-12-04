#!/usr/bin/env python3
"""Patch a game's internal render resolution in a work-folder clone of its `main.patched.bin`.

  python3 -m core.res_scaler --tiers                          sizes and memory per tier
  python3 -m core.res_scaler --table 1440p [--groups ...]     the patch as a table (stdout)
  python3 -m core.res_scaler <main.patched.bin> --status      what every site holds now
  python3 -m core.res_scaler <main.patched.bin> --res 1440p   apply (also 1800p, 2160p, 4k, 2560x1440)
  python3 -m core.res_scaler <main.patched.bin> --revert      back to stock, byte for byte

--res 1080p is the same as --revert. --groups picks groups (comma separated; default: the profile's
default set), --with adds one (for example --with text), --dry-run plans without writing.
Never point this at the installed app or nxnative's build folder: clone `Resources/dm` first.
"""
import argparse, sys
from pathlib import Path

from . import patcher
from .games import PROFILES
from .tiers import NAMED, parse_resolution


def tiers_text(profile) -> str:
    rows = ['tier\tsize\tpool A\tpool B\tmain heap\tregion 1\tadded MB\tDM_APP_POOL_MB\tnote']
    for name in ('1080p', '1152p', '1440p', '1800p', '2160p'):
        w, h = NAMED[name]
        m = patcher.target_for(profile, w, h).memory
        s = m.sizes
        if m.app_pool_mb is None: pool, note = 'unset', 'stock'
        elif m.app_pool_verified: pool, note = str(m.app_pool_mb), f'run live; computed floor {m.app_pool_floor_mb}, not yet tried'
        else: pool, note = str(m.app_pool_mb), 'computed, not yet run'
        rows.append(f'{name}\t{w}x{h}\t{s["pool_a"]:#x}\t{s["pool_b"]:#x}\t{s["main_heap"]:#x}\t{s["region1"]:#x}\t{m.growth_mb}\t{pool}\t{note}')
    return '\n'.join(rows)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('path', nargs='?')
    ap.add_argument('--game', default='fe3h', choices=sorted(PROFILES))
    ap.add_argument('--res'); ap.add_argument('--table'); ap.add_argument('--groups'); ap.add_argument('--with', dest='extra', action='append', default=[])
    ap.add_argument('--status', action='store_true'); ap.add_argument('--revert', action='store_true')
    ap.add_argument('--tiers', action='store_true'); ap.add_argument('--dry-run', action='store_true')
    a = ap.parse_args(argv)
    profile = PROFILES[a.game]
    groups = tuple(a.groups.split(',')) if a.groups else profile.default_groups
    groups += tuple(g for g in a.extra if g not in groups)
    try:
        if a.tiers:
            print(tiers_text(profile)); return 0
        if a.table:
            print(patcher.table(profile, patcher.target_for(profile, *parse_resolution(a.table)), groups), end=''); return 0
        if not a.path: ap.error('give the path of a main.patched.bin clone')
        path = Path(a.path).expanduser()
        if a.status or not (a.res or a.revert):
            data = path.read_bytes()
            print('\n'.join(patcher.describe(profile, data)))
            print('groups: ' + ', '.join(f'{g}={s}' for g, s in patcher.summary(profile, data).items()))
            return 0
        if a.revert:
            target, groups = None, (tuple(a.groups.split(',')) if a.groups else tuple(profile.groups))
        else:
            target = patcher.target_for(profile, *parse_resolution(a.res))
    except ValueError as e:
        print(f'error: {e}', file=sys.stderr); return 2
    n, problems = patcher.patch_file(profile, path, target, groups, a.dry_run)
    if problems:
        print('nothing changed:\n  ' + '\n  '.join(problems), file=sys.stderr); return 1
    verb = 'would write' if a.dry_run else 'written'
    print(f'{n} word(s) {verb}' if n else 'already in that state, nothing written')
    if target and target.memory.app_pool_mb:
        m = target.memory
        print(f'{target.w}x{target.h}: start the host with DM_APP_POOL_MB={m.app_pool_mb}' + ('' if m.app_pool_verified else ' (computed, not yet run)'))
    return 0


if __name__ == '__main__':
    sys.exit(main())
