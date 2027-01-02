"""pcss patcher (core/shader_patcher/pcss.py, core/shaders/env_pcss.metal).

    python3 -m unittest core.tests.test_pcss -v

Layers as in test_core.py: hand-written fixtures always (no game data); the Metal compiler when present; FE3H's
build when on this Mac (its stock MSL read in place, nothing written).
"""
import json, re, unittest

from core.shader_patcher import apply as apply_mod, pcss
from core.shader_patcher.msl import PatchError
from core.tests import fixtures, test_env_light
from core.tests.test_core import EXTRACT, HAVE_GAME, HAVE_METAL, LIB, REPO, TITLE

C3 = '(*spvDescriptorSet0.fp_c3)._m0'
UV = 'select(_4102, float2(0.0), isnan(_4102))'                              # the translator's NaN guard on the buffer's coordinate
N = 'spvDescriptorSet0.fp_t_tcb_'
# Reflection of the fixture: two world-to-shadow matrices at rows 0-7, the cascade rectangles at 8-9, the cascade plane at 10,
# the fade plane at 13, the projection-to-world matrix at 14-17 (the layout of FE3H's resolve, as it happens).
UNIFORMS = {'mW2S': [0, 0, 50, 2], 'vSMOf': [0, 128, 39, 2], 'vS2VZ': [0, 160, 39, 1], 'scSM': [0, 176, 39, 1], 'scSM2': [0, 192, 39, 1],
            'sdplane': [0, 208, 39, 1], 'mP2W': [0, 224, 50, 1]}
ARGS = dict(shadow_map='fp_t_tcb_8', depth='fp_t_tcb_A', uniforms=UNIFORMS)
# What a recipe's shader_patches.json entry for this patcher looks like (docs/pcss_handoff.md).
ENTRY = {'id': 'pcss', 'patcher': 'pcss',
         'select': {'role': ['SHADOW_DEPTH', 'ENV_WORLD', 'CHAR_CEL'], 'sub': ['shadow_resolve', 'deferred_light'], 'stage': 'ps',
                    'has_samplers_any': ['sShadow', 'sShadowBuffer']},
         'members': {'shadow_map': 'sShadow', 'shadow': 'sShadowBuffer', 'depth': 'sDepth'}}


def resolve_pass(nested=False, cascades=True):
    """A shadow resolve in the translator's form: scene depth fetch (register 1), a world position (taken from the varying, to
    keep it short) through each cascade's matrix, four point samples of the shadow map (register 0) compared by hand, and
    1 - 0.25 * sum * fade."""
    b = ['    float _44 = gl_FragCoord.x;', '    float _50 = gl_FragCoord.y;',
         f'    float _100 = {N}A.read(uint2(int2(int(_44), int(_50))), 0).x;',
         '    float _170 = in.m_39.x;', '    float _166 = in.m_39.y;', '    float _174 = _100;', '    float _180 = 1.0;']
    names = {0: ('_194', '_200', '_206', '_210'), 4: ('_276', '_262', '_393', '_246')}
    for base, vs in names.items():
        if base and not cascades: continue
        for k, (c, v) in enumerate(zip('xyzw', vs)):
            a, bb, cc = f'_{2000 + base * 100 + k}', f'_{2020 + base * 100 + k}', f'_{2040 + base * 100 + k}'
            b += [f'    float {a} = _166 * {C3}[{base + 1}].{c};', f'    float {bb} = fma(_170, {C3}[{base}].{c}, {a});',
                  f'    float {cc} = fma(_174, {C3}[{base + 2}].{c}, {bb});', f'    float {v} = fma(_180, {C3}[{base + 3}].{c}, {cc});']
    b += ['    float _260 = 1.0 / _210;', '    float _286 = _194 * _260;', '    float _284 = _200 * _260;', '    float _443 = precise::min(_206 * _260, 1.0);',
          f'    float _391 = _194 * {C3}[13].x;', f'    float _423 = fma(_210, {C3}[13].w, _391);', '    float _425 = precise::clamp(_423, 0.0, 1.0);']
    taps = []
    for i, (du, dv) in enumerate(((0, 0), (1, 0), (0, 1), (1, 1))):
        uv, s, t = f'_{1650 + i}', f'_{381 + 2 * i}', f'_{581 + 2 * i}'
        b += [f'    float2 {uv} = float2(fma({du}.0, {C3}[11].x, _286), fma({dv}.0, {C3}[11].y, _284));',
              f'    float {s} = dm_bs({N}8.sample({N}8Smplr, select({uv}, float2(0.0), isnan({uv})), level(0.0)), spvDescriptorSet0.dm_border, 0u, {N}8, {N}8Smplr_w, '
              f'select({uv}, float2(0.0), isnan({uv})), level(0.0)).x;',
              f'    float {t} = float({s} < _443);']
        taps.append(t)
    b += [f'    float _1057 = {" + ".join(taps)};', '    float _1059 = _1057 * _425;']
    if nested: b += ['    float _1061 = 1.0;', '    if (_425 > 0.0)', '    {', '        float _1063 = fma(_1059, -0.25, 1.0);', '        _1061 = _1063;', '    }']
    else: b += ['    float _1061 = fma(_1059, -0.25, 1.0);']
    b += ['    out.m_40.x = _1061;', '    out.m_40.y = _1061;', '    out.m_40.z = _1061;', '    out.m_40.w = _1061;']
    return fixtures.shader([fixtures.tex(0), fixtures.tex(1)], 1, b, fragcoord=True)


class Resolve(unittest.TestCase):
    def test_hook(self):
        t, r = pcss.apply(resolve_pass(), **ARGS)
        self.assertEqual(r, {'resolve': True, 'filter_hooks': 0, 'cascades': 2, 'lod': True})
        self.assertIn('float4 nxr_ps0 = float4(_194, _200, _206, _210), nxr_ps1 = float4(_276, _262, _393, _246);', t)
        call = next(l for l in t.split('\n') if l.startswith('    _1061 = 1.0 - nxr_pcss('))
        self.assertIn(f'nxr_pcss({N}8, nxr_ps0, nxr_ps1, nxr_pp0, nxr_pp1, dfdx(nxr_pp0), dfdy(nxr_pp0), dfdx(nxr_pp1), dfdy(nxr_pp1), ', call)
        self.assertIn(f'nxr_pcss_scale({C3}[0], {C3}[1], {C3}[2]), nxr_pcss_scale({C3}[4], {C3}[5], {C3}[6]), {C3}[10], {C3}[13], {C3}[8], {C3}[9], ', call)
        self.assertTrue(call.endswith(f'gl_FragCoord.xy, nxr_pcss_viewz(_100, {C3}[16].w, {C3}[17].w));'))
        lines = t.split('\n')                                                    # right after the game's own statement, which stays
        self.assertEqual(lines.index(call) - lines.index('    float _1061 = fma(_1059, -0.25, 1.0);'), 3)
        self.assertEqual(t.count('.sample('), resolve_pass().count('.sample('))  # the game's taps are left in place (dead code for the compiler)
        with self.assertRaises(PatchError): pcss.apply(t, **ARGS)

    def test_one_cascade(self):
        u = {**UNIFORMS, 'mW2S': [0, 0, 50, 1]}
        t, r = pcss.apply(resolve_pass(cascades=False), **{**ARGS, 'uniforms': u})
        self.assertEqual(r['cascades'], 1)
        self.assertIn('nxr_ps1 = float4(_194, _200, _206, _210);', t)
        self.assertIn(f'nxr_pcss_scale({C3}[0], {C3}[1], {C3}[2]), nxr_pcss_scale({C3}[0], {C3}[1], {C3}[2]), float4(0.0, 0.0, 0.0, -1.0), {C3}[13], {C3}[8], {C3}[8], ', t)

    def test_no_cascade_rectangle_and_sixteen_lookups(self):
        """The character lighting form: one matrix, no vSMOf, base - sum / 16."""
        u = {k: v for k, v in UNIFORMS.items() if k not in ('vSMOf', 'vS2VZ')}; u['mW2S'] = [0, 0, 50, 1]
        t, r = pcss.apply(resolve_pass(cascades=False).replace('-0.25, 1.0)', '-0.0625, 1.0)'), **{**ARGS, 'uniforms': u})
        self.assertEqual(r['cascades'], 1)
        self.assertIn(f'float4(0.0, 0.0, 0.0, -1.0), {C3}[13], float4(1.0, 1.0, 0.0, 0.0), float4(1.0, 1.0, 0.0, 0.0), ', t)
        if HAVE_METAL: self.assertEqual(apply_mod.metal_check(t), '')

    def test_a_full_size_lighting_pass_splits_the_taps_over_the_quad(self):
        src = resolve_pass().replace(fixtures.tex(1), fixtures.tex(1) + '\n' + fixtures.tex(3))      # a G-buffer texture beside the map and the depth
        with self.assertRaises(PatchError) as e: pcss.apply(src, **ARGS)                                      # by default such a pass is left stock
        self.assertEqual(str(e.exception), pcss.FULL_SIZE_OFF)
        t, r = pcss.apply(src, full_size=True, **ARGS)
        self.assertTrue(r['split']); self.assertIn('#define NXR_PCSS_QUAD_SPLIT 1\n', t)
        self.assertIn('#define NXR_PCSS_BLOCKER_TAPS 12\n#define NXR_PCSS_PCF_TAPS 20\n#define NXR_PCSS_QUAD_SPLIT 1\n', t)
        t, r = pcss.apply(src, full_size=True, defines={'NXR_PCSS_QUAD_SPLIT': '0', 'NXR_PCSS_QUAD': '1'}, **ARGS)         # the recipe's word wins
        self.assertIn('#define NXR_PCSS_QUAD_SPLIT 0\n', t)
        self.assertNotIn('#define NXR_PCSS_PCF_TAPS 20', t)
        t, r = pcss.apply(resolve_pass(), **ARGS)
        self.assertNotIn('split', r); self.assertNotIn('#define NXR_PCSS_QUAD_SPLIT', t.split('// env_pcss')[0])

    def test_no_depth_means_no_lod(self):
        t, r = pcss.apply(resolve_pass(), full_size=True, **{**ARGS, 'depth': None})    # an unnamed depth texture reads as a lighting pass
        self.assertFalse(r['lod'])
        self.assertIn('gl_FragCoord.xy, -1.0);', t)

    def test_fragcoord_is_added(self):
        src = resolve_pass().replace(', float4 gl_FragCoord [[position]]', '').replace(', float4 gl_FragCoord', '').replace('spvDescriptorSet0, gl_FragCoord,', 'spvDescriptorSet0,')
        src = src.replace('gl_FragCoord.x;', 'in.m_39.z;').replace('gl_FragCoord.y;', 'in.m_39.w;')
        t, _ = pcss.apply(src, **ARGS)
        self.assertIn('float4 gl_FragCoord [[position]]', t)

    def test_refusals(self):
        cases = [(resolve_pass(), {**ARGS, 'uniforms': {k: v for k, v in UNIFORMS.items() if k != 'mW2S'}}, 'vertex shader'),     # a forward-lit material
                 (resolve_pass(), {**ARGS, 'uniforms': {k: v for k, v in UNIFORMS.items() if k != 'sdplane'}}, 'sdplane'),
                 (resolve_pass(nested=True), ARGS, 'top level'),
                 (resolve_pass().replace('-0.25, 1.0)', '-0.5, 1.0)'), ARGS, '0 statements'),
                 (resolve_pass(), {**ARGS, 'shadow_map': 'fp_t_tcb_A'}, 'no sample of the shadow map'),                                             # the depth texture is not the map
                 (resolve_pass(), {**ARGS, 'shadow_map': None}, 'no shadow map filter and no shadow buffer')]
        for src, args, why in cases:
            with self.assertRaises(PatchError) as e: pcss.apply(src, **args)
            self.assertIn(why, str(e.exception))

    @unittest.skipUnless(HAVE_METAL, 'no Metal compiler')
    def test_compiles_with_every_switch(self):
        self.assertEqual(apply_mod.metal_check(resolve_pass()), '')
        for d in ({}, {'NXR_PCSS_QUAD': '1'}, {'NXR_PCSS_QUAD_SPLIT': '1'}, {'NXR_PCSS_QUAD_SEARCH': '0'}, {'NXR_PCSS_DEBUG': '1'}, {'NXR_PCSS_NOISE': '1'}, {'NXR_PCSS_NOISE': '2'},
                  {'NXR_PCSS_PCF_TAPS': '12', 'NXR_PCSS_BLOCKER_TAPS': '6', 'NXR_PCSS_CASTER_BIAS': '0.005', 'NXR_PCSS_LIGHT_SIZE': '0.05'}):
            t, _ = pcss.apply(resolve_pass(), defines=d, **ARGS)
            self.assertEqual(apply_mod.metal_check(t), '', d)
        t, _ = pcss.apply(resolve_pass(cascades=False), full_size=True, **{**ARGS, 'uniforms': {**UNIFORMS, 'mW2S': [0, 0, 50, 1]}, 'depth': None})
        self.assertEqual(apply_mod.metal_check(t), '')


class BufferFilter(unittest.TestCase):
    LIGHT = dict(test_env_light.ARGS)                                          # shadow: the buffer at register 7

    def test_hook(self):
        t, r = pcss.apply(test_env_light.light_pass(), shadow=self.LIGHT['shadow'])
        self.assertEqual(r, {'resolve': False, 'filter_hooks': 1})
        self.assertIn(f'    _782 = nxr_pcss_filter({N}16, {UV}, _782);', t)

    def test_goes_between_the_sample_and_env_light_power(self):
        """Applied after env_light: sample, filter, then env_light's shadow power on the filtered value."""
        from core.shader_patcher import patchers
        t, _ = patchers.apply(test_env_light.light_pass(), 'env_light_p5', 'env_light', defines={'NXR_SHADOW_POW': '1.35'}, **self.LIGHT)
        t, r = pcss.apply(t, shadow=self.LIGHT['shadow'])
        lines = t.split('\n')
        at = next(i for i, l in enumerate(lines) if l.startswith('    float _782 = '))
        self.assertEqual(lines[at + 1:at + 3], [f'    _782 = nxr_pcss_filter({N}16, {UV}, _782);', '    _782 = nxr_light_shadow_all(_782);'])
        if HAVE_METAL: self.assertEqual(apply_mod.metal_check(t), '')

    def shade_pass(self):
        """The world light's two rules on the shadow, as the translator writes them: min(shadow, max(baked, 0.01)), and -0.05 a channel at a full shadow."""
        c1 = '(*spvDescriptorSet0.fp_c3)._m0[1]'.replace('fp_c3', 'fp_c1')
        rules = ['    float _1318 = precise::max(_160.y, 0.01000213623046875);'.replace('_160.y', '_164'), '    int _1320 = as_type<int>(_1318);', '    float _1368 = precise::max(0.0, _782);',
                 '    int _1370 = as_type<int>(_1368);', '    int _1372 = _1370 | _1320;', '    bool _1376 = (_1372 << 1) == 0;',
                 '    float _1378 = precise::min(as_type<float>(_1370), as_type<float>(_1320));', '    float _1380 = _1376 ? as_type<float>(_1372) : _1378;',
                 f'    bool _2772 = _782 <= {c1}.y;', '    float _2990 = 0.0;']
        for i, x in enumerate(('_1246', '_1248', '_1252')):
            rules += ['    if (_2772)', '    {', f'        float _{3000 + i} = {x} + {c1}.z;', f'        _2990 += _{3000 + i};', '    }']
        t = test_env_light.light_pass(); at = '    out.m_40.x = '
        self.assertEqual(t.count(at), 1)
        return t.replace(at, '\n'.join(['    float _164 = _160.y;'] + rules) + '\n' + at)

    def test_shade_rules_follow_the_soft_shadow(self):
        """Indoors the baked sun is the 0.01 floor: a min with it makes every soft edge on / off, and the game's -0.05 at exactly 0 cuts the rest to black."""
        t, r = pcss.apply(self.shade_pass(), shadow=self.LIGHT['shadow'])
        self.assertTrue(r['sun'] and r['dark']); L = t.split('\n')
        at = next(i for i, l in enumerate(L) if l.startswith('    float _1380 = ')); self.assertEqual(L[at + 1], '    _1380 = nxr_pcss_sun(as_type<float>(_1370), as_type<float>(_1320));')
        at = next(i for i, l in enumerate(L) if l.startswith('    bool _2772 = ')); self.assertEqual(L[at + 1], '    _2772 = true;')
        self.assertEqual([l.strip().split(',')[0] for l in L if ' = nxr_pcss_dark(' in l], [f'_{3000 + i} = nxr_pcss_dark({x}' for i, x in enumerate(('_1246', '_1248', '_1252'))])
        newer = self.shade_pass().replace('precise::min(as_type<float>(_1370), as_type<float>(_1320))', 'precise::min(as_type<float>(_1370), _1318)')   # the baked side as a plain float
        t, r = pcss.apply(newer, shadow=self.LIGHT['shadow']); self.assertTrue(r['sun']); self.assertIn('    _1380 = nxr_pcss_sun(as_type<float>(_1370), _1318);', t)
        t, r = pcss.apply(self.shade_pass(), shadow=self.LIGHT['shadow'], sun=False); self.assertNotIn('sun', r); self.assertNotIn('_2772 = true', t)

    def test_shade_rules_meet_the_games_own_where_the_sun_reaches(self):
        """The two functions written out: in the open the game's numbers, in the shade a shadow with a soft edge that is never black."""
        d = {k: float(v) for k, v in re.findall(r'#define (NXR_PCSS_(?:SHADE|DARK)_\w+) ([\d.]+)', (REPO / 'core/shaders/env_pcss.metal').read_text())}
        mix = lambda a, b, k: a + (b - a) * k                                                                         # noqa: E731
        def sun(s, b):
            k = min(max((b - d['NXR_PCSS_SHADE_FROM']) / (d['NXR_PCSS_SHADE_TO'] - d['NXR_PCSS_SHADE_FROM']), 0), 1); k = k * k * (3 - 2 * k)
            return mix(b * mix(d['NXR_PCSS_SHADE_KEEP'], 1, s), min(s, b), k)
        dark = lambda c, s: max(c - .05 * (1 - s), min(c, c * mix(d['NXR_PCSS_DARK_KEEP'], 1, s)))                    # noqa: E731
        for b in (.15, .5, 1):
            for s in (0, .3, 1): self.assertAlmostEqual(sun(s, b), min(s, b))
        steps = [sun(s / 10, .01) for s in range(11)]
        self.assertTrue(all(x < y for x, y in zip(steps, steps[1:]))); self.assertAlmostEqual(steps[-1], .01); self.assertGreater(steps[0], .003)
        self.assertAlmostEqual(dark(.4, 0), .35); self.assertEqual(dark(.4, 1), .4); self.assertGreater(dark(.02, 0), .013)

    def test_a_lighting_pass_without_either_hook_is_refused(self):
        with self.assertRaises(PatchError): pcss.apply(test_env_light.light_pass(shadow=False), shadow=self.LIGHT['shadow'])

    @unittest.skipUnless(HAVE_METAL, 'no Metal compiler')
    def test_compiles_with_every_switch(self):
        for d in ({}, {'NXR_PCSS_FILTER': '0'}, {'NXR_PCSS_FILTER_GATHERS': '3'}, {'NXR_PCSS_FILTER_FROM': '0.5', 'NXR_PCSS_FILTER_FULL': '0.9'}):
            t, _ = pcss.apply(test_env_light.light_pass(), shadow=self.LIGHT['shadow'], defines=d)
            self.assertEqual(apply_mod.metal_check(t), '', d)


class Module(unittest.TestCase):
    """The module's text: the tap counts the budget was measured with, and no dependence on the map's size."""
    TEXT = (REPO / 'core/shaders/env_pcss.metal').read_text()

    def default(self, name): return re.search(rf'^#define {name} (\S+)', self.TEXT, re.M)[1]

    def test_tap_counts_are_in_the_asked_range(self):
        self.assertIn(int(self.default('NXR_PCSS_BLOCKER_TAPS')), range(6, 9))
        self.assertIn(int(self.default('NXR_PCSS_PCF_TAPS')), range(8, 13))
        self.assertLess(float(self.default('NXR_PCSS_LOD_NEAR')), float(self.default('NXR_PCSS_LOD_FAR')))

    def test_an_empty_texel_never_blocks(self):
        """The map is cleared to 1, and the receiver's depth can pass 1 by the caster bias: every comparison goes through the one that stops at 1."""
        code = re.sub(r'//.*', '', self.TEXT)
        self.assertEqual(re.findall(r'd < [^;]+;', code), ['d < float4(min(r, 1.0)));'])
        self.assertEqual(len(re.findall(r'= nxr_pcss_nearer\(d, r\);', code)), 2)

    def test_no_literal_map_size(self):
        """The kernel is sized in world units through the matrix and in texels through get_width: a 1024, 2048 or 4096 map needs no change."""
        code = re.sub(r'//.*', '', self.TEXT)
        for lit in ('1024', '2048', '4096', '0.0009765625', '0.00048828125', '0.000244140625'): self.assertNotIn(lit, code)
        self.assertIn('map.get_width()', code)

    def test_every_define_can_be_overridden(self):
        names = re.findall(r'^#define (NXR_PCSS_\w+) ', self.TEXT, re.M)
        self.assertGreater(len(names), 20)
        for n in names: self.assertRegex(self.TEXT, rf'#ifndef {n}\n#define {n} ')


@unittest.skipUnless(HAVE_GAME, 'FE3H build not on this machine')
class Fe3hOffline(unittest.TestCase):
    """Against the game's stock MSL, read in place. Nothing is written anywhere."""
    RESOLVE = '7b35ad356a867f43'                                              # SDW: the screen-space shadow resolve
    DIRECT = ['43013c895452930d', 'eb1eed7f602631ad']                         # world lighting permutations that sample sShadow themselves
    BUFFER = ['29e98c0cf34da3f1', 'f54830a75e07e14a']                         # world lighting permutations that read sShadowBuffer
    CHAR_BUFFER = ['094a2d11253f126c', '1ee0c80f1898d47c', 'ed28c12e694a22ff']   # character lighting permutations that read sShadowBuffer
    CHAR_DIRECT = ['64bb2637b1f817dd', '6ab9e62354140bd4', '756d5a555222a632']   # and those that sample sShadow themselves (16 lookups)
    NONE = ['90bd0c5affa59a89', 'ae006b18bf27a78b', 'cc18889aa0fe28b5', 'f95e5feb0da000e2']   # no real-time shadow at all

    @classmethod
    def setUpClass(cls):
        import os
        os.environ.setdefault('DM_GAME', TITLE)
        cls.roles = json.loads((REPO / 'recipes/fire-emblem-three-houses/shader_roles.json').read_text())
        recipe = json.loads((REPO / 'recipes/fire-emblem-three-houses/shader_patches.json').read_text())
        cls.p5 = next(p for p in recipe['patches'] if p['id'] == 'env_light_p5')
        cls.report, cls.texts = apply_mod.run(TITLE, EXTRACT, LIB, cls.roles, {'patches': [ENTRY]})
        cls.full_report, cls.full = apply_mod.run(TITLE, EXTRACT, LIB, cls.roles, {'patches': [{**ENTRY, 'params': {'full_size': True}}]})
        cls.stacked_report, cls.stacked = apply_mod.run(TITLE, EXTRACT, LIB, cls.roles, {'patches': [cls.p5, ENTRY]})

    def world_light_keys(self):
        return sorted(k for k, r in self.roles['shaders'].items() if r['role'] == 'ENV_WORLD' and r.get('sub') == 'deferred_light' and r['stage'] == 'ps')

    def test_every_world_lighting_permutation_is_accounted_for(self):
        self.assertEqual(self.world_light_keys(), sorted(self.DIRECT + self.BUFFER + self.NONE))
        r = self.report['pcss']
        for k in self.BUFFER + [self.RESOLVE]: self.assertIn(k, r['keys'])
        shade = 'eb1eed7f602631ad'                                              # full size too: its filter stays the game's, only the shade rule goes in
        self.assertIn(shade, r['keys']); self.assertIn(' = nxr_pcss_sun(', self.texts[shade]); self.assertNotIn(' - nxr_pcss(', self.texts[shade])
        for k in self.NONE + self.DIRECT:
            if k != shade: self.assertNotIn(k, r['keys'])                       # NONE: not selected (neither sampler). DIRECT: left stock
        self.assertEqual(dict(r['skipped']), {pcss.FULL_SIZE_OFF: 4})           # one world and three character permutations
        self.assertEqual(sorted(self.full_report['pcss']['keys']), sorted(self.DIRECT + self.BUFFER + self.CHAR_BUFFER + self.CHAR_DIRECT + [self.RESOLVE]))

    def test_hooks(self):
        r = self.report['pcss']
        chars = [k for k in r['keys'] if self.roles['shaders'][k]['role'] == 'CHAR_CEL']
        self.assertEqual(sorted(chars), sorted(self.CHAR_BUFFER))
        self.assertEqual((r['selected'], r['patched']), (11, 7)); self.assertEqual((r['hooks']['sun'], r['hooks']['dark']), (3, 2))
        self.assertEqual(r['hooks']['resolve'], 1); self.assertEqual(r['hooks']['lod'], 1); self.assertEqual(r['hooks']['filter_hooks'], 5)
        self.assertNotIn('split', r['hooks'])
        f = self.full_report['pcss']                                            # full_size: every full-size sampler of the map too
        self.assertEqual((f['patched'], f['hooks']['resolve'], f['hooks']['split'], dict(f['skipped'])), (11, 6, 5, {}))
        self.assertNotIn('#define NXR_PCSS_QUAD_SPLIT 1', self.texts[self.RESOLVE])
        t = self.texts[self.RESOLVE]
        self.assertIn('float4 nxr_ps0 = float4(_194, _200, _206, _210), nxr_ps1 = float4(_276, _262, _393, _246);', t)
        self.assertIn(f'{C3}[10], {C3}[13], {C3}[8], {C3}[9], gl_FragCoord.xy, nxr_pcss_viewz(_100, {C3}[16].w, {C3}[17].w));', t)
        self.assertIn('    _1061 = 1.0 - nxr_pcss(spvDescriptorSet0.fp_t_tcb_8, ', t)
        for k in self.DIRECT:
            self.assertRegex(self.full[k], rf'\n    (_\d+) = _\d+ - nxr_pcss\(spvDescriptorSet0\.fp_t_tcb_8, .*{re.escape(C3)}\[19\], {re.escape(C3)}\[22\], {re.escape(C3)}\[17\], {re.escape(C3)}\[18\], ')
        self.assertIn(f'    _782 = nxr_pcss_filter(spvDescriptorSet0.fp_t_tcb_16, {UV}, _782);', self.texts['f54830a75e07e14a'])
        for k in self.CHAR_BUFFER: self.assertEqual(self.texts[k].count(' = nxr_pcss_filter('), 1)
        for k in self.CHAR_DIRECT:                                              # sixteen lookups of one cascade, no rectangle: base - sum / 16
            self.assertRegex(self.full[k], r'\n    (_\d+) = [^;\n]+ - nxr_pcss\(spvDescriptorSet0\.fp_t_tcb_8, .*float4\(0\.0, 0\.0, 0\.0, -1\.0\), [^;]+, float4\(1\.0, 1\.0, 0\.0, 0\.0\), float4\(1\.0, 1\.0, 0\.0, 0\.0\), ')
            self.assertIn('#define NXR_PCSS_QUAD_SPLIT 1', self.full[k])
        for k in self.DIRECT: self.assertIn('#define NXR_PCSS_QUAD_SPLIT 1', self.full[k])

    def test_world_lighting_permutations_without_a_shadow_are_refused(self):
        from core import nxn
        lib = nxn.Library(str(LIB) + '.img')
        for k in self.NONE:
            with self.assertRaises(PatchError): pcss.apply(lib.msl(k), shadow_map=None, shadow=None, depth='fp_t_tcb_A')

    def test_stacks_on_env_light_p5(self):
        self.assertEqual(sorted(self.stacked_report['pcss']['keys']), sorted(self.report['pcss']['keys']))
        t = self.stacked['f54830a75e07e14a'].split('\n')
        at = next(i for i, l in enumerate(t) if l.startswith('    float _782 = '))
        self.assertEqual(t[at + 1:at + 3], [f'    _782 = nxr_pcss_filter(spvDescriptorSet0.fp_t_tcb_16, {UV}, _782);', '    _782 = nxr_light_shadow_all(_782);'])

    @unittest.skipUnless(HAVE_METAL, 'no Metal compiler')
    def test_all_compile(self):
        """Every shader the patch touches, alone and on top of env_light_p5, and the four world lighting permutations it leaves
        alone (stock, so the list of eight is whole)."""
        from core import nxn
        lib = nxn.Library(str(LIB) + '.img')
        todo = {f'pcss {k}': t for k, t in self.full.items()}                   # full_size: the six of the default set and the five it leaves stock
        todo.update({f'env_light_p5 + pcss {k}': t for k, t in self.stacked.items() if k in self.world_light_keys()})
        todo.update({f'stock {k}': lib.msl(k) for k in self.NONE})
        self.assertEqual(len(todo), 11 + 8 + 4)
        for name, text in todo.items(): self.assertEqual(apply_mod.metal_check(text), '', name)


if __name__ == '__main__':
    unittest.main()
