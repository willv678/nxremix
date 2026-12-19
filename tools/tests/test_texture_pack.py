"""Unit tests for tools/texture_pack.py (prompts.md export + QA-gated KTX2 import)."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / 'tools'))
sys.path.insert(0, str(REPO / 'core' / 'assets'))

import ktx2  # noqa: E402
import texture_pack as tp  # noqa: E402


def _color_img(w=32, h=32, cutout=False) -> np.ndarray:
    y, x = np.mgrid[0:h, 0:w]
    arr = np.zeros((h, w, 4), dtype=np.uint8)
    arr[..., 0] = np.clip(110 + x * 3, 0, 255)
    arr[..., 1] = np.clip(80 + y * 3, 0, 255)
    arr[..., 2] = np.clip(60 + ((x ^ y) * 2), 0, 255)
    arr[..., 3] = 255
    if cutout:
        arr[:8, :8, 3] = 0
    return arr


def _bw_mask(w=32, h=32) -> np.ndarray:
    arr = np.zeros((h, w, 4), dtype=np.uint8)
    v = np.where((np.arange(w)[None, :] + np.arange(h)[:, None]) % 8 < 4, 240, 15).astype(np.uint8)
    arr[..., :3] = v[..., None]
    arr[..., 3] = 255
    return arr


class TexturePackTests(unittest.TestCase):
    def test_export_and_import_roundtrip_and_qa_reject(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            recipes = root / 'recipes'
            rec = recipes / 'demo-game'
            work = root / 'work'
            dump = work / 'texdump_scene'
            pack = root / 'pack'
            cache = work / 'pbr-cache'
            for d in (rec, dump, cache):
                d.mkdir(parents=True)

            (rec / 'game.json').write_text(json.dumps({
                'name': 'Demo',
                'title_id': '0100123456789000',
                'app': str(root / 'Demo.app'),
                'work': str(work),
                'build': str(root / 'build'),
                'host': str(root / 'dmhost'),
                'chain': '0000',
                'binary': 'main.bin',
                'res_profile': 'rp.py',
                'shadows': {'module': 'pb.py', 'group': 'shadow', 'stock': 1024, 'sizes': [1024]},
                'shaders': {'roles': 'roles.json', 'patches': 'patches.json', 'sets': {'stock': []}},
                'pbr_cache': 'pbr-cache',
            }))
            h_env = 'aaaaaaaaaaaaaaaa'
            h_char = 'bbbbbbbbbbbbbbbb'
            h_mask = 'cccccccccccccccc'
            (rec / 'texture_rules.yaml').write_text(
                'textures:\n'
                f'  "{h_env}": {{class: ENV_PBR, source: manual}}\n'
                f'  "{h_char}": {{class: ANIME_CHAR, source: manual}}\n'
                f'  "{h_mask}": {{class: ANIME_CHAR, source: manual}}\n'
            )
            env_arr = _color_img(32, 32, cutout=False)
            char_arr = _color_img(32, 32, cutout=True)
            Image.fromarray(env_arr, 'RGBA').save(dump / f'{h_env}.png')
            Image.fromarray(char_arr, 'RGBA').save(dump / f'{h_char}.png')
            Image.fromarray(_bw_mask(32, 32), 'RGBA').save(dump / f'{h_mask}.png')
            (dump / 'manifest.tsv').write_text(
                'hash\twidth\theight\tlevels\tnvn_format\tmetal_format\tsrgb\n'
                f'{h_env}\t32\t32\t1\t0x0\t71\t1\n'
                f'{h_char}\t32\t32\t1\t0x0\t71\t1\n'
                f'{h_mask}\t32\t32\t1\t0x0\t70\t0\n'
            )

            ex = tp.export_prompts(
                'demo-game', pack, classes=('ENV_PBR', 'ANIME_CHAR'),
                recipes_dir=recipes, work_dir=work, allow_repo=True,
            )
            self.assertEqual(ex['exported'], 2)
            self.assertEqual(ex['skipped'], 1)
            self.assertTrue((pack / 'prompts.md').is_file())
            prompts = (pack / 'prompts.md').read_text()
            self.assertIn(h_env, prompts)
            self.assertIn(h_char, prompts)
            self.assertNotIn(h_mask, prompts)

            # Good replacement for ENV_PBR (upscaled 2x) and bad grayscale replacement for ANIME_CHAR
            Image.fromarray(env_arr, 'RGBA').resize((64, 64), Image.Resampling.LANCZOS).save(pack / 'replacements' / f'{h_env}.png')
            Image.fromarray(_bw_mask(64, 64), 'RGBA').save(pack / 'replacements' / f'{h_char}.png')

            im = tp.import_pack(
                'demo-game', pack, cache_dir=cache, recipes_dir=recipes, work_dir=work, allow_repo=True,
            )
            self.assertEqual(len(im['imported']), 1)
            self.assertEqual(im['imported'][0]['hash'], h_env)
            self.assertEqual(len(im['rejected']), 1)
            self.assertEqual(im['rejected'][0]['hash'], h_char)

            # Verify packed KTX2 RGB matches source (not blown out to 255) and normal+rough exist
            k = ktx2.read_ktx2(cache / f'{h_env}_albedo.ktx2')
            dec = ktx2.decode_level(k, 0)
            diff = float(np.abs(dec[..., :3].mean(axis=(0, 1)) - env_arr[..., :3].mean(axis=(0, 1))).max())
            self.assertLess(diff, 12.0)
            self.assertTrue((cache / f'{h_env}_normal.ktx2').is_file())
            self.assertTrue((cache / f'{h_env}_rough.ktx2').is_file())


if __name__ == '__main__':
    unittest.main()
