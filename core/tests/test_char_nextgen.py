"""Offline tests of the character next-gen patches (core/shaders/char_nextgen.metal, core/shader_patcher/char_nextgen.py).

    python3 -m unittest core.tests.test_char_nextgen -v

Layers as in test_core.py: hand-written fixtures always; the Metal compiler when present; the preview harness
(core/shaders/preview/char_preview.m, built into a temporary folder) when clang and a Metal device are present; FE3H's
build when on this Mac. Nothing game-derived is written anywhere.
"""
import json, math, os, shutil, subprocess, tempfile, unittest
from pathlib import Path

from core.shader_patcher import apply as apply_mod, char_nextgen as ng, patchers
from core.shader_patcher.char_nextgen_verify import all_pass, diagnostics
from core.shader_patcher.msl import PatchError
from core.tests import fixtures
from core.tests.test_core import EXTRACT, HAVE_GAME, HAVE_METAL, LIB, REPO, TITLE

C3 = '(*spvDescriptorSet0.fp_c3)._m0'
N = 'spvDescriptorSet0.fp_t_tcb_'
RAMP, HAIR, MASK, SKIN, GBUF1 = 'fp_t_tcb_E', 'fp_t_tcb_10', 'fp_t_tcb_12', 'fp_t_tcb_14', 'fp_t_tcb_12'
UNIFORMS = {'litDir': [0, 0, 39, 3], 'vEye': [0, 112, 39, 1]}
MODULE = REPO / 'core/shaders/char_nextgen.metal'
PATCHES = REPO / 'recipes/fire-emblem-three-houses/char_nextgen_patches.json'


def lit_body(members, pre=(), eye=True, normal_top=True, ramps=1, clamp=True, nx='in.m_39.w'):
    """A ramp-lit character shader in the translator's form: the eye vector (-P + vEye), the sun's N.L chain, one ramp
    sample inside a branch, the lit colour written out."""
    b = ['    float _116 = in.m_39.x;', '    float _120 = in.m_39.y;', '    float _124 = in.m_39.z;', *pre]
    if eye: b += ['    float _140 = -_116;', f'    float _142 = _140 + {C3}[7].x;', '    float _146 = -_120;', f'    float _148 = _146 + {C3}[7].y;',
                  '    float _154 = -_124;', f'    float _156 = _154 + {C3}[7].z;']
    normal = [f'float _168 = {nx};', 'float _170 = 0.5;', 'float _172 = 0.25;']
    b += ['    ' + l for l in normal] if normal_top else ['    float _2101 = 0.0;', '    if (_116 > 0.0)', '    {'] + ['        ' + l for l in normal]
    ind = '    ' if normal_top else '        '
    b += [f'{ind}float _2083 = -{C3}[0].x;', f'{ind}float _2085 = _168 * _2083;', f'{ind}float _2087 = -{C3}[0].y;', f'{ind}float _2089 = fma(_170, _2087, _2085);',
          f'{ind}float _2097 = -{C3}[0].z;', f'{ind}float _2099 = fma(_172, _2097, _2089);']
    if normal_top: b.append('    float _2101 = precise::clamp(_2099, 0.0, 1.0);' if clamp else '    float _2101 = _2099;')
    else: b += ['        _2101 = _2099;', '    }']
    b += ['    float3 _3193 = float3(0.0);', '    if (_2101 > 0.0)', '    {', '        float2 _8727 = float2(_2101, 0.5);',
          '    ' + fixtures.sample('_3387', 3, '_8727', 'xyz', 'float3'), '        _3193 = _3387;']
    if ramps == 2: b += ['    ' + fixtures.sample('_3389', 3, '_8727', 'xyz', 'float3'), '        _3193 = _3193 + _3389;']
    b += ['    }', '    out.m_40.x = _3193.x;', '    out.m_40.y = _3193.y;', '    out.m_40.z = _3193.z;', '    out.m_40.w = 1.0;']
    return fixtures.shader([fixtures.tex(3), *members], 1, b)


def forward(kind='cloth', **kw):
    members = {'cloth': [], 'hair': [fixtures.tex(4, 'texturecube_array<float>')], 'skin': [fixtures.tex(6)], 'mask': [fixtures.tex(5)]}[kind]
    pre = ['    float2 _3578 = float2(_116, _120);', fixtures.sample('_87', 5, '_3578', 'xy', 'float2')] if kind == 'mask' else []
    return lit_body(members, pre, **kw)


def deferred(**kw):
    """The same, lit from a G-buffer: the normal target fetched as .xyw (z is the free channel)."""
    return lit_body([fixtures.tex(5)], [f'    float3 _137 = {N}12.read(uint2(int2(int(_116), int(_120))), 0).xyw;'], nx='_137.x', **kw)


def gbuffer(z='0.0', mask=False):
    """A character G-buffer shader: albedo, the normal target with z (and w) constant, the baked-light target."""
    b = ['    float _37 = in.m_39.x;', '    float _39 = in.m_39.y;', '    float2 _303 = float2(_37, _39);', fixtures.sample('_60', 0, '_303', 'xyzw', 'float4')]
    if mask: b.append(fixtures.sample('_87', 5, '_303', 'xy', 'float2'))
    b += ['    out.m_40.x = _60.x;', '    out.m_40.y = _60.y;', '    out.m_40.z = _60.z;', '    out.m_40.w = 0.0;',
          '    out.m_42.x = _37;', '    out.m_42.y = _39;', f'    out.m_42.z = {z};', '    out.m_42.w = 0.0;',
          '    out.m_44.x = 1.0;', '    out.m_44.y = _60.w;', '    out.m_44.z = 0.0117647;', '    out.m_44.w = 0.0;']
    return fixtures.shader([fixtures.tex(0)] + ([fixtures.tex(5)] if mask else []), 3, b)


def patch(text, pid='ng', **kw):
    kw.setdefault('uniforms', UNIFORMS)
    return patchers.apply(text, pid, 'char_nextgen', ramp=RAMP, **kw)


class Patcher(unittest.TestCase):
    def test_registered(self):
        self.assertIs(patchers.PATCHERS['char_nextgen'], ng.char_nextgen); self.assertIs(patchers.PATCHERS['char_tag'], ng.char_tag)

    def test_forward_hair_hooks(self):
        text, rep = patch(forward('hair'), hair=HAIR, skin=SKIN, mask=(MASK, 'x'))
        self.assertEqual(rep, {'ramp_hooks': 1, 'tag_read': False, 'material': 'hair'})
        lines = text.split('\n')
        i = next(n for n, l in enumerate(lines) if l.startswith('        float3 _3387 = dm_bs('))
        self.assertEqual(lines[i + 1], f'        _3387.xyz = nxr_ng_ramp(_3387.xyz, {N}E, {N}ESmplr, select(_8727, float2(0.0), isnan(_8727)), '
                                       f'float3(_168, _170, _172), float3(_142, _148, _156), -{C3}[0].xyz, float3(0.0, 1.0, 0.0), nxr_ng_gain);')
        self.assertIn('    main0_out out = {};\n    float nxr_ng_gain = 0.0;\n', text)
        self.assertIn('    out.m_40.xyz = nxr_ng_finish(out.m_40.xyz, nxr_ng_gain);\n    dm_blend0(out, dm_blend);\n    return out;', text)
        self.assertIn('// nxr:module char_nextgen\n', text); self.assertIn('// nxr:patched ng\n', text)

    def test_material_comes_from_what_the_shader_has(self):
        members = dict(gbuf1=None, hair=HAIR, skin=SKIN, mask=(MASK, 'x'))
        self.assertEqual(patch(forward('skin'), **members)[1]['material'], 'skin')
        text, rep = patch(forward('mask'), **members)
        self.assertEqual(rep['material'], 'mask'); self.assertIn('float3(0.0, 0.0, _87.x), nxr_ng_gain);', text)
        with self.assertRaises(PatchError) as e: patch(forward('cloth'), **members)
        self.assertIn('no hair, skin or metal channel', str(e.exception))
        text, rep = patch(forward('cloth'), passthrough=True, **members)
        self.assertEqual(rep['material'], 'cloth'); self.assertIn('float3(0.0), nxr_ng_gain);', text)
        self.assertEqual(patch(forward('hair'), material='skin', hair=HAIR)[1]['material'], 'skin')        # the recipe may say so itself

    def test_deferred_reads_the_tag_from_the_free_channel(self):
        text, rep = patch(deferred(), gbuf1=GBUF1, hair=HAIR)
        self.assertEqual(rep, {'ramp_hooks': 1, 'tag_read': True, 'material': 'tag'})
        self.assertIn(f'    float3 _137 = {N}12.read(uint2(int2(int(_116), int(_120))), 0).xyw;\n'
                      f'    float3 nxr_ng_w = nxr_ng_classify({N}12.read(uint2(int2(int(_116), int(_120))), 0).z);\n', text)
        self.assertIn(f'-{C3}[0].xyz, nxr_ng_w, nxr_ng_gain);', text)
        self.assertIn('.read(uint2(int2(int(_116), int(_120))), 0).w);', patch(deferred(), gbuf1=GBUF1, tag_channel='w')[0])

    def test_uniform_rows_follow_the_reflection(self):
        text = lit_body([fixtures.tex(4, 'texturecube_array<float>')]).replace(f'{C3}[7]', f'{C3}[9]').replace(f'{C3}[0]', f'{C3}[2]')
        out, _ = patch(text, hair=HAIR, uniforms={'litDir': [0, 32, 39, 3], 'vEye': [0, 144, 39, 1]})
        self.assertIn(f'float3(_142, _148, _156), -{C3}[2].xyz,', out)
        with self.assertRaises(PatchError): patch(text, hair=HAIR)                                           # the default rows are not this shader's

    def test_refusals(self):
        for text, kw, why in ((forward('hair', eye=False), {}, 'no eye vector'), (forward('hair', normal_top=False), {}, 'not at the body\'s top level'),
                              (forward('hair', ramps=2), {}, '2 rgb samples of the ramp'), (forward('hair'), {'uniforms': {'litDir': [0, 0, 39, 3]}}, 'no vEye uniform'),
                              (forward('hair'), {'material': 'tag'}, 'no G-buffer normal target'), (forward('hair'), {'material': 'velvet'}, 'unknown material')):
            with self.assertRaises(PatchError) as e: patch(text, hair=HAIR, **kw)
            self.assertIn(why, str(e.exception))
        with self.assertRaises(PatchError) as e: patchers.apply(forward('hair'), 'ng', 'char_nextgen', ramp='fp_t_tcb_99', hair=HAIR, uniforms=UNIFORMS)
        self.assertIn('0 rgb samples', str(e.exception))
        text, _ = patch(forward('hair'), hair=HAIR)
        with self.assertRaises(PatchError): patch(text, hair=HAIR)                                           # twice under one id

    def test_an_unclamped_chain_still_gives_the_normal(self):
        self.assertIn('float3(_168, _170, _172)', patch(forward('hair', clamp=False), hair=HAIR)[0])

    def test_chains_after_char_npr(self):
        """The recipe's order: char_npr_p5, then char_nextgen. The ramp then goes through nxr_ng_ramp as the game sampled it and
        is warmed afterwards, and the roll-off is the last thing before the return, after char_npr's rim."""
        a, _ = patchers.apply(deferred(), 'char_npr_p5', 'char_npr', ramp=RAMP, depth=GBUF1)
        a, _ = patch(a, gbuf1=GBUF1)
        self.assertEqual(a.count('nxr_ng_ramp(_3387.xyz'), 1); self.assertEqual(a.count('= nxr_npr_warm_ramp(_3387.xyz);'), 1)
        self.assertLess(a.index('nxr_ng_ramp(_3387.xyz'), a.index('= nxr_npr_warm_ramp('))
        self.assertLess(a.index('= nxr_npr_finish('), a.index('= nxr_ng_finish(')); self.assertIn('nxr_ng_gain);\n    dm_blend0(out, dm_blend);', a)
        b, _ = patch(forward('hair'), hair=HAIR)                                                          # the other order still gives one of each
        b, _ = patchers.apply(b, 'char_npr_p5', 'char_npr', ramp=RAMP)
        self.assertEqual(b.count('nxr_ng_ramp(_3387.xyz'), 1); self.assertEqual(b.count('= nxr_npr_warm_ramp(_3387.xyz);'), 1)
        da, _ = patchers.apply(deferred(), 'npr', 'char_npr', ramp=RAMP)
        self.assertIn('nxr_ng_finish(', patch(da, gbuf1=GBUF1)[0])


class Tag(unittest.TestCase):
    def tag(self, text, **kw): return patchers.apply(text, 'tag', 'char_tag', **kw)

    def test_each_material_writes_its_id(self):
        for material, value in (('skin', '0.125'), ('hair', '0.25'), ('metal', '0.375')):
            text, rep = self.tag(gbuffer(), material=material)
            self.assertEqual(rep, {'material': material, 'masked': False})
            self.assertIn(f'    out.m_42.w = 0.0;\n    out.m_44.x = 1.0;', text)                            # nothing existing is touched
            self.assertIn(f'    out.m_42.z = {value};\n    dm_blend0(out, dm_blend);', text)
        self.assertEqual(ng.TAGS, {'skin': 1, 'hair': 2, 'metal': 3})

    def test_a_mask_limits_the_tag(self):
        text, rep = self.tag(gbuffer(mask=True), material='metal', mask=(MASK, 'x'))
        self.assertTrue(rep['masked']); self.assertIn('    out.m_42.z = ((_87.x > 0.5) ? 0.375 : 0.0);\n', text)
        with self.assertRaises(PatchError): self.tag(gbuffer(), material='metal', mask=(MASK, 'x'))

    def test_a_channel_in_use_is_refused(self):
        for z in ('_60.w', '0.5'):
            with self.assertRaises(PatchError) as e: self.tag(gbuffer(z=z), material='hair')
            self.assertIn('not a constant 0', str(e.exception))
        text, _ = self.tag(gbuffer(), material='hair')
        with self.assertRaises(PatchError): patchers.apply(text, 'tag2', 'char_tag', material='skin')     # one tag per shader
        with self.assertRaises(PatchError): self.tag(gbuffer(), material='hair', target=5)
        with self.assertRaises(PatchError): self.tag(gbuffer(), material='fur')

    def test_tag_values_match_the_module(self):
        src = MODULE.read_text()
        self.assertIn(f'#define NXR_NG_TAG_SCALE {float(ng.TAG_SCALE)}', src)
        self.assertIn('float3(float(id == 1.0), float(id == 2.0), float(id == 3.0))', src)                  # (skin, hair, metal), as TAGS orders them
        for v in ng.TAGS.values(): self.assertEqual(round(round(v / ng.TAG_SCALE * 1023) / 1023 * ng.TAG_SCALE), v)   # survives a 10-bit target


class Recipe(unittest.TestCase):
    """The proposed patch list has the shape apply.run takes, and stays out of the live recipe."""

    def test_shape(self):
        p = json.loads(PATCHES.read_text())['patches']
        self.assertEqual([x['id'] for x in p], ['char_ng_tag_hair', 'char_ng_tag_skin', 'char_ng_tag_metal', 'char_nextgen'])
        for x in p:
            self.assertIn(x['patcher'], patchers.PATCHERS); self.assertEqual(x['select']['role'], 'CHAR_CEL'); self.assertEqual(x['select']['stage'], 'ps')
        self.assertEqual({x['params']['material'] for x in p[:3]}, set(ng.TAGS))
        wide = all_pass({'patches': p})
        self.assertNotIn('has_samplers_any', wide['select']); self.assertTrue(wide['params']['passthrough']); self.assertIn('has_samplers_any', p[3]['select'])

    def test_only_in_the_opt_in_set(self):
        """Not judged live yet (docs/char_nextgen_handoff.md, section 6): the Phase 6 merge put the patches in one set of
        their own, phase6_ng, and in no set a bring-up starts from."""
        sets = json.loads((REPO / 'recipes/fire-emblem-three-houses/game.json').read_text())['shaders']['sets']
        ours = {'char_ng_tag_hair', 'char_ng_tag_skin', 'char_ng_tag_metal', 'char_nextgen'}
        self.assertEqual([name for name, ids in sets.items() if ours & set(ids)], ['phase6_ng'])
        self.assertLessEqual(ours, set(sets['phase6_ng']))


# ---- the module's arithmetic, mirrored (same constants, same order) -------------------------------------------------
def defaults():
    """The module's #define defaults → {name: float or tuple}."""
    import re
    out = {}
    for m in re.finditer(r'^#define (NXR_NG_\w+) (.+?)\s*(?://.*)?$', MODULE.read_text(), re.M):
        v = m[2].strip(); t = re.fullmatch(r'float\d\((.*)\)', v)
        out[m[1]] = tuple(float(x) for x in t[1].split(',')) if t else float(v)
    return out


def finish(c, gain, d):
    if not gain > 0.0: return c
    lum, k, m = max(c), d['NXR_NG_KNEE'], d['NXR_NG_MAX']
    if lum <= k: return c
    over = lum - k; rolled = k + over / (1.0 + over / max(m - k, 1e-4))
    f = 1.0 + (rolled / lum - 1.0) * min(max(gain * 4.0, 0.0), 1.0)
    return tuple(x * f for x in c)


def sss(u, ramp, d):
    """nxr_ng_sss on a ramp function u → luminance (grey ramp), red channel's share only."""
    reach = d['NXR_NG_SSS_REACH']; s, lit = ramp(u), ramp(min(u + reach, 1.0))
    if not lit - s > d['NXR_NG_SSS_MIN_STEP']: return 0.0
    mid, lo, hi = s + 0.5 * (lit - s), 0.0, 1.0
    for _ in range(5):
        m = 0.5 * (lo + hi)
        if ramp(min(u + m * reach, 1.0)) > mid: hi = m
        else: lo = m
    dist = 0.5 * (lo + hi)
    return max(lit - s, 0.0) * (1.0 - dist) ** d['NXR_NG_SSS_FALLOFF'][0] * d['NXR_NG_SSS_COLOR'][0] * d['NXR_NG_SSS_STRENGTH']


class Arithmetic(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.d = defaults()

    def test_defaults_are_stylised_not_physical(self):
        d = self.d
        self.assertLess(d['NXR_NG_MAX'], 1.3)                                    # under bloom_bright's threshold
        self.assertLess(d['NXR_NG_KNEE'], d['NXR_NG_MAX'])
        r, g, b = d['NXR_NG_SSS_COLOR']; self.assertTrue(r > g > b > 0)          # crimson towards peach, never grey
        fr, fg, fb = d['NXR_NG_SSS_FALLOFF']; self.assertTrue(fr < fg < fb)      # red travels farthest
        self.assertLess(d['NXR_NG_HAIR_EDGE'][0], d['NXR_NG_HAIR_EDGE'][1]); self.assertLess(d['NXR_NG_HAIR_EDGE'][1] - d['NXR_NG_HAIR_EDGE'][0], 0.25)   # a band, not a gradient
        self.assertEqual(d['NXR_NG_HAIR_JITTER'], 0.0)                           # world-anchored: off until judged live
        self.assertLessEqual(d['NXR_NG_SHADE_KEEP'], 0.2)

    def test_finish_leaves_unhighlighted_pixels_alone_and_bounds_the_rest(self):
        d = self.d
        for c in ((0.2, 0.3, 0.1), (3.0, 2.0, 1.0)): self.assertEqual(finish(c, 0.0, d), c)
        self.assertEqual(finish((0.5, 0.4, 0.3), 1.0, d), (0.5, 0.4, 0.3))       # under the knee
        for peak in (1.0, 2.0, 8.0, 100.0):
            out = finish((peak, peak * 0.8, peak * 0.4), 1.0, d)
            self.assertLess(max(out), d['NXR_NG_MAX']); self.assertAlmostEqual(out[1] / out[0], 0.8)     # bounded, hue kept
        a, b = finish((1.5, 1.0, 1.0), 0.05, d), finish((1.5, 1.0, 1.0), 1.0, d)
        self.assertGreater(a[0], b[0])                                           # a faint highlight is rolled off less
        last = 0.0
        for i in range(200):
            v = finish((i / 50.0, 0.0, 0.0), 1.0, d)[0]; self.assertGreaterEqual(v, last); last = v     # monotonic: no banding at the knee

    def test_scatter_sits_on_the_shadow_side_only(self):
        d = self.d
        step = lambda u: 1.0 if u >= 0.5 else 0.5                                # noqa: E731
        self.assertEqual(sss(0.7, step, d), 0.0); self.assertEqual(sss(0.5, step, d), 0.0)               # lit skin
        self.assertEqual(sss(0.5 - d['NXR_NG_SSS_REACH'] - 0.01, step, d), 0.0)                          # deep shadow
        near, far = sss(0.499, step, d), sss(0.5 - d['NXR_NG_SSS_REACH'] * 0.9, step, d)
        self.assertGreater(near, 0.3); self.assertGreater(near, far * 5); self.assertGreater(far, 0.0)
        us = [0.5 - d['NXR_NG_SSS_REACH'] * i / 400 for i in range(1, 400)]
        vals = [sss(u, step, d) for u in us]
        self.assertTrue(all(a >= b - 1e-9 for a, b in zip(vals, vals[1:])))                               # falls off with distance
        self.assertLess(max(a - b for a, b in zip(vals, vals[1:])), near * 0.12)                          # in small steps: no terraces
        self.assertEqual(sss(0.2, lambda u: 0.8, d), 0.0)                                                 # a flat ramp has no edge

    def test_classify_is_exact_at_10_bits(self):
        scale = self.d['NXR_NG_TAG_SCALE']
        for name, i in ng.TAGS.items():
            stored = round(i / scale * 1023) / 1023
            self.assertEqual(math.floor(stored * scale + 0.5), i, name)
        self.assertEqual(math.floor(0.0 * scale + 0.5), 0)


@unittest.skipUnless(HAVE_METAL, 'no Metal compiler')
class Compiles(unittest.TestCase):
    def check(self, text): self.assertEqual(diagnostics(text), '')                # errors and warnings both

    def test_every_material_path(self):
        for kind, kw in (('hair', {'hair': HAIR}), ('skin', {'skin': SKIN}), ('mask', {'mask': (MASK, 'x')}), ('cloth', {'passthrough': True})):
            self.check(patch(forward(kind), **kw)[0])
        self.check(patch(deferred(), gbuf1=GBUF1)[0])

    def test_with_char_npr_and_with_every_part_off_or_on(self):
        t, _ = patchers.apply(deferred(), 'npr', 'char_npr', ramp=RAMP)
        self.check(patch(t, gbuf1=GBUF1)[0])
        off = {'NXR_NG_SSS_STRENGTH': '0.0', 'NXR_NG_HAIR_STRENGTH': '0.0', 'NXR_NG_HAIR_SOFT': '0.0', 'NXR_NG_METAL_STRENGTH': '0.0', 'NXR_NG_METAL_SOFT': '0.0'}
        self.check(patch(deferred(), gbuf1=GBUF1, defines=off)[0])
        self.check(patch(deferred(), gbuf1=GBUF1, defines={'NXR_NG_HAIR_JITTER': '0.3', 'NXR_NG_UP': 'float3(0.0, 0.0, 1.0)'})[0])

    def test_tagged_gbuffer(self):
        self.check(patchers.apply(gbuffer(mask=True), 'tag', 'char_tag', material='metal', mask=(MASK, 'x'))[0])


CLANG = shutil.which('clang')


@unittest.skipUnless(CLANG and HAVE_METAL and os.environ.get('NXR_SKIP_GPU') != '1', 'no clang / Metal (or NXR_SKIP_GPU=1)')
class Preview(unittest.TestCase):
    """The module run on the GPU through the preview harness, at a small size (a few milliseconds of GPU time)."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(); cls.dir = Path(cls.tmp.name); cls.exe = cls.dir / 'char_preview'
        r = subprocess.run([CLANG, '-O1', '-fobjc-arc', '-Wall', '-Werror', '-o', str(cls.exe), str(REPO / 'core/shaders/preview/char_preview.m'),
                            '-framework', 'Metal', '-framework', 'Foundation', '-framework', 'ImageIO', '-framework', 'CoreGraphics'], capture_output=True, text=True)
        if r.returncode: raise unittest.SkipTest(f'the harness does not build here: {r.stderr[:300]}')
        probe = cls.run_(cls, 'probe.png', 'w=64', 'h=64')
        if 'no Metal device' in probe.stderr: raise unittest.SkipTest('no Metal device')

    @classmethod
    def tearDownClass(cls): cls.tmp.cleanup()

    def run_(self, name, *args):
        return subprocess.run([str(self.exe), str(MODULE), str(REPO / 'core/shaders/char_npr_upgrade.metal'), str(self.dir / name), *args], capture_output=True, text=True)

    def picture(self, name, *args):
        r = self.run_(name, 'w=480', 'h=270', *args)
        self.assertEqual(r.returncode, 0, r.stderr); self.assertTrue(r.stdout.startswith('saved'), r.stdout)
        return (self.dir / name).read_bytes(), r.stdout

    def over(self, *args):
        import re
        return int(re.search(r'(\d+) pixels over', self.picture('clip.png', *args)[1])[1])

    def test_cloth_is_untouched_and_the_other_materials_change(self):
        for mat, same in ((3, True), (0, False), (1, False), (2, False), (4, False)):
            a, _ = self.picture('a.png', f'mat={mat}', 'on=0'); b, _ = self.picture('b.png', f'mat={mat}', 'on=1')
            self.assertEqual(a == b, same, f'material {mat}')

    def test_every_part_off_is_the_picture_without_the_hooks(self):
        off = ['D:NXR_NG_SSS_STRENGTH=0.0', 'D:NXR_NG_HAIR_STRENGTH=0.0', 'D:NXR_NG_HAIR_SOFT=0.0', 'D:NXR_NG_METAL_STRENGTH=0.0', 'D:NXR_NG_METAL_SOFT=0.0']
        self.assertEqual(self.picture('a.png', 'on=0')[0], self.picture('b.png', 'on=1', *off)[0])

    def test_highlights_stay_under_the_bloom_threshold_with_the_rim_on(self):
        base = self.over('on=0', 'clip=1.3'); self.assertGreater(base, 0)                           # char_npr's rim alone goes over: the scene is a fair test
        self.assertLessEqual(self.over('on=1', 'clip=1.3'), base + 8)
        self.assertGreater(self.over('on=1', 'clip=1.3', 'D:NXR_NG_KNEE=1e9'), base * 2)            # and it is the roll-off that keeps them there

    def test_in_shade_the_sheen_and_glint_are_a_fraction(self):
        lit = self.over('on=1', 'npr=0', 'light=0', 'mat=4', 'clip=0.9'); shade = self.over('on=1', 'npr=0', 'light=1', 'mat=4', 'clip=0.9')
        self.assertGreater(lit, 0); self.assertEqual(shade, 0)


@unittest.skipUnless(HAVE_GAME, 'FE3H build not on this machine')
class Fe3hOffline(unittest.TestCase):
    """Against the game's stock MSL, read in place. Nothing is written anywhere. The whole-set compile is
    core.shader_patcher.char_nextgen_verify's job; here a pick of each kind is compiled."""

    @classmethod
    def setUpClass(cls):
        os.environ.setdefault('DM_GAME', TITLE)
        cls.roles = json.loads((REPO / 'recipes/fire-emblem-three-houses/shader_roles.json').read_text())
        ours = json.loads(PATCHES.read_text())
        base = [p for p in json.loads((REPO / 'recipes/fire-emblem-three-houses/shader_patches.json').read_text())['patches'] if p['id'] in ('char_npr_p5', 'char_npr_p5f')]   # deferred, and forward (main's split for the red enemy previews)
        cls.report, cls.texts = apply_mod.run(TITLE, EXTRACT, LIB, cls.roles, {'patches': base + ours['patches']})
        cls.wide, cls.wide_texts = apply_mod.run(TITLE, EXTRACT, LIB, cls.roles, {'patches': base + [all_pass(ours)]})

    def test_every_selected_shader_takes_its_patch(self):
        want = {'char_npr_p5': 9, 'char_npr_p5f': 118, 'char_ng_tag_hair': 44, 'char_ng_tag_skin': 10, 'char_ng_tag_metal': 12, 'char_nextgen': 71}
        for pid, n in want.items():
            r = self.report[pid]
            self.assertEqual((r['selected'], r['patched'], dict(r['skipped'])), (n, n, {}), pid)
        self.assertEqual(dict(self.report['char_nextgen']['notes']), {'material: hair': 44, 'material: mask': 12, 'material: tag': 9, 'material: skin': 6})
        self.assertEqual(self.report['char_nextgen']['hooks']['tag_read'], 9)                        # every deferred character lighting shader
        self.assertEqual(self.report['char_ng_tag_metal']['hooks']['masked'], 12)

    def test_all_127_ramp_shaders_take_the_hooks(self):
        r = self.wide['char_nextgen_all']
        self.assertEqual((r['selected'], r['patched'], dict(r['skipped'])), (127, 127, {}))
        self.assertEqual(r['notes']['material: cloth'], 56)
        for key in r['keys']:
            t = self.wide_texts[key]
            self.assertEqual(t.count(' = nxr_ng_ramp('), 1, key); self.assertEqual(t.count('.xyz = nxr_ng_finish('), 1, key)
            self.assertIn('// nxr:patched char_npr_p5', t, key)

    def test_tagged_and_lit_sets_do_not_overlap_and_tags_are_one_per_shader(self):
        tags = [set(self.report[p]['keys']) for p in ('char_ng_tag_hair', 'char_ng_tag_skin', 'char_ng_tag_metal')]
        self.assertEqual(sum(len(t) for t in tags), len(set().union(*tags)))
        self.assertFalse(set().union(*tags) & set(self.report['char_nextgen']['keys']))
        for key in set().union(*tags): self.assertEqual(self.roles['shaders'][key]['sub'], 'gbuffer')

    @unittest.skipUnless(HAVE_METAL, 'no Metal compiler')
    def test_a_pick_of_each_kind_compiles_silently(self):
        picks = [self.report[p]['keys'][0] for p in ('char_ng_tag_hair', 'char_ng_tag_skin', 'char_ng_tag_metal')]
        r = self.wide['char_nextgen_all']; seen = set()
        for key in r['keys']:
            t = self.wide_texts[key]
            kind = 'tag' if 'nxr_ng_classify(spv' in t else 'hair' if 'float3(0.0, 1.0, 0.0), nxr_ng_gain' in t else 'skin' if 'float3(1.0, 0.0, 0.0), nxr_ng_gain' in t \
                else 'cloth' if 'float3(0.0), nxr_ng_gain' in t else 'mask'
            if kind not in seen: seen.add(kind); picks.append(key)
        self.assertEqual(seen, {'tag', 'hair', 'skin', 'cloth', 'mask'})
        for key in picks: self.assertEqual(diagnostics(self.texts.get(key) or self.wide_texts[key]), '', key)


if __name__ == '__main__':
    unittest.main()
