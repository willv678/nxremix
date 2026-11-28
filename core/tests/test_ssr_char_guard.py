"""Tagged character pixels take no screen-space reflection.

char_tag (core/shader_patcher/char_nextgen.py) writes a material id (skin 1/8, hair 2/8, metal 3/8) into the z of the
G-buffer target that post_light's SSR and adaptive_grade's floor gate read as gloss. The two modules treat a value at or
under NXR_PL_TAG_MAX / NXR_AG_TAG_MAX as an id, not as gloss.

    python3 -m unittest core.tests.test_ssr_char_guard -v

The first layer is arithmetic on the constants the files hold. The second runs post_light's own nxr_pl_ssr on the GPU
(core/shaders/preview/fx_run.m) over a made-up frame: a dark floor under a bright wall, where a glossy floor reflects the
wall. The same frame with the floor's gloss channel holding a tag must come back unchanged, bit for bit, also with the
gloss range and the floor-only gate opened as far as they go. With the guard switched off the same pixels do reflect, which
is what shows the guard is the reason.
"""
import re, struct, unittest

from core.shader_patcher import apply as apply_mod, char_nextgen as ng, patchers
from core.tests import fixtures, fx_harness as fx
from core.tests.test_core import HAVE_METAL, REPO

PL = (REPO / 'core/shaders/post_light.metal').read_text()
AG = (REPO / 'core/shaders/adaptive_grade.metal').read_text()
HAVE_FX = HAVE_METAL and fx.available()
W, H = 64, 64
TAN, NEAR, OFFSET = (float(re.search(rf'^#define {n} ([\d.]+)', PL, re.M)[1]) for n in ('NXR_PL_TAN_HALF_FOV_Y', 'NXR_PL_DEPTH_NEAR', 'NXR_PL_DEPTH_OFFSET'))
TAGS = {name: i / ng.TAG_SCALE for name, i in ng.TAGS.items()}
OPEN = {'NXR_PL_GLOSS_MIN': '0.0', 'NXR_PL_GLOSS_FULL': '0.05', 'NXR_PL_SSR_UP': 'float2(-2.0, -1.5)', 'NXR_PL_SSR_STRENGTH': '4.0'}   # every other gate as open as it goes


def default(text, name): return float(re.search(rf'^#define {name} (-?[\d.]+)', text, re.M)[1])


def stored(v, bits):
    """What a UNORM channel of `bits` bits hands back for v."""
    n = (1 << bits) - 1
    return round(v * n) / n


def frame(gloss):
    """Camera 150 cm over a floor, a wall 900 cm ahead. → (scene rows, raw depth rows, G-buffer rows, floor mask).
    post_light's view space has y down, so the floor is the lower half of the picture. The G-buffer's normal is up
    (octahedral (0.5, 1.0)); its z is `gloss` on the floor and 0 on the wall."""
    scene, depth, gbuf, floor = [], [], [], []
    for j in range(H):
        ndc_y = (j + 0.5) / H * 2.0 - 1.0
        z_floor = 150.0 / (ndc_y * TAN) if ndc_y > 1e-6 else 1e9
        on_floor = z_floor < 900.0
        z = z_floor if on_floor else 900.0
        scene.append([(0.05, 0.05, 0.05) if on_floor else (6.0, 5.0, 4.0)] * W)
        depth.append([NEAR / z - OFFSET] * W)
        gbuf.append([(0.5, 1.0, gloss if on_floor else 0.0, 0.0)] * W)
        floor.append(on_floor)
    return scene, depth, gbuf, floor


def ssr(gloss, defines=None):
    """nxr_pl_ssr on the GPU over the frame → (output rows, input rows, floor mask)."""
    scene, depth, gbuf, floor = frame(gloss)
    src = ''.join(f'#define {k} {v}\n' for k, v in (defines or {}).items()) + PL + '''
fragment float4 fx_main(fx_v in [[stage_in]], texture2d<float> scene [[texture(0)]], depth2d<float> depth [[texture(1)]], texture2d<float> gbuf [[texture(4)]])
{
    float3 hdr = scene.sample(nxr_pl_pt, in.uv, level(0)).xyz;
    return float4(nxr_pl_ssr(hdr, in.uv, 1.0, scene, depth, gbuf), 1.0);
}
'''
    out = fx.run(src, W, H, {0: fx.rgba(scene), 1: fx.depth(depth), 4: fx.rgba(gbuf)})
    return out, scene, floor


def added(out, scene, floor):
    """Largest change of any channel on a floor pixel, and how many floor pixels changed at all."""
    worst, n = 0.0, 0
    for j in range(H):
        if not floor[j]: continue
        for i in range(W):
            d = max(abs(out[j][i][c] - fx_f32(scene[j][i][c])) for c in range(3))     # the input as the float texture holds it
            worst = max(worst, d); n += d > 0.0
    return worst, n


class Contract(unittest.TestCase):
    def test_every_tag_is_under_the_guard_in_any_target_format(self):
        for text, name in ((PL, 'NXR_PL_TAG_MAX'), (AG, 'NXR_AG_TAG_MAX')):
            limit = default(text, name)
            self.assertEqual(limit, 0.4375, name)                                    # half an id over metal's 3/8
            for tag, v in TAGS.items():
                for bits in (8, 10, 16):
                    self.assertLess(stored(v, bits), limit - 0.05, (name, tag, bits))
        self.assertEqual(TAGS, {'skin': 0.125, 'hair': 0.25, 'metal': 0.375})

    def test_the_guard_is_under_every_gloss_range_the_recipe_uses(self):
        """So no world pixel loses a reflection to it: a surface below the guard was below the range's start already."""
        import json
        doc = json.loads((REPO / 'recipes/fire-emblem-three-houses/shader_patches.json').read_text())
        mins = {p['id']: float(p['defines']['NXR_PL_GLOSS_MIN']) for p in doc['patches'] if 'NXR_PL_GLOSS_MIN' in p.get('defines', {})}
        self.assertEqual(set(mins), {'sun_post_p5', 'sun_post_ag'})
        for pid, v in mins.items(): self.assertGreater(v, default(PL, 'NXR_PL_TAG_MAX'), pid)
        self.assertGreater(default(PL, 'NXR_PL_GLOSS_MIN'), default(PL, 'NXR_PL_TAG_MAX'))
        lo = float(re.search(r'^#define NXR_AG_GLOSS float2\(([\d.]+),', AG, re.M)[1])
        self.assertGreater(lo, default(AG, 'NXR_AG_TAG_MAX'))

    def test_the_ssr_takes_its_weight_from_the_guarded_function_only(self):
        body = PL[PL.index('static inline float3 nxr_pl_ssr('):PL.index('// ---- contact shadows')]
        self.assertIn('float g = nxr_pl_ssr_gloss(gb.NXR_PL_GLOSS_CH);', body)
        self.assertNotIn('smoothstep(NXR_PL_GLOSS_MIN', body)
        fn = PL[PL.index('static inline float nxr_pl_ssr_gloss('):PL.index('static inline float3 nxr_pl_ssr(')]
        self.assertLess(fn.index('if (ch <= NXR_PL_TAG_MAX) return 0.0;'), fn.index('smoothstep(NXR_PL_GLOSS_MIN'))
        gate = AG[AG.index('static inline float nxr_ag_floor_gate('):]
        self.assertLess(gate.index('if (gb.NXR_AG_GLOSS_CH <= NXR_AG_TAG_MAX) return 0.0;'), gate.index('smoothstep(NXR_AG_GLOSS.x'))

    @unittest.skipUnless(HAVE_METAL, 'no Metal compiler')
    def test_the_patched_composite_compiles_with_the_guard(self):
        text, _ = patchers.apply(fixtures.composite(), 'sun', 'sun_post', scene='fp_t_tcb_C', depth_slot=1, gbuf_slot=4, post_light=True,
                                 bloom='fp_t_tcb_10', defines={'NXR_PL_SSR_STRENGTH': '2.0'})
        self.assertIn('nxr_pl_ssr_gloss', text); self.assertEqual(apply_mod.metal_check(text), '')


@unittest.skipUnless(HAVE_FX, 'no Metal compiler or no GPU for core/shaders/preview/fx_run.m')
class OnTheGpu(unittest.TestCase):
    def test_a_glossy_floor_reflects_the_wall(self):
        """The frame does what it is for: without this the zeros below would prove nothing."""
        for defines in ({'NXR_PL_SSR_STRENGTH': '2.0'}, OPEN):
            worst, n = added(*ssr(1.0, defines))
            self.assertGreater(worst, 0.5, defines); self.assertGreater(n, 200, defines)

    def test_a_tagged_pixel_returns_its_input_bit_for_bit(self):
        for tag, v in TAGS.items():
            for bits in (8, 10):                                                     # the value as an RGBA8 or RGB10A2 target stores it
                for name, defines in (('recipe', {'NXR_PL_SSR_STRENGTH': '2.0', 'NXR_PL_GLOSS_MIN': '0.55', 'NXR_PL_GLOSS_FULL': '0.8'}), ('every gate open', OPEN)):
                    with self.subTest(tag=tag, bits=bits, tunables=name):
                        out, scene, floor = ssr(stored(v, bits), defines)
                        self.assertEqual(added(out, scene, floor), (0.0, 0))
                        for j in range(H):
                            for i in range(0, W, 7): self.assertEqual(tuple(out[j][i][:3]), tuple(fx_f32(c) for c in scene[j][i]))

    def test_an_untagged_character_pixel_reflects_nothing_either(self):
        self.assertEqual(added(*ssr(0.0, OPEN)), (0.0, 0))                           # cloth and every character without the patch: z is 0

    def test_without_the_guard_the_same_pixels_would_reflect(self):
        """Control: the gates opened and the guard off (NXR_PL_TAG_MAX under 0) gives chrome hair. The guard is what stops it."""
        off = {**OPEN, 'NXR_PL_TAG_MAX': '-1.0'}
        for tag, v in TAGS.items():
            worst, n = added(*ssr(stored(v, 10), off))
            self.assertGreater(worst, 0.5, tag); self.assertGreater(n, 200, tag)

    def test_with_the_recipes_gloss_range_the_guard_changes_no_pixel(self):
        """Phase 5 is the A/B baseline: its composite carries the guard too, and with its range (0.55 to 0.8, above the
        guard) the picture is the same with the guard and without it, for any gloss the G-buffer can hold."""
        recipe = {'NXR_PL_SSR_STRENGTH': '2.0', 'NXR_PL_GLOSS_MIN': '0.55', 'NXR_PL_GLOSS_FULL': '0.8', 'NXR_PL_SSR_UP': 'float2(-2.0, -1.5)'}
        some = 0
        for gloss in (0.0, 0.125, 0.25, 0.375, 0.4375, 0.44, 0.5, 0.56, 0.6, 0.7, 0.8, 0.9, 1.0):
            with self.subTest(gloss=gloss):
                on, scene, floor = ssr(gloss, recipe)
                off, _, _ = ssr(gloss, {**recipe, 'NXR_PL_TAG_MAX': '-1.0'})
                self.assertEqual(on, off)
                some += added(on, scene, floor)[1] > 0
        self.assertGreaterEqual(some, 5)                                             # and the range's upper part does reflect

    def test_just_over_the_guard_is_gloss_again(self):
        self.assertEqual(added(*ssr(0.4375, OPEN)), (0.0, 0))
        self.assertGreater(added(*ssr(0.45, OPEN))[0], 0.5)


def fx_f32(v):
    return struct.unpack('<f', struct.pack('<f', v))[0]


if __name__ == '__main__':
    unittest.main()
