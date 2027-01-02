"""The folder a downloaded app brings: put in place, updated, and what the player made kept."""
import json, sys, tempfile, unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import setup_mac, unpack  # noqa: E402


def folder(top: Path, recipes, version: str) -> Path:
    for r in recipes:
        d = top / 'nx-remix/recipes' / r; d.mkdir(parents=True); (d / 'game.json').write_text(json.dumps({'v': version}))
    (top / 'bundle.json').write_text(json.dumps({'id': version, 'recipes': list(recipes)})); return top


class Unpack(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup); self.t = Path(t.name); self.place = self.t / 'NXRemaster'; self.new = self.t / 'NXRemaster.new'

    def version(self, r): return json.loads((self.place / 'nx-remix/recipes' / r / 'game.json').read_text())['v']

    def test_first_start(self):
        folder(self.new, ['a'], '1'); self.assertEqual(unpack.put(self.new, self.place), []); self.assertEqual(self.version('a'), '1'); self.assertFalse(self.new.exists())

    def test_an_update_keeps_what_the_player_made(self):
        folder(self.place, ['a', 'gone', 'gone-but-added'], '1'); r = self.place / 'nx-remix/recipes'
        (r / 'a/local.json').write_text('mine'); (r / 'gone-but-added/local.json').write_text('mine')
        (r / 'own').mkdir(); (r / 'own/game.json').write_text('{"v": "own"}')
        folder(self.new, ['a', 'b'], '2'); unpack.put(self.new, self.place)
        self.assertEqual(self.version('a'), '2'); self.assertEqual((r / 'a/local.json').read_text(), 'mine'); self.assertEqual(self.version('b'), '2')
        self.assertEqual(self.version('own'), 'own'); self.assertTrue((r / 'gone-but-added/local.json').is_file()); self.assertFalse((r / 'gone').exists())
        self.assertEqual(sorted(p.name for p in self.t.iterdir()), ['NXRemaster'])

    def test_a_stop_in_the_middle_loses_nothing(self):
        folder(self.place, ['a'], '1'); (self.place / 'nx-remix/recipes/a/local.json').write_text('mine')
        self.place.rename(self.t / 'NXRemaster.old'); folder(self.new, ['a'], '2')
        unpack.put(self.new, self.place); self.assertEqual(self.version('a'), '2'); self.assertEqual((self.place / 'nx-remix/recipes/a/local.json').read_text(), 'mine')


class Bundled(unittest.TestCase):
    def test_nothing_to_install_and_only_its_own_tools(self):
        with tempfile.TemporaryDirectory() as t, mock.patch.object(setup_mac, 'REPO', Path(t) / 'nx-remix'), mock.patch.dict('os.environ', {'PATH': '/opt/homebrew/bin:/usr/bin'}):
            self.assertIsNone(setup_mac.bundle()); (Path(t) / 'bundle.json').write_text('{"id": "1"}')
            self.assertEqual({r['id'] for r in setup_mac.checks()}, {'mac', 'macos'})
            setup_mac.add_brew_to_path()
            import os
            self.assertTrue(os.environ['PATH'].startswith(f'{t}/bin:')); self.assertNotIn('homebrew', os.environ['PATH']); self.assertEqual(os.environ['DM_PREBUILT'], f'{t}/prebuilt')
            nxn = Path(t) / 'nxnative'; self.assertEqual(setup_mac.host_tree({'host_ref': {'branch': 'another'}}, nxn), nxn); self.assertEqual(setup_mac.venv_python(nxn), Path(t) / 'python/bin/python3')


if __name__ == '__main__': unittest.main()
