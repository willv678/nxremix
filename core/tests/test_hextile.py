"""Offline tests of stochastic hex-tiling: core/shaders/env_hextile.metal and the env_pbr_hex patcher (core/shader_patcher/hextile.py).

    python3 -m unittest discover -s core/tests -v

Layers as in test_core.py: the module's geometry through a Python mirror written here (its constants are read out of the
.metal file, so the two cannot drift apart silently) and the patcher on hand-written fixtures, always; the Metal compiler
when present; FE3H's build when on this Mac (the game's stock MSL read in place, nothing written).
The pictures are core/shaders/preview/hextile_preview.m's job (docs/hextile_handoff.md).
"""
import copy, json, math, os, random, re, unittest

from core.shader_patcher import apply as apply_mod, hextile, patchers
from core.shader_patcher.msl import PatchError
from core.tests import fixtures
from core.tests.test_core import EXTRACT, HAVE_GAME, HAVE_METAL, LIB, REPO, TITLE

MODULE = (REPO / 'core/shaders/env_hextile.metal').read_text()
POM = dict(normal='fp_t_tcb_C', spec='fp_t_tcb_A', albedo='fp_t_tcb_8', gloss_channel='x', pom_scale=0.035, pom_steps=16)
HEAD = '#include <metal_stdlib>\nusing namespace metal;\n'


def const(pattern):
    m = re.search(pattern, MODULE)
    assert m, pattern
    return [float(x) for x in m.groups()]


SCALE, = const(r'#define NXR_HEX_SCALE (\d+\.\d+)')
EXP, = const(r'#define NXR_HEX_EXP (\d+\.\d+)')
CUT, = const(r'#define NXR_HEX_CUT (\d+\.\d+)')
SKEW_X, SKEW_Y = const(r'float2 sk = float2\(p\.x - (\d+\.\d+) \* p\.y, (\d+\.\d+) \* p\.y\);')
CEN_X, CEN_Y = const(r'float2 c = float2\(float\(v\.x\) \+ (\d+\.\d+) \* float\(v\.y\), (\d+\.\d+) \* float\(v\.y\)\) / float\(NXR_HEX_SCALE\);')
TAG_OFF, TAG_OFFSET, TAG_QUARTER = const(r'return b >= (\d+\.\d+) \? -1 : \(b >= (\d+\.\d+) \? 0 : \(b >= (\d+\.\d+) \? 1 : 2\)\);')
M32 = 0xFFFFFFFF


# ---- the module's geometry, line for line ---------------------------------------------------------------------------
def rand(v):
    """nxr_hex_rand: three numbers in [0, 1) for a lattice vertex, from 32-bit integer arithmetic."""
    x = [v[0] & M32, v[1] & M32, 0x9E3779B9]
    x = [(a * 1664525 + 1013904223) & M32 for a in x]

    def mix():
        x[0] = (x[0] + x[1] * x[2]) & M32; x[1] = (x[1] + x[2] * x[0]) & M32; x[2] = (x[2] + x[0] * x[1]) & M32
    mix()
    x = [a ^ (a >> 16) for a in x]
    mix()
    return [(a >> 8) / 16777216.0 for a in x]


def lattice(uv, scale=SCALE):
    """The triangle the point is in → [(vertex, barycentric weight)] * 3, in the module's slot order."""
    px, py = uv[0] * scale, uv[1] * scale
    sx, sy = px - SKEW_X * py, SKEW_Y * py
    bx, by = math.floor(sx), math.floor(sy)
    fx, fy = sx - bx, sy - by
    t = 1.0 - fx - fy
    up = t < 0.0
    b = (-t, 1.0 - fy, 1.0 - fx) if up else (t, fx, fy)
    v0 = (bx + 1, by + 1) if up else (bx, by)
    return [(v0, b[0]), ((bx + 1, by), b[1]), ((bx, by + 1), b[2])]


def centre(v, scale=SCALE): return ((v[0] + CEN_X * v[1]) / scale, CEN_Y * v[1] / scale)


def cell(v, mode, aspect, uv, scale=SCALE):
    """nxr_hex_cell → (st, m): the hexagon's texture coordinate for uv, and its transform's rows (m00, m01, m10, m11)."""
    r = rand(v)
    c = centre(v, scale)
    cs, sn = 1.0, 0.0
    if mode == 1:
        q = int(r[2] * 4.0) & 3
        cs, sn = (1.0, 0.0, -1.0, 0.0)[q], (0.0, 1.0, 0.0, -1.0)[q]
    elif mode == 2:
        a = r[2] * 6.2831853
        cs, sn = math.cos(a), math.sin(a)
    m = (cs, -sn * aspect, sn / aspect, cs)
    d = (uv[0] - c[0], uv[1] - c[1])
    return (m[0] * d[0] + m[1] * d[1] + c[0] + r[0], m[2] * d[0] + m[3] * d[1] + c[1] + r[1]), m


def unturn(n, m):
    """nxr_hex_unturn: a hexagon's sampled normal xy (y up) → the slope in the frame of the untransformed uv."""
    p = (n[0], -n[1])
    q = (m[0] * p[0] + m[2] * p[1], m[1] * p[0] + m[3] * p[1])
    pl, ql = math.hypot(*p), math.hypot(*q)
    if ql > 1e-12: q = (q[0] * pl / ql, q[1] * pl / ql)
    return (q[0], -q[1])


def weights(b, exp=EXP, cut=CUT):
    g = [max(min(x, 1.0), 0.0) ** exp for x in b]
    s = sum(g)
    return [max(x / s - cut, 0.0) for x in g]


def mode_of(blue): return -1 if blue >= TAG_OFF else (0 if blue >= TAG_OFFSET else (1 if blue >= TAG_QUARTER else 2))


class Geometry(unittest.TestCase):
    def setUp(self): self.rng = random.Random(7)

    def points(self, n, span=40.0): return [(self.rng.uniform(-span, span), self.rng.uniform(-span, span)) for _ in range(n)]

    def test_barycentrics(self):
        for uv in self.points(2000):
            tri = lattice(uv)
            self.assertAlmostEqual(sum(w for _, w in tri), 1.0, places=9)
            self.assertTrue(all(-1e-9 <= w <= 1.0 + 1e-9 for _, w in tri))
            self.assertEqual(len({v for v, _ in tri}), 3)

    def test_a_vertex_has_all_the_weight_at_its_own_centre(self):
        """Ties the vertex position nxr_hex_cell turns about to the skew nxr_hex_setup finds the triangle with."""
        for vx in range(-6, 7):
            for vy in range(-6, 7):
                c = centre((vx, vy))
                near = (c[0] + 1e-7, c[1] + 2e-7)                           # just inside one of the six triangles around it
                w = dict(lattice(near))
                self.assertAlmostEqual(w[(vx, vy)], 1.0, places=5)
        a, b = centre((0, 0)), centre((1, 0)); c = centre((0, 1))
        side = [math.dist(a, b), math.dist(a, c), math.dist(b, c)]
        self.assertAlmostEqual(max(side) / min(side), 1.0, places=5)        # equilateral: hexagons, not lozenges

    def test_no_step_across_a_triangle_edge(self):
        """Either side of an edge names the same vertices with the same weights (the third one, on each side, is at zero):
        the blend has no seam along the lattice."""
        for uv in self.points(3000):
            for dx, dy in ((2e-4, 0.0), (0.0, 2e-4), (1.4e-4, -1.4e-4)):
                a, b = dict(lattice(uv)), dict(lattice((uv[0] + dx, uv[1] + dy)))
                for v in set(a) | set(b):
                    self.assertAlmostEqual(a.get(v, 0.0), b.get(v, 0.0), delta=2e-3)

    def test_cut_weights_are_continuous_and_drop_small_hexagons(self):
        self.assertEqual(weights((1.0, 0.0, 0.0))[1:], [0.0, 0.0])
        one = more = 0
        for uv in self.points(4000):
            b = [w for _, w in lattice(uv)]
            g = weights(b)
            self.assertGreater(max(g), 0.3 - CUT)
            live = sum(x > 0.0 for x in g); one += live == 1; more += live > 1
            g2 = weights([w for _, w in lattice((uv[0] + 1e-5, uv[1]))])
            if {v for v, _ in lattice(uv)} == {v for v, _ in lattice((uv[0] + 1e-5, uv[1]))}:
                self.assertLess(max(abs(x - y) for x, y in zip(sorted(g), sorted(g2))), 1e-3)    # no threshold step
        self.assertGreater(one / (one + more), 0.4)                         # the saving: this share of pixels fetches one hexagon only

    def test_random_numbers(self):
        seen, turns, total = set(), set(), [0.0, 0.0, 0.0]
        for vx in range(-32, 32):
            for vy in range(-32, 32):
                r = rand((vx, vy))
                self.assertTrue(all(0.0 <= x < 1.0 for x in r))
                seen.add(tuple(r)); turns.add(int(r[2] * 4.0) & 3)
                total = [a + b for a, b in zip(total, r)]
        self.assertEqual(len(seen), 64 * 64)                                # no two vertices share a hexagon
        self.assertEqual(turns, {0, 1, 2, 3})
        for t in total: self.assertAlmostEqual(t / 4096, 0.5, delta=0.03)
        self.assertEqual(rand((3, -5)), rand((3, -5)))                      # integer bits: the same for every pixel around a vertex

    def test_modes(self):
        for v in ((0, 0), (3, -2), (-7, 11)):
            c = centre(v); r = rand(v)
            for mode in (0, 1, 2):
                st, m = cell(v, mode, 1.0, c)
                self.assertAlmostEqual(st[0], c[0] + r[0]); self.assertAlmostEqual(st[1], c[1] + r[1])   # turned about its own centre
                self.assertAlmostEqual(m[0] * m[3] - m[1] * m[2], 1.0, places=6)                       # never mirrored, never scaled
            self.assertEqual(cell(v, 0, 0.5, c)[1], (1.0, -0.0, 0.0, 1.0))                             # offset only: no turn at all
            self.assertTrue(all(abs(x) in (0.0, 1.0) for x in cell(v, 1, 1.0, c)[1]))                  # quarter turns
        # On a texture that is not square the turn is one in texels: D M D^-1 is a rotation (D = diag(1, height / width)).
        for aspect in (0.5, 2.0):
            _, m = cell((2, 5), 2, aspect, (0.3, 0.7))
            r = (m[0], m[1] / aspect, m[2] * aspect, m[3])
            self.assertAlmostEqual(r[0] * r[0] + r[2] * r[2], 1.0, places=6); self.assertAlmostEqual(r[0] * r[1] + r[2] * r[3], 0.0, places=6)

    def test_gradients_follow_the_transform(self):
        """What the module hands gradient2d is M times the surface's own derivative: the finite difference of the
        hexagon's coordinate along the same step."""
        for uv in self.points(50, 5.0):
            v = lattice(uv)[0][0]
            for mode in (0, 1, 2):
                st, m = cell(v, mode, 1.0, uv)
                g = (3e-4, -1e-4)
                st2, _ = cell(v, mode, 1.0, (uv[0] + g[0], uv[1] + g[1]))
                self.assertAlmostEqual(st2[0] - st[0], m[0] * g[0] + m[1] * g[1], places=9)
                self.assertAlmostEqual(st2[1] - st[1], m[2] * g[0] + m[3] * g[1], places=9)

    def test_a_turned_hexagon_keeps_its_normals_facing_the_right_way(self):
        """A height field read through a hexagon's transform: the normal of what is on screen (the slope of the height
        along uv) must be what nxr_hex_unturn makes of the normal stored in the map (the slope along st)."""
        def height(s, t): return math.sin(5.0 * s + 0.3) * math.cos(3.0 * t - 0.2) + 0.4 * math.sin(2.0 * s * t)

        def normal_xy(f, x, y, e=1e-5):                                     # a normal map's xy: x right, y up, v running down
            return (-(f(x + e, y) - f(x - e, y)) / (2 * e), (f(x, y + e) - f(x, y - e)) / (2 * e))
        for uv in self.points(60, 3.0):
            v = lattice(uv)[self.rng.randrange(3)][0]
            for mode, aspect in ((0, 1.0), (1, 1.0), (2, 1.0), (2, 0.5), (1, 2.0)):
                st, m = cell(v, mode, aspect, uv)
                stored = normal_xy(height, *st)
                seen = normal_xy(lambda a, b: height(*cell(v, mode, aspect, (a, b))[0]), *uv)
                got = unturn(stored, m)
                if math.hypot(*seen) < 1e-3: continue
                cosine = (got[0] * seen[0] + got[1] * seen[1]) / (math.hypot(*got) * math.hypot(*seen))
                self.assertGreater(cosine, 0.99999, (mode, aspect))
                self.assertAlmostEqual(math.hypot(*got), math.hypot(*stored), places=9)                # the relief's strength is the map's
                if aspect == 1.0:
                    self.assertAlmostEqual(got[0], seen[0], places=4); self.assertAlmostEqual(got[1], seen[1], places=4)
        # the wrong way round (turning the slope with the picture instead of against it) fails this test
        st, m = cell((1, 1), 2, 1.0, (0.4, 0.9))
        stored = normal_xy(height, *st)
        wrong = unturn(stored, (m[0], m[2], m[1], m[3]))
        seen = normal_xy(lambda a, b: height(*cell((1, 1), 2, 1.0, (a, b))[0]), 0.4, 0.9)
        self.assertGreater(math.hypot(wrong[0] - seen[0], wrong[1] - seen[1]), 0.1)


class Contract(unittest.TestCase):
    def test_the_tag_values_the_header_documents(self):
        self.assertEqual([mode_of(b / 255.0) for b in (255, 231, 128, 102, 56, 0)], [-1, -1, -1, 0, 1, 2])
        for write in ('write 102', 'write 56', 'write 0'): self.assertIn(write, MODULE)
        # every replacement normal map written so far has z or 1.0 in blue: far above the line, with room for block compression
        self.assertGreaterEqual(TAG_OFF, 0.5)
        for a, b in ((102, TAG_OFF), (102, TAG_OFFSET), (56, TAG_OFFSET), (56, TAG_QUARTER), (0, TAG_QUARTER)):
            self.assertGreater(abs(a / 255.0 - b), 0.08)                    # a written tag is at least 20 / 255 from a threshold

    def test_every_fetch_has_explicit_derivatives(self):
        """No implicit mip selection anywhere in the module: a sample either passes gradient2d (taken from the continuous
        uv, through the hexagon's transform) or names its level. The module itself never calls dfdx / dfdy."""
        code = '\n'.join(l.split('//')[0] for l in MODULE.split('\n'))
        calls = re.findall(r'\.sample\(([^;]*);', code)
        self.assertGreaterEqual(len(calls), 9)
        for c in calls: self.assertTrue('gradient2d(' in c or 'level(' in c, c)
        self.assertNotIn('dfdx', code); self.assertNotIn('dfdy', code)
        self.assertIn('if (!(w > 0.0)) return h;', code)                    # distance and size gate ahead of the tag fetch and every sample
        self.assertLess(code.index('if (!(w > 0.0)) return h;'), code.index('int mode = nxr_hex_mode(normal_map);'))
        self.assertLess(code.index('if (mode < 0) return h;'), code.index('float2 p = uv * float(NXR_HEX_SCALE);'))

    def test_defaults(self):
        self.assertIn('#define NXR_HEX_FORCE_MODE -1', MODULE)               # the tag decides unless a recipe says otherwise
        soft, = const(r'#define NXR_HEX_FADE_SOFT (\d+\.\d+)'); hgt, = const(r'#define NXR_HEX_FADE_HEIGHT (\d+\.\d+)')
        self.assertLess(soft + hgt, 1.0)                                    # so the cross-fade ends at exactly 0 and 1
        self.assertLess(CUT, 1.0 / 3.0)


class Patcher(unittest.TestCase):
    def apply(self, fx=None, **kw): return patchers.apply(fx or fixtures.env_gbuffer(), 'hex', 'env_pbr_hex', **{**POM, **kw})

    def test_registered(self): self.assertIs(patchers.PATCHERS['env_pbr_hex'], hextile.env_pbr_hex)

    def test_hooks(self):
        text, rep = self.apply()
        self.assertEqual(rep, {'normal_hooks': 1, 'gloss_hooks': 1, 'pom': True, 'pom_samples': 3, 'albedo_uv': True,
                               'hex': True, 'hex_albedo': 1, 'hex_normal': 1, 'hex_gloss': 1, 'hex_stock_layout_textures': 1})
        # one setup, at the top, after the albedo's uv and its derivatives (taken before any hexagon transform) and after the march
        self.assertEqual(text.count(' = nxr_hex_setup('), 1)
        self.assertIn('    float2 nxr_agx = dfdx(nxr_auv), nxr_agy = dfdy(nxr_auv);\n    float4 nxr_pom = nxr_env_pom(nxr_normal, nxr_auv, gl_FragCoord);\n'
                      '    float2 nxr_auvp = nxr_pom_shift(nxr_auv, nxr_agx, nxr_agy, nxr_pom);\n'
                      '    nxr_hex_t nxr_hx = nxr_hex_setup(nxr_normal, nxr_auv, nxr_agx, nxr_agy, gl_FragCoord);\n', text)
        # the albedo: after the parallax resample and its self-shadow, through the game's own texture and sampler
        self.assertIn('    if (nxr_pom.w > 0.0) _60.xyz = _60.xyz * nxr_pom.z;\n'
                      '    if (nxr_hx.w > 0.0) _60 = mix(_60, nxr_hex_albedo(spvDescriptorSet0.fp_t_tcb_8, spvDescriptorSet0.fp_t_tcb_8Smplr, nxr_hx).xyzw, nxr_hx.w);\n', text)
        # normal and gloss: env_pbr's own line only where hex-tiling is not all of the pixel, then the hexagons'
        self.assertIn('    if (nxr_hx.w < 1.0) _88.xy = nxr_env_normal_at(_88.xy, nxr_normal, nxr_auvp, nxr_agx, nxr_agy, nxr_gx_88, nxr_gy_88);\n'
                      '    if (nxr_hx.w > 0.0) _88.xy = nxr_hex_normal_at(_88.xy, nxr_hx, nxr_agx, nxr_agy, nxr_gx_88, nxr_gy_88);\n', text)
        self.assertIn('    if (nxr_hx.w < 1.0) _106.x = nxr_env_gloss(_106.x, nxr_rough, nxr_auvp, nxr_agx, nxr_agy);\n'
                      '    if (nxr_hx.w > 0.0) _106.x = nxr_hex_gloss(_106.x, nxr_rough, nxr_hx);\n', text)
        # the module follows env_pbr's, with the fade set to the span over which the parallax goes away (none given: the module's own)
        self.assertLess(text.index('// nxr:module env_pbr_sample'), text.index('// nxr:module env_hextile'))
        self.assertNotIn('// nxr:module env_hextile\n#define', text)
        self.assertIn('float4 gl_FragCoord [[position]], texture2d<float> nxr_normal [[texture(2)]], texture2d<float> nxr_rough [[texture(3)]])', text)
        with self.assertRaises(PatchError): self.apply(text)
        with self.assertRaises(PatchError): patchers.apply(patchers.apply(fixtures.env_gbuffer(), 'env', 'env_pbr', **POM)[0], 'hex', 'env_pbr_hex', **POM)

    def test_stock_statements_untouched(self):
        for fx in (fixtures.env_gbuffer(), fixtures.env_gbuffer(normal_first=True), fixtures.env_gbuffer(warped=True)):
            text, _ = self.apply(fx)
            it = iter(text.split('\n'))
            for line in fx.split('\n'):
                if 'dm_body_main0(' in line or line.startswith('fragment '): continue
                self.assertTrue(any(line == got for got in it), line)

    def test_without_hex_tiling_it_is_env_pbr(self):
        """Every line the patch adds beyond env_pbr's is behind nxr_hx.w, and the two guards only ever skip a fetch where the
        hexagons replace its result: strip those and the body is env_pbr's."""
        def body(t): return t[t.index('main0_out out = {};'):]
        ours, _ = self.apply(pom_lod=[2.5, 6.0, 10.0])
        ref, _ = patchers.apply(fixtures.env_gbuffer(), 'env', 'env_pbr', **POM, pom_lod=[2.5, 6.0, 10.0])
        kept = [l.replace('if (nxr_hx.w < 1.0) ', '') for l in body(ours).split('\n') if 'nxr_hex_' not in l]
        self.assertEqual('\n'.join(kept), body(ref))
        added = [l for l in body(ours).split('\n') if 'nxr_hex_' in l]
        self.assertEqual(len(added), 4)
        self.assertTrue(all(l.startswith('    if (nxr_hx.w > 0.0) ') for l in added[1:]))

    def test_range_follows_the_parallax(self):
        text, _ = self.apply(pom_lod=[2.5, 6.0, 10.0])
        self.assertIn('// nxr:module env_hextile\n#define NXR_HEX_FULL 10.0\n#define NXR_HEX_NEAR 6.0\n', text)
        text, _ = self.apply(pom_lod=[2.5, 6.0, 10.0], hex_range=[8, 14], hex_mode='free', hex_scale=2.5)
        self.assertIn('// nxr:module env_hextile\n#define NXR_HEX_FORCE_MODE 2\n#define NXR_HEX_FULL 14.0\n#define NXR_HEX_NEAR 8.0\n#define NXR_HEX_SCALE 2.5\n', text)
        text, _ = self.apply(hex_range=[8, 14], defines={'NXR_HEX_NEAR': '9.0', 'NXR_POM_STEPS': '8', 'NXR_HEX_EXP': '8.0'})   # an explicit define wins
        self.assertIn('// nxr:module env_hextile\n#define NXR_HEX_EXP 8.0\n#define NXR_HEX_FULL 14.0\n#define NXR_HEX_NEAR 9.0\n', text)
        self.assertIn('// nxr:module env_pbr_sample\n#define NXR_POM_SCALE 0.035\n#define NXR_POM_STEPS 8\n', text)                # and each module gets its own
        self.assertEqual([hextile.MODES[m] for m in ('offset', 'quarter', 'free')], [0, 1, 2])
        for bad in ({'hex_range': [10, 6]}, {'hex_range': [6]}, {'hex_range': [-1, 4]}, {'hex_mode': 'spin'}, {'hex_mode': 3}, {'hex_scale': 0}):
            with self.assertRaises(PatchError): self.apply(**bad)

    def test_all_or_nothing(self):
        """No albedo coordinate at the top of the body (no albedo, an albedo whose uv comes from a texture, or albedo_uv off):
        the shader is env_pbr's, with no hexagons under a stock-layout albedo."""
        for kw, fx in (({'albedo': None}, None), ({}, fixtures.env_gbuffer(warped=True)), ({'albedo_uv': False}, None)):
            text, rep = self.apply(fx, **kw)
            self.assertFalse(rep['hex']); self.assertIn('albedo coordinate', rep['hex_off'])
            self.assertNotIn('nxr_hx', text); self.assertNotIn('// nxr:module env_hextile', text)
            ref, _ = patchers.apply(fx or fixtures.env_gbuffer(), 'hex', 'env_pbr', **{**POM, **kw})
            self.assertEqual(text, ref)

    def test_without_parallax(self):
        text, rep = self.apply(pom_scale=None)
        self.assertTrue(rep['hex']); self.assertNotIn('pom', rep)
        self.assertIn('    float2 nxr_auvp = nxr_auv;\n    nxr_hex_t nxr_hx = nxr_hex_setup(nxr_normal, nxr_auv, nxr_agx, nxr_agy, gl_FragCoord);\n', text)
        self.assertIn('nxr_hex_normal_at(_88.xy, nxr_hx, nxr_agx, nxr_agy, dfdx(select(_423, float2(0.0), isnan(_423))), dfdy(select(_423, float2(0.0), isnan(_423))));', text)
        self.assertIn(', float4 gl_FragCoord [[position]]', text)           # the fade needs the view depth even with no march

    def test_shell_grass_colours_the_hex_tiled_albedo(self):
        text, rep = self.apply(grass=True)
        self.assertTrue(rep['grass']); self.assertTrue(rep['hex'])
        self.assertLess(text.index('_60 = mix(_60, nxr_hex_albedo('), text.index('_60.xyz = nxr_grass_albedo(nxr_gh, _60.xyz);'))


@unittest.skipUnless(HAVE_METAL, 'no Metal compiler')
class Compiles(unittest.TestCase):
    def check(self, text): self.assertEqual(apply_mod.metal_check(text), '')

    def test_patched_fixtures(self):
        for fx in (fixtures.env_gbuffer(), fixtures.env_gbuffer(normal_first=True), fixtures.env_gbuffer(warped=True)):
            self.check(patchers.apply(fx, 'hex', 'env_pbr_hex', **POM, pom_lod=[2.5, 6.0, 10.0])[0])
        for kw in ({'pom_scale': None}, {'pom_scale': 0}, {'grass': True}, {'hex_mode': 'offset'}, {'hex_mode': 'quarter', 'hex_scale': 2.0}, {'spec': None}, {'normal': None},
                   {'defines': {'NXR_HEX_DEBUG': '1'}}, {'defines': {'NXR_HEX_VARIANCE': '0', 'NXR_HEX_HEIGHT': '0.0', 'NXR_HEX_FADE_HEIGHT': '0.0', 'NXR_HEX_CUT': '0.0'}},
                   {'defines': {'NXR_ENV_NORMAL_FLIP_Y': '1', 'NXR_ENV_STOCK_IS_ROUGHNESS': '1', 'NXR_HEX_ANISO': '4'}}, {'hex_range': [5, 5]}, {'defines': {'NXR_HEX_STRENGTH': '0.0'}}):
            self.check(patchers.apply(fixtures.env_gbuffer(), 'hex', 'env_pbr_hex', **{**POM, **kw})[0])

    def test_module_alone(self):
        """Without env_pbr_sample.metal ahead of it, and with its other entry point (a normal map on the albedo's own uv)."""
        use = ('\nfragment float4 main0(float4 p [[position]], texture2d<float> a [[texture(0)]], sampler s [[sampler(0)]], texture2d<float> n [[texture(2)]], texture2d<float> r [[texture(3)]])\n{\n'
               '    float2 uv = p.xy * 0.01;\n    nxr_hex_t h = nxr_hex_setup(n, uv, dfdx(uv), dfdy(uv), p);\n'
               '    return float4(nxr_hex_albedo(a, s, h).xy + nxr_hex_normal(float2(0.5), h), nxr_hex_gloss(0.5, r, h), float(nxr_hex_mode(n)) + h.height);\n}\n')
        for defines in ({}, {'NXR_HEX_FORCE_MODE': '1'}, {'NXR_HEX_DEBUG': '1'}):
            self.check(HEAD + patchers.module_text('env_hextile.metal', defines) + use)


@unittest.skipUnless(HAVE_GAME, 'FE3H build not on this machine')
class Fe3hOffline(unittest.TestCase):
    """The recipe's Phase 5 env_pbr patch with the patcher swapped for env_pbr_hex, against the game's stock MSL read in place.
    Nothing is written, and the recipe's files are not changed: the patch entry is made here."""

    @classmethod
    def setUpClass(cls):
        os.environ.setdefault('DM_GAME', TITLE)
        cls.roles = json.loads((REPO / 'recipes/fire-emblem-three-houses/shader_roles.json').read_text())
        patches = json.loads((REPO / 'recipes/fire-emblem-three-houses/shader_patches.json').read_text())
        p5 = next(p for p in patches['patches'] if p['id'] == 'env_pbr_p5')
        cls.patch = {**copy.deepcopy(p5), 'id': 'env_pbr_hex', 'patcher': 'env_pbr_hex'}
        cls.report, cls.texts = apply_mod.run(TITLE, EXTRACT, LIB, cls.roles, {'patches': [cls.patch]})
        cls.ref_report, cls.ref_texts = apply_mod.run(TITLE, EXTRACT, LIB, cls.roles, {'patches': [p5]})

    def test_coverage(self):
        r, ref = self.report['env_pbr_hex'], self.ref_report['env_pbr_p5']
        self.assertEqual((r['selected'], r['patched'], dict(r['skipped'])), (119, 119, {}))
        self.assertEqual(sorted(r['keys']), sorted(ref['keys']))
        for k in ('normal_hooks', 'gloss_hooks', 'pom', 'pom_samples', 'albedo_uv'): self.assertEqual(r['hooks'][k], ref['hooks'][k], k)
        # every shader env_pbr gives parallax (an albedo sample at a coordinate known up front) gets the hexagons, and no other
        self.assertEqual((r['hooks']['hex'], r['hooks']['hex_albedo'], r['hooks']['hex_normal'], r['hooks']['hex_gloss']), (96, 96, 80, 80))
        self.assertEqual(r['notes']['hex_off: no albedo coordinate at the top of the body'], 23)
        hexed = [k for k in r['keys'] if ' = nxr_hex_setup(' in self.texts[k]]
        self.assertEqual(sorted(hexed), sorted(k for k in ref['keys'] if ' = nxr_env_pom(' in self.ref_texts[k]))
        for k in r['keys']:
            if k not in hexed: self.assertEqual(self.texts[k].replace('nxr:patched env_pbr_hex', 'nxr:patched env_pbr_p5'), self.ref_texts[k], k)
        # the fade is the span over which the recipe's parallax goes away
        lod = self.patch['params']['pom_lod']
        self.assertIn(f'// nxr:module env_hextile\n#define NXR_HEX_FULL {float(lod[2])}\n#define NXR_HEX_NEAR {float(lod[1])}\n', self.texts[hexed[0]])

    def test_only_additions_and_only_behind_the_weight(self):
        def body(t): return t[t.index('main0_out out = {};'):]
        for k, text in self.texts.items():
            if ' = nxr_hex_setup(' not in text: continue
            kept = [l.replace('if (nxr_hx.w < 1.0) ', '') for l in body(text).split('\n') if 'nxr_hex_' not in l]
            self.assertEqual('\n'.join(kept), body(self.ref_texts[k]), k)
            added = [l.strip() for l in body(text).split('\n') if 'nxr_hex_' in l]
            self.assertTrue(added[0].startswith('nxr_hex_t nxr_hx = nxr_hex_setup(nxr_normal, nxr_auv, nxr_agx, nxr_agy, gl_FragCoord);'), k)
            self.assertTrue(all(l.startswith('if (nxr_hx.w > 0.0) ') for l in added[1:]), k)

    @unittest.skipUnless(HAVE_METAL, 'no Metal compiler')
    def test_a_few_compile(self):
        """The first, the last and the one with the most hooks. All 119 were compiled once by hand (docs/hextile_handoff.md);
        `python3 -m core.shader_patcher.apply --compile` with the patch in the recipe does it again."""
        hexed = sorted(k for k, t in self.texts.items() if ' = nxr_hex_setup(' in t)
        most = max(hexed, key=lambda k: self.texts[k].count('nxr_hx.w > 0.0'))
        off = next(k for k in sorted(self.texts) if k not in hexed)
        for k in {hexed[0], hexed[-1], most, off}: self.assertEqual(apply_mod.metal_check(self.texts[k]), '', k)


if __name__ == '__main__':
    unittest.main()
