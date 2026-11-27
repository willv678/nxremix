"""Tests for rubric_mlx.py with a fake model. No weights, no mlx-vlm, no network."""
from __future__ import annotations

import builtins
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
from PIL import Image

HERE = Path(__file__).resolve().parent
CRITIC = HERE.parent
REPO = CRITIC.parents[1]
sys.path.insert(0, str(CRITIC))

import rubric_mlx  # noqa: E402

RUBRIC = """# comment
Context line about the game.

- Faces keep their likeness.
- No crushed blacks.
- UI unchanged.
"""


class Fake:
    def __init__(self, answer):
        self.answer, self.calls = answer, []

    def __call__(self, images, prompt):
        sizes = []
        for i in images:
            with Image.open(i) as im:
                sizes.append(im.size)
        self.calls.append(([Path(i) for i in images], prompt, sizes))
        return self.answer


class Base(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.td = Path(self._td.name)
        rng = np.random.default_rng(1)
        for n in ('s.png', 'c.png'):
            Image.fromarray(rng.integers(0, 255, (90, 160, 3), dtype=np.uint8)).save(self.td / n)
        self.s, self.c = self.td / 's.png', self.td / 'c.png'
        (self.td / 'r.txt').write_text(RUBRIC)

    def tearDown(self):
        self._td.cleanup()

    def main(self, responder, *extra):
        out = self.td / 'o.json'
        rc = rubric_mlx.main([str(self.s), str(self.c), '--rubric', str(self.td / 'r.txt'), '--json', str(out), *extra],
                             responder=responder)
        return rc, json.loads(out.read_text()) if out.exists() else None


class Parse(unittest.TestCase):
    def test_rubric(self):
        ctx, crit = rubric_mlx.parse_rubric(RUBRIC)
        self.assertEqual(crit, ['Faces keep their likeness.', 'No crushed blacks.', 'UI unchanged.'])
        self.assertIn('Context line', ctx)
        self.assertNotIn('comment', ctx)

    def test_shipped_rubrics_have_criteria(self):
        for p in (CRITIC / 'rubric_default.txt', REPO / 'recipes/fire-emblem-three-houses/critic_rubric.txt'):
            self.assertGreaterEqual(len(rubric_mlx.parse_rubric(p.read_text())[1]), 5, p)

    def test_json_answer_in_fence(self):
        a = '```json\n{"scores":[{"id":1,"score":8,"note":"ok"},{"id":2,"score":12},{"id":9,"score":1}],"overall":7.5}\n```'
        r = rubric_mlx.parse_answer(a, 3)
        self.assertEqual(r['scores'], {1: (8.0, 'ok'), 2: (10.0, '')})
        self.assertEqual(r['overall'], 7.5)

    def test_loose_lines(self):
        r = rubric_mlx.parse_answer('1: 7/10 fine\n2. score 3 - crushed\n3) 9', 3)
        self.assertEqual({k: v[0] for k, v in r['scores'].items()}, {1: 7.0, 2: 3.0, 3: 9.0})

    def test_garbage(self):
        self.assertIsNone(rubric_mlx.parse_answer('I cannot see any images.', 3))


class Score(Base):
    def test_pass(self):
        fake = Fake('{"scores":[{"id":1,"score":9},{"id":2,"score":8},{"id":3,"score":10}],"overall":9,"summary":"good"}')
        rc, r = self.main(fake)
        self.assertEqual(rc, 0)
        self.assertEqual(r['verdict'], 'PASS')
        self.assertEqual(r['status'], 'scored')
        imgs, prompt, sizes = fake.calls[0]
        self.assertEqual(len(imgs), 1)  # side-by-side composite
        self.assertGreater(sizes[0][0], 2 * 160 - 1)
        self.assertIn('LEFT is STOCK', prompt)
        self.assertIn('3. UI unchanged.', prompt)

    def test_low_criterion_fails_even_with_good_overall(self):
        rc, r = self.main(Fake('{"scores":[{"id":1,"score":10},{"id":2,"score":2},{"id":3,"score":10}],"overall":8}'))
        self.assertEqual(rc, 1)
        self.assertTrue(any('criterion 2' in x for x in r['reasons']))

    def test_overall_falls_back_to_mean(self):
        rc, r = self.main(Fake('1: 6\n2: 6\n3: 6'))
        self.assertEqual(r['overall'], 6.0)
        self.assertEqual(rc, 1)

    def test_unparsed_answer(self):
        rc, r = self.main(Fake('no idea'))
        self.assertEqual(rc, 4)
        self.assertEqual(r['status'], 'unparsed')
        self.assertEqual(r['raw'], 'no idea')

    def test_two_images_and_metrics_in_prompt(self):
        metrics = {'tone': {'stock': {'crush_pct': 0.1, 'clip_pct': 0.2}, 'candidate': {'crush_pct': 0.3, 'clip_pct': 0.4}},
                   'scene_3d': {'mean_luma_delta': -4.0}, 'ui': {'pixels': 10, 'changed_pixels': 0, 'max_diff': 0},
                   'detail': {'hf_ratio': 1.1}}
        (self.td / 'm.json').write_text(json.dumps(metrics))
        fake = Fake('1: 9\n2: 9\n3: 9')
        rc, _ = self.main(fake, '--images', 'two', '--metrics', str(self.td / 'm.json'))
        self.assertEqual(rc, 0)
        imgs, prompt, _ = fake.calls[0]
        self.assertEqual(imgs, [self.s, self.c])
        self.assertIn('UI pixels changed: 0', prompt)
        self.assertIn('-4.0 levels', prompt)


class Unavailable(Base):
    def test_missing_mlx_vlm_is_a_clean_skip(self):
        real_import = builtins.__import__

        def no_mlx(name, *a, **k):
            if name == 'mlx_vlm' or name.startswith('mlx_vlm.'):
                raise ImportError('No module named mlx_vlm')
            return real_import(name, *a, **k)
        with mock.patch.object(builtins, '__import__', no_mlx), mock.patch.dict(sys.modules, {'mlx_vlm': None}):
            rc, r = self.main(None)
        self.assertEqual(rc, 3)
        self.assertEqual(r['status'], 'unavailable')
        self.assertIn('pip install mlx-vlm', r['reason'])

    def test_uncached_weights_never_download(self):
        calls = []

        class FakeHub:
            @staticmethod
            def snapshot_download(repo, local_files_only=False):
                calls.append(local_files_only)
                raise FileNotFoundError('not cached')
        with mock.patch.dict(sys.modules, {'huggingface_hub': FakeHub}):
            with self.assertRaises(rubric_mlx.Unavailable) as cm:
                rubric_mlx.resolve_weights('someone/some-model')
        self.assertEqual(calls, [True])
        self.assertIn('huggingface-cli download someone/some-model', str(cm.exception))

    def test_local_folder_model(self):
        self.assertEqual(rubric_mlx.resolve_weights(str(self.td)), self.td)

    def test_bad_input(self):
        rc = rubric_mlx.main([str(self.td / 'nope.png'), str(self.c)], responder=Fake(''))
        self.assertEqual(rc, 2)


if __name__ == '__main__':
    unittest.main()
