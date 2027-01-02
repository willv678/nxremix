#!/usr/bin/env python3
"""Puts what a downloaded app brought (tools/bundle_mac.py) in its place, at the first start and after each update.

  python3 <new folder>/nx-remix/tools/unpack.py <new folder> <place>

The app unpacks its archive to <new folder> beside <place>, then starts this with the Python in it. The player's own things move over from the
folder that was there: each recipe's local.json (where the game is on this Mac) and recipes the app did not bring. Then the new folder takes the
old one's name, in one step: a stop at any moment leaves one whole folder, and the next start goes on.
"""
from __future__ import annotations
import json, shutil, sys
from pathlib import Path


def brought(top: Path) -> set[str]:
    try: return set(json.loads((top / 'bundle.json').read_text())['recipes'])
    except (OSError, ValueError, KeyError): return set()


def keep(old: Path, new: Path) -> list[str]:
    """Copy the player's own things into the new folder. → what was kept, for the log"""
    kept = []; theirs = brought(old)
    for r in sorted((old / 'nx-remix/recipes').glob('*')):
        to = new / 'nx-remix/recipes' / r.name
        if not (r / 'game.json').is_file(): continue
        if to.is_dir():                                                    # the app's own, now perhaps newer: only this Mac's paths
            if (r / 'local.json').is_file(): shutil.copy2(r / 'local.json', to / 'local.json'); kept.append(f'{r.name}/local.json')
        elif r.name not in theirs or (r / 'local.json').is_file():         # the player's own, or one the app no longer brings for a game that was added
            shutil.copytree(r, to, ignore=shutil.ignore_patterns('__pycache__')); kept.append(r.name)
    return kept


def put(new: Path, place: Path) -> list[str]:
    old = place.with_name(place.name + '.old')
    if old.exists():
        if place.exists(): shutil.rmtree(old)                              # a stop after the swap
        else: old.rename(place)                                            # a stop in the middle of it
    kept = keep(place, new) if place.exists() else []
    if place.exists(): place.rename(old)
    new.rename(place)
    shutil.rmtree(old, ignore_errors=True)
    return kept


if __name__ == '__main__':
    kept = put(Path(sys.argv[1]), Path(sys.argv[2]))
    print('ready' + (f', kept {", ".join(kept)}' if kept else ''))
