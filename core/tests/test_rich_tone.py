"""rich_tone (core/shaders/rich_tone.metal) on the GPU: black stays black, middle grey stays put, a stone keeps its hue in the shade."""
import unittest

from core.shader_patcher import patchers
from core.shader_patcher.msl import PatchError
from core.tests import fx_harness

OLD = {'NXR_AGX_EXPOSURE': '0.78', 'NXR_AGX_SLOPE': '1.12', 'NXR_AGX_POWER': '1.25'}


def tone(colours, module='rich_tone', defines=None):
    text = patchers.module_text(f'{module}.metal', defines or {'NXR_AGX_EXPOSURE': '0.78'})
    src = text + '\nfragment float4 fx_main(fx_v in [[stage_in]], texture2d<float> t [[texture(0)]]) { return float4(nxr_agx(t.read(uint2(in.uv * float2(t.get_width(), 1.0))).xyz), 1.0); }\n'
    return [c[:3] for c in fx_harness.run(src, len(colours), 1, {0: fx_harness.rgba([colours])})[0]]


def luma(c): return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]


@unittest.skipUnless(fx_harness.available(), 'no Metal device')
class RichTone(unittest.TestCase):
    STONE = (1.0, 0.66, 0.42)

    def test_black_is_black_and_nothing_is_invalid(self):
        out = tone([(0, 0, 0), (1e-5, 1e-5, 1e-5), (1000, 1000, 1000), (0, 0, 5), (-1, 0.1, 0.1)])
        self.assertLess(max(out[0]), 1e-4); self.assertLess(max(out[1]), 1e-3)
        for c in out: self.assertTrue(all(0 <= v <= 1 for v in c), c)

    def test_brighter_in_is_brighter_out(self):
        y = [luma(c) for c in tone([tuple(2 ** (-12 + i / 8) * v for v in self.STONE) for i in range(128)])]
        self.assertTrue(all(b >= a - 1e-6 for a, b in zip(y, y[1:])))

    def test_middle_grey_and_highlights_stay_and_the_shade_opens(self):
        greys = [(0.18 * 2 ** s,) * 3 for s in (3, 0, -4)]
        new, old = tone(greys), tone(greys, 'agx_hdr', OLD)
        for n, o in zip(new[:2], old): self.assertAlmostEqual(luma(n) ** (1 / 2.2), luma(o) ** (1 / 2.2), delta=0.03)
        self.assertGreater(luma(new[2]), 1.4 * luma(old[2])); self.assertLess(luma(new[2]), 0.02)

    def test_a_stone_does_not_turn_red_in_the_shade(self):
        shade = [tuple(0.18 / luma(self.STONE) * 2 ** -3 * v for v in self.STONE)]
        n, o = tone(shade)[0], tone(shade, 'agx_hdr', OLD)[0]
        self.assertLess(o[1] / o[0], 0.45)                  # what the old curve does
        self.assertGreater(n[1] / n[0], 0.55); self.assertGreater(n[2] / n[0], 0.25)

    def test_only_known_tone_modules(self):
        with self.assertRaises(PatchError): patchers.filmic_to_agx(type('M', (), {'body': lambda s: []})(), module='x')


if __name__ == '__main__': unittest.main()
