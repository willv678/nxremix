"""Tests for core/shaders/god_rays.metal (structure, math reference, and optional Metal compile)."""
import math
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
MSL = REPO / 'core/shaders/god_rays.metal'


def _ref_god_rays(sky_mask, lum_buf, w, h, uv, sun_uv, sun_facing=1.0, intensity=1.0,
                  samples=24, density=0.92, decay=0.94, weight=0.22, exposure=0.35, max_sample=6.0):
    if intensity <= 0.0 or sun_facing <= 0.0:
        return 0.0
    ex = max(abs(sun_uv[0] - 0.5) - 0.5, 0.0)
    ey = max(abs(sun_uv[1] - 0.5) - 0.5, 0.0)
    offscreen = max(0.0, min(1.0, 1.0 - math.hypot(ex, ey) * 2.0))
    if offscreen <= 0.001:
        return 0.0
    dx = (uv[0] - sun_uv[0]) * (density / samples)
    dy = (uv[1] - sun_uv[1]) * (density / samples)
    cx, cy = uv[0], uv[1]
    illum = 1.0
    accum = 0.0
    for _ in range(samples):
        cx -= dx
        cy -= dy
        if 0.0 <= cx <= 1.0 and 0.0 <= cy <= 1.0:
            ix = min(w - 1, int(cx * w))
            iy = min(h - 1, int(cy * h))
            if sky_mask[iy][ix]:
                val = min(max(lum_buf[iy][ix], 0.0), max_sample)
                accum += val * illum * weight
        illum *= decay
    dist_fade = max(0.0, min(1.0, 1.0 - math.hypot(uv[0] - sun_uv[0], uv[1] - sun_uv[1]) * 0.65))
    return accum * (exposure * offscreen * sun_facing * dist_fade * intensity)


class GodRaysTests(unittest.TestCase):
    def test_module_guards_and_modes(self):
        src = MSL.read_text()
        for needle in ('nxr_god_rays', 'NXR_GR_FORWARD_Z', 'scene.get_width() <= 1', 'depth.get_width() <= 1', 'isnan(out)', 'isinf(out)'):
            self.assertIn(needle, src)

    def test_reference_behavior(self):
        w, h = 16, 16
        open_sky = [[True] * w for _ in range(h)]
        occluded = [[False] * w for _ in range(h)]
        lum = [[2.0] * w for _ in range(h)]
        bright = _ref_god_rays(open_sky, lum, w, h, (0.5, 0.5), (0.5, 0.2))
        blocked = _ref_god_rays(occluded, lum, w, h, (0.5, 0.5), (0.5, 0.2))
        behind = _ref_god_rays(open_sky, lum, w, h, (0.5, 0.5), (0.5, 0.2), sun_facing=0.0)
        offscreen = _ref_god_rays(open_sky, lum, w, h, (0.5, 0.5), (2.0, 2.0))
        self.assertGreater(bright, 0.0)
        self.assertEqual(blocked, 0.0)
        self.assertEqual(behind, 0.0)
        self.assertEqual(offscreen, 0.0)

    def test_metal_compiles_both_depth_modes(self):
        check = subprocess.run(['xcrun', '-sdk', 'macosx', '-f', 'metal'], capture_output=True)
        if check.returncode != 0:
            self.skipTest('Metal compiler unavailable')
        for defs in ([], ['-DNXR_GR_FORWARD_Z=1']):
            with tempfile.TemporaryDirectory() as td:
                src = Path(td) / 'gr.metal'
                src.write_text(
                    '#include <metal_stdlib>\nusing namespace metal;\n' + MSL.read_text() +
                    '\nfragment float4 main_f(float4 p [[position]], texture2d<float> s [[texture(0)]], depth2d<float> d [[texture(1)]])'
                    '{ return float4(nxr_god_rays(s, d, float2(0.5), p.xy, float2(0.5, 0.2), 1.0), 1.0); }\n'
                )
                r = subprocess.run(['xcrun', '-sdk', 'macosx', 'metal', '-std=metal3.0', *defs, '-c', str(src), '-o', str(Path(td) / 'gr.air')],
                                   capture_output=True, text=True)
                self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == '__main__':
    unittest.main()
