"""Offline tests of the screen-space bounce (core/shaders/ssgi_bounce.metal, core/shader_patcher/ssgi.py).

    python3 -m unittest core.tests.test_ssgi_bounce -v

Layers:
* always: the Python reference (core/shaders/ssgi_reference.py): its defaults are the shader's, the ray directions have
  the density the energy argument needs, the receiver's side keeps the energy bound, and a made-up room behaves (a
  shaded wall beside a lit floor takes the floor's colour; a dim room takes nothing);
* with the Metal compiler and a GPU: the shader itself, run over the same room by core/shaders/preview/fx_run.m, equals
  the reference and keeps the bound; the patched composite fixture compiles;
* with FE3H's build on this Mac: the bounce on top of the Phase 5 set compiles in each of the game's composite shaders.
"""
import json, math, unittest

from core.shader_patcher import apply as apply_mod, patchers, ssgi
from core.shader_patcher.msl import Msl, PatchError
from core.shaders import ssgi_reference as R
from core.tests import fixtures, fx_harness
from core.tests.test_core import EXTRACT, HAVE_GAME, HAVE_METAL, LIB, REPO, TITLE
from core.tests.test_post_light import p5_composite

HAVE_FX = HAVE_METAL and fx_harness.available()
ON = {'NXR_SSGI_STRENGTH': '1.0'}
VIEW = R.view_matrix(*R.IDENTITY_WV)
LIT = (1.0, 0.78, 0.45)
OPEN = {'STRENGTH': 1.0, 'DEBUG': 1, 'SRC': (0.0, 0.01), 'RECV': (50.0, 60.0), 'MAX': 100.0, 'ALBEDO': 1.0}     # every gate open: the gather itself


def lcg(seed):
    """A fixed stream of numbers in 0..1 (no `random`: the same on every Python)."""
    s = seed
    while True:
        s = (s * 6364136223846793005 + 1442695040888963407) & (2 ** 64 - 1)
        yield (s >> 11) / float(2 ** 53)


def kind(frame, x, y):
    n = frame.normal_world(((x + 0.5) / frame.w, (y + 0.5) / frame.h))
    return 'floor' if n[1] > 0.9 else 'back' if n[2] > 0.9 else 'left'


def band(frame, values, what, rows):
    v = [values[y][x] for y in rows for x in range(frame.w) if kind(frame, x, y) == what]
    return v


def shader(params, has_view):
    """The harness's fragment function around the module: hdr is the scene itself, the view matrix the identity camera's."""
    head = ''.join(f'#define {k} {v}\n' for k, v in R.defines(params).items())
    return head + R.METAL.read_text() + '''
fragment float4 fx_main(fx_v in [[stage_in]], texture2d<float> scene [[texture(0)]], depth2d<float> depth [[texture(1)]], texture2d<float> gbuf [[texture(4)]])
{
    float3 hdr = scene.sample(nxr_gi_pt, in.uv, level(0)).xyz;
    float3x3 view = nxr_ssgi_view(float4(1.0, 0.0, 0.0, 0.0), float4(0.0, 1.0, 0.0, 0.0), float4(0.0, 0.0, 1.0, 0.0));
    return float4(nxr_ssgi_bounce(hdr, in.uv, 1.0, scene, depth, gbuf, 1.0, view, %s), 1.0);
}
''' % ('1.0' if has_view else '0.0')


def on_gpu(frame, params, has_view, depth_rows=None):
    tex = {0: fx_harness.rgba(frame.scene), 1: fx_harness.depth(depth_rows or frame.depth), 4: fx_harness.rgba([[(*c, 0.0, 0.0) for c in row] for row in frame.gbuf])}
    return [[c[:3] for c in row] for row in fx_harness.run(shader(params, has_view), frame.w, frame.h, tex)]


class Reference(unittest.TestCase):
    def test_defaults_are_the_shaders(self):
        self.assertEqual(R.metal_defaults(), R.DEFAULTS)
        self.assertEqual(R.DEFAULTS['STRENGTH'], 0.0)                                           # off unless a recipe asks
        self.assertLessEqual(R.DEFAULTS['ALBEDO'], 1.0)

    def test_directions_have_the_cosine_density(self):
        # With density cos / pi: every direction is in the hemisphere, E[cos] = 2/3 and E[direction] = (2/3) n.
        for n in ((0.0, -1.0, 0.0), (0.0, 0.0, -1.0), R.normalize((0.3, -0.8, -0.5)), (1.0, 0.0, 0.0)):
            N, s, mean = 48, 0.0, [0.0, 0.0, 0.0]
            for i in range(N):
                for j in range(N):
                    d = R.hemisphere_dir(n, (i + 0.5) / N, (j + 0.5) / N)
                    self.assertAlmostEqual(R.dot(d, d), 1.0, places=9)
                    c = R.dot(d, n); self.assertGreaterEqual(c, 0.0)
                    s += c; mean = [m + x for m, x in zip(mean, d)]
            self.assertAlmostEqual(s / N / N, 2.0 / 3.0, places=3)
            for m, x in zip(mean, n): self.assertAlmostEqual(m / N / N, 2.0 / 3.0 * x, places=3)

    def test_a_quad_covers_every_stratum_once(self):
        for rays in (1, 2, 3):
            total = 4 * rays
            slots = [lane + 4.0 * k for lane in range(4) for k in range(rays)]
            self.assertEqual(sorted(slots), [float(i) for i in range(total)])                    # azimuth strata
            self.assertEqual(sorted(math.fmod(s * 2.0 + 1.0, total) for s in slots),
                             sorted([float(i) for i in range(1, total, 2)] * 2))                 # elevation: the odd strata, twice each

    def test_march_parameter(self):
        f = R.Frame(1, 1, [[0.5]], [[(0.0, 0.0, 0.0)]])
        for jit in (0.0, 0.5, 0.999):
            t = [f.t(i, jit) for i in range(f.p['STEPS'])]
            self.assertEqual(t, sorted(t)); self.assertGreater(t[0], 0.0); self.assertLessEqual(t[-1], 1.0)
        self.assertLess(f.t(1, 0.5) - f.t(0, 0.5), f.t(4, 0.5) - f.t(3, 0.5))                    # denser near the surface

    def test_octahedral_and_view(self):
        g = lcg(7)
        for _ in range(200):
            n = R.normalize(tuple(next(g) * 2.0 - 1.0 for _ in range(3)))
            for a, b in zip(R.oct_decode(R.oct_encode(n)), n): self.assertAlmostEqual(a, b, places=9)
        self.assertEqual(R.to_view(VIEW, (0.0, 1.0, 0.0)), (0.0, -1.0, 0.0))                     # the world's up is -y in the module's view space
        self.assertEqual(R.to_view(VIEW, (0.0, 0.0, 1.0)), (0.0, 0.0, -1.0))                     # a wall facing the viewer

    def test_the_receivers_side_keeps_the_energy_bound(self):
        g = lcg(11)
        P = {'STRENGTH': 1.0}
        full = {**R.DEFAULTS, **P}
        for _ in range(4000):
            hdr = tuple(next(g) ** 3 * 2.0 for _ in range(3)); gathered = tuple(next(g) * 3.0 for _ in range(3))
            sky, z = next(g), next(g) * 14000.0
            b = R.apply(hdr, gathered, z, sky, P)
            for bc, gc in zip(b, gathered):
                self.assertGreaterEqual(bc, 0.0)
                self.assertLessEqual(bc, full['ALBEDO'] * gc + 1e-12)                            # never more than a Lambert surface reflects of it
            self.assertLessEqual(R.luma(b), full['MAX'] + 1e-9)
            self.assertLessEqual(R.luma(R.apply(hdr, gathered, z, 0.0, P)), R.luma(R.apply(hdr, gathered, z, 1.0, P)) + 1e-12)   # indoors never more
        self.assertEqual(R.apply((0.1, 0.1, 0.1), (1.0, 1.0, 1.0), 500.0, 1.0, {'STRENGTH': 0.0}), (0.0, 0.0, 0.0))
        self.assertEqual(R.apply((2.0, 2.0, 2.0), (1.0, 1.0, 1.0), 500.0, 1.0, P), (0.0, 0.0, 0.0))                   # a bright receiver takes none
        self.assertEqual(R.apply((0.1, 0.1, 0.1), (1.0, 1.0, 1.0), 13000.0, 1.0, P), (0.0, 0.0, 0.0))                 # nor one past the range
        warm = R.apply((0.1, 0.1, 0.1), LIT, 500.0, 1.0, P)
        self.assertGreater(warm[0], warm[1]); self.assertGreater(warm[1], warm[2])                                    # a grey wall takes the source's colour
        red = R.apply((0.2, 0.02, 0.02), (1.0, 1.0, 1.0), 500.0, 1.0, P)
        self.assertGreater(red[0], 5.0 * red[1])                                                                      # and a red one stays red

    def test_gathering_under_a_lit_floor(self):
        # Every gate open, 16 rays a pixel, the whole floor lit. A wall element above an endless lit floor sees it in
        # half its cosine-weighted hemisphere, so nothing may gather more than L / 2 from the floor (plus the little the
        # shaded walls give each other), and the wall's foot should get a good share of that.
        f = R.room(params={**OPEN, 'QUAD': 0, 'RAYS': 16}, lit_from_x=-1e9)
        g = [[c[0] for c in row] for row in f.gather(VIEW)]
        shade = 0.07
        self.assertLessEqual(max(max(row) for row in g), 0.5 * LIT[0] + 0.5 * shade)
        foot, mid, top = band(f, g, 'back', range(26, 31)), band(f, g, 'back', range(17, 22)), band(f, g, 'back', range(3, 8))
        mean = lambda v: sum(v) / len(v)
        self.assertGreater(mean(foot), 0.15); self.assertLess(mean(foot), 0.5)
        self.assertGreater(mean(foot), 2.0 * mean(mid)); self.assertGreater(mean(mid), 5.0 * mean(top))               # it falls off up the wall
        self.assertLess(mean(band(f, g, 'floor', range(34, 40))), 0.02)                                               # the floor does not light itself

    def test_room(self):
        P = {'STRENGTH': 1.0, 'DEBUG': 1}
        f = R.room(params=P)
        b = f.bounce(view=VIEW)
        top = max(max(c) for row in f.scene for c in row)
        for row in b:
            for c in row:
                for v in c: self.assertGreaterEqual(v, 0.0); self.assertLessEqual(v, f.p['ALBEDO'] * top + 1e-9)
                self.assertLessEqual(R.luma(c), f.p['MAX'] + 1e-9)
        lit = [c for y in range(22, 31) for x in range(f.w) for c in [b[y][x]] if kind(f, x, y) == 'back' and max(c) > 0.0]
        self.assertGreater(len(lit), 60)                                                         # the wall's foot is reached
        s = [sum(c[k] for c in lit) for k in range(3)]
        self.assertGreater(s[0], s[1]); self.assertGreater(s[1], s[2])                           # and what it gets is warm, as the floor
        self.assertEqual(max(max(c) for c in band(f, b, 'floor', range(33, 40))), 0.0)           # the sunlit floor itself: bright, so none
        self.assertLess(max(max(c) for c in band(f, b, 'back', range(0, 6))), 0.02)              # high on the wall, out of reach
        # the same room with no sunlit patch: nothing is a source, nothing is added anywhere
        dark = R.room(params=P, lit=(0.07, 0.075, 0.09)).bounce(view=VIEW)
        self.assertEqual(max(max(c) for row in dark for c in row), 0.0)
        # a patch half as bright gives less
        dim = R.room(params=P, lit=tuple(0.6 * v for v in LIT)).bounce(view=VIEW)
        self.assertLess(sum(max(c) for row in dim for c in row), 0.7 * sum(max(c) for row in b for c in row))

    def test_strength_zero_and_no_gbuffer(self):
        f = R.room(params={'DEBUG': 1})
        self.assertEqual(max(max(c) for row in f.bounce(view=VIEW) for c in row), 0.0)
        g = R.room(params={'STRENGTH': 1.0, 'DEBUG': 1, 'GBUF': 0})
        self.assertIsNone(g.gbuf)
        self.assertGreater(sum(max(c) for row in g.bounce() for c in row), 1.0)                  # depth normals alone still carry it


@unittest.skipUnless(HAVE_FX, 'no Metal compiler or no GPU for core/shaders/preview/fx_run.m')
class ShaderOnTheGpu(unittest.TestCase):
    def compare(self, params, has_view, **room):
        f = R.room(params=params, **room)
        gpu, ref = on_gpu(f, params, has_view), f.bounce(view=VIEW if has_view else None)
        err = [max(abs(a - b) for a, b in zip(gpu[y][x], ref[y][x])) for y in range(f.h) for x in range(f.w)]
        self.assertLess(max(err), 5e-3, (params, has_view)); self.assertLess(sum(err) / len(err), 1e-4)
        self.assertGreater(sum(max(c) > 1e-3 for row in gpu for c in row), 200)                  # and it is not a comparison of two empty frames
        return f, gpu

    def test_the_shader_is_the_reference(self):
        for has_view in (False, True):
            self.compare({'STRENGTH': 1.0, 'DEBUG': 1}, has_view)                                # the quad-shared default
            self.compare({'STRENGTH': 1.0, 'DEBUG': 1, 'QUAD': 0, 'RAYS': 4}, has_view)
        self.compare({'STRENGTH': 1.0, 'DEBUG': 1, 'RAYS': 2, 'STEPS': 6, 'REFINE': 2}, True)
        self.compare({**OPEN, 'QUAD': 0, 'RAYS': 6}, True, lit_from_x=-1e9)

    def test_energy_bound_on_the_gpu(self):
        for params in ({'STRENGTH': 1.0, 'DEBUG': 1}, {**OPEN, 'RAYS': 2}):
            f = R.room(params=params, lit_from_x=-1e9)
            gpu = on_gpu(f, params, True)
            top = [max(c[k] for row in f.scene for c in row) for k in range(3)]
            for row in gpu:
                for c in row:
                    for k in range(3):
                        self.assertGreaterEqual(c[k], 0.0); self.assertLessEqual(c[k], f.p['ALBEDO'] * top[k] + 1e-6)
                    self.assertLessEqual(R.luma(c), f.p['MAX'] + 1e-6)

    def test_off_is_the_frame_bit_for_bit(self):
        f = R.room()
        for params in ({}, {'STRENGTH': 1.0}):                                                   # strength 0; and strength 1 on the 1x1 depth stand-in
            gpu = on_gpu(f, params, False, depth_rows=None if not params else [[1.0]])
            import struct
            for y in range(f.h):
                for x in range(f.w): self.assertEqual(gpu[y][x], struct.unpack('<3f', struct.pack('<3f', *f.scene[y][x])))

    def test_a_dim_room_takes_nothing(self):
        params = {'STRENGTH': 1.0, 'DEBUG': 1}
        gpu = on_gpu(R.room(params=params, lit=(0.07, 0.075, 0.09)), params, True)
        self.assertEqual(max(max(c) for row in gpu for c in row), 0.0)


class Patcher(unittest.TestCase):
    def test_the_bounce_goes_ahead_of_the_haze(self):
        base, _ = p5_composite(gbuf_slot=4)
        text, rep = ssgi.apply(base, defines=ON)
        self.assertEqual(rep, {'bounce': True, 'gbuf': True, 'view': False})
        lines = text.split('\n')
        i = next(n for n, l in enumerate(lines) if 'float3 nxr_gi_hdr = nxr_ssgi_bounce(float3(_139, _141, _143), ' in l)
        self.assertIn('nxr_pl_sky = nxr_pl_sky_frac(', lines[i - 1])
        self.assertTrue(lines[i].endswith('spvDescriptorSet0.fp_t_tcb_C, nxr_scene_depth, nxr_scene_gbuf, nxr_pl_sky, float3x3(1.0), 0.0);'))
        self.assertEqual([l.strip() for l in lines[i + 1:i + 4]], ['_139 = nxr_gi_hdr.x;', '_141 = nxr_gi_hdr.y;', '_143 = nxr_gi_hdr.z;'])
        self.assertIn('nxr_sun_hdr = nxr_sun_post(float3(_139, _141, _143)', lines[i + 4])       # sun_post then takes the lifted value
        self.assertTrue(lines[i].startswith('    ') and not lines[i].startswith('     '))        # top level: the quad is whole
        self.assertEqual(Msl(text).patched, ['agx_hdr', 'gtao', 'ssgi_bounce', 'sun_post_p5'])
        for decl in (', depth2d<float> nxr_scene_depth [[texture(1)]]', ', texture2d<float> nxr_scene_gbuf [[texture(4)]]'):
            self.assertEqual(text.count(decl), base.count(decl)); self.assertEqual(text.count(decl), 1)               # no new slot
        self.assertEqual(len(text.split('\n')) - len(base.split('\n')), len((R.METAL.read_text().rstrip('\n')).split('\n')) + 1 + 3 + 4 + 1)   # insert-only: defines, module + its two marks and a blank, 4 lines, the patch mark

    def test_without_the_gbuffer_slot(self):
        base, _ = p5_composite()
        text, rep = ssgi.apply(base, defines=ON)
        self.assertEqual(rep, {'bounce': True, 'gbuf': False, 'view': False})
        self.assertIn('#define NXR_SSGI_GBUF 0\n', text)                                         # the scene texture stands in and is never read as normals
        self.assertIn('nxr_scene_depth, spvDescriptorSet0.fp_t_tcb_C, nxr_pl_sky, float3x3(1.0), 0.0);', text)
        with self.assertRaises(PatchError): ssgi.apply(base, defines=ON, camera_buffer=26)

    def test_with_the_camera_block(self):
        base, _ = p5_composite(gbuf_slot=4)
        text, rep = ssgi.apply(base, defines=ON, camera_buffer=26)
        self.assertTrue(rep['view'])
        self.assertIn(', constant nxr_camera& nxr_cam [[buffer(26)]])', text)
        self.assertIn('nxr_ssgi_view(nxr_cam.wv[0], nxr_cam.wv[1], nxr_cam.wv[2]), nxr_cam.flags.x);', text)
        self.assertLess(text.index('// nxr:module nxr_camera'), text.index('// nxr:module ssgi_bounce'))

    def test_refusals(self):
        with self.assertRaises(PatchError): ssgi.apply(fixtures.composite(), defines=ON)                               # no sun_post at all
        plain, _ = patchers.apply(fixtures.composite(), 'sun', 'sun_post', scene='fp_t_tcb_C')
        with self.assertRaises(PatchError): ssgi.apply(plain, defines=ON)                                              # sun_post without post_light
        once, _ = ssgi.apply(p5_composite(gbuf_slot=4)[0], defines=ON)
        with self.assertRaises(PatchError): ssgi.apply(once, defines=ON)

    def test_module_contract(self):
        src = R.METAL.read_text()
        self.assertRegex(src, r'#define NXR_SSGI_STRENGTH 0\.0\b')
        self.assertIn('if (NXR_SSGI_STRENGTH <= 0.0 || depth.get_width() <= 1u) return hdr;', src)
        self.assertNotIn('[[texture(', src); self.assertNotIn('[[buffer(', src)                  # slots are the patcher's business
        self.assertNotIn('/ ws', src.split('nxr_gi_trace')[1].split('nxr_ssgi_gather')[0])       # a ray is never renormalised by its hits


@unittest.skipUnless(HAVE_METAL, 'no Metal compiler')
class Compiles(unittest.TestCase):
    def test_fixtures(self):
        base, _ = p5_composite(gbuf_slot=4)
        for kw in ({}, {'camera_buffer': 26}):
            for d in (ON, {**ON, 'NXR_SSGI_QUAD': '0', 'NXR_SSGI_RAYS': '6'}, {**ON, 'NXR_SSGI_DEBUG': '1', 'NXR_SSGI_RAYS': '2', 'NXR_SSGI_REFINE': '0'}):
                self.assertEqual(apply_mod.metal_check(ssgi.apply(base, defines=d, **kw)[0]), '', (kw, d))
        self.assertEqual(apply_mod.metal_check(ssgi.apply(p5_composite()[0], defines=ON)[0]), '')


@unittest.skipUnless(HAVE_GAME, 'FE3H build not on this Mac')
class Fe3h(unittest.TestCase):
    COMPOSITES = ['1abcf3e67b889673', 'b62363f4324d97db', 'd173c968bf96d599']

    @classmethod
    def setUpClass(cls):
        import os
        os.environ.setdefault('DM_GAME', TITLE)
        roles = json.loads((REPO / 'recipes/fire-emblem-three-houses/shader_roles.json').read_text())
        patches = json.loads((REPO / 'recipes/fire-emblem-three-houses/shader_patches.json').read_text())
        game = json.loads((REPO / 'recipes/fire-emblem-three-houses/game.json').read_text())
        cls.set = [p for p in game['shaders']['sets']['phase5'] if p in ('agx_hdr', 'gtao_p5', 'bloom_warm', 'sun_post_p5')]   # the patches of the composite
        cls.report, cls.texts = apply_mod.run(TITLE, EXTRACT, LIB, roles, patches, only=cls.set)

    def test_the_phase5_composites_take_the_bounce(self):
        self.assertEqual(sorted(self.report['sun_post_p5']['keys']), self.COMPOSITES)
        for k in self.COMPOSITES:
            text, rep = ssgi.apply(self.texts[k], defines=ON)
            self.assertEqual(rep, {'bounce': True, 'gbuf': True, 'view': False}, k)
            lines = text.split('\n')
            i = next(n for n, l in enumerate(lines) if 'float3 nxr_gi_hdr = nxr_ssgi_bounce(' in l)
            self.assertIn('nxr_pl_sky_frac(nxr_scene_depth', lines[i - 1]); self.assertIn('nxr_sun_hdr = nxr_sun_post(', lines[i + 4])
            self.assertIn('ssgi_bounce', Msl(text).patched)

    @unittest.skipUnless(HAVE_METAL, 'no Metal compiler')
    def test_they_compile(self):
        for k in self.COMPOSITES:
            self.assertEqual(apply_mod.metal_check(ssgi.apply(self.texts[k], defines=ON)[0]), '', k)
            self.assertEqual(apply_mod.metal_check(ssgi.apply(self.texts[k], defines={**ON, 'NXR_SSGI_RAYS': '2'}, camera_buffer=26)[0]), '', k)


if __name__ == '__main__':
    unittest.main()
