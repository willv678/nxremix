"""Offline tests of the water patch (core/shaders/env_water_p6.metal, core/shader_patcher/water.py).

    python3 -m unittest core.tests.test_water -v

Layers as in test_core.py: hand-written fixtures always (a river surface G-buffer shader and a deferred lighting pass
with refraction, written for these tests in the translator's statement forms; no game data); a Python mirror of the
module's formulas against the module's own default values; the Metal compiler when present; FE3H's build when on this Mac.
"""
import json, math, re, unittest

from core.shader_patcher import apply as apply_mod, patchers, water
from core.shader_patcher.msl import PatchError
from core.tests import fixtures
from core.tests.test_core import EXTRACT, HAVE_GAME, HAVE_METAL, LIB, REPO, TITLE

MODULE = (REPO / 'core/shaders/env_water_p6.metal').read_text()
C3 = '(*spvDescriptorSet0.fp_c3)._m0'
N = 'spvDescriptorSet0.fp_t_tcb_'
IN2 = '    float4 m_27 [[user(locn0)]];\n    float4 m_29 [[user(locn2)]];'


def surface(uv='zw', outs=3):
    """One .yw sample of the normal map (register 0) on a scrolling uv, added to the vertex normal's x and z,
    normalized into target 1 with the gloss from a uniform."""
    b = [f'    float _43 = in.m_27.{uv[0]};', f'    float _45 = in.m_27.{uv[1]};', '    float2 _210 = float2(_43, _45);',
         fixtures.sample('_49', 0, '_210', 'yw', 'float2'),
         '    float _51 = _49.x;', '    float _53 = _49.y;', '    float _55 = in.m_29.x;', '    float _57 = in.m_29.z;', '    float _59 = in.m_29.y;',
         '    float _61 = fma(_53, 2.0, _55);', '    float _63 = fma(_51, 2.0, _57);', '    float _65 = _61 + (-1.0);', '    float _67 = _63 + (-1.0);',
         '    float _69 = _65 * _65;', '    float _71 = fma(_59, _59, _69);', '    float _73 = fma(_67, _67, _71);', '    float _75 = rsqrt(_73);',
         '    out.m_40.x = 0.1;', '    out.m_40.y = 0.2;', '    out.m_40.z = 0.3;', '    out.m_40.w = 0.0;']
    if outs > 1: b += ['    out.m_42.x = fma(_75 * _65, 0.5, 0.5);', '    out.m_42.y = fma(_75 * _67, 0.5, 0.5);', f'    out.m_42.z = {C3}[15].w;', '    out.m_42.w = 0.0;']
    if outs > 2: b += [f'    out.m_44.x = {C3}[7].x;', f'    out.m_44.y = {C3}[7].y;', '    out.m_44.z = 0.0;', '    out.m_44.w = 0.0;']
    return fixtures.shader([fixtures.tex(0)], outs, b).replace('    float4 m_39 [[user(locn1)]];', IN2)


def light(nv=True, refraction=True, power=True):
    """G-buffer fetches (registers 4 / 5 / 6), the sun's N.L chain and half-vector terms, N.V and (1 - N.V)^5, two
    reflection weights, and the refraction branch: a sample of the refraction map (register 1), exp2 extinction, three
    channels mixed and copied out, specular added after."""
    rd = '.read(uint2(int2(int(_93), int(_95))), 0)'
    b = ['    float _93 = gl_FragCoord.x;', '    float _95 = gl_FragCoord.y;',
         f'    float3 _117 = {N}12{rd}.xyz;', f'    float2 _143 = {N}14{rd}.xy;', f'    float4 _166 = {N}10{rd}.xyzw;',
         '    float _123 = _117.z;', '    float _145 = _143.x;', '    float _147 = _143.y;',
         '    float _336 = fma(_117.x, 2.0, -1.0);', '    float _348 = fma(_117.y, 2.0, -1.0);', '    float _346 = sqrt(saturate(1.0 - _336 * _336 - _348 * _348));',
         '    float _448 = in.m_39.x;', '    float _454 = in.m_39.y;', '    float _480 = in.m_39.z;',
         f'    float _434 = -{C3}[0].x;', '    float _436 = _336 * _434;', f'    float _444 = -{C3}[0].y;', '    float _446 = fma(_346, _444, _436);',
         f'    float _456 = -{C3}[0].z;', '    float _458 = fma(_348, _456, _446);', '    float _460 = precise::clamp(_458, 0.0, 1.0);',
         f'    float _462 = -{C3}[0].x;', '    float _464 = _448 + _462;', f'    float _482 = -{C3}[0].y;', '    float _484 = _454 + _482;',
         f'    float _504 = -{C3}[0].z;', '    float _506 = _480 + _504;', '    float _508 = _464 * _484 * _506;']
    if nv: b += ['    float _801 = _448 * _336;', '    float _813 = fma(_454, _346, _801);', '    float _827 = fma(_480, _348, _813);']
    else: b += ['    float _827 = _480;']
    b += ['    float _829 = precise::clamp(_827, 0.0, 1.0);',
          '    float _1997 = -_829;', '    float _1999 = _1997 + 1.0;', '    float _2003 = abs(_1999);', '    float _2005 = log2(_2003);',
          '    float _2021 = _2005 * 5.0;', '    float _2027 = exp2(_2021);', '    float _2073 = fma(_2027, _123, _166.w);', '    float _2075 = fma(_2027, _123, 0.0);',
          f'    float _1246 = _460 * {C3}[3].x;', f'    float _1248 = _460 * {C3}[3].y;', f'    float _1252 = _460 * {C3}[3].z;',
          '    float _2125 = _166.x * _1246;', '    float _2129 = _166.y * _1248;', '    float _2131 = _166.z * _1252;',
          '    float _2133 = fma(_2073, 0.5, _508 * _145);', '    float _2127 = _2075 * 0.5;', '    float _438 = fma(_123, 10.0, 1.0);',
          '    float _522 = exp2(_438);' if power else '    float _522 = _438;', '    float _2135 = fma(_2075, 0.6, _522 * 0.001);',
          '    bool _2069 = _147 > 0.0;', '    float _2137 = _2131;', '    float _2139 = _2125;', '    float _2141 = _2129;']
    if refraction:
        b += ['    if (_2069)', '    {', '        float2 _5885 = float2(_93, _95) * 0.001;', '    ' + fixtures.sample('_2301', 1, '_5885', 'xyz', 'float3'),
              '        float _2303 = _2301.x;', '        float _2305 = _2301.y;', '        float _2307 = _2301.z;',
              '        float _2309 = 1.0 / _147;', '        float _2317 = -in.m_39.w;', '        float _2319 = _2309 * _2317;', '        float _2321 = exp2(_2319);',
              '        float _2331 = precise::min(_2321, 1.0);',
              '        float _2333 = -_2125;', '        float _2335 = _2333 + _2303;', '        float _2337 = -_2129;', '        float _2339 = _2337 + _2305;',
              '        float _2341 = -_2131;', '        float _2343 = _2341 + _2307;',
              '        float _2345 = fma(_2335, _2331, _2125);', '        float _2347 = fma(_2339, _2331, _2129);', '        float _2349 = fma(_2343, _2331, _2131);',
              '        _2137 = _2349;', '        _2139 = _2345;', '        _2141 = _2347;', '    }']
    b += ['    float _2351 = _2137;', '    float _2353 = _2139;', '    float _2355 = _2141;',
          '    float _2397 = _2135 + _2351;', '    float _2409 = _2133 + _2353;', '    float _2417 = _2127 + _2355;',
          '    out.m_40.x = _2409;', '    out.m_40.y = _2417;', '    out.m_40.z = _2397;', '    out.m_40.w = 1.0;']
    return fixtures.shader([fixtures.tex(1), fixtures.tex(4), fixtures.tex(5), fixtures.tex(6)], 1, b, fragcoord=True)


S_ARGS = dict(normal='fp_t_tcb_8')
L_ARGS = dict(refr='fp_t_tcb_A', gbuf1='fp_t_tcb_12', gbuf2='fp_t_tcb_14')
E_ARGS = dict(gbuf0='fp_t_tcb_10', gbuf1='fp_t_tcb_12', gbuf2='fp_t_tcb_14')


def check(text):
    """→ (return code, warning / error lines) of the Metal compiler."""
    return water.metal_log(text)


class Surface(unittest.TestCase):
    def test_hooks(self):
        t, r = patchers.apply(surface(), 'ws', 'water_surface', **S_ARGS)
        self.assertEqual(r, {'ripple': True, 'second_uv': True})
        lines = t.split('\n')
        i = lines.index('    nxr_water_rip nxr_wr = nxr_water_ripple(_210, in.m_27.xy, float2(_65, _67), float2(_53, _51) * 2.0 - 1.0);')
        self.assertEqual(lines[i - 1], '    float _67 = _63 + (-1.0);')                     # after both components exist
        self.assertEqual(lines[i + 1:i + 4], ['    _65 = nxr_wr.xz.x;', '    _67 = nxr_wr.xz.y;', '    float _69 = _65 * _65;'])   # and before the first use
        j = lines.index('    out.m_42.z = nxr_water_gloss(out.m_42.z, nxr_wr.lost);')
        self.assertEqual(lines[j + 1].strip(), 'dm_blend0(out, dm_blend);')
        self.assertEqual(len(t.split('\n')) - len(surface().split('\n')) - len(MODULE.rstrip('\n').split('\n')), 8)    # lines are only added: 5 hook lines, the marks
        with self.assertRaises(PatchError): patchers.apply(t, 'ws', 'water_surface', **S_ARGS)

    def test_only_adds_lines(self):
        t, _ = patchers.apply(surface(), 'ws', 'water_surface', **S_ARGS)
        it = iter(t.split('\n'))
        self.assertTrue(all(l in it for l in surface().split('\n')))                        # every stock line survives, in order

    def test_uv_from_another_half_has_no_second_set(self):
        t, r = patchers.apply(surface(uv='xy'), 'ws', 'water_surface', **S_ARGS)
        self.assertFalse(r['second_uv'])
        self.assertIn('nxr_water_ripple(_210, (float2(-_210.y, _210.x) * 1.37), ', t)

    def test_refusals(self):
        for text, args, why in ((surface(), {}, 'no water normal map'), (surface(outs=1), S_ARGS, 'not a G-buffer'),
                                (surface().replace('fma(_53, 2.0, _55)', 'fma(_53, 3.0, _55)'), S_ARGS, 'not added to the vertex normal'),
                                (surface().replace('    float _67 = _63', '    float _66 = _65 * 2.0;\n    float _67 = _63'), S_ARGS, 'used before')):
            with self.assertRaises(PatchError) as e: patchers.apply(text, 'ws', 'water_surface', **args)
            self.assertIn(why, str(e.exception))

    @unittest.skipUnless(HAVE_METAL, 'no Metal compiler')
    def test_compiles_clean(self):
        self.assertEqual(check(surface()), (0, []))
        for d in (None, {'NXR_WATER_RIPPLE': '0.0'}, {'NXR_WATER_FREQ_A': '30.0', 'NXR_WATER_WANDER': '0.0', 'NXR_WATER_TEX_KEEP': '1.0'}, {'NXR_WATER_OCTAVES': '8'}, {'NXR_WATER_OCTAVES': '6'}, {'NXR_WATER_OCTAVES': '4'}, {'NXR_WATER_OCTAVES': '2'}, {'NXR_WATER_LACUNARITY': '1.9'}):
            self.assertEqual(check(patchers.apply(surface(), 'ws', 'water_surface', defines=d, **S_ARGS)[0]), (0, []), d)
        self.assertEqual(check(patchers.apply(surface(uv='xy'), 'ws', 'water_surface', **S_ARGS)[0]), (0, []))


class Light(unittest.TestCase):
    def test_hooks(self):
        t, r = patchers.apply(light(), 'wl', 'water_light', **L_ARGS)
        self.assertEqual(r, {'fresnel': 2, 'body': True, 'transparency': True, 'power': True})
        lines = t.split('\n')
        i = lines.index('    float nxr_w_f = nxr_water_schlick(_829);')
        self.assertEqual(lines[i - 1], '    float _829 = precise::clamp(_827, 0.0, 1.0);')
        for v in ('_2073', '_2075'):
            i = lines.index(f'    {v} = nxr_water_fresnel({v}, nxr_w_f);')
            self.assertTrue(lines[i - 1].startswith(f'    float {v} = fma(_2027, '))
        i = lines.index('    if (_2069)')
        self.assertEqual(lines[i - 2:i], ['    float nxr_w_od = -1.0;', '    float3 nxr_w_refr = float3(0.0);'])
        i = lines.index('        _2141 = _2347;')
        self.assertEqual(lines[i + 1:i + 4], ['        nxr_w_od = precise::max(-_2319, 0.0);', '        nxr_w_refr = _2301.xyz;', '    }'])
        i = lines.index('    float _2355 = _2141;')
        self.assertEqual(lines[i + 1], '    float3 nxr_w = nxr_water_body(float3(_2353, _2355, _2351), float3(_2125, _2129, _2131), nxr_w_refr, nxr_w_od, _143.y, '
                         f'_829, nxr_w_f, dot(float3(_448, _454, _480), -{C3}[0].xyz), _460, {C3}[3].xyz, float3(_2133, _2127, _2135), _522);')
        self.assertEqual(lines[i + 2:i + 6], ['    _2353 = nxr_w.x;', '    _2355 = nxr_w.y;', '    _2351 = nxr_w.z;', '    float _2397 = _2135 + _2351;'])
        with self.assertRaises(PatchError): patchers.apply(t, 'wl', 'water_light', **L_ARGS)

    def test_only_adds_lines(self):
        t, _ = patchers.apply(light(), 'wl', 'water_light', **L_ARGS)
        it = iter(t.split('\n'))
        self.assertTrue(all(l in it for l in light().split('\n')))

    def test_optional_members_and_uniform_rows(self):
        t, r = patchers.apply(light(), 'wl', 'water_light', refr='fp_t_tcb_A', uniforms={'litDir': [0, 0, 39, 3], 'litCol': [0, 48, 39, 3]})
        self.assertEqual((r['transparency'], r['power']), (False, True))
        self.assertIn('nxr_w_od, 1.0, _829, ', t)
        t, r = patchers.apply(light(power=False), 'wl', 'water_light', **L_ARGS)            # no specular power in the body: made from the gloss
        self.assertFalse(r['power']); self.assertIn('float3(_2133, _2127, _2135), exp2(fma(_117.z, 10.0, 1.0)));', t)
        t, r = patchers.apply(light(power=False), 'wl', 'water_light', refr='fp_t_tcb_A')
        self.assertIn('float3(_2133, _2127, _2135), 1.0e9);', t)

    def test_refusals(self):
        for text, args, why in ((light(), {}, 'no refraction map'), (light(nv=False), L_ARGS, 'no clamped N.V'),
                                (light(refraction=False), L_ARGS, 'not exactly one rgb sample'),
                                (light().replace('float _2075 = fma(_2027, _123, 0.0);', 'float _2075 = _123;').replace('float _2073 = fma(_2027, _123, _166.w);', 'float _2073 = _123;'),
                                 L_ARGS, 'reflection weight'),
                                (light().replace('        _2141 = _2347;', '        _2141 = _2129;'), L_ARGS, 'three channels'),
                                (light().replace('    float _2417 = _2127 + _2355;', '    float _2417 = _2355;'), L_ARGS, 'no specular added')):
            with self.assertRaises(PatchError) as e: patchers.apply(text, 'wl', 'water_light', **args)
            self.assertIn(why, str(e.exception))

    @unittest.skipUnless(HAVE_METAL, 'no Metal compiler')
    def test_compiles_clean(self):
        self.assertEqual(check(light()), (0, []))
        for d in (None, {'NXR_WATER_STRENGTH': '0.0'}, {'NXR_WATER_ABSORB': 'float3(1.0)', 'NXR_WATER_SUN': '0.0', 'NXR_WATER_FRESNEL': '0.0'}, {'NXR_WATER_SUN_EPS': '1.0e-9'}):
            self.assertEqual(check(patchers.apply(light(), 'wl', 'water_light', defines=d, **L_ARGS)[0]), (0, []), d)

    @unittest.skipUnless(HAVE_METAL, 'no Metal compiler')
    def test_chains_with_env_light_in_either_order(self):
        a, ra = patchers.apply(light(), 'el', 'env_light', **E_ARGS)
        self.assertTrue(ra['ggx'])
        ab, r = patchers.apply(a, 'wl', 'water_light', **L_ARGS)
        self.assertEqual(r['fresnel'], 2)
        b, _ = patchers.apply(light(), 'wl', 'water_light', **L_ARGS)
        ba, rb = patchers.apply(b, 'el', 'env_light', **E_ARGS)
        self.assertEqual(rb['sun_reads'], 3)                                                # the sun colour the water line reads as .xyz is not rewritten
        self.assertIn(f'{C3}[3].xyz, float3(_2133', ba)
        for t in (ab, ba): self.assertEqual(check(t), (0, []))


def default(name):
    m = re.search(rf'^#define {name} +(.+?) *(?://.*)?$', MODULE, re.M)
    v = m[1].strip()
    f3 = re.fullmatch(r'float3\((.+)\)', v)
    return tuple(float(x) for x in f3[1].split(',')) if f3 else float(v)


class Formulas(unittest.TestCase):
    """The module's formulas, mirrored here, at the module's default values."""

    def test_schlick(self):
        f0 = default('NXR_WATER_F0')
        f = lambda c: f0 + (1 - f0) * (1 - c) ** 5                                          # noqa: E731
        self.assertAlmostEqual(f(1.0), 0.02); self.assertAlmostEqual(f(0.0), 1.0)
        self.assertLess(f(0.5), 0.06)                                                       # dark from 60 degrees up
        self.assertGreater(f(math.cos(math.radians(85))), 0.6)                              # a mirror at 5 degrees over the water
        self.assertIn('fma(1.0 - float(NXR_WATER_F0), m2 * m2 * m, float(NXR_WATER_F0))', MODULE)

    def test_octave_shape_and_filter(self):
        xs = [-0.5 + (i + 0.5) / 8192 for i in range(8192)]                                  # turns from the crest
        g = [-6.98771 * x * (1 - 4 * x * x) ** 2 for x in xs]
        h = [(1 - 4 * x * x) ** 3 for x in xs]
        for i in range(1, len(xs) - 1): self.assertAlmostEqual((h[i + 1] - h[i - 1]) * 8192 / 2 * (6.98771 / 24), g[i], places=3)   # g is the profile's slope, scaled
        self.assertAlmostEqual(max(g), 1.0, places=3)                                        # the slope define is the octave's peak slope
        self.assertAlmostEqual(sum(g) / len(g), 0.0, places=6)                               # no tilt
        self.assertAlmostEqual(g[0], 0.0, places=2); self.assertAlmostEqual(g[-1], 0.0, places=2)   # continuous where the period wraps
        self.assertAlmostEqual(sum(x * x for x in g) / len(g), 0.45, places=2)               # the variance the gloss gets back
        self.assertIn('push = m * m;', MODULE); self.assertIn('grad += (d * -6.98771) * (sw * x * push);', MODULE); self.assertIn('max(total - kept, 0.0) * (0.45 * float(NXR_WATER_RIPPLE))', MODULE)
        code = re.sub(r'//.*', '', MODULE.split('// ---- lighting')[0].split('struct nxr_water_rip')[1])
        self.assertNotRegex(code, r'\b(sin|cos|sincos|exp|exp2|log2|pow|sqrt|normalize)\(')   # the surface part: no trigonometry, exponential or root
        s = default('NXR_WATER_AA')
        w = lambda px: max(1 - s * s * (2 * math.pi / px) ** 2 / 2, 0.0)                # noqa: E731  an octave `px` pixels long
        self.assertEqual(w(2), 0.0); self.assertEqual(w(4), 0.0); self.assertGreater(w(8), 0.68); self.assertGreater(w(16), 0.9)
        for px in (4.5, 6, 8, 16, 64): self.assertLessEqual(w(px), math.exp(-0.5 * s * s * (2 * math.pi / px) ** 2))   # never keeps more than the Gaussian
        self.assertIn('max(1.0 - dot(q, (k * k / 2.0) * float3(d.x * d.x, 2.0 * d.x * d.y, d.y * d.y)), 0.0)', MODULE)

    def test_footprint_form(self):
        ux, uy, d = (0.013, -0.004), (0.002, 0.021), (0.46656, 0.88449)
        q = (ux[0] * ux[0] + uy[0] * uy[0], ux[0] * ux[1] + uy[0] * uy[1], ux[1] * ux[1] + uy[1] * uy[1])
        direct = (d[0] * ux[0] + d[1] * ux[1]) ** 2 + (d[0] * uy[0] + d[1] * uy[1]) ** 2     # (d.ux)^2 + (d.uy)^2: the phase per pixel, squared, over k^2
        self.assertAlmostEqual(d[0] * d[0] * q[0] + 2 * d[0] * d[1] * q[1] + d[1] * d[1] * q[2], direct, places=12)
        self.assertIn('return float3(fma(ux.x, ux.x, uy.x * uy.x), fma(ux.x, ux.y, uy.x * uy.y), fma(ux.y, ux.y, uy.y * uy.y));', MODULE)

    def test_octave_directions_are_unit_and_spread(self):
        d = [(float(a), float(b)) for a, b in re.findall(r'nxr_water_octave\(\w+, \w+, float2\((-?[\d.]+), (-?[\d.]+)\)', MODULE)]
        self.assertEqual(len(d), 8)
        for x, y in d: self.assertAlmostEqual(math.hypot(x, y), 1.0, places=3)
        freqs = re.findall(r'nxr_water_octave\(uvn, qa, float2\([^)]*\), (.+?), s', MODULE)
        lac = default('NXR_WATER_LACUNARITY')
        vals = [eval(f.replace('fa', '1.0').replace('NXR_WATER_LACUNARITY', str(lac))) for f in freqs]
        self.assertEqual(vals, sorted(vals))                                                 # ascending: an octave is pushed only by a coarser one
        ang = sorted(math.atan2(y, x) % math.pi for x, y in d)                              # a wave and its opposite are one direction
        self.assertGreater(min(b - a for a, b in zip(ang, ang[1:])), 0.3)

    def test_gloss_follows_toksvig(self):
        k = default('NXR_WATER_TOKSVIG')
        fit = lambda g, lost: g * (1 - 0.66 * k * lost / (lost + 0.0085))                    # noqa: E731
        toksvig = lambda g, lost: g - 0.1 * math.log2(1 + 2 ** (10 * g + 1) * lost)          # noqa: E731  p / (1 + p var), back to a gloss
        self.assertEqual(fit(0.85, 0.0), 0.85)
        for lost in (0.0005, 0.001, 0.003, 0.005, 0.01, 0.02, 0.03): self.assertAlmostEqual(fit(0.85, lost), toksvig(0.85, lost), delta=0.025)
        for g in (0.3, 0.6, 0.85, 1.0):
            vals = [fit(g, x) for x in (0.0, 0.001, 0.01, 0.1, 10.0)]
            self.assertEqual(vals, sorted(vals, reverse=True)); self.assertGreater(vals[-1], 0.0)   # monotone, never negative
        self.assertIn('return gloss * (1.0 - (0.66 * float(NXR_WATER_TOKSVIG)) * lost / (lost + 0.0085));', MODULE)

    def test_absorption_is_emerald_and_clear_when_shallow(self):
        a = default('NXR_WATER_ABSORB')

        def t(od): return tuple(max(1 - od * 0.0866434 * k, 0.0) ** 8 for k in a)
        self.assertAlmostEqual(0.0866434, math.log(2) / 8, places=7)
        for od in (0.0, 0.1, 0.5, 1.0, 2.0, 4.0, 8.0):                                       # (1 - x / 8)^8 stands in for exp2 within 0.04
            for got, k in zip(t(od), a): self.assertAlmostEqual(got, 2 ** (-od * k), delta=0.04)
        self.assertIn('float3 t = max(1.0 - (od * 0.0866434) * NXR_WATER_ABSORB, 0.0);', MODULE); self.assertIn('t *= t; t *= t; t *= t;', MODULE)
        self.assertEqual(t(0.0), (1.0, 1.0, 1.0))                                            # no water in the way: the refracted scene as it is
        r, g, b = t(1.0)
        self.assertTrue(g > b > r)                                                           # red goes first, green last
        self.assertLess(max(t(8.0)), 0.01)                                                   # deep: the deep colour alone
        deep = default('NXR_WATER_DEEP')
        self.assertAlmostEqual(0.2126 * deep[0] + 0.7152 * deep[1] + 0.0722 * deep[2], 1.0, delta=0.06)   # a tint, not a brightness change
        self.assertTrue(deep[1] > deep[2] > deep[0])

    def test_glitter_cosines(self):
        """N.H^2 and V.H^2 from N.V, N.L and V.L alone, as nxr_water_glitter takes them."""
        norm = lambda a: tuple(x / math.sqrt(sum(y * y for y in a)) for x in a)              # noqa: E731
        dot = lambda a, b: sum(x * y for x, y in zip(a, b))                                  # noqa: E731
        for n, v, l in (((0.05, 1.0, -0.08), (0.1, 0.3, -0.95), (0.22, 0.40, 0.89)), ((0.0, 1.0, 0.0), (0.6, 0.7, 0.2), (-0.3, 0.5, 0.8))):
            n, v, l = norm(n), norm(v), norm(l)
            h = norm(tuple(a + b for a, b in zip(v, l)))
            hh = 2 + 2 * dot(v, l)
            self.assertAlmostEqual((dot(n, v) + dot(n, l)) ** 2 / hh, dot(n, h) ** 2, places=12)
            self.assertAlmostEqual(hh / 4, dot(v, h) ** 2, places=12)
        # and the folded GGX: alpha^2 / (pi d^2) with d = N.H^2 (alpha^2 - 1) + 1 equals c p hh^2 / (pi m^2), m = (N.V + N.L)^2 (c - p) + hh p
        c, p, s, hh = 0.7, 726.0, 1.31, 3.2
        a2, nh2 = c / p, s * s / hh
        self.assertAlmostEqual(a2 / (math.pi * (nh2 * (a2 - 1) + 1) ** 2), c * p * hh * hh / (math.pi * (s * s * (c - p) + hh * p) ** 2), places=9)
        self.assertAlmostEqual(0.0795775, 1 / (4 * math.pi), places=6)                       # Kelemen's 1 / 4 with D's 1 / pi
        self.assertIn('float m = fma(s * s, c - p, hh * p);', MODULE)
        # the early out: with F, N.L <= 1 and V.H^2 >= 0.05 the highlight is at most (c / (4 pi 0.05)) p hh^2 / m^2 = 1.59155 c p hh^2 / m^2
        self.assertAlmostEqual(1.59155, 1 / (4 * math.pi * 0.05), places=4)
        self.assertIn('if (m * m > (c * 1.59155 / float(NXR_WATER_SUN_EPS)) * p * (hh * hh)) return 0.0;', MODULE)

    def test_strength_zero_is_stock_by_construction(self):
        self.assertIn('return mix(body, total - spec, float(NXR_WATER_STRENGTH));', MODULE)
        self.assertIn('float(NXR_WATER_FRESNEL) * float(NXR_WATER_STRENGTH));', MODULE)
        self.assertIn('r.xz = stock_xz - float(NXR_WATER_RIPPLE) * (', MODULE)
        self.assertIn('r.lost = max(total - kept, 0.0) * (0.45 * float(NXR_WATER_RIPPLE));', MODULE)       # lost 0: nxr_water_gloss returns the gloss


class Recipe(unittest.TestCase):
    def test_patch_file(self):
        p = json.loads((REPO / 'recipes/fire-emblem-three-houses/water_p6_patches.json').read_text())
        self.assertEqual([(x['id'], x['patcher']) for x in p['patches']], [('water_surface_p6', 'water_surface'), ('water_light_p6', 'water_light')])
        for x in p['patches']: self.assertIn(x['patcher'], patchers.PATCHERS)
        roles = json.loads((REPO / 'recipes/fire-emblem-three-houses/shader_roles.json').read_text())['shaders']
        for x in p['patches']:
            sel = {k: v for k, v in x['select'].items() if 'samplers' not in k}
            self.assertTrue(any(apply_mod.selected(sel, k, r, {}) for k, r in roles.items()))


@unittest.skipUnless(HAVE_GAME, 'FE3H build not on this Mac')
class WaterFe3h(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import os
        os.environ.setdefault('DM_GAME', TITLE)
        cls.roles = json.loads((REPO / 'recipes/fire-emblem-three-houses/shader_roles.json').read_text())
        cls.patches = json.loads((REPO / 'recipes/fire-emblem-three-houses/water_p6_patches.json').read_text())
        cls.report, cls.texts = apply_mod.run(TITLE, EXTRACT, LIB, cls.roles, cls.patches)

    def test_coverage(self):
        r = self.report
        self.assertEqual(r['water_surface_p6']['keys'], ['08c8be382d21f7bc'])
        self.assertEqual(r['water_light_p6']['keys'], ['cc18889aa0fe28b5'])
        for pid in r: self.assertEqual(sum(r[pid]['skipped'].values()), 0, (pid, r[pid]['skipped']))
        self.assertEqual(r['water_surface_p6']['hooks']['second_uv'], 1)
        self.assertEqual(r['water_light_p6']['hooks'], {'fresnel': 2, 'body': 1, 'transparency': 1, 'power': 1})

    def test_on_top_of_env_light(self):
        el = json.loads((REPO / 'recipes/fire-emblem-three-houses/shader_patches.json').read_text())
        both = {'patches': [p for p in el['patches'] if p['id'] == 'env_light_p5'] + self.patches['patches']}
        report, texts = apply_mod.run(TITLE, EXTRACT, LIB, self.roles, both)
        self.assertIn('cc18889aa0fe28b5', report['env_light_p5']['keys'])
        self.assertEqual(report['water_light_p6']['keys'], ['cc18889aa0fe28b5'])
        if HAVE_METAL: self.assertEqual(check(texts['cc18889aa0fe28b5']), (0, []))

    @unittest.skipUnless(HAVE_METAL, 'no Metal compiler')
    def test_compiles_clean(self):
        for k, t in self.texts.items(): self.assertEqual(check(t), (0, []), k)


if __name__ == '__main__':
    unittest.main()
