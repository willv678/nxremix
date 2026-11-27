"""Game profiles for the resolution patcher. A profile is game-specific, so it lives in the game's recipe
folder (recipes/<game>/<profile>.py) and is loaded from there by path."""
import importlib.util
from pathlib import Path

RECIPES = Path(__file__).resolve().parents[3] / 'recipes'


def load(game: str, name: str):
    spec = importlib.util.spec_from_file_location(f'nxr_profile_{name}', RECIPES / game / f'{name}.py')
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return m.PROFILE


PROFILES = {'fe3h': load('fire-emblem-three-houses', 'fe3h_120')}
