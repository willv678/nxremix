"""Where nxnative and a game's build live, and read-only access to what they hold.

Nothing here writes. nxnative's own modules are imported from its checkout (never copied), the way
tools/psrebuild.py does it.
"""
import json, os, sys
from pathlib import Path

_BESIDE = Path(__file__).resolve().parents[2] / 'nxnative'                       # where setup puts it, and where the app that brings its own has it
NXN = Path(os.environ.get('NXNATIVE') or (_BESIDE if (_BESIDE / 'scripts').is_dir() else Path.home() / 'dev/nxnative'))


def nxn_import(name):
    """Import one of nxnative's tool modules (dm/tools, dm/gfx/tools) by name."""
    for d in (NXN / 'dm/gfx/tools', NXN / 'dm/tools'):
        if str(d) not in sys.path: sys.path.insert(0, str(d))
    return __import__(name)


def profile_dir(title_id): return NXN / 'dm/games' / title_id


def read_shader_map(title_id, path=None):
    """nxnative's shader_map.tsv → {key: {'package', 'index', 'stage', 'source'}} (first appearance of each key)."""
    out = {}
    tsv = Path(path) if path else profile_dir(title_id) / 'shader_map.tsv'
    for line in tsv.read_text().splitlines():
        f = line.split('\t')
        if len(f) < 5 or line.startswith('#') or f[0] == 'package': continue
        out.setdefault(f[3], {'package': f[0], 'index': int(f[1]), 'stage': f[2], 'source': f[4]})
    return out


class Library:
    """A built shader library (b-<chain>, a folder or its .img), read in place.

    msl(key) and reflection(key) return the translated MSL and nxnative's reflection JSON of one
    shader. Only a Mac build's library carries the .metal sources; an app's copy leaves them out.
    """

    def __init__(self, lib):
        self.lib = str(lib)
        self.view = nxn_import('shader_lib').view(self.lib)
        self.chain = os.path.basename(self.lib[:-4] if self.lib.endswith('.img') else self.lib.rstrip('/'))[2:]

    def keys(self):
        return sorted(p.name[:-len('_b.json')] for p in self.view.iterdir()
                      if p.name.endswith('_b.json') and not p.name.endswith('_b_build.json'))

    def msl(self, key): return (self.view / f'{key}_b.metal').read_bytes().decode()
    def reflection(self, key): return json.loads((self.view / f'{key}_b.json').read_bytes())
    def has_msl(self, key): return (self.view / f'{key}_b.metal').exists()
