"""Offline tests of Phase 6: clouds in the sky pass (env_sky_clouds), the backlit character rim (char_npr_p6) and the
composite's light wrap (backlit_wrap).

    python3 -m unittest core.tests.test_phase6 -v

Four layers. Hand-written fixtures always (the patchers' structure). The Metal compiler when present (the patched
fixtures and the modules compile with no warning). A Metal device and clang when present: the modules' own MSL is run on
the GPU through core/shaders/preview/msl_eval.m, one pixel a case, so what is checked is what the shader computes and
not a copy of its math. FE3H's build when on this Mac: the recipe's patches against the real shaders.
"""
import json, math, random, shutil, struct, subprocess, tempfile, unittest
from pathlib import Path

from core.shader_patcher import apply as apply_mod, patchers, phase6
from core.shader_patcher.msl import PatchError
from core.tests import fixtures
from core.tests.test_core import EXTRACT, HAVE_GAME, HAVE_METAL, LIB, REPO, TITLE

SHADERS = REPO / 'core/shaders'
RECIPE = REPO / 'recipes/fire-emblem-three-houses'
C3 = '(*spvDescriptorSet0.fp_c3)._m0'
SKY_U = {'Scat': (0, 0, 39, 4), 'litDir': (0, 64, 39, 1), 'litCol': (0, 80, 39, 1), 'skyPos': (0, 96, 39, 1)}
CHAR_U = {'litDir': (0, 0, 39, 3), 'litCol': (0, 48, 39, 3), 'vEye': (0, 112, 39, 1)}


def sky_fixture(read_lit_dir=True):
    """A sky pass in the chain's shape: the view vector normalised, dotted with -litDir, a colour out."""
    row = f'{C3}[4]' if read_lit_dir else f'{C3}[2]'
    b = ['    float _36 = in.m_39.x;', '    float _38 = in.m_39.y;', '    float _40 = in.m_39.z;',
         '    float _42 = _36 * _36;', '    float _44 = fma(_38, _38, _42);', '    float _46 = fma(_40, _40, _44);', '    float _48 = rsqrt(_46);',
         '    float _50 = _36 * _48;', '    float _52 = _38 * _48;', '    float _58 = _40 * _48;',
         f'    float _54 = -{row}.x;', '    float _56 = _50 * _54;', f'    float _62 = -{row}.y;', '    float _64 = fma(_52, _62, _56);',
         f'    float _66 = -{row}.z;', '    float _68 = fma(_58, _66, _64);',
         f'    float _70 = fma(_68, {C3}[2].w, {C3}[3].w);',
         f'    out.m_40.x = _70 * {C3}[1].x;', f'    out.m_40.y = _70 * {C3}[1].y;', f'    out.m_40.z = _70 * {C3}[1].z;', '    out.m_40.w = 1.0;']
    return fixtures.shader([], 1, b)


def char_fixture(depth=False, sun_dot=True, eye=True):
    """A character lighting shader in the chain's shape: camera minus position, N.L against litDir[0] (the y term through
    another variable, as the translator's packing leaves it), a ramp sample (slot 1), the sun colour, a colour out.
    depth: a depth texture in slot 3 and gl_FragCoord (a deferred pass)."""
    b = ['    float _123 = in.m_39.x;', '    float _127 = in.m_39.y;', '    float _131 = in.m_39.z;']
    if eye:
        b += ['    float _147 = -_123;', f'    float _149 = _147 + {C3}[7].x;', '    float _153 = -_127;', f'    float _155 = _153 + {C3}[7].y;',
              '    float _161 = -_131;', f'    float _163 = _161 + {C3}[7].z;']
    b += ['    float _183 = in.m_39.w;', '    float _185 = in.m_39.x * 0.5;', '    float _196 = in.m_39.y * 0.5;', '    float _1282 = _185;']
    if sun_dot:
        b += [f'    float _1266 = -{C3}[0].x;', '    float _1268 = _183 * _1266;', f'    float _1284 = -{C3}[0].y;', '    float _1286 = fma(_1282, _1284, _1268);',
              f'    float _1338 = -{C3}[0].z;', '    float _1340 = fma(_196, _1338, _1286);']
    else:
        b += [f'    float _1340 = {C3}[0].x;']
    b += ['    float _1342 = precise::clamp(_1340, 0.0, 1.0);', '    float2 _6215 = float2(_1342, 0.5);', fixtures.sample('_2378', 1, '_6215', 'xyz', 'float3'),
          f'    out.m_40.x = _2378.x * {C3}[3].x;', f'    out.m_40.y = _2378.y * {C3}[3].y;', f'    out.m_40.z = _2378.z * {C3}[3].z;', '    out.m_40.w = 1.0;']
    return fixtures.shader([fixtures.tex(1)] + ([fixtures.tex(3)] if depth else []), 1, b, fragcoord=depth)


def p6_char(text=None, **kw):
    kw.setdefault('uniforms', CHAR_U)
    return patchers.apply(text or char_fixture(), 'char_npr_p6', 'char_npr_p6', ramp='fp_t_tcb_A', **kw)


class Registered(unittest.TestCase):
    def test_the_three_patchers_are_registered_by_the_import(self):
        for name in ('sky_clouds', 'char_npr_p6', 'backlit_wrap'): self.assertIn(name, patchers.PATCHERS)

    def test_recipe_patches(self):
        p6 = json.loads((RECIPE / 'shader_patches_p6.json').read_text())
        p5 = json.loads((RECIPE / 'shader_patches.json').read_text())
        ids = [p['id'] for p in p6['patches']]
        self.assertEqual(ids, ['env_sky_clouds', 'env_sky_clouds_lite', 'env_sky_clouds_quad', 'env_sky_clouds_march', 'char_npr_p6', 'backlit_wrap_p6'])
        merged = {p['id']: p for p in p5['patches']}                                 # shader_patches.json has them since the Phase 6 merge, unchanged
        for p in p6['patches']: self.assertEqual(merged.get(p['id']), p, p['id'])
        for p in p6['patches']:
            self.assertIn(p['patcher'], patchers.PATCHERS)
            self.assertTrue({'id', 'patcher', 'what', 'select', 'status'} <= set(p))
            src = ''.join((SHADERS / m).read_text() for m in (phase6.SKY, phase6.RIM, phase6.WRAP, 'char_npr_upgrade.metal'))
            for name in p.get('defines', {}): self.assertIn(f'#ifndef {name}\n', src, name)   # no define the modules do not know
        self.assertEqual(p6['patches'][4]['select'], dict(next(p for p in p5['patches'] if p['id'] == 'char_npr_p5')['select'], sub=['deferred_light', 'forward']))   # char_npr_p5 and char_npr_p5f together

    def test_module_contracts(self):
        sky, rim, wrap = ((SHADERS / m).read_text() for m in (phase6.SKY, phase6.RIM, phase6.WRAP))
        self.assertIn('bool ok = float(NXR_SKY_STRENGTH) > 0.0 && ', sky); self.assertIn('    if (!ok) return sky;\n', sky)
        self.assertIn('if (float(NXR_BLR_STRENGTH) <= 0.0) return lit;', rim)
        self.assertIn('if (float(NXR_BLW_STRENGTH) <= 0.0 || depth.get_width() <= 1u) return hdr;', wrap)
        for word in ('.sample(', 'dfdx', 'dfdy', 'discard_fragment', 'quad_shuffle'): self.assertNotIn(word, rim)   # safe in any control flow
        for word in ('.sample(', 'discard_fragment'): self.assertNotIn(word, sky)
        quad = sky[sky.index('#if NXR_SKY_QUAD\n    //'):]; quad = quad[:quad.index('#else')]
        self.assertEqual(sky.count('quad_shuffle(') + sky.count('dfdx(') + sky.count('dfdy('), quad.count('quad_shuffle(') + quad.count('dfdx(') + quad.count('dfdy('))   # only under NXR_SKY_QUAD
        self.assertIn('#define NXR_SKY_QUAD 0 ', sky)                                # off unless the patcher turns it on
        self.assertNotIn('sin(', sky)                                              # the hash has no sine: the same field on every GPU


class SkyPatcher(unittest.TestCase):
    def test_hook(self):
        text, rep = patchers.apply(sky_fixture(), 'env_sky_clouds', 'sky_clouds', uniforms=SKY_U, defines={'NXR_SKY_COVER': '0.5'})
        self.assertEqual(rep, {'clouds': True, 'quad': False, 'lit_col': "litCol, on the reflection's word (the stock shader does not read it)"})
        self.assertIn(f'    out.m_40.xyz = nxr_sky_clouds(out.m_40.xyz, in.m_39.xyz, {C3}[4].xyz, {C3}[5].xyz, float2(0.0), float2(0.0));\n    dm_blend0(out, dm_blend);\n    return out;', text)
        self.assertIn('// nxr:module env_sky_clouds\n#define NXR_SKY_COVER 0.5\n#define NXR_SKY_QUAD 0\n', text)
        self.assertNotIn('[[position]]', text)
        self.assertIn('// nxr:patched env_sky_clouds\n', text)
        self.assertEqual(text.count('nxr_sky_clouds(out.'), 1)
        stock = sky_fixture().split('\n')
        self.assertTrue(all(l in text.split('\n') for l in stock))                 # insert-only: every stock line is still there

    def test_quad_mode_takes_the_pixel_position_and_sets_the_define_itself(self):
        text, rep = patchers.apply(sky_fixture(), 'q', 'sky_clouds', uniforms=SKY_U, quad=True, defines={'NXR_SKY_QUAD': '0'})
        self.assertTrue(rep['quad'])
        self.assertIn(f'{C3}[5].xyz, float2(0.0), gl_FragCoord.xy);', text)
        self.assertIn('#define NXR_SKY_QUAD 1\n', text); self.assertNotIn('#define NXR_SKY_QUAD 0\n', text)      # the parameter wins over the recipe's define
        self.assertEqual(text.count(', float4 gl_FragCoord [[position]])'), 1)
        _, rep = patchers.apply(sky_fixture(), 'q', 'sky_clouds', uniforms=SKY_U, defines={'NXR_SKY_QUAD': '1'})
        self.assertFalse(rep['quad'])                                               # and the other way round
        text, _ = patchers.apply(sky_fixture(), 'q', 'sky_clouds', uniforms=SKY_U, quad=2)
        self.assertIn('#define NXR_SKY_QUAD 2\n', text)                             # 2: one evaluation a pixel

    def test_quad_mode_is_refused_where_the_quad_may_not_reach_the_hook(self):
        fx = sky_fixture().replace('    float _42 = _36 * _36;', '    float _42 = _36 * _36;\n    if (_42 > 9.0)\n    {\n        _42 = 9.0;\n    }')
        text, rep = patchers.apply(fx, 'q', 'sky_clouds', uniforms=SKY_U, quad=True)
        self.assertEqual((rep['quad'], rep['quad_off']), (False, 'the body is not straight-line code'))
        self.assertIn('float2(0.0), float2(0.0));', text); self.assertIn('#define NXR_SKY_QUAD 0\n', text)

    def test_twice_is_refused(self):
        text, _ = patchers.apply(sky_fixture(), 'env_sky_clouds', 'sky_clouds', uniforms=SKY_U)
        with self.assertRaises(PatchError): patchers.apply(text, 'env_sky_clouds', 'sky_clouds', uniforms=SKY_U)

    def test_the_sun_direction_must_be_read_by_the_shader(self):
        with self.assertRaisesRegex(PatchError, 'does not read `litDir`'):
            patchers.apply(sky_fixture(read_lit_dir=False), 'sky', 'sky_clouds', uniforms=SKY_U)
        with self.assertRaisesRegex(PatchError, 'no uniform `litDir`'):
            patchers.apply(sky_fixture(), 'sky', 'sky_clouds', uniforms={})
        with self.assertRaisesRegex(PatchError, 'not a row of block 0'):
            patchers.apply(sky_fixture(), 'sky', 'sky_clouds', uniforms=dict(SKY_U, litDir=(1, 64, 39, 1)))

    def test_no_sun_colour_in_the_reflection(self):
        text, rep = patchers.apply(sky_fixture(), 'sky', 'sky_clouds', uniforms={'litDir': SKY_U['litDir']})
        self.assertIn(f'{C3}[4].xyz, float3(0.0), float2(0.0), float2(0.0));', text)
        self.assertTrue(rep['lit_col'].startswith('none'))

    def test_a_shader_without_one_view_vector_is_refused(self):
        for fx in (fixtures.composite(), fixtures.char_light()):                   # uv only / no stage input read at all
            with self.assertRaisesRegex(PatchError, 'no view vector'): patchers.apply(fx, 'sky', 'sky_clouds', uniforms=SKY_U)
        two = sky_fixture().replace('    float _42 = _36 * _36;', '    float _42 = _36 * _36;\n    float _900 = in.m_41.x;\n    float _901 = in.m_41.y;\n    float _902 = in.m_41.z;')
        with self.assertRaisesRegex(PatchError, 'no view vector'): patchers.apply(two, 'sky', 'sky_clouds', uniforms=SKY_U)


class CharPatcher(unittest.TestCase):
    def test_forward_hook(self):
        text, rep = p6_char(defines={'NXR_BLR_STRENGTH': '0.7', 'NXR_NPR_RIM_STRENGTH': '0.15'})
        self.assertEqual(rep, {'ramp_hooks': 1, 'rim': False, 'spec_mask': None, 'backlit': True, 'backlit_depth': False})
        self.assertIn(f'    out.m_40.xyz = nxr_blr_rim(out.m_40.xyz, float3(_183, _1282, _196), float3(_149, _155, _163), {C3}[0].xyz, {C3}[3].xyz, NXR_BLR_NO_DEPTH);\n'
                      '    dm_blend0(out, dm_blend);', text)
        self.assertIn('    _2378.xyz = nxr_npr_warm_ramp(_2378.xyz);\n', text)                    # the char_npr part is there too
        self.assertIn('// nxr:module char_backlit_rim\n#define NXR_BLR_STRENGTH 0.7\n// NXRemix module', text)      # each module gets its own defines only
        self.assertIn('// nxr:module char_npr_upgrade\n#define NXR_NPR_RIM_STRENGTH 0.15\n// NXRemix module', text)
        self.assertNotIn('[[position]]', text)                                      # no depth: nothing reads the pixel position

    def test_deferred_hook_uses_the_depth(self):
        text, rep = p6_char(char_fixture(depth=True), depth='fp_t_tcb_E')
        self.assertEqual((rep['rim'], rep['backlit'], rep['backlit_depth']), (True, True, True))
        lines = text.split('\n')
        a = next(i for i, l in enumerate(lines) if 'out.m_40.xyz = nxr_npr_finish(' in l)
        self.assertIn('nxr_blr_rim(out.m_40.xyz, ', lines[a + 1])                   # the rim is the last thing to touch the colour
        self.assertTrue(lines[a + 1].endswith('nxr_blr_edge(spvDescriptorSet0.fp_t_tcb_E, gl_FragCoord.xy));'))

    def test_without_the_hooks_char_npr_stays_and_the_report_says_why(self):
        text, rep = p6_char(char_fixture(sun_dot=False))
        self.assertEqual((rep['backlit'], rep['backlit_off']), (False, 'no sun N.L found: no shading normal'))
        self.assertIn('nxr_npr_warm_ramp(', text); self.assertNotIn('nxr_blr_rim(', text); self.assertNotIn('// nxr:module char_backlit_rim', text)
        _, rep = p6_char(char_fixture(eye=False))
        self.assertEqual(rep['backlit_off'], 'the shader does not read `vEye` at ' + C3 + '[7]')
        _, rep = p6_char(uniforms={})
        self.assertEqual(rep['backlit_off'], 'no uniform `litDir`')

    def test_the_eye_vector_must_be_camera_minus_position(self):
        fx = char_fixture().replace('    float _147 = -_123;', '    float _147 = _123;')        # position + camera: not a view vector
        _, rep = p6_char(fx)
        self.assertEqual(rep['backlit_off'], 'no camera-minus-position vector found')

    def test_a_normal_declared_inside_a_branch_is_not_used(self):
        fx = char_fixture().replace('    float _183 = in.m_39.w;', '    float _9 = 0.0;\n    if (_123 > 0.0)\n    {\n        float _183 = in.m_39.w;\n        _9 = _183;\n    }')
        fx = fx.replace('    float _1268 = _183 * _1266;', '    float _1268 = _9 * _1266;').replace('    float _9 = 0.0;', '    float _9 = 0.0;\n    float _183 = 1.0;', 1)
        text, rep = p6_char(fx)
        self.assertIn('float3(_9, _1282, _196)', text)                              # the variable the dot uses, which is in scope at the end

    def test_no_ramp_is_still_char_npr_s_error(self):
        with self.assertRaisesRegex(PatchError, 'no rgb sample of the ramp'): p6_char(ramp_missing := None) if False else patchers.apply(sky_fixture(), 'c', 'char_npr_p6', ramp='fp_t_tcb_A', uniforms=CHAR_U)


class WrapPatcher(unittest.TestCase):
    KW = dict(scene='fp_t_tcb_C', adapted='fp_t_tcb_C', shaft='fp_t_tcb_10')

    def test_alone(self):
        text, rep = patchers.apply(fixtures.composite(), 'backlit_wrap_p6', 'backlit_wrap', **self.KW)
        self.assertEqual(rep, {'wrap': True, 'exposure': True, 'sun': True})
        self.assertIn('float3 nxr_blw_hdr = nxr_blw_wrap(float3(', text)
        self.assertIn('spvDescriptorSet0.fp_t_tcb_C, nxr_scene_depth, nxr_blw_relay_read(spvDescriptorSet0.fp_t_tcb_10));', text)
        self.assertEqual(text.count(', depth2d<float> nxr_scene_depth [[texture(1)]]'), 1)

    def test_after_phase_5_it_runs_ahead_of_the_haze_and_shares_the_depth_slot(self):
        t, _ = patchers.apply(fixtures.composite(), 'agx_hdr', 'filmic_to_agx')
        t, _ = patchers.apply(t, 'gtao', 'scene_ao', scene='fp_t_tcb_C', defines={'NXR_GTAO_QUAD': '1'})
        t, _ = patchers.apply(t, 'sun_post_p5', 'sun_post', bloom='fp_t_tcb_10', post_light=True, **self.KW)
        text, _ = patchers.apply(t, 'backlit_wrap_p6', 'backlit_wrap', **self.KW)
        self.assertLess(text.index('nxr_blw_wrap(float3('), text.index('nxr_sun_post(float3('))
        self.assertEqual(text.count(', depth2d<float> nxr_scene_depth [[texture(1)]]'), 1)
        self.assertEqual(text.count('// nxr:patched '), 4)

    def test_without_a_relay_or_a_curve(self):
        text, rep = patchers.apply(fixtures.composite(), 'w', 'backlit_wrap', scene='fp_t_tcb_C')
        self.assertEqual((rep['sun'], rep['exposure']), (False, False))
        self.assertIn(', 1.0, spvDescriptorSet0.fp_t_tcb_C, nxr_scene_depth, float4(0.0));', text)
        with self.assertRaisesRegex(PatchError, 'no filmic'): patchers.apply(sky_fixture(), 'w', 'backlit_wrap', scene='fp_t_tcb_C')
        with self.assertRaisesRegex(PatchError, 'no scene texture'): patchers.apply(fixtures.composite(), 'w', 'backlit_wrap', scene='fp_t_tcb_99')


@unittest.skipUnless(HAVE_METAL, 'no Metal compiler')
class Compiles(unittest.TestCase):
    def clean(self, text): self.assertEqual(phase6.warnings(text), (True, []))

    def test_modules_alone_give_no_warning(self):
        for m in (phase6.SKY, phase6.RIM, phase6.WRAP):
            with self.subTest(m): self.clean('#include <metal_stdlib>\nusing namespace metal;\n' + (SHADERS / m).read_text())

    def test_patched_fixtures_give_no_warning_the_fixture_lacks(self):
        cases = [(sky_fixture(), lambda t: patchers.apply(t, 'sky', 'sky_clouds', uniforms=SKY_U)),
                 (char_fixture(), lambda t: p6_char(t)),
                 (char_fixture(depth=True), lambda t: p6_char(t, depth='fp_t_tcb_E')),
                 (fixtures.composite(), lambda t: patchers.apply(t, 'w', 'backlit_wrap', **WrapPatcher.KW))]
        for stock, fn in cases:
            ok, base = phase6.warnings(stock); self.assertTrue(ok)
            ok, mine = phase6.warnings(fn(stock)[0])
            self.assertTrue(ok); self.assertEqual([w for w in mine if w not in base], [])

    def test_every_define_of_the_recipe_compiles(self):
        for p in json.loads((RECIPE / 'shader_patches_p6.json').read_text())['patches']:
            fx = {'sky_clouds': sky_fixture(), 'char_npr_p6': char_fixture(depth=True), 'backlit_wrap': fixtures.composite()}[p['patcher']]
            kw = {'sky_clouds': dict(uniforms=SKY_U), 'char_npr_p6': dict(ramp='fp_t_tcb_A', depth='fp_t_tcb_E', uniforms=CHAR_U), 'backlit_wrap': WrapPatcher.KW}[p['patcher']]
            text, _ = patchers.apply(fx, p['id'], p['patcher'], defines=p.get('defines'), **kw)
            with self.subTest(p['id']): self.assertEqual(apply_mod.metal_check(text), '')


# ---- the modules' own MSL, run on the GPU ---------------------------------------------------------------
EVAL_SRC = REPO / 'core/shaders/preview/msl_eval.m'
SIG = 'static float4 nxr_eval(const device float *v, texture2d<float> depth, depth2d<float> depth2, texture2d<float> color)'
_eval = {}


def eval_tool():
    """Build msl_eval once (outside the repository) → its path, or None when there is no clang or no Metal device."""
    if 'bin' in _eval: return _eval['bin']
    _eval['bin'] = None
    if not shutil.which('clang'): return None
    _eval['dir'] = tempfile.TemporaryDirectory()
    out = Path(_eval['dir'].name) / 'msl_eval'
    r = subprocess.run(['clang', '-O1', '-fobjc-arc', '-o', str(out), str(EVAL_SRC), '-framework', 'Metal', '-framework', 'Foundation'], capture_output=True)
    if r.returncode: return None
    w = Path(_eval['dir'].name)
    (w / 'p.metal').write_text(SIG + ' { return float4(v[0]); }'); (w / 'p.f32').write_bytes(struct.pack('<f', 7.0))
    if subprocess.run([str(out), str(w / 'p.metal'), str(w / 'p.f32'), str(w / 'p.out'), '1'], capture_output=True).returncode: return None
    _eval['bin'] = out
    return out


def gpu(module, body, cases, defines=None):
    """Run `body` (the statements of nxr_eval; v is one case's floats) after `module` for each case → [(x, y, z, w)]."""
    k = len(cases[0])
    w = Path(_eval['dir'].name)
    head = ''.join(f'#define {a} {b}\n' for a, b in (defines or {}).items())
    (w / 's.metal').write_text(head + (SHADERS / module).read_text() + f'\n{SIG}\n{{\n{body}\n}}\n')
    (w / 'in.f32').write_bytes(b''.join(struct.pack(f'<{k}f', *c) for c in cases))
    r = subprocess.run([str(eval_tool()), str(w / 's.metal'), str(w / 'in.f32'), str(w / 'out.f32'), str(k)], capture_output=True, text=True)
    if r.returncode: raise AssertionError(r.stderr)
    raw = (w / 'out.f32').read_bytes()
    return [struct.unpack_from('<4f', raw, 16 * i) for i in range(len(cases))]


def luma(c): return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]


def unit(az, el):
    """World direction (y up) from azimuth and elevation in degrees."""
    a, e = math.radians(az), math.radians(el)
    return (math.sin(a) * math.cos(e), math.sin(e), math.cos(a) * math.cos(e))


SUN = unit(25, 30)                       # FE3H's monastery sun is 30 degrees up (litDir -0.433, -0.5, -0.75)
BLUE = (0.35, 0.62, 1.30)
SKY_BODY = '    return float4(nxr_sky_clouds(float3(v[6], v[7], v[8]), float3(v[0], v[1], v[2]), -float3(v[3], v[4], v[5]), float3(v[9], v[10], v[11]), float2(v[12], v[13]), float2(0.0)), 1.0);'


def sky_case(view, sun=SUN, sky=BLUE, sun_col=(1.8, 1.7, 1.65), drift=(0.0, 0.0)): return (*view, *sun, *sky, *sun_col, *drift)


def dome(n, lo=1.0, hi=89.0, seed=7):
    rnd = random.Random(seed)
    return [unit(rnd.uniform(-180, 180), rnd.uniform(lo, hi)) for _ in range(n)]


@unittest.skipUnless(eval_tool(), 'no clang or no Metal device')
class SkyOnTheGpu(unittest.TestCase):
    def run_sky(self, cases, **defines): return gpu(phase6.SKY, SKY_BODY, cases, defines)

    def test_strength_0_is_the_stock_sky(self):
        cases = [sky_case(v) for v in dome(64)]
        for c, o in zip(cases, self.run_sky(cases, NXR_SKY_STRENGTH='0.0')): self.assertEqual(o[:3], struct.unpack('<3f', struct.pack('<3f', *c[6:9])))

    def test_at_and_below_the_horizon_the_luminance_is_the_stock_one(self):
        views = [unit(az, el) for az in range(-180, 180, 15) for el in (-60, -10, -1, 0, 0.4, 0.8)]
        for sun in (SUN, unit(25, 4), unit(-120, 70)):
            cases = [sky_case(v, sun=sun) for v in views]
            for c, o in zip(cases, self.run_sky(cases)):
                self.assertAlmostEqual(luma(o) / luma(c[6:9]), 1.0, delta=2e-4)     # the golden horizon moves chroma only; no cloud reaches this low

    def test_the_horizon_turns_warm_towards_a_low_sun_and_not_without_gold(self):
        low = unit(25, 4)
        cases = [sky_case(unit(25, 0.5), sun=low), sky_case(unit(-155, 0.5), sun=low), sky_case(unit(25, 0.5), sun=unit(25, 80))]
        out = self.run_sky(cases)
        warmth = [o[0] / o[2] for o in out]
        stock = BLUE[0] / BLUE[2]
        self.assertGreater(warmth[0], stock * 2.0)                                  # towards the sun: clearly warm
        self.assertGreater(warmth[0], warmth[1]); self.assertGreater(warmth[1], stock)   # away from it: less, still some
        self.assertGreater(warmth[0], warmth[2])                                    # a high sun leaves a fraction
        for c, o in zip(cases, self.run_sky(cases, NXR_SKY_GOLD='0.0')):
            for a, b in zip(o[:3], c[6:9]): self.assertAlmostEqual(a, b, delta=1e-5)

    def test_luminance_stays_within_the_stated_multiples_of_the_stock_sky(self):
        for sun, sky in ((SUN, BLUE), (unit(25, 5), (1.9, 1.2, 0.7)), (unit(200, 60), (0.5, 0.5, 0.5))):
            cases = [sky_case(v, sun=sun, sky=sky) for v in dome(3000)]
            ratios = [luma(o) / luma(sky) for o in self.run_sky(cases)]
            self.assertGreaterEqual(min(ratios), 0.35 - 1e-3); self.assertLessEqual(max(ratios), 5.0 + 1e-3)
            self.assertGreater(max(ratios), 1.3); self.assertLess(min(ratios), 0.95)   # and there are clouds: lit sides and shaded ones

    def test_a_dark_sky_stays_dark(self):
        """The output scales with the stock sky: the same sky a hundred times darker gives the same picture a hundred times darker."""
        views = dome(1500)
        day = self.run_sky([sky_case(v) for v in views])
        dark = self.run_sky([sky_case(v, sky=tuple(c * 0.01 for c in BLUE)) for v in views])
        for a, b in zip(day, dark):
            for x, y in zip(a[:3], b[:3]): self.assertAlmostEqual(x * 0.01, y, delta=1e-4 + 2e-3 * x * 0.01)

    def test_at_night_clouds_never_brighten_the_sky(self):
        night = (0.012, 0.016, 0.03)
        cases = [sky_case(v, sky=night, sun_col=(0.04, 0.05, 0.08)) for v in dome(3000)]
        out = self.run_sky(cases)
        ratios = [luma(o) / luma(night) for o in out]
        self.assertLessEqual(max(ratios), 1.0 + 1e-3)                               # no sunlit term, no lining, no gold
        self.assertLess(min(ratios), 0.97)                                          # the clouds are there, as darker shapes
        day = [luma(o) / luma(night) for o in self.run_sky([sky_case(v, sky=night) for v in dome(3000)])]
        covered = lambda r: sum(abs(x - 1.0) > 0.02 for x in r)                     # noqa: E731
        self.assertGreater(covered(day), covered(ratios))                           # and thinner than by day (NXR_SKY_NIGHT)

    def test_silver_lining_is_at_the_sun(self):
        """The lining term lifts cloud pixels within 12 degrees of the sun a great deal and those 90 to 150 degrees off hardly at all."""
        rnd = random.Random(3)
        near = [unit(25 + rnd.uniform(-9, 9), 30 + rnd.uniform(-9, 9)) for _ in range(3000)]
        drifts = [(rnd.uniform(-40, 40), rnd.uniform(-40, 40)) for _ in range(3000)]      # other parts of the field: one patch of sky may be clear
        far = []
        while len(far) < 3000:
            v = unit(rnd.uniform(-180, 180), rnd.uniform(8, 80))
            if 90 < math.degrees(math.acos(max(-1.0, min(1.0, sum(a * b for a, b in zip(v, SUN)))))) < 150: far.append(v)

        def gain(views):
            """Luminance with the lining over luminance without it, for the cloud pixels among `views`, sorted."""
            run = lambda **d: self.run_sky([sky_case(v, drift=w) for v, w in zip(views, drifts)], NXR_SKY_CIRRUS='0.0', **d)      # noqa: E731
            clear, on, off = run(NXR_SKY_COVER='-9.0'), run(), run(NXR_SKY_LINING='0.0')
            return sorted(luma(a) / luma(b) for a, b, c in zip(on, off, clear) if abs(luma(b) / luma(c) - 1.0) > 0.03)
        n, f = gain(near), gain(far)
        self.assertGreater(len(n), 200); self.assertGreater(len(f), 200)
        self.assertGreater(n[int(len(n) * 0.9)], 1.3)                               # near the sun the thin parts gain a third or more
        self.assertGreater(n[len(n) // 2], 1.03)
        self.assertLess(f[int(len(f) * 0.9)], 1.08); self.assertGreaterEqual(f[0], 1.0 - 1e-4)   # far from it: a few percent at most, never less

    def test_coverage_follows_the_define_and_no_cover_is_clear_sky(self):
        views = dome(2500, lo=15)
        def covered(cover):
            clear = self.run_sky([sky_case(v) for v in views], NXR_SKY_COVER='-9.0', NXR_SKY_CIRRUS='0.0')
            out = self.run_sky([sky_case(v) for v in views], NXR_SKY_COVER=cover, NXR_SKY_CIRRUS='0.0')
            return sum(abs(luma(a) / luma(b) - 1.0) > 0.02 for a, b in zip(out, clear)) / len(views)
        a, b, c = covered('0.15'), covered('0.40'), covered('0.75')
        self.assertLess(a, b); self.assertLess(b, c)
        self.assertGreater(b, 0.08); self.assertLess(b, 0.75)                       # the default is a broken sky, neither clear nor overcast

    def test_unknown_sun_colour_is_a_white_day_sun(self):
        views = dome(400)
        a = self.run_sky([sky_case(v, sun_col=(0.0, 0.0, 0.0)) for v in views])
        b = self.run_sky([sky_case(v, sun_col=(1.0, 1.0, 1.0)) for v in views])
        for x, y in zip(a, b):
            for p, q in zip(x[:3], y[:3]): self.assertAlmostEqual(p, q, delta=1e-5)

    def test_view_length_does_not_matter_and_the_field_is_anchored(self):
        views = dome(300)
        a = self.run_sky([sky_case(v) for v in views])
        b = self.run_sky([sky_case(tuple(c * 31622.0 for c in v)) for v in views])
        for x, y in zip(a, b):
            for p, q in zip(x[:3], y[:3]): self.assertAlmostEqual(p, q, delta=2e-3 * max(p, 1e-3))
        self.assertEqual(a, self.run_sky([sky_case(v) for v in views]))             # the same direction gives the same sky: nothing varies by frame
        moved = self.run_sky([sky_case(v, drift=(3.0, 1.0)) for v in views])
        self.assertGreater(sum(abs(luma(x) - luma(y)) > 0.02 for x, y in zip(a, moved)), 30)   # drift moves the field

    def test_degenerate_inputs_are_finite(self):
        cases = [sky_case((0.0, 0.0, 0.0)), sky_case(unit(0, 40), sun=(0.0, 0.0, 0.0)), sky_case(unit(0, 40), sky=(0.0, 0.0, 0.0)),
                 sky_case(unit(0, 40), sky=(-1.0, -2.0, -0.5)), sky_case((0.0, 1.0, 0.0)), sky_case(unit(0, 40), sun=unit(0, -60)),
                 sky_case(unit(10, 89.99), sun=unit(10, 89.99)), sky_case(unit(0, 40), sky=(1e6, 1e6, 1e6))]
        out = self.run_sky(cases)
        for o in out: self.assertTrue(all(math.isfinite(x) for x in o), o)
        self.assertEqual(out[0][:3], struct.unpack('<3f', struct.pack('<3f', *BLUE)))  # no view vector: the stock colour
        self.assertEqual(out[2][:3], (0.0, 0.0, 0.0))                                  # a black sky stays black

    def test_cost_knobs_change_the_picture_only_where_they_should(self):
        views = dome(600, lo=20)
        full = self.run_sky([sky_case(v) for v in views], NXR_SKY_CIRRUS='0.0')
        march = self.run_sky([sky_case(v) for v in views], NXR_SKY_CIRRUS='0.0', NXR_SKY_STEPS='4')
        flat = self.run_sky([sky_case(v) for v in views], NXR_SKY_CIRRUS='0.0', NXR_SKY_RELIEF='0.0')
        clear = self.run_sky([sky_case(v) for v in views], NXR_SKY_CIRRUS='0.0', NXR_SKY_COVER='-9.0')
        cloud = 0
        for f, m, l, c in zip(full, march, flat, clear):
            if abs(luma(f) / luma(c) - 1.0) < 1e-4:                                 # clear sky: the march and the relief change nothing
                self.assertAlmostEqual(luma(m), luma(f), delta=1e-4 * luma(f)); self.assertAlmostEqual(luma(l), luma(f), delta=1e-4 * luma(f))
            else: cloud += abs(luma(m) - luma(f)) > 0.02 * luma(f)
        self.assertGreater(cloud, 20)                                               # on cloud the march is another estimate of the shadow
        smooth = self.run_sky([sky_case(v) for v in views], NXR_SKY_CIRRUS='0.0', NXR_SKY_NO_CARVE='1')
        ratios = [luma(o) / luma(BLUE) for o in smooth]
        self.assertGreater(max(ratios), 1.3); self.assertLess(min(ratios), 0.99)   # the cheapest clouds are still lit and shaded
        self.assertGreaterEqual(min(ratios), 0.35 - 1e-3); self.assertLessEqual(max(ratios), 5.0 + 1e-3)


PREVIEW_SRC = REPO / 'core/shaders/preview/sky_preview.m'


def preview_tool():
    """Build sky_preview once (outside the repository) → its path, or None."""
    if 'preview' in _eval: return _eval['preview']
    _eval['preview'] = None
    if not eval_tool(): return None
    out = Path(_eval['dir'].name) / 'sky_preview'
    r = subprocess.run(['clang', '-O1', '-fobjc-arc', '-o', str(out), str(PREVIEW_SRC), '-framework', 'Metal', '-framework', 'Foundation',
                        '-framework', 'ImageIO', '-framework', 'CoreGraphics'], capture_output=True)
    if r.returncode == 0: _eval['preview'] = out
    return _eval['preview']


def preview(*args, w=640, h=360):
    """A sky_preview frame as rows of linear (r, g, b) → flat list of luminances."""
    out = Path(_eval['dir'].name) / 'frame.f32'
    r = subprocess.run([str(preview_tool()), str(SHADERS / phase6.SKY), str(out), f'w={w}', f'h={h}', *args], capture_output=True, text=True)
    if r.returncode: raise AssertionError(r.stderr)
    raw = struct.unpack(f'<{w * h * 4}f', out.read_bytes())
    return [luma(raw[i:i + 3]) for i in range(0, len(raw), 4)]


@unittest.skipUnless(preview_tool(), 'no clang or no Metal device')
class SkyQuadOnTheGpu(unittest.TestCase):
    """NXR_SKY_QUAD needs real 2x2 quads, so it is checked on whole frames: the same picture as the per-pixel module."""

    def compare(self, *args):
        a, b = preview(*args, w=1920, h=1080), preview(*args, 'D:NXR_SKY_QUAD=1', w=1920, h=1080)
        stock = preview(*args, 'stock=1', w=1920, h=1080)
        rel = sorted(abs(x - y) / max(s, 1e-6) for x, y, s in zip(a, b, stock))
        clouds = sum(abs(x - s) > 0.03 * s for x, s in zip(a, stock))
        return rel, clouds / len(a)

    def test_quad_mode_draws_the_same_sky(self):
        for args in (('pitch=12',), ('pitch=60', 'yaw=40', 'fov=70'), ('pitch=20', 'yaw=200'), ('pitch=10', 'yaw=40', 'sun_el=8')):
            rel, clouds = self.compare(*args)
            with self.subTest(args):
                self.assertGreater(clouds, 0.05)                                    # there are clouds in the frame to compare
                # At 1080p (at 4K a quad covers half the angle). The shape steps to each pixel along its gradient; the
                # carve's fine detail is the quad's, so the differences sit on cloud edges and lobes.
                self.assertLess(rel[len(rel) // 2], 0.005)                          # half the pixels: the same to 0.5% of the sky's luminance
                self.assertLess(sum(rel) / len(rel), 0.04)                          # 4% on average
                self.assertLess(rel[int(len(rel) * 0.95)], 0.20)

    def test_quad_mode_keeps_the_identities(self):
        for extra in (('D:NXR_SKY_STRENGTH=0.0',), ('pitch=-40',)):                 # strength 0; a frame under the horizon line
            a, s = preview('D:NXR_SKY_QUAD=1', 'D:NXR_SKY_GOLD=0.0', *extra, w=128, h=72), preview('stock=1', *extra, w=128, h=72)
            for x, y in zip(a, s): self.assertAlmostEqual(x, y, delta=1e-5 * max(y, 1e-3))

    def test_one_evaluation_a_pixel_is_lit_bounded_and_the_same_clouds(self):
        """NXR_SKY_QUAD 2 (the recipe's env_sky_clouds_quad, and with NXR_SKY_NO_CARVE its lite): fewer octaves, the same field."""
        view = ('pitch=40', 'yaw=120', 'D:NXR_SKY_CIRRUS=0.0')
        s, full = preview('stock=1', *view), preview(*view)
        covered = [abs(x - y) > 0.03 * y for x, y in zip(full, s)]
        for extra in ((), ('D:NXR_SKY_NO_CARVE=1',)):
            a = preview('D:NXR_SKY_QUAD=2', *extra, *view)
            r = [x / y for x, y in zip(a, s)]
            self.assertTrue(all(math.isfinite(x) for x in r))
            self.assertGreaterEqual(min(r), 0.35 - 1e-3); self.assertLessEqual(max(r), 5.0 + 1e-3)
            self.assertGreater(max(r), 1.3)                                         # lit clouds in a view away from the sun
            mine = [abs(x - y) > 0.03 * y for x, y in zip(a, s)]
            agree = sum(m == c for m, c in zip(mine, covered)) / len(covered)
            self.assertGreater(agree, 0.8, extra)                                   # cloud where the full module has cloud, sky where it has sky (no carve: a little more)
            self.assertGreater(sum(mine) / len(mine), 0.05)


RIM_BODY = ('    float3 lit = float3(v[9], v[10], v[11]);\n'
            '    float3 o = nxr_blr_rim(lit, float3(v[0], v[1], v[2]), float3(v[3], v[4], v[5]), -float3(v[6], v[7], v[8]), float3(v[12], v[13], v[14]), v[15]);\n'
            '    return float4(o - lit, nxr_blr_edge(depth, float2(v[16], v[17])));')
EYE = (0.0, 0.0, -1.0)                   # the camera is at -z of the surface, looking along +z


def rim_case(n, eye=EYE, sun=(0.0, 0.8, 0.6), lit=(0.3, 0.25, 0.2), sun_col=(1.8, 1.7, 1.65), edge=-1.0, pixel=(2.0, 2.0)):
    return (*n, *eye, *sun, *lit, *sun_col, edge, *pixel)


def grazing(deg, towards=(0.0, 1.0)):
    """A normal `deg` degrees away from the camera direction (-z), tilted towards screen direction `towards` (x, y)."""
    a = math.radians(deg)
    return (math.sin(a) * towards[0], math.sin(a) * towards[1], -math.cos(a))


@unittest.skipUnless(eval_tool(), 'no clang or no Metal device')
class RimOnTheGpu(unittest.TestCase):
    def rim(self, cases, **defines): return [luma(o) for o in gpu(phase6.RIM, RIM_BODY, cases, defines)]

    def test_a_surface_facing_the_camera_gets_nothing_and_a_grazing_one_does(self):
        r = self.rim([rim_case(grazing(d)) for d in (0, 30, 50, 60, 70, 80, 88)])
        self.assertEqual(r[:4], [0.0, 0.0, 0.0, 0.0])
        self.assertGreater(r[4], 0.02); self.assertGreater(r[5], 2.0 * r[4]); self.assertGreater(r[5], 0.15)
        self.assertAlmostEqual(r[5], r[6], delta=0.02 * r[5])                       # past the band's end it is flat: a band with an edge, not a glow

    def test_the_band_is_crisp(self):
        r = self.rim([rim_case(grazing(d)) for d in range(40, 90)])
        rise = [d for d, x in zip(range(40, 90), r) if 0.05 * r[-1] < x < 0.95 * r[-1]]
        self.assertLessEqual(len(rise), 14)                                         # from nothing to whole within 14 degrees of turn
        self.assertEqual(sorted(r), r)                                              # and it only grows towards the silhouette

    def test_backlit_is_stronger_than_side_lit_and_than_front_lit(self):
        n = grazing(80, (1.0, 0.0))
        back, side, front = self.rim([rim_case(n, sun=unit(80, 10)), rim_case(n, sun=(1.0, 0.1, 0.0)), rim_case(n, sun=(0.35, 0.2, -1.0))])
        self.assertGreater(back, 1.5 * side); self.assertGreater(side, front); self.assertGreater(front, 0.0)
        self.assertLess(front, 0.4 * back)
        n, sun = grazing(90, (1.0, 0.0)), lambda z: (1.0, 0.3, z)                   # the normal faces the sun the same in both: only the camera's side changes
        behind, facing = self.rim([rim_case(n, sun=sun(0.0), eye=(0.0, 0.0, -1.0)), rim_case(n, sun=(1.0, 0.3, 0.0), eye=(1.0, 0.0, -0.02))])
        self.assertGreater(behind, facing)

    def test_only_the_side_of_the_figure_towards_the_sun(self):
        sun = (1.0, 0.2, 0.6)                                                       # to the right, behind the figure
        right, left = self.rim([rim_case(grazing(80, (1.0, 0.0)), sun=sun), rim_case(grazing(80, (-1.0, 0.0)), sun=sun)])
        self.assertGreater(right, 0.1); self.assertEqual(left, 0.0)

    def test_no_sun_no_rim(self):
        n = grazing(80)
        r = self.rim([rim_case(n, sun_col=(0.0, 0.0, 0.0)), rim_case(n, sun_col=(0.05, 0.05, 0.05)), rim_case(n, sun=(0.0, -0.6, 1.0)),
                      rim_case(n, sun_col=(0.4, 0.4, 0.4)), rim_case(n)])
        self.assertEqual(r[:3], [0.0, 0.0, 0.0])                                    # unknown or dark sun, sun under the horizon
        self.assertGreater(r[3], 0.0); self.assertLess(r[3], 0.5 * r[4])            # a dim interior key: a fraction

    def test_it_never_glows(self):
        """The added luminance is at most NXR_BLR_STRENGTH * (NXR_BLR_BASE + the lit colour's own luminance), whatever the inputs."""
        rnd = random.Random(11)
        cases = []
        for _ in range(4000):
            lit = tuple(rnd.uniform(0, 1) ** 3 * rnd.choice((0.05, 1.0, 6.0)) for _ in range(3))
            cases.append(rim_case(unit(rnd.uniform(-180, 180), rnd.uniform(-89, 89)), eye=unit(rnd.uniform(-180, 180), rnd.uniform(-89, 89)),
                                  sun=unit(rnd.uniform(-180, 180), rnd.uniform(-30, 89)), lit=lit, sun_col=tuple(rnd.uniform(0, 6) for _ in range(3)),
                                  edge=rnd.choice((-1.0, 0.0, 0.5, 1.0))))
        for c, add in zip(cases, self.rim(cases)):
            self.assertTrue(math.isfinite(add)); self.assertGreaterEqual(add, 0.0)
            self.assertLessEqual(add, 0.9 * (0.22 + luma(c[9:12])) * 1.001 + 1e-6)

    def test_deep_shade_keeps_a_third(self):
        n = grazing(80)
        shade, lit = self.rim([rim_case(n, lit=(0.01, 0.01, 0.01)), rim_case(n, lit=(0.6, 0.6, 0.6))])
        self.assertAlmostEqual((shade / (0.22 + 0.01)) / (lit / (0.22 + 0.6)), 0.35, delta=0.02)

    def test_strength_0_and_degenerate_inputs_return_the_colour(self):
        cases = [rim_case(grazing(80)), rim_case((0.0, 0.0, 0.0)), rim_case(grazing(80), eye=(0.0, 0.0, 0.0)), rim_case(grazing(80), sun=(0.0, 0.0, 0.0))]
        self.assertEqual(self.rim(cases, NXR_BLR_STRENGTH='0.0'), [0.0] * 4)
        self.assertEqual(self.rim(cases)[1:], [0.0] * 3)

    def test_the_rim_is_golden(self):
        o = gpu(phase6.RIM, RIM_BODY, [rim_case(grazing(80))])[0]
        self.assertGreater(o[0], o[1]); self.assertGreater(o[1], o[2]); self.assertGreater(o[2], 0.0)

    def test_depth_tells_a_silhouette_from_a_fold(self):
        n = grazing(80)
        fold, far, sky, none = self.rim([rim_case(n, edge=0.0), rim_case(n, edge=0.65), rim_case(n, edge=1.0), rim_case(n)])
        self.assertAlmostEqual(fold / sky, 0.40, delta=0.01)                        # NXR_BLR_INNER inside the figure
        self.assertLess(fold, far); self.assertLess(far, sky)
        self.assertAlmostEqual(sky, none, delta=1e-4)                               # against the sky: all of what a shader without depth gives
        flat = self.rim([rim_case(grazing(20), edge=1.0), rim_case(grazing(20), edge=0.0), rim_case(grazing(20))])
        self.assertGreater(flat[0], 0.0); self.assertEqual(flat[1:], [0.0, 0.0])    # a flat-on outline gets a rim from the depth edge alone
        self.assertAlmostEqual(flat[0] / sky, 0.35 * 0.5, delta=0.01)               # half of NXR_BLR_EDGE_ONLY: its normal faces away from the sun

    def test_depth_edge(self):
        """msl_eval's depth picture: a near figure on the left (x < 8), a far wall top right, sky bottom right."""
        px = [(2.5, 3.5), (6.5, 3.5), (6.5, 12.5), (7.5, 8.5), (12.5, 6.5)]
        out = gpu(phase6.RIM, RIM_BODY, [rim_case(grazing(80), pixel=p) for p in px], {'NXR_BLR_WIDTH': '135.0'})   # 2 pixels at 16 rows
        e = [o[3] for o in out]
        self.assertEqual(e[0], 0.0)                                                 # inside the figure
        self.assertAlmostEqual(e[1], 0.65, delta=1e-5)                              # its outline against the wall
        self.assertEqual(e[2], 1.0); self.assertEqual(e[3], 1.0)                    # against the sky
        self.assertEqual(e[4], 1.0)                                                 # the wall against the sky below it


WRAP_BODY = ('    float3 hdr = float3(v[2]);\n'
             '    float3 o = nxr_blw_wrap(hdr, float2(v[0], v[1]) / 16.0, v[3], color, depth2, float4(v[4], v[5], v[6], v[7]));\n'
             '    return float4(o - hdr, 0.0);')
WRAP_D = {'NXR_BLW_WIDTH': '67.5'}       # one texel of msl_eval's 16 x 16 picture


def wrap_case(x, y, own=0.1, exposure=1.0, sun=(1.0, 0.0, 0.5, 1.0)): return (x, y, own, exposure, *sun)


@unittest.skipUnless(eval_tool(), 'no clang or no Metal device')
class WrapOnTheGpu(unittest.TestCase):
    def wrap(self, cases, **d): return gpu(phase6.WRAP, WRAP_BODY, cases, dict(WRAP_D, **d))

    def test_a_near_edge_towards_the_sun_takes_light_from_a_bright_background(self):
        edge_sky, edge_wall, inside, sky = self.wrap([wrap_case(7.5, 12.5), wrap_case(7.5, 3.5), wrap_case(3.5, 12.5), wrap_case(12.5, 12.5)])
        self.assertGreater(luma(edge_sky), 0.5)
        self.assertGreater(luma(edge_wall), 0.5)                                    # the wall is far behind and as bright
        self.assertEqual(inside[:3], (0.0, 0.0, 0.0)); self.assertEqual(sky[:3], (0.0, 0.0, 0.0))
        self.assertGreater(edge_sky[0], edge_sky[2])                                # warm

    def test_two_pixels_in_gets_less_and_three_nothing(self):
        a, b, c = (luma(o) for o in self.wrap([wrap_case(7.5, 12.5), wrap_case(6.5, 12.5), wrap_case(5.5, 12.5)]))
        self.assertGreater(a, b); self.assertGreater(b, 0.0); self.assertEqual(c, 0.0)

    def test_a_dim_background_or_a_bright_figure_gets_nothing(self):
        dim, bright = self.wrap([wrap_case(7.5, 12.5, exposure=0.1), wrap_case(7.5, 12.5, own=5.0)])
        self.assertEqual(dim[:3], (0.0, 0.0, 0.0)); self.assertEqual(bright[:3], (0.0, 0.0, 0.0))

    def test_the_side_away_from_the_sun_gets_nothing_and_no_relay_means_from_above(self):
        away = self.wrap([wrap_case(7.5, 12.5, sun=(-1.0, 0.0, 0.5, 1.0))])[0]
        self.assertEqual(away[:3], (0.0, 0.0, 0.0))                                 # the sun is on the left: the tap lands on the figure itself
        up = self.wrap([wrap_case(7.5, 12.5, sun=(0.0, 0.0, 0.0, 0.0)), wrap_case(12.5, 8.5, sun=(0.0, 0.0, 0.0, 0.0))])
        self.assertEqual(up[0][:3], (0.0, 0.0, 0.0)); self.assertEqual(up[1][:3], (0.0, 0.0, 0.0))   # above both: the same surface (and a sky pixel takes none)

    def test_cap_strength_and_range(self):
        big = luma(self.wrap([wrap_case(7.5, 12.5, exposure=50.0)])[0])
        self.assertAlmostEqual(big, 1.5, delta=1e-3)                                # NXR_BLW_CAP
        self.assertEqual(self.wrap([wrap_case(7.5, 12.5)], NXR_BLW_STRENGTH='0.0')[0][:3], (0.0, 0.0, 0.0))
        far = self.wrap([wrap_case(7.5, 12.5)], NXR_BLW_RANGE='float2(10.0, 20.0)')[0]   # the figure is 50 units away: out of range
        self.assertEqual(far[:3], (0.0, 0.0, 0.0))


# ---- the game's shaders ---------------------------------------------------------------------------------
@unittest.skipUnless(HAVE_GAME, 'FE3H build not on this machine')
class OnTheGame(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.roles = json.loads((RECIPE / 'shader_roles.json').read_text())
        cls.p6 = json.loads((RECIPE / 'shader_patches_p6.json').read_text())
        cls.p5 = json.loads((RECIPE / 'shader_patches.json').read_text())

    def run_one(self, pid, ahead=()):
        by = {p['id']: p for p in self.p5['patches'] + self.p6['patches']}
        rep, texts = apply_mod.run(TITLE, EXTRACT, str(LIB) + '.img', self.roles, {'patches': [by[i] for i in (*ahead, pid)]})
        return rep[pid], texts

    def test_sky(self):
        r, texts = self.run_one('env_sky_clouds')
        self.assertEqual((r['selected'], r['patched'], dict(r['skipped'])), (4, 4, {}))
        self.assertEqual(sorted(r['keys']), ['5b048a3e009475fe', '621abac7ea32c844', 'aaf44c8c56ed0efb', 'b8168c026dd08566'])
        for t in texts.values():
            self.assertIn('.xyz = nxr_sky_clouds(out.m_29.xyz, in.m_24.xyz, (*spvDescriptorSet0.fp_c3)._m0[4].xyz, (*spvDescriptorSet0.fp_c3)._m0[5].xyz, float2(0.0), float2(0.0));', t)
        if HAVE_METAL:
            for k, t in texts.items():
                with self.subTest(k): self.assertEqual(phase6.warnings(t), (True, []))          # no warning at all, at -Wall -Wextra

    def test_sky_quad_variants_take_the_hook_on_all_four(self):
        for pid in ('env_sky_clouds_quad', 'env_sky_clouds_lite'):
            r, texts = self.run_one(pid)
            self.assertEqual((r['selected'], r['patched'], r['hooks']['quad']), (4, 4, 4), pid)
            self.assertFalse([n for n in r['notes'] if n.startswith('quad_off')])
            for t in texts.values():
                self.assertIn('float2(0.0), gl_FragCoord.xy);', t); self.assertIn('#define NXR_SKY_QUAD 2\n', t)
            if HAVE_METAL:
                for k, t in texts.items():
                    with self.subTest(pid + k): self.assertEqual(phase6.warnings(t), (True, []))

    def test_every_character_shader_takes_the_backlit_rim(self):
        r, texts = self.run_one('char_npr_p6')
        self.assertEqual((r['selected'], r['patched'], dict(r['skipped'])), (127, 127, {}))
        self.assertEqual((r['hooks']['backlit'], r['hooks']['backlit_depth'], r['hooks']['ramp_hooks']), (127, 9, 127))
        self.assertFalse([n for n in r['notes'] if n.startswith('backlit_off')])
        self.assertEqual(sum('nxr_blr_rim(out.' in t for t in texts.values()), 127)
        if HAVE_METAL:
            for k in ('094a2d11253f126c', '2678f81e20a66c6b', 'be9abc3cf3e0bf1f'):              # the three the pass dumps show in a frame
                with self.subTest(k): self.assertEqual(apply_mod.metal_check(texts[k]), '')

    def test_wrap_on_the_phase_5_composite(self):
        r, texts = self.run_one('backlit_wrap_p6', ahead=('agx_hdr', 'gtao_p5', 'sun_post_p5'))
        self.assertEqual((r['selected'], r['patched'], dict(r['skipped'])), (3, 3, {}))
        if HAVE_METAL:
            for k, t in texts.items():
                with self.subTest(k): self.assertEqual(apply_mod.metal_check(t), '')

    def test_the_command_s_chain_is_the_phase_5_composite(self):
        self.assertEqual([p['id'] for p in phase6.chain_patches(self.p5, self.p6, ['backlit_wrap_p6'])], ['agx_hdr', 'gtao_p5', 'sun_post_p5'])
        self.assertEqual(phase6.chain_patches(self.p5, self.p6, ['env_sky_clouds']), [])


if __name__ == '__main__':
    unittest.main()
