"""tools/draft_light.py: where the draft goes, and that a recipe is only changed when asked. No game is started."""
import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPO / 'tools'), str(REPO)]
import nxremix  # noqa: E402

LOG = REPO / 'core/scanner/tests/frames/pikmin-1.txt'            # its numbers are in the log itself


class DraftLight(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup); tmp = Path(t.name); self.dir, self.work = tmp / 'recipe', tmp / 'work'; self.dir.mkdir()
        (self.dir / 'game.json').write_text(json.dumps({'shaders': {'sets': {'stock': []}}}, indent=1) + '\n'); t = self

        class Fake:
            name, dir, work = 'a-game', t.dir, t.work
            def guard(self, p): return p
            def shader_map(self): return {}
        self.g = Fake()

    def go(self, *argv):
        import argparse
        import draft_light
        ap = argparse.ArgumentParser(); draft_light.add_args(ap); out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err): r = draft_light.cmd(self.g, ap.parse_args(argv))
        return r, out.getvalue() + err.getvalue()

    def test_a_draft_leaves_the_recipe_alone(self):
        r, said = self.go('--log', str(LOG)); self.assertEqual(r, 0, said); self.assertFalse((self.dir / 'passes.json').exists())
        self.assertEqual(json.loads((self.work / 'light-draft/passes.json').read_text())['passes'][0]['before'], '8ea179e76be77671')
        c = json.loads((self.work / 'light-draft/checks.json').read_text()); self.assertEqual([x['compare'][1] for x in c[:2]], ['soft_light:NXR_SL_SHOW=4', 'soft_light:NXR_SL_SHOW=3'])
        self.assertIn('--game a-game', said)

    def test_write_and_force(self):
        self.assertEqual(self.go('--log', str(LOG), '--write')[0], 0); self.assertEqual(json.loads((self.dir / 'game.json').read_text())['shaders']['passes'], 'passes.json')
        (self.dir / 'passes.json').write_text('mine'); r, said = self.go('--log', str(LOG), '--write'); self.assertEqual((r, (self.dir / 'passes.json').read_text()), (1, 'mine')); self.assertIn('--force', said)
        self.assertEqual(self.go('--log', str(LOG), '--write', '--force')[0], 0); self.assertEqual((self.work / 'light-draft/passes.old1.json').read_text(), 'mine')

    def test_passes_a_look_still_uses_are_never_dropped(self):
        (self.dir / 'game.json').write_text(json.dumps({'shaders': {'set_passes': {'remastered': ['soft_light', 'air_light']}}})); (self.dir / 'passes.json').write_text('mine')
        r, said = self.go('--log', str(LOG), '--write', '--force'); self.assertEqual((r, (self.dir / 'passes.json').read_text()), (1, 'mine')); self.assertIn('air_light', said)

    def test_a_dump_goes_by_name_too(self):
        d = self.work / 'dumps/noon'; d.mkdir(parents=True); (d / 'log.txt').write_text(LOG.read_text()); self.assertEqual(self.go('--name', 'noon')[0], 0)
        r, said = self.go('--name', 'cave'); self.assertEqual(r, 1); self.assertIn('no dump `cave`', said)

    def test_no_camera_is_not_written(self):
        r, said = self.go('--log', str(REPO / 'core/scanner/tests/frames/tears-of-the-kingdom.txt'), '--write'); self.assertEqual(r, 1); self.assertIn('--blocks', said); self.assertFalse((self.dir / 'passes.json').exists())

    def test_the_command_is_there(self):
        with self.assertRaises(SystemExit) as e, contextlib.redirect_stdout(io.StringIO()) as out: nxremix.main(['draft-light', '--help'])
        self.assertEqual(e.exception.code, 0); self.assertIn('--pick', out.getvalue())


if __name__ == '__main__':
    unittest.main()
