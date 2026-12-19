"""Tests for core/shaders/ssr.metal (structure, math reference, and optional Metal compile)."""
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
MSL = REPO / 'core/shaders/ssr.metal'


def _linear_z(d, z_near, z_far, forward=False):
    if forward:
        return (z_near * z_far) / max(z_far - d * (z_far - z_near), 1e-5)
    return (z_near * z_far) / max(z_near + d * (z_far - z_near), 1e-5)


def _schlick(f0, nov):
    return f0 + (1.0 - f0) * ((1.0 - max(0.0, min(1.0, nov))) ** 5)


class SSRTests(unittest.TestCase):
    def test_module_guards_and_modes(self):
        src = MSL.read_text()
        for needle in ('nxr_ssr', 'NXR_SSR_FORWARD_Z', 'NXR_SSR_REFINE', 'NXR_SSR_THICKNESS',
                       'scene.get_width() <= 1', 'depth.get_width() <= 1', 'isnan(out)', 'isinf(out)'):
            self.assertIn(needle, src)

    def test_linear_z_endpoints_and_fresnel(self):
        n, f = 0.1, 1000.0
        self.assertAlmostEqual(_linear_z(1.0, n, f, forward=False), n, places=4)
        self.assertAlmostEqual(_linear_z(0.0, n, f, forward=False), f, places=2)
        self.assertAlmostEqual(_linear_z(0.0, n, f, forward=True), n, places=4)
        self.assertAlmostEqual(_linear_z(1.0, n, f, forward=True), f, places=2)
        self.assertAlmostEqual(_schlick(0.04, 1.0), 0.04, places=5)
        self.assertAlmostEqual(_schlick(0.04, 0.0), 1.0, places=5)

    def test_metal_compiles_both_depth_modes(self):
        check = subprocess.run(['xcrun', '-sdk', 'macosx', '-f', 'metal'], capture_output=True)
        if check.returncode != 0:
            self.skipTest('Metal compiler unavailable')
        for defs in ([], ['-DNXR_SSR_FORWARD_Z=1']):
            with tempfile.TemporaryDirectory() as td:
                src = Path(td) / 'ssr.metal'
                src.write_text(
                    '#include <metal_stdlib>\nusing namespace metal;\n' + MSL.read_text() +
                    '\nfragment float4 main_f(texture2d<float> s [[texture(0)]], depth2d<float> d [[texture(1)]])'
                    '{ return nxr_ssr(s, d, float3(0.0, 0.0, -5.0), float3(0.0, 1.0, 0.0), 0.1, float2(1.0, 1.777), 0.1, 500.0); }\n'
                )
                r = subprocess.run(['xcrun', '-sdk', 'macosx', 'metal', '-std=metal3.0', *defs, '-c', str(src), '-o', str(Path(td) / 'ssr.air')],
                                   capture_output=True, text=True)
                self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == '__main__':
    unittest.main()
