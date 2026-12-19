"""Unit tests for tools/validate_recipes.py."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / 'tools'))

import validate_recipes as vr  # noqa: E402


def _make_valid_recipe(root: Path, slug: str = 'demo-game', **overrides) -> Path:
    d = root / slug
    d.mkdir(parents=True, exist_ok=True)
    cfg = {
        'name': 'Demo Game',
        'title_id': '0100123456789000',
        'chain': 'abcdef012345',
        'binary': 'main.patched.bin',
        'app': '/Applications/Demo Game.app',
        'work': '~/games/demo/work',
        'build': '~/games/demo/build',
        'status': 'experimental',
        'engine': 'Unity',
        'features': ['res_unlock', 'lighting'],
        'res_profile': 'res_profile.py',
        'shadows': {'module': 'shadow_patches.py', 'group': 'shadow', 'stock': 1024, 'sizes': [1024]},
        'shaders': {'roles': 'shader_roles.json', 'patches': 'shader_patches.json', 'sets': {'stock': []}},
    }
    cfg.update(overrides)
    (d / 'game.json').write_text(json.dumps(cfg, indent=1) + '\n')
    (d / 'res_profile.py').write_text('PROFILE = object()\n')
    (d / 'shadow_patches.py').write_text(
        'GROUPS = {"shadow": {}}\n'
        'def state(data): return {}\n'
        'def plan(data, wanted): return [], []\n'
    )
    (d / 'shader_roles.json').write_text('{"shaders": {}}\n')
    (d / 'shader_patches.json').write_text('{"patches": []}\n')
    return d


class ValidateRecipesTests(unittest.TestCase):
    def test_real_recipes_pass(self):
        results = vr.validate_all(REPO / 'recipes')
        self.assertGreaterEqual(len(results), 1)
        for r in results:
            self.assertEqual(r['errors'], [], f"{r['recipe']} failed: {r['errors']}")

    def test_valid_minimal_recipe(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = _make_valid_recipe(Path(tmp))
            res = vr.validate_recipe(d)
            self.assertEqual(res['errors'], [])
            self.assertEqual(res['status'], 'experimental')

    def test_rejects_forbidden_asset_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = _make_valid_recipe(Path(tmp))
            (d / 'leak.png').write_bytes(b'fake')
            (d / 'prod.keys').write_text('secret')
            res = vr.validate_recipe(d)
            joined = '\n'.join(res['errors'])
            self.assertIn('leak.png', joined)
            self.assertIn('prod.keys', joined)

    def test_rejects_machine_specific_user_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = _make_valid_recipe(Path(tmp), work='/Users/alice/games/demo')
            res = vr.validate_recipe(d)
            self.assertTrue(any('machine-specific' in e for e in res['errors']))

    def test_rejects_unknown_patch_in_set(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = _make_valid_recipe(
                Path(tmp),
                shaders={'roles': 'shader_roles.json', 'patches': 'shader_patches.json', 'sets': {'stock': [], 'fancy': ['missing_id']}},
            )
            res = vr.validate_recipe(d)
            self.assertTrue(any('missing_id' in e for e in res['errors']))

    def test_smo_4k_4096_pools_fit_in_32bit_movz(self):
        import importlib.util
        sys.path.insert(0, str(REPO))
        import nxremix
        g = nxremix.Game('super-mario-odyssey')
        self.assertEqual(g.profile.memory.containers['os_heap'], ('agl_heap',))
        self.assertEqual(g.profile.memory.containers['root_heap'], ('agl_heap',))
        src = g.backup if g.backup.is_file() else g.binary_source()
        if src.is_file():
            data = bytearray(src.read_bytes())
            for res, sh in (('1080p', 2048), ('1080p', 4096), ('1440p', 4096), ('4k', 4096)):
                rw, sw, probs = g.plan_binary(data, res=res, shadows=sh)
                self.assertEqual(probs, [], f'{res} + {sh}: {probs}')
                self.assertTrue(rw and sw)


if __name__ == '__main__':
    unittest.main()
