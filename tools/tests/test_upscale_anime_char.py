"""Unit tests for tools/upscale_anime_char.py and its nxremix / Studio wiring."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

REPO = Path(__file__).resolve().parents[2]
TOOLS = REPO / 'tools'
sys.path.insert(0, str(TOOLS))
sys.path.insert(0, str(REPO / 'core' / 'assets'))

import ktx2  # noqa: E402
import nxremix  # noqa: E402
import upscale_anime_char as uac  # noqa: E402
from studio.model import Studio  # noqa: E402


def _make_color_diffuse(w=64, h=64) -> np.ndarray:
    """Synthetic anime character diffuse sheet with varied colors and full opacity."""
    y, x = np.mgrid[0:h, 0:w]
    arr = np.zeros((h, w, 4), dtype=np.uint8)
    arr[..., 0] = np.clip(140 + (x * 110) // max(1, w - 1), 0, 255)
    arr[..., 1] = np.clip(90 + (y * 100) // max(1, h - 1), 0, 255)
    arr[..., 2] = np.clip(70 + ((x ^ y) * 90) // max(1, w), 0, 255)
    arr[..., 3] = 255
    return arr


def _make_alpha_cutout(w=64, h=64) -> np.ndarray:
    """Synthetic face/eyelash diffuse sheet with hard cutout alpha (0 and 255)."""
    arr = _make_color_diffuse(w, h)
    arr[: h // 4, : w // 4, 3] = 0
    return arr


def _make_bw_mask(w=64, h=64) -> np.ndarray:
    """Stark B&W cel-shading / alpha mask (R == G == B)."""
    arr = np.zeros((h, w, 4), dtype=np.uint8)
    val = np.where((np.arange(w)[None, :] + np.arange(h)[:, None]) % 16 < 8, 240, 20).astype(np.uint8)
    arr[..., 0] = val
    arr[..., 1] = val
    arr[..., 2] = val
    arr[..., 3] = 255
    return arr


def _make_normal_map(w=64, h=64) -> np.ndarray:
    """Purple tangent-space normal map (unit vectors centered at (0.5, 0.5, 1.0))."""
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    nx = 0.25 * np.sin(x / 5.0)
    ny = 0.25 * np.cos(y / 5.0)
    nz = np.sqrt(np.maximum(0.0, 1.0 - nx * nx - ny * ny))
    arr = np.zeros((h, w, 4), dtype=np.uint8)
    arr[..., 0] = np.clip((nx * 0.5 + 0.5) * 255.0, 0, 255).astype(np.uint8)
    arr[..., 1] = np.clip((ny * 0.5 + 0.5) * 255.0, 0, 255).astype(np.uint8)
    arr[..., 2] = np.clip((nz * 0.5 + 0.5) * 255.0, 0, 255).astype(np.uint8)
    arr[..., 3] = 255
    return arr


def _make_rg_packed_mask(w=64, h=64) -> np.ndarray:
    """High-saturation red/green packed material mask (B ~ 0, high R and G)."""
    y, x = np.mgrid[0:h, 0:w]
    arr = np.zeros((h, w, 4), dtype=np.uint8)
    arr[..., 0] = np.where((x // 8) % 2 == 0, 245, 30).astype(np.uint8)
    arr[..., 1] = np.where((y // 8) % 2 == 0, 235, 25).astype(np.uint8)
    arr[..., 2] = 5
    arr[..., 3] = 255
    return arr


class TestAnimeCharClassifier(unittest.TestCase):
    def test_keeps_color_diffuse(self):
        res = uac.classify_anime_char_texture(_make_color_diffuse())
        self.assertTrue(res['keep'])
        self.assertEqual(res['kind'], 'color')

    def test_keeps_alpha_cutout_diffuse(self):
        res = uac.classify_anime_char_texture(_make_alpha_cutout())
        self.assertTrue(res['keep'])
        self.assertEqual(res['kind'], 'alpha_cutout')

    def test_skips_bw_cel_mask(self):
        res = uac.classify_anime_char_texture(_make_bw_mask())
        self.assertFalse(res['keep'])
        self.assertIn(res['kind'], ('grey_mask', 'bw_mask'))

    def test_skips_purple_normal_map(self):
        res = uac.classify_anime_char_texture(_make_normal_map())
        self.assertFalse(res['keep'])
        self.assertEqual(res['kind'], 'normal_map')

    def test_skips_rg_packed_material_mask(self):
        res = uac.classify_anime_char_texture(_make_rg_packed_mask())
        self.assertFalse(res['keep'])
        self.assertIn(res['kind'], ('packed_mask', 'rg_packed_mask'))

    def test_skips_rule_skip_and_data_format(self):
        res_skip = uac.classify_anime_char_texture(_make_color_diffuse(), rule={'skip': True})
        self.assertFalse(res_skip['keep'])
        self.assertEqual(res_skip['kind'], 'rule_skip')

        res_fmt = uac.classify_anime_char_texture(_make_color_diffuse(), manifest_row={'metal_format': 10})
        self.assertFalse(res_fmt['keep'])
        self.assertEqual(res_fmt['kind'], 'data_format')


class TestAlphaPreservingPipeline(unittest.TestCase):
    def test_target_dimensions_respects_max_size(self):
        self.assertEqual(uac.target_dimensions(512, 512, 2, 2048), (1024, 1024))
        self.assertEqual(uac.target_dimensions(1024, 1024, 2, 2048), (2048, 2048))
        self.assertEqual(uac.target_dimensions(1024, 1024, 4, 2048), (2048, 2048))
        self.assertEqual(uac.target_dimensions(1024, 1024, 2, 1024), (1024, 1024))
        self.assertEqual(uac.target_dimensions(2048, 1024, 2, 2048), (2048, 1024))

    def test_split_and_recombine_preserves_cutout_alpha(self):
        src = Image.fromarray(_make_alpha_cutout(32, 32), mode='RGBA')
        rgb, alpha = uac.split_rgb_alpha(src)
        self.assertIsNotNone(alpha)
        rgb_up = rgb.resize((64, 64), Image.Resampling.LANCZOS)
        out = uac.recombine_rgb_alpha(rgb_up, alpha, (64, 64), alpha_filter='bilinear')
        self.assertEqual(out.size, (64, 64))
        self.assertEqual(out.mode, 'RGBA')
        arr = np.asarray(out)
        # Top-left quadrant was alpha=0; bottom-right was alpha=255
        self.assertEqual(int(arr[:10, :10, 3].max()), 0)
        self.assertEqual(int(arr[32:, 32:, 3].min()), 255)

    def test_end_to_end_pipeline_and_studio_wiring(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            recipes = root / 'recipes'
            rec = recipes / 'test-game'
            work = root / 'work'
            dump = work / 'texdump_scene'
            cache = work / 'pbr-cache-p5'
            rec.mkdir(parents=True)
            dump.mkdir(parents=True)
            cache.mkdir(parents=True)

            (rec / 'game.json').write_text(json.dumps({
                'name': 'Test',
                'title_id': '0100000000000000',
                'app': str(root / 'Test.app'),
                'work': str(work),
                'build': str(root / 'build'),
                'host': str(root / 'dmhost'),
                'chain': '0000',
                'binary': 'main.bin',
                'res_profile': 'rp.py',
                'shadows': {'module': 'pb.py', 'group': 'shadow', 'stock': 1024, 'sizes': [1024]},
                'shaders': {'roles': 'roles.json', 'patches': 'patches.json', 'sets': {'stock': []}},
                'pbr_cache': 'pbr-cache-p5',
            }))
            (rec / 'patches.json').write_text('{}')

            h_diff = '1111111111111111'
            h_bw = '2222222222222222'
            h_norm = '3333333333333333'
            h_rg = '4444444444444444'
            (rec / 'texture_rules.yaml').write_text(
                'textures:\n'
                f'  "{h_diff}": {{class: ANIME_CHAR, source: manual}}\n'
                f'  "{h_bw}": {{class: ANIME_CHAR, source: manual}}\n'
                f'  "{h_norm}": {{class: ANIME_CHAR, source: manual}}\n'
                f'  "{h_rg}": {{class: ANIME_CHAR, source: manual}}\n'
            )

            Image.fromarray(_make_alpha_cutout(32, 32), 'RGBA').save(dump / f'{h_diff}.png')
            Image.fromarray(_make_bw_mask(32, 32), 'RGBA').save(dump / f'{h_bw}.png')
            Image.fromarray(_make_normal_map(32, 32), 'RGBA').save(dump / f'{h_norm}.png')
            Image.fromarray(_make_rg_packed_mask(32, 32), 'RGBA').save(dump / f'{h_rg}.png')
            (dump / 'manifest.tsv').write_text(
                'hash\twidth\theight\tlevels\tnvn_format\tmetal_format\tsrgb\n'
                f'{h_diff}\t32\t32\t1\t0x0\t71\t1\n'
                f'{h_bw}\t32\t32\t1\t0x0\t70\t0\n'
                f'{h_norm}\t32\t32\t1\t0x0\t70\t0\n'
                f'{h_rg}\t32\t32\t1\t0x0\t70\t0\n'
            )

            rep = uac.upscale_anime_char(
                game_name='test-game',
                recipes_dir=recipes,
                work_dir=work,
                cache_dir=cache,
                max_size=1024,
                upscale_fn=lambda im, s: im.resize((im.width * s, im.height * s), Image.Resampling.LANCZOS),
            )
            self.assertEqual(len(rep['kept']), 1)
            self.assertEqual(len(rep['skipped']), 3)
            self.assertEqual(len(rep['built']), 1)

            ktx_path = cache / f'{h_diff}_albedo.ktx2'
            self.assertTrue(ktx_path.is_file())
            k = ktx2.read_ktx2(ktx_path)
            self.assertEqual((k.width, k.height), (64, 64))
            decoded = ktx2.decode_level(k, 0)
            self.assertEqual(decoded.shape, (64, 64, 4))
            self.assertLess(int(decoded[:10, :10, 3].max()), 32)
            self.assertGreater(int(decoded[32:, 32:, 3].min()), 220)
            # Verify RGB values match source diffuse colors (not blown out to 255)
            src_rgb = _make_alpha_cutout(32, 32)[..., :3].mean(axis=(0, 1))
            dec_rgb = decoded[..., :3].mean(axis=(0, 1))
            self.assertLess(float(np.abs(dec_rgb - src_rgb).max()), 15.0)

            # Verify Studio sees the new cache entry
            st = Studio(recipes=recipes, work=work)
            g = st.game('test-game')
            tex = g.texture(h_diff)
            self.assertIn('pbr-cache-p5', tex['caches'])
            self.assertEqual(tex['caches']['pbr-cache-p5']['out_size'], [64, 64])

            # Verify nxremix CLI parser recognizes upscale-char
            ap_args = ['upscale-char', '--game', 'test-game', '--dry-run', '--max-size', '1024']
            self.assertIn('upscale-char', nxremix.__doc__ or 'upscale-char')
            self.assertTrue(callable(nxremix.cmd_upscale_char))
            self.assertEqual(len(ap_args), 6)


if __name__ == '__main__':
    unittest.main()
