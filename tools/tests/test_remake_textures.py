import contextlib, io, json, sys, tempfile, unittest
from pathlib import Path
from unittest import mock
import numpy as np
from PIL import Image, ImageFilter
REPO = Path(__file__).resolve().parents[2]; sys.path.insert(0, str(REPO))
from tools import remake_textures as R


class Remake(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup); self.d = Path(t.name); (self.d / 'src').mkdir()
        out = contextlib.redirect_stdout(io.StringIO()); out.__enter__(); self.addCleanup(out.__exit__, None, None, None)
        r = np.random.default_rng(1); a = r.integers(40, 200, (16, 16, 3), np.uint8)
        self.im = Image.fromarray(a).resize((512, 512), Image.BICUBIC); self.im.save(self.d / 'src/rock.png')
        self.im.crop((0, 0, 256, 256)).convert('RGBA').save(self.d / 'src/leaf.png')
        im = Image.open(self.d / 'src/leaf.png'); im.putalpha(Image.linear_gradient('L')); im.save(self.d / 'src/leaf.png')
        (self.d / 'm.json').write_text(json.dumps({'rock': {'material': 'rock.', 'wrap': True}, 'leaf': {'material': 'leaf'}}))
        R.main(['split', str(self.d / 'src'), str(self.d / 'job'), '--style', 'a garden', '--materials', str(self.d / 'm.json')])
        self.j = R.Job(self.d / 'job')

    def remade(self, p, lift=0):
        a = np.asarray(Image.open(self.j.sent(p)).convert('RGB'), np.float32); n = np.random.default_rng(2).normal(0, 12, a.shape)
        return Image.fromarray(np.clip(a + n + lift, 0, 255).astype(np.uint8))

    def test_cuts_cover_and_overlap(self):
        for n in (64, 320, 512, 576, 1024):
            c = min(n, 320); s = R.cuts(n, c); self.assertEqual((s[0], s[-1] + c), (0, n))
            self.assertTrue(all(b - a <= c - 48 for a, b in zip(s, s[1:])))

    def test_any_name_is_filed_and_colours_stay(self):
        for i, p in enumerate(reversed(list(self.j.pieces))): self.remade(p, lift=30).save(self.d / f'job/drop/Generated ({i}).png')
        self.assertEqual(R.main(['collect', str(self.d / 'job')]), 0); self.assertEqual(self.j.missing(), [])
        self.assertEqual(list((self.d / 'job/todo').iterdir()), [])
        self.assertEqual(R.main(['join', str(self.d / 'job'), str(self.d / 'out')]), 0)
        o = Image.open(self.d / 'out/rock.png'); self.assertEqual(o.size, (2048, 2048))
        self.assertLess(np.abs(np.asarray(o, float).mean((0, 1)) - np.asarray(self.im, float).mean((0, 1))).max(), 2)
        b = np.asarray(o.filter(ImageFilter.GaussianBlur(6)).resize((512, 512)), float); self.assertLess(np.abs(b - np.asarray(self.im, float)).mean(), 5)
        leaf = Image.open(self.d / 'out/leaf.png'); self.assertEqual((leaf.mode, leaf.size), ('RGBA', (1024, 1024)))

    def test_parts_can_stay_as_they_were(self):
        for p in self.j.pieces: self.remade(p).save(self.d / f'job/drop/{p}.png')
        R.main(['collect', str(self.d / 'job')]); k = self.d / 'keep.json'; go = lambda: R.main(['join', str(self.d / 'job'), str(self.d / 'out'), '--keep', str(k)])
        k.write_text(json.dumps({'rock': [[100, 40, 60, 80]]})); self.assertEqual(go(), 0)
        d = np.abs(np.asarray(Image.open(self.d / 'out/rock.png'), float) - np.asarray(self.im.resize((2048, 2048), Image.LANCZOS), float)).mean(2)
        self.assertEqual(d[160:480, 400:640].max(), 0); self.assertGreater(d[500:800, 400:640].mean(), 1)
        for bad in ({'rock': [[500, 0, 60, 80]]}, {'moss': [[0, 0, 1, 1]]}):
            k.write_text(json.dumps(bad))
            with self.assertRaises(SystemExit): go()

    def test_wrong_results_are_refused(self):
        p = next(iter(self.j.pieces)); drop = self.d / 'job/drop'
        self.remade(p).transpose(Image.FLIP_LEFT_RIGHT).save(drop / 'moved.png'); self.remade(p).resize((1024, 700)).save(drop / 'wide.png')
        Image.open(self.j.sent(p)).save(drop / 'same.png'); (drop / 'broken.png').write_text('x')
        self.assertEqual(R.main(['collect', str(self.d / 'job')]), 1); self.assertEqual(len(self.j.missing()), len(self.j.pieces))
        self.assertEqual(len(list((self.d / 'job/refused').iterdir())), 4)

    def test_quota_stops_the_run(self):
        with mock.patch.object(R.shutil, 'which', return_value='agy'), mock.patch.object(R, 'agy_one', return_value=(False, 'QUOTA resets in 1h')) as m:
            self.assertEqual(R.main(['auto', str(self.d / 'job'), '--at-once', '1']), 3)
        self.assertEqual(m.call_count, 1)

    def test_sheets_pair_each_remake_with_its_original(self):
        (self.d / 'new').mkdir(); self.im.resize((1024, 1024)).save(self.d / 'new/rock.png'); self.im.save(self.d / 'new/stranger.png')
        self.assertEqual(R.main(['sheets', str(self.d / 'src'), str(self.d / 'new'), str(self.d / 'eye')]), 0)
        a = np.asarray(Image.open(self.d / 'eye/00.jpg').convert('RGB'), np.float32); self.assertEqual(len(list((self.d / 'eye').iterdir())), 1)
        self.assertLess(np.abs(a[4:220, 4:220] - a[234:450, 4:220]).mean(), 6)                       # the same spot, above and below
        self.assertEqual(R.main(['sheets', str(self.d / 'src'), str(self.d / 'job'), str(self.d / 'eye2')]), 1)
        with self.assertRaises(SystemExit): R.main(['sheets', str(self.d / 'src'), str(self.d / 'new'), str(REPO / 'eye')])

    def test_jobs_stay_out_of_the_repository(self):
        with self.assertRaises(SystemExit): R.main(['status', str(REPO / 'job')])


if __name__ == '__main__': unittest.main()
