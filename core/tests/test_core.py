"""Offline tests. Run from the repository root:

    python3 -m unittest discover -s core/tests -v

Three layers:
* always: parsers, rule engine, patchers on hand-written fixtures, the binary patch logic, colour math, parallax geometry;
* when Xcode's Metal compiler is present: every module and every patched fixture compiles;
* when FE3H's nxnative build is on this Mac (NXR_FE3H_BUILD, default ~/games/FE3H-nxnative/010055D009F78000_build):
  the patchers against the game's stock MSL, read in place, compiled, nothing written.
"""
import importlib.util, json, math, os, re, shutil, struct, subprocess, sys, tempfile, unittest, zlib
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
from core.shader_classify import classify, ktgl_reflect, passdump          # noqa: E402
from core.shader_patcher import apply as apply_mod, patchers                # noqa: E402
from core.shader_patcher.msl import Msl, PatchError                         # noqa: E402
from core.shaders import reference                                          # noqa: E402
from core.tests import fixtures                                             # noqa: E402

HAVE_METAL = shutil.which('xcrun') is not None and subprocess.run(['xcrun', '-sdk', 'macosx', '-f', 'metal'], capture_output=True).returncode == 0
BUILD = Path(os.environ.get('NXR_FE3H_BUILD', Path.home() / 'games/FE3H-nxnative/010055D009F78000_build'))
LIB = BUILD / 'shader/cache/b-ac039319bdb1'
EXTRACT = BUILD / 'extract/v327680'
HAVE_GAME = Path(str(LIB) + '.img').exists() and (EXTRACT / 'RomFS.img').exists()
TITLE = '010055D009F78000'


def load_patch_binary():
    spec = importlib.util.spec_from_file_location('patch_binary', REPO / 'recipes/fire-emblem-three-houses/patch_binary.py')
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return m


class MslView(unittest.TestCase):
    def test_structure(self):
        m = Msl(fixtures.composite())
        self.assertEqual(m.outputs, {0: ('float4', 'm_40')})
        self.assertIn('fp_t_tcb_C', m.members)
        self.assertFalse(m.has_fragcoord)
        self.assertTrue(Msl(fixtures.char_light()).has_fragcoord)

    def test_samples_and_reads(self):
        m = Msl(fixtures.env_gbuffer())
        s = m.samples('fp_t_tcb_C')
        self.assertEqual([(x.var, x.type, x.swizzle) for x in s], [('_88', 'float3', 'xyw')])
        self.assertEqual(s[0].coord, 'select(_423, float2(0.0), isnan(_423))')
        self.assertTrue(s[0].expr.startswith('dm_bs(spvDescriptorSet0.fp_t_tcb_C.sample(') and s[0].expr.endswith('.xyw'))
        c = Msl(fixtures.char_light())
        self.assertEqual([(v, t, sw) for _, v, t, sw in c.reads('fp_t_tcb_10')], [('_162', 'float4', 'xyzw')])
        self.assertEqual(len(c.samples('fp_t_tcb_A')), 1)      # found inside the branch

    def test_output_sources(self):
        src = Msl(fixtures.env_gbuffer()).output_sources()
        self.assertEqual(src[('m_40', 'x')], {'fp_t_tcb_8.x'})
        self.assertEqual(src[('m_40', 'w')], {'fp_t_tcb_A.y'})
        self.assertEqual(src[('m_42', 'y')], {'fp_t_tcb_C.y'})
        self.assertEqual(src[('m_42', 'z')], {'fp_t_tcb_A.x'})

    def test_not_a_pixel_shader(self):
        with self.assertRaises(PatchError): Msl('vertex float4 main0() { return float4(0.0); }\n')


class Patchers(unittest.TestCase):
    def test_filmic_found_by_dataflow_not_order(self):
        f = patchers.find_filmic(Msl(fixtures.composite()))
        self.assertEqual(f['hdr'], ['_139', '_141', '_143'])
        self.assertEqual(f['result'], ['_179', '_175', '_177'])     # r, g, b: the fixture defines them in g, b, r order
        self.assertEqual(f['white'], '(*spvDescriptorSet0.fp_c3)._m0[0].x')
        self.assertIsNone(patchers.find_filmic(Msl(fixtures.env_gbuffer())))

    def test_agx(self):
        text, rep = patchers.apply(fixtures.composite(), 'agx', 'filmic_to_agx')
        self.assertEqual(rep['hooks'], 1)
        self.assertIn('nxr_agx_for_curve(float3(_139, _141, _143), float3(_179, _175, _177), (*spvDescriptorSet0.fp_c3)._m0[0].x);', text)
        lines = text.split('\n')
        last_result = max(i for i, l in enumerate(lines) if l.startswith('    float _179 = '))
        self.assertTrue(lines[last_result + 1].lstrip().startswith('float3 nxr_tm ='))      # right after the last curve result, before `* white`
        self.assertEqual(text.count('\n    return out;\n'), 2)                                # body + entry point, as stock
        with self.assertRaises(PatchError): patchers.apply(text, 'agx', 'filmic_to_agx')
        with self.assertRaises(PatchError): patchers.apply(fixtures.env_gbuffer(), 'agx', 'filmic_to_agx')

    def test_scene_ao_threads_the_depth_texture(self):
        text, rep = patchers.apply(fixtures.composite(), 'gtao', 'scene_ao', scene='fp_t_tcb_C')
        self.assertEqual(rep['hooks'], 1)
        self.assertIn(', depth2d<float> nxr_scene_depth [[texture(1)]])\n{', text)
        self.assertIn('dm_body_main0(in, spvDescriptorSet0, dm_blend, nxr_scene_depth);', text)
        self.assertIn('_64.xyz = nxr_gtao_shade(_64.xyz, nxr_vis);', text)
        self.assertEqual(text.count('nxr_gtao_once('), 2)      # the module's definition + one hook

    def test_patches_chain(self):
        text, _ = patchers.apply(fixtures.composite(), 'agx', 'filmic_to_agx')
        text, _ = patchers.apply(text, 'gtao', 'scene_ao', scene='fp_t_tcb_C')
        self.assertEqual(Msl(text).patched, ['agx', 'gtao'])

    def test_char_npr(self):
        text, rep = patchers.apply(fixtures.char_light(), 'npr', 'char_npr', ramp='fp_t_tcb_A', depth='fp_t_tcb_E', spec_mask=('fp_t_tcb_10', 'w'))
        self.assertEqual(rep, {'ramp_hooks': 1, 'rim': True, 'spec_mask': 'fp_t_tcb_10.w'})
        self.assertIn('\n        _2378.xyz = nxr_npr_warm_ramp(_2378.xyz);\n', text)        # keeps the branch's indentation
        self.assertIn('out.m_40.xyz = nxr_npr_finish(out.m_40.xyz, spvDescriptorSet0.fp_t_tcb_E, gl_FragCoord.xy, _162.w);\n    dm_blend0(out, dm_blend);', text)
        text, rep = patchers.apply(fixtures.char_light(), 'npr', 'char_npr', ramp='fp_t_tcb_A', depth=None)
        self.assertFalse(rep['rim'])

    def test_env_pbr(self):
        text, rep = patchers.apply(fixtures.env_gbuffer(), 'env', 'env_pbr', normal='fp_t_tcb_C', spec='fp_t_tcb_A', gloss_channel='x')
        self.assertEqual(rep, {'normal_hooks': 1, 'gloss_hooks': 1})
        self.assertIn('_88.xy = nxr_env_normal(_88.xy, nxr_normal, select(_423, float2(0.0), isnan(_423)));', text)
        self.assertIn('_106.x = nxr_env_gloss(_106.x, nxr_rough,', text)
        self.assertIn('texture2d<float> nxr_normal [[texture(2)]], texture2d<float> nxr_rough [[texture(3)]])', text)
        with self.assertRaises(PatchError): patchers.apply(fixtures.composite(), 'env', 'env_pbr', normal='fp_t_tcb_1E', spec=None)

    POM = dict(normal='fp_t_tcb_C', spec='fp_t_tcb_A', albedo='fp_t_tcb_8', gloss_channel='x', pom_scale=0.035, pom_steps=16)

    def test_env_pbr_pom(self):
        text, rep = patchers.apply(fixtures.env_gbuffer(), 'env', 'env_pbr', **self.POM)
        self.assertEqual(rep, {'normal_hooks': 1, 'gloss_hooks': 1, 'pom': True, 'pom_samples': 3, 'albedo_uv': True})
        self.assertIn('#define NXR_POM_SCALE 0.035\n#define NXR_POM_STEPS 16\n', text)
        # one march, at the top of the body, in the albedo's uv written from the shader inputs
        self.assertEqual(text.count(' = nxr_env_pom('), 1)
        self.assertIn('    main0_out out = {};\n    float2 nxr_auv = select((float2((in.m_39.x), (in.m_39.y))), float2(0.0), '
                      'isnan((float2((in.m_39.x), (in.m_39.y)))));\n    float2 nxr_agx = dfdx(nxr_auv), nxr_agy = dfdy(nxr_auv);\n'
                      '    float4 nxr_pom = nxr_env_pom(nxr_normal, nxr_auv, gl_FragCoord);\n'
                      '    float2 nxr_auvp = nxr_pom_shift(nxr_auv, nxr_agx, nxr_agy, nxr_pom);\n', text)
        # each of the three samples is taken again at the moved uv, only when parallax ran, with the surface's own gradients
        for var, uv in (('_60', '_421'), ('_88', '_423'), ('_106', '_421')):
            c = f'select({uv}, float2(0.0), isnan({uv}))'
            self.assertIn(f'    float2 nxr_gx{var} = dfdx({c}), nxr_gy{var} = dfdy({c});\n    float2 nxr_uv{var} = nxr_pom_shift({c}, nxr_gx{var}, nxr_gy{var}, nxr_pom);\n'
                          f'    if (nxr_pom.w > 0.0) {var} = dm_bs(spvDescriptorSet0.', text)
            self.assertEqual(text.count(f'nxr_uv{var}, gradient2d(nxr_gx{var}, nxr_gy{var})'), 2)     # the sample and its border twin
        self.assertIn('    if (nxr_pom.w > 0.0) _60.xyz = _60.xyz * nxr_pom.z;', text)                  # self-shadow on the albedo
        self.assertIn('_88.xy = nxr_env_normal_at(_88.xy, nxr_normal, nxr_auvp, nxr_agx, nxr_agy, nxr_gx_88, nxr_gy_88);', text)
        self.assertIn('_106.x = nxr_env_gloss(_106.x, nxr_rough, nxr_auvp, nxr_agx, nxr_agy);', text)
        self.assertIn('float4 gl_FragCoord [[position]], texture2d<float> nxr_normal [[texture(2)]], texture2d<float> nxr_rough [[texture(3)]])', text)
        self.assertIn('dm_body_main0(in, spvDescriptorSet0, dm_blend, gl_FragCoord, nxr_normal, nxr_rough);', text)
        with self.assertRaises(PatchError): patchers.apply(text, 'env', 'env_pbr', **self.POM)

    def test_env_pbr_pom_sun_through_the_view_matrix(self):
        """With the engine's world-to-view uniform and a world sun direction, the sun reaches nxr_env_pom in view space. The
        rows are taken only where the shader itself reads them from that buffer; otherwise the fixed light stays."""
        kw = dict(self.POM, view_matrix='mWV', light_world=[0.433, 0.5, 0.75], viewport=[2560, 1440])
        c3 = '(*spvDescriptorSet0.fp_c3)._m0'
        fx = fixtures.env_gbuffer().replace('    float _55 = in.m_39.x;',
                                            f'    float _55 = in.m_39.x;\n    float _901 = {c3}[2].x + {c3}[3].y + {c3}[4].z;')
        text, rep = patchers.apply(fx, 'env', 'env_pbr', uniforms={'mWV': (0, 32, 39, 3)}, **kw)
        self.assertEqual(rep['pom_light'], 'world')
        self.assertIn(f'    float3 nxr_lv = nxr_pom_light_view(float3(0.433, 0.5, 0.75), {c3}[2], {c3}[3], {c3}[4]);\n'
                      '    float4 nxr_pom = nxr_env_pom(nxr_normal, nxr_auv, gl_FragCoord, nxr_lv);\n', text)
        self.assertIn('#define NXR_POM_VIEWPORT float2(2560.0, 1440.0)\n', text)
        for uniforms, why in (({'mWV': (0, 0, 39, 3)}, 'no mWV rows read from the uniform buffer'),        # rows the shader never reads
                              ({'mWV': (1, 32, 39, 3)}, 'no mWV rows read from the uniform buffer'),        # another block
                              ({}, 'no mWV rows read from the uniform buffer'), (None, 'no mWV rows read from the uniform buffer')):
            text, rep = patchers.apply(fx, 'env', 'env_pbr', uniforms=uniforms, **kw)
            self.assertEqual(rep['pom_light'], 'fixed: ' + why)
            self.assertIn('nxr_env_pom(nxr_normal, nxr_auv, gl_FragCoord);', text); self.assertNotIn('nxr_lv', text)
        self.assertNotIn('pom_light', patchers.apply(fx, 'env', 'env_pbr', uniforms={'mWV': (0, 32, 39, 3)}, **self.POM)[1])

    def test_env_pbr_pom_needs_the_albedo_uv_up_front(self):
        """The normal map sampled first is fine (the uv is rewritten from the inputs); a uv that comes out of a texture, or no
        albedo at all, leaves the shader patched as before, with the reason in the report."""
        text, rep = patchers.apply(fixtures.env_gbuffer(normal_first=True), 'env', 'env_pbr', **self.POM)
        self.assertTrue(rep['pom']); self.assertLess(text.index(' = nxr_env_pom('), text.index('fp_t_tcb_C.sample('))
        plain_kw = dict(normal='fp_t_tcb_C', spec='fp_t_tcb_A', gloss_channel='x')
        for fx, kw, why in ((fixtures.env_gbuffer(warped=True), self.POM, 'the albedo coordinate is not a plain function of the shader inputs'),
                            (fixtures.env_gbuffer(), {**self.POM, 'albedo': None}, 'no albedo sample'),
                            (fixtures.env_gbuffer(), {**self.POM, 'albedo': 'fp_t_tcb_1E'}, 'no albedo sample')):
            text, rep = patchers.apply(fx, 'env', 'env_pbr', **kw)
            self.assertEqual((rep['pom'], rep['pom_samples'], rep['pom_off']), (False, 0, why))
            self.assertNotIn(' = nxr_env_pom(', text); self.assertNotIn('nxr_pom_shift(select', text); self.assertNotIn('gl_FragCoord [[position]]', text)
            self.assertEqual(self.body_of(text), self.body_of(patchers.apply(fx, 'env', 'env_pbr', **plain_kw)[0]))
        # scale 0 switches it off in the recipe: the body is the one a patch without parallax gives
        text, rep = patchers.apply(fixtures.env_gbuffer(), 'env', 'env_pbr', **{**self.POM, 'pom_scale': 0})
        self.assertEqual((rep['pom'], rep['pom_samples']), (False, 0)); self.assertIn('#define NXR_POM_SCALE 0.0\n', text)
        self.assertEqual(self.body_of(text), self.body_of(patchers.apply(fixtures.env_gbuffer(), 'env', 'env_pbr', **plain_kw, albedo='fp_t_tcb_8')[0]))
        # shell grass: the call before the parallax march, the albedo darkened or kept by its factor, constants at buffer 27
        g, grep_ = patchers.apply(fixtures.env_gbuffer(), 'env', 'env_pbr', **self.POM, grass=True)
        self.assertTrue(grep_['grass']); self.assertLess(g.index('nxr_grass_hit nxr_gh = nxr_grass('), g.index(' = nxr_env_pom('))
        self.assertIn('    if (nxr_gh.kill) discard_fragment();\n', g); self.assertIn('_60.xyz = nxr_grass_albedo(nxr_gh, _60.xyz);', g)
        self.assertLess(g.index('_60.xyz = _60.xyz * nxr_pom.z;'), g.index('_60.xyz = nxr_grass_albedo('))    # a blade's colour is its own: after the parallax shade
        self.assertIn('constant nxr_grass_params& nxr_grass_c [[buffer(27)]]', g)
        # the weight: 1 where the host says the tagged texture is in the albedo's register (slot 0 here), 0 where the draw binds it elsewhere
        self.assertIn('gl_FragCoord, nxr_grass_weight(nxr_grass_c, 0u), spvDescriptorSet0.fp_t_tcb_8);', g)     # and the albedo's texture, for the blades' colour
        self.assertNotIn('grass_off', grep_)
        # without parallax the replacement maps are still read at the albedo's uv, not the normal map's own
        self.assertIn('    float2 nxr_auvp = nxr_auv;\n', text)
        self.assertIn('_88.xy = nxr_env_normal_at(_88.xy, nxr_normal, nxr_auvp, nxr_agx, nxr_agy, dfdx(', text)
        # albedo_uv=False keeps the old reading at each sample's own coordinate
        text, rep = patchers.apply(fixtures.env_gbuffer(), 'env', 'env_pbr', **plain_kw, albedo='fp_t_tcb_8', albedo_uv=False)
        self.assertNotIn('nxr_auv', text.split('main0_out dm_body_main0(')[1]); self.assertNotIn('albedo_uv', rep)

    def test_shell_grass_only_where_the_albedo_alone_makes_the_colour(self):
        """The host repeats a draw when any of its textures is tagged; the hook must know the tagged one is what the surface
        shows. A colour target that takes another texture too (a layer blend) gets no hook, and the patch is env_pbr's."""
        self.assertEqual([patchers.texture_reg(m) for m in ('fp_t_tcb_8', 'fp_t_tcb_A', 'fp_t_tcb_C', 'fp_t_tcb_10', 'fp_t_tcb_9', 'fp_t_tcb_4', 'fp_c3', None)],
                         [0, 1, 2, 4, None, None, None, None])
        blend = fixtures.env_gbuffer().replace('    out.m_40.x = _60.x;', '    out.m_40.x = _60.x * _116;')     # the spec map's green in the colour
        self.assertNotEqual(blend, fixtures.env_gbuffer())
        self.assertEqual(patchers.colour_sources(Msl(fixtures.env_gbuffer())), {'fp_t_tcb_8'})
        self.assertEqual(patchers.colour_sources(Msl(blend)), {'fp_t_tcb_8', 'fp_t_tcb_A'})
        text, rep = patchers.apply(blend, 'env', 'env_pbr', **self.POM, grass=True)
        self.assertEqual(rep['grass_off'], 'the colour target blends other textures with the albedo'); self.assertNotIn('grass', rep)
        self.assertNotIn('nxr_grass', text); self.assertNotIn('buffer(27)', text)
        self.assertEqual(self.body_of(text), self.body_of(patchers.apply(blend, 'env', 'env_pbr', **self.POM)[0]))
        text, rep = patchers.apply(fixtures.env_gbuffer(), 'env', 'env_pbr', **{**self.POM, 'albedo': None}, grass=True)   # no albedo: nothing to grow blades from
        self.assertIn('grass_off', rep); self.assertNotIn('nxr_grass', text)

    TERRAIN = dict(normal='fp_t_tcb_8', land0='fp_t_tcb_A', land1='fp_t_tcb_C', blend='fp_t_tcb_E')

    def test_shell_grass_on_terrain_layers(self):
        """A terrain shader has no albedo: its colour is land layers under per-pixel weights. The patcher finds each layer's
        weight (what multiplies its sample in the colour target) and the hook passes them, each times the host's word on
        whether that layer's texture is a tagged one, with both layers' uv and texture."""
        fx = fixtures.terrain_gbuffer()
        found, line = patchers.terrain_weights(Msl(fx), ['fp_t_tcb_A', 'fp_t_tcb_C'])
        self.assertEqual([(m, s.var, w) for m, s, w in found], [('fp_t_tcb_A', '_80', '_108'), ('fp_t_tcb_C', '_90', '_106')])
        self.assertEqual(Msl(fx).lines[line], '    float _108 = _63 * _104;')                   # the last thing the call needs
        found, _ = patchers.terrain_weights(Msl(fixtures.terrain_gbuffer(far=True)), ['fp_t_tcb_A', 'fp_t_tcb_C'])
        self.assertEqual([w for _, _, w in found], ['_116', '_118'])                            # the far texture's share is out of both
        text, rep = patchers.apply(fx, 'env', 'env_pbr', **self.TERRAIN, grass=True, grass_light=[2, 'y'])
        self.assertTrue(rep['grass']); self.assertTrue(rep['grass_terrain']); self.assertNotIn('grass_off', rep)
        call = ('    nxr_grass_hit nxr_gh = nxr_grass2(nxr_grass_c, gl_FragCoord, '
                'select(_403, float2(0.0), isnan(_403)), nxr_grass_weight(nxr_grass_c, 1u) * (_108), spvDescriptorSet0.fp_t_tcb_A, '
                'select(_405, float2(0.0), isnan(_405)), nxr_grass_weight(nxr_grass_c, 2u) * (_106), spvDescriptorSet0.fp_t_tcb_C);\n'
                '    if (nxr_gh.kill) discard_fragment();\n')
        self.assertIn('    float _108 = _63 * _104;\n' + call + '    float _140 = _106 * _92;\n', text)   # once the weights are known, outside any branch
        end = '    out.m_40.xyz = nxr_grass_albedo(nxr_gh, out.m_40.xyz);\n    if (nxr_grass_unlit(nxr_gh, out.m_44.y)) discard_fragment();\n'
        self.assertIn('    out.m_44.w = 0.0;\n' + end + '    dm_blend0(out, dm_blend);\n    return out;\n', text)   # the whole colour target: a blade's colour, or the ground under it
        self.assertIn('constant nxr_grass_params& nxr_grass_c [[buffer(27)]]', text); self.assertIn('float4 gl_FragCoord [[position]]', text)
        # the rest is the patch without grass: under mode 0 the two calls do nothing
        plain, prep = patchers.apply(fx, 'env', 'env_pbr', **self.TERRAIN)
        self.assertNotIn('nxr_grass', plain); self.assertNotIn('grass', prep)
        strip = self.body_of(text).replace(call, '').replace(end, '').replace(', constant nxr_grass_params& nxr_grass_c [[buffer(27)]]', '').replace(', constant nxr_grass_params& nxr_grass_c', '')
        strip = strip.replace(', float4 gl_FragCoord [[position]]', '').replace(', float4 gl_FragCoord', '').replace(', gl_FragCoord, nxr_grass_c, nxr_normal)', ', nxr_normal)')
        self.assertEqual(strip, self.body_of(plain))
        # one land layer and nothing else in the colour: nxr_grass with that layer's weight
        one, rep = patchers.apply(fx.replace('    out.m_40.x = _122;', '    out.m_40.x = _82;').replace('    out.m_40.y = _124;', '    out.m_40.y = _84;').replace('    out.m_40.z = _126;', '    out.m_40.z = _86;'),
                                  'env', 'env_pbr', normal='fp_t_tcb_8', land0='fp_t_tcb_A', grass=True)
        self.assertTrue(rep['grass_terrain'])
        self.assertIn('    nxr_grass_hit nxr_gh = nxr_grass(nxr_grass_c, select(_403, float2(0.0), isnan(_403)), float(spvDescriptorSet0.fp_t_tcb_A.get_width()) / float(max(spvDescriptorSet0.fp_t_tcb_A.get_height(), 1u)), '
                      'gl_FragCoord, nxr_grass_weight(nxr_grass_c, 1u) * (1.0), spvDescriptorSet0.fp_t_tcb_A);\n', one)
        # the albedo path is not the terrain's: a shader with an albedo is hooked as before, whatever land members are named
        a, _ = patchers.apply(fixtures.env_gbuffer(), 'env', 'env_pbr', **self.POM, grass=True)
        b, _ = patchers.apply(fixtures.env_gbuffer(), 'env', 'env_pbr', **self.POM, grass=True, land0='fp_t_tcb_A', land1='fp_t_tcb_C', blend='fp_t_tcb_1E')
        self.assertEqual(a, b)

    def test_shell_grass_leaves_terrain_it_cannot_read(self):
        """No weight found with confidence, no hook: the shader is patched as without grass and the report says why."""
        two = ['fp_t_tcb_A', 'fp_t_tcb_C']
        for fx, kw, why in ((fixtures.terrain_gbuffer(lands=1), {k: v for k, v in self.TERRAIN.items() if k != 'land1'}, 'one land layer under a blend map: a layer drawn on its own, not the ground'),
                            (fixtures.terrain_gbuffer(branch=True), self.TERRAIN, "a land layer's weight is set in a branch"),
                            (fixtures.terrain_gbuffer(mixed=True), self.TERRAIN, 'a land layer reaches the colour through more than sums and products'),
                            (fixtures.terrain_gbuffer().replace('    out.m_40.y = _124;', '    out.m_40.y = _122;'), self.TERRAIN, "a land layer's channels are mixed in the colour"),
                            (fixtures.terrain_gbuffer().replace('    float _124 = fma(_84, _108, _142);', '    float _124 = fma(_84, _63, _142);'), self.TERRAIN, "a land layer's weight differs between red, green and blue"),
                            (fixtures.terrain_gbuffer().replace('    float _140 = _106 * _92;', '    float _140 = _106 * _63;'), self.TERRAIN, 'a land layer does not reach the colour target')):
            text, rep = patchers.apply(fx, 'env', 'env_pbr', **kw, grass=True)
            self.assertEqual(rep.get('grass_off'), why); self.assertNotIn('grass', rep); self.assertNotIn('grass_terrain', rep)
            self.assertNotIn('nxr_grass', text); self.assertNotIn('buffer(27)', text)
            self.assertEqual(self.body_of(text), self.body_of(patchers.apply(fx, 'env', 'env_pbr', **kw)[0]))
        self.assertEqual(patchers.terrain_weights(Msl(fixtures.terrain_gbuffer(mixed=True)), two)[0], None)

    def test_shell_grass_grows_no_blade_from_an_unlit_root(self):
        """grass_light names the output the shader writes its baked light to. A shell fragment computes its root's there, and is
        discarded at the end of the body where that is near black. A channel the shader sets to a literal is no light map."""
        lit = fixtures.env_gbuffer().replace('    out.m_44.y = 0.0;', '    out.m_44.y = _116;')
        self.assertNotEqual(lit, fixtures.env_gbuffer())
        text, rep = patchers.apply(lit, 'env', 'env_pbr', **self.POM, grass=True, grass_light=[2, 'xy'], grass_dark=0.1)
        self.assertTrue(rep['grass_light'])
        self.assertIn('    if (nxr_grass_unlit(nxr_gh, out.m_44.y)) discard_fragment();\n', text)       # x is the literal 0.0: left out
        at = text.index('if (nxr_grass_unlit(nxr_gh, out.m_44.y))')
        self.assertLess(text.index('    out.m_44.w = 0.0;'), at); self.assertLess(at, text.index('    return out;', at)); self.assertEqual(text.count('nxr_grass_unlit(nxr_gh, out.'), 1)
        self.assertIn('#define NXR_GRASS_DARK 0.1\n', text)
        plain, _ = patchers.apply(lit, 'env', 'env_pbr', **self.POM, grass=True)
        self.assertEqual(text.replace('    if (nxr_grass_unlit(nxr_gh, out.m_44.y)) discard_fragment();\n', '').replace('#define NXR_GRASS_DARK 0.1\n', ''), plain)
        text, rep = patchers.apply(fixtures.env_gbuffer(), 'env', 'env_pbr', **self.POM, grass=True, grass_light=[2, 'xy'])   # both literals: nothing to test
        self.assertNotIn('grass_light', rep); self.assertNotIn('nxr_grass_unlit(nxr_gh, out.', text)
        self.assertNotIn('nxr_grass_unlit(', patchers.apply(lit, 'env', 'env_pbr', **self.POM, grass_light=[2, 'y'])[0])     # no grass, no test
        mod = (REPO / 'core/shaders/shell_grass.metal').read_text()
        self.assertIn('    return hit.mode == 2u && !(baked >= float(NXR_GRASS_DARK));\n', mod)                                  # shells only

    def test_shell_grass_module_keeps_the_hosts_constants(self):
        """The module's constants are the host's 48 bytes (nxnative nvn_remix_grass.h), the last word the register mask; the
        rest is this repository's. Mode 0 must leave a shader as it was: no discard, the albedo handed back untouched."""
        mod = (REPO / 'core/shaders/shell_grass.metal').read_text()
        st = re.search(r'struct nxr_grass_params\n\{\n(.*?)\n\};', mod, re.S)[1]
        fields = re.findall(r'^\s*(uint|float) (\w+);', st, re.M)
        self.assertEqual([n for _, n in fields], ['mode', 'shift_hi', 'shift_lo', 'up_y', 'height', 'density', 'reach', 'frame', 'wind', 'ao', 'layer', 'tex'])
        self.assertEqual([t for t, _ in fields], ['uint'] + ['float'] * 10 + ['uint'])
        from core import nxn
        h = nxn.NXN / 'dm/gfx/nvn/nvn_remix_grass.h'
        if h.is_file() and 'uint32_t tex; } nxr_grass_params' in h.read_text():
            self.assertIn('typedef struct { uint32_t mode; float shift_hi, shift_lo, up_y, height, density, reach, frame, wind, ao, layer; uint32_t tex; } nxr_grass_params;', h.read_text())
        # nxr_grass is its derivatives and nxr_grass_at; nxr_grass2 (two layers) takes both layers' derivatives ahead of its choice
        self.assertIn('static inline nxr_grass_hit nxr_grass(constant nxr_grass_params& g, float2 uv, float aspect, float4 frag, float weight, texture2d<float> albedo)\n{\n'
                      '    return nxr_grass_at(g, uv, dfdx(uv), dfdy(uv), dfdy(frag.w), aspect, frag, weight, albedo);\n}\n', mod)
        two = mod[mod.index('static inline nxr_grass_hit nxr_grass2('):]
        self.assertLess(two.index('dfdy(frag.w)'), two.index('if (')); self.assertNotIn('dfd', two[two.index('if ('):])
        fn = mod[mod.index('static inline nxr_grass_hit nxr_grass_at('):]
        self.assertNotIn('dfd', fn[:fn.index('\n}\n')])
        early = fn[:fn.index('if (g.mode == 0u) return o;')]
        self.assertIn('o.kill = false;', early); self.assertNotIn('.sample(', early); self.assertFalse([l for l in mod.splitlines() if 'discard_fragment' in l.split('//')[0]])    # the caller discards
        alb = mod[mod.index('static inline float3 nxr_grass_albedo('):]
        self.assertIn('    if (hit.mode == 0u) return albedo;\n', alb[:alb.index('}')])

    def test_env_pbr_explicit_define_wins(self):
        """An explicit define wins over the recipe's knob."""
        text, _ = patchers.apply(fixtures.env_gbuffer(), 'env', 'env_pbr', defines={'NXR_POM_SCALE': '0.05'}, **self.POM)
        self.assertIn('// nxr:module env_pbr_sample\n#define NXR_POM_SCALE 0.05\n#define NXR_POM_STEPS 16\n', text)

    def test_env_pbr_pom_lod(self):
        """pom_lod [near, mid, far] (+ shadow end) reaches the module as NXR_POM_LOD_* defines; absent, the module's defaults
        (on); false, NXR_POM_LOD_FAR 0 (off). The far test returns before the module's first texture sample in the march."""
        text, _ = patchers.apply(fixtures.env_gbuffer(), 'env', 'env_pbr', pom_lod=[5, 10, 15], **self.POM)
        self.assertIn('#define NXR_POM_LOD_FAR 15.0\n#define NXR_POM_LOD_MID 10.0\n#define NXR_POM_LOD_NEAR 5.0\n', text)
        self.assertNotIn('#define NXR_POM_LOD_SHADOW 1', text)
        self.assertIn('#define NXR_POM_LOD_SHADOW 8.0\n', patchers.apply(fixtures.env_gbuffer(), 'env', 'env_pbr', pom_lod=[5, 10, 15, 8], **self.POM)[0])
        self.assertIn('#define NXR_POM_LOD_FAR 0.0\n', patchers.apply(fixtures.env_gbuffer(), 'env', 'env_pbr', pom_lod=False, **self.POM)[0])
        plain = patchers.apply(fixtures.env_gbuffer(), 'env', 'env_pbr', **self.POM)[0]
        self.assertNotIn('// nxr:module env_pbr_sample\n#define NXR_POM_LOD_', plain); self.assertNotIn('#define NXR_POM_LOD_FAR 0.0', plain)
        for bad in ([10, 5, 15], [5, 10], [5, 10, 15, 2], [-1, 10, 15]):
            with self.assertRaises(patchers.PatchError): patchers.apply(fixtures.env_gbuffer(), 'env', 'env_pbr', pom_lod=bad, **self.POM)
        module = (REPO / 'core/shaders/env_pbr_sample.metal').read_text()
        for k, v in (('NEAR', '6.0'), ('MID', '12.0'), ('FAR', '18.0'), ('LAYERS', '4')):
            self.assertRegex(module, rf'#ifndef NXR_POM_LOD_{k}\n#define NXR_POM_LOD_{k} {re.escape(v)} ')
        fn = module[module.index('static inline float4 nxr_env_pom(texture2d<float> normal_map, float2 uv, float4 frag, float3 light)'):]
        self.assertLess(fn.index('dist >= float(NXR_POM_LOD_FAR)) return off;'), fn.index('.sample('))

    @staticmethod
    def body_of(text):
        """Everything from the body's signature on: the part of a patched shader that is not the module."""
        return text[text.index('main0_out dm_body_main0('):]

    def test_pure_expr(self):
        m = Msl(fixtures.env_gbuffer(warped=True))
        self.assertEqual(m.pure_expr('float2(_55, _57)'), 'float2((in.m_39.x), (in.m_39.y))')
        self.assertEqual(m.pure_expr('_423.x'), '(float2((in.m_39.y), (in.m_39.x))).x')
        self.assertIsNone(m.pure_expr('_421'))            # built from a texture fetch
        self.assertIsNone(m.pure_expr('_9999'))           # not a local of this body
        self.assertIsNone(Msl(fixtures.char_light()).pure_expr('_2400'))   # assigned twice

    def test_stock_statements_untouched(self):
        """A patch only adds lines: every stock line survives, in order (entry signatures and body calls gain a parameter)."""
        for fx, args in ((fixtures.composite(), ('gtao', 'scene_ao', {'scene': 'fp_t_tcb_C'})), (fixtures.char_light(), ('npr', 'char_npr', {'ramp': 'fp_t_tcb_A', 'depth': 'fp_t_tcb_E'})),
                         (fixtures.env_gbuffer(), ('env', 'env_pbr', self.POM)), (fixtures.env_gbuffer(normal_first=True), ('env', 'env_pbr', self.POM))):
            text, _ = patchers.apply(fx, args[0], args[1], **args[2])
            it = iter(text.split('\n'))
            for line in fx.split('\n'):
                if 'dm_body_main0(' in line or line.startswith('fragment '): continue
                self.assertTrue(any(line == got for got in it), line)


@unittest.skipUnless(HAVE_METAL, 'no Metal compiler')
class Compiles(unittest.TestCase):
    def check(self, text): self.assertEqual(apply_mod.metal_check(text), '')

    def test_fixtures_stock(self):
        for f in (fixtures.composite, fixtures.char_light, fixtures.env_gbuffer): self.check(f())

    def test_patched_fixtures(self):
        t, _ = patchers.apply(fixtures.composite(), 'agx', 'filmic_to_agx', defines={'NXR_AGX_SATURATION': '1.2'})
        t, _ = patchers.apply(t, 'gtao', 'scene_ao', scene='fp_t_tcb_C')
        self.check(t)
        self.check(patchers.apply(fixtures.char_light(), 'npr', 'char_npr', ramp='fp_t_tcb_A', depth='fp_t_tcb_E', spec_mask=('fp_t_tcb_10', 'w'), defines={'NXR_NPR_SPEC_STRENGTH': '0.3'})[0])
        self.check(patchers.apply(fixtures.env_gbuffer(), 'env', 'env_pbr', normal='fp_t_tcb_C', spec='fp_t_tcb_A', gloss_channel='x')[0])

    def test_pom_compiles(self):
        """Parallax occlusion mapping: every shape of the patched fixture, and the module's functions called directly with
        the switches a recipe can set (off, no self-shadow, no refinement, most and fewest layers)."""
        pom = Patchers.POM
        for fx in (fixtures.env_gbuffer(), fixtures.env_gbuffer(normal_first=True), fixtures.env_gbuffer(warped=True)):
            self.check(patchers.apply(fx, 'env', 'env_pbr', **pom)[0])
        self.check(patchers.apply(fixtures.env_gbuffer(), 'env', 'env_pbr', **{**pom, 'pom_scale': 0.06, 'pom_steps': 8})[0])
        self.check(patchers.apply(fixtures.env_gbuffer(), 'env', 'env_pbr', **{**pom, 'pom_scale': 0})[0])
        use = ('\nfragment float4 main0(float4 p [[position]], texture2d<float> n [[texture(2)]], texture2d<float> r [[texture(3)]])\n{\n'
               '    float2 uv = p.xy * 0.01;\n    float4 pom = nxr_env_pom(n, uv, p);\n    float2 gx = dfdx(uv), gy = dfdy(uv);\n'
               '    float2 at = nxr_pom_shift(uv, gx, gy, pom);\n'
               '    return float4(nxr_env_normal(float2(0.5), n, at, gx, gy), nxr_env_gloss(0.5, r, at, gx, gy), pom.z);\n}\n')
        lit = use.replace('nxr_env_pom(n, uv, p)', 'nxr_env_pom(n, uv, p, nxr_pom_light_view(float3(0.4, 0.5, 0.75), p, p.yzwx, p.zwxy))')
        for defines in ({}, {'NXR_POM_VIEW_EXACT': '0'}, {'NXR_POM_VIEWPORT': 'float2(1920.0, 1080.0)', 'NXR_POM_TAN_HALF_FOV_Y': '0.364'}):
            self.check('#include <metal_stdlib>\nusing namespace metal;\n' + patchers.module_text('env_pbr_sample.metal', defines) + lit)
        for defines in ({}, {'NXR_POM_SCALE': '0.0'}, {'NXR_POM_VIEW_EXACT': '0'}, {'NXR_POM_SHADOW_STRENGTH': '0.0', 'NXR_POM_REFINE': '0'}, {'NXR_POM_STEPS': '32', 'NXR_POM_SHADOW_STEPS': '8'},
                        {'NXR_POM_STEPS': '2', 'NXR_POM_MIN_COS': '0.3', 'NXR_POM_LIGHT_TS': 'float3(0.5, 0.2, 0.84)', 'NXR_ENV_NORMAL_FLIP_Y': '1'},
                        {'NXR_POM_LOD_FAR': '0.0'}, {'NXR_POM_LOD_NEAR': '8.0', 'NXR_POM_LOD_MID': '8.0', 'NXR_POM_LOD_FAR': '8.0', 'NXR_POM_LOD_SHADOW': '8.0', 'NXR_POM_LOD_LAYERS': '2'}):
            self.check('#include <metal_stdlib>\nusing namespace metal;\n' + patchers.module_text('env_pbr_sample.metal', defines) + use)

    def test_shell_grass_compiles(self):
        """The hook on an albedo, and on terrain layers: two (nxr_grass2), two under a far texture, one (nxr_grass)."""
        self.check(patchers.apply(fixtures.env_gbuffer(), 'env', 'env_pbr', **Patchers.POM, grass=True, grass_light=[2, 'y'])[0])
        for f in (fixtures.terrain_gbuffer(), fixtures.terrain_gbuffer(far=True), fixtures.terrain_gbuffer(lands=1), fixtures.terrain_gbuffer(branch=True), fixtures.terrain_gbuffer(mixed=True)):
            self.check(f)
        for fx, kw in ((fixtures.terrain_gbuffer(), Patchers.TERRAIN), (fixtures.terrain_gbuffer(far=True), Patchers.TERRAIN),
                       (fixtures.terrain_gbuffer(far=True), {'normal': 'fp_t_tcb_8', 'land0': 'fp_t_tcb_A'})):
            text, rep = patchers.apply(fx, 'env', 'env_pbr', **kw, grass=True, grass_light=[2, 'y'])
            self.assertTrue(rep['grass_terrain']); self.check(text)

    def test_modules_alone_and_switched_off(self):
        for name, defines in (('agx_hdr.metal', {'NXR_AGX_MIX': '0.0'}), ('gtao.metal', {'NXR_GTAO_STRENGTH': '0.0', 'NXR_DEPTH_FORWARD_Z': '1'}),
                              ('char_npr_upgrade.metal', {'NXR_DEPTH_FORWARD_Z': '1'}), ('env_pbr_sample.metal', {'NXR_ENV_NORMAL_FLIP_Y': '1', 'NXR_ENV_STOCK_IS_ROUGHNESS': '1'})):
            self.check('#include <metal_stdlib>\nusing namespace metal;\n' + patchers.module_text(name, defines) + '\nfragment float4 main0() { return float4(0.0); }\n')


class ColourMath(unittest.TestCase):
    def test_black_stays_black(self):
        self.assertEqual(reference.agx((0.0, 0.0, 0.0)), (0.0, 0.0, 0.0))

    def test_default_exposure_matches_stock_mid_grey(self):
        self.assertAlmostEqual(reference.agx((0.18,) * 3)[1], reference.hable_display(0.18), delta=0.002)
        self.assertAlmostEqual(reference.solve_exposure(reference.hable_display(0.18)), 0.53, delta=0.01)

    def test_monotonic_and_bounded(self):
        prev = -1.0
        for i in range(200):
            v = reference.agx((i * 0.1,) * 3)[1]
            self.assertGreaterEqual(v, prev); self.assertLessEqual(v, 1.0); prev = v

    def test_less_shadow_lift_than_hable(self):
        """The haze: the stock curve puts a deep shadow (1% scene) four times brighter than AgX does."""
        self.assertLess(reference.agx((0.01,) * 3)[1] * 3, reference.hable_display(0.01))


class PomMath(unittest.TestCase):
    """The parallax module's geometry, through its Python mirror (core/shaders/reference.py), against a camera that is known."""

    @staticmethod
    def plane(tilt, spin, fov=45.0, size=(1920, 1080), tile=2.0, dist=10.0):
        """A textured plane `dist` in front of a pinhole camera, leaning back by `tilt` degrees, its uv axes turned by `spin`.
        → at(x, y) → (uv, gl_FragCoord.w, true tangent-space view direction) for a pixel."""
        def dot(a, b): return sum(x * y for x, y in zip(a, b))
        def cross(a, b): return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])
        f = size[1] / 2 / math.tan(math.radians(fov) / 2)
        t, sp = math.radians(tilt), math.radians(spin)
        n = (0.0, math.sin(t), -math.cos(t))
        t0 = (1.0, 0.0, 0.0); b0 = cross(n, t0)
        tu = tuple(math.cos(sp) * a + math.sin(sp) * b for a, b in zip(t0, b0)); tv = cross(n, tu)

        def at(x, y):
            d = ((x - size[0] / 2) / f, -(y - size[1] / 2) / f, 1.0)
            k = dist * n[2] / dot(d, n)
            pos = tuple(c * k for c in d); rel = (pos[0], pos[1], pos[2] - dist)
            ln = math.sqrt(dot(pos, pos)); v = tuple(-c / ln for c in pos)
            return (dot(rel, tu) / tile, dot(rel, tv) / tile), 1.0 / pos[2], (dot(v, tu), dot(v, tv), abs(dot(v, n)))
        return at

    def view(self, at, x, y, **kw):
        (uv, w, true), (ux, wx, _), (uy, wy, _) = at(x, y), at(x + 1, y), at(x, y + 1)
        dx, dy = (ux[0] - uv[0], ux[1] - uv[1]), (uy[0] - uv[0], uy[1] - uv[1])
        got = reference.pom_view(dx, dy, (wx - w, wy - w), **kw)
        err = math.degrees(math.acos(max(-1.0, min(1.0, sum(a * b for a, b in zip(got, true))))))
        return got, true, err, dx, dy

    def test_view_direction_on_the_camera_axis(self):
        """At the centre of the frame the direction rebuilt from derivatives is the true one, for any tilt and any turn of
        the uv axes: the sign (which side the eye is on) and the angle both hold."""
        for tilt in (0, 10, 30, 50, 65, 75):
            for spin in (0, 37, 90, 200, 315):
                got, true, err, _, _ = self.view(self.plane(tilt, spin), 960, 540, min_cos=0.0)
                self.assertLess(err, 0.2, (tilt, spin, got, true))
                self.assertAlmostEqual(sum(c * c for c in got), 1.0, places=6)

    def test_view_direction_off_axis_is_an_approximation(self):
        """Away from the centre the derivatives give the surface's lean against the camera's axis, not against the pixel's
        own ray, so the result is off by about the angle between the two. On a floor seen at 60 to 70 degrees that stays
        under 10 degrees over the whole frame, and the uv offset it leads to is within 0.75 x scale x depth of the true one
        (which is 1.2 to 5.5 there). A wall that faces the camera reads as head-on right out to the corner, where the true
        ray is about 34 degrees off: it gets no parallax at all where it should get a little."""
        def reach(v): return v[0] / max(v[2], 0.18), v[1] / max(v[2], 0.18)                   # uv offset per unit of scale x depth
        for tilt in (60, 70):
            for px in ((100, 300), (1800, 300), (100, 1000), (1800, 1000), (500, 540), (1400, 800)):
                got, true, err, _, _ = self.view(self.plane(tilt, 0), *px, min_cos=0.0)
                self.assertLess(err, 10.0, (tilt, px))
                self.assertLess(math.dist(reach(got), reach(true)), 0.75, (tilt, px))
                self.assertGreater(math.hypot(*reach(true)), 1.1)
        got, true, err, _, _ = self.view(self.plane(0, 0), 1800, 300, min_cos=0.0)
        self.assertAlmostEqual(got[2], 1.0, places=4); self.assertTrue(30.0 < err < 37.0, err)
        self.assertLess(math.hypot(*reach(true)), 0.75)

    def test_grazing_angle_is_clamped_not_faded(self):
        """Past NXR_POM_MIN_COS the angle stops steepening: the relief keeps its full depth, and the ray's reach is bounded."""
        got, true, _, _, _ = self.view(self.plane(86, 0), 960, 540)
        self.assertLess(true[2], 0.1); self.assertAlmostEqual(got[2], 0.18, places=6)
        r = reference.pom_trace(lambda u, v: 0.0, (0.0, 0.0), got, shadow_strength=0.0)
        self.assertAlmostEqual(r['hit'], 1.0, places=6)                                   # the bottom is still reached
        self.assertLess(math.hypot(*r['duv']), 5.5 * 0.035)
        self.assertIsNone(reference.pom_view((0.0, 0.0), (0.0, 0.0), (0.0, 0.0)))            # no footprint: the shader keeps the stock samples
        self.assertIsNone(reference.pom_view((0.01, 0.0), (0.02, 0.0), (0.0, 0.0)))          # degenerate footprint
        self.assertEqual(reference.pom_view((0.01, 0.0), (0.0, 0.02), (0.0, 0.0))[:2], (0.0, 0.0))   # no depth gradient (orthographic): no offset

    def exact(self, at, x, y, fov=45.0, size=(1920, 1080), **kw):
        """pom_view_exact for pixel (x, y) of plane `at` → (its result, the true uv span over the full depth, dx, dy)."""
        (uv, w, true), (ux, wx, _), (uy, wy, _) = at(x, y), at(x + 1, y), at(x, y + 1)
        dx, dy = (ux[0] - uv[0], ux[1] - uv[1]), (uy[0] - uv[0], uy[1] - uv[1])
        got = reference.pom_view_exact((x, y, w), (wx - w, wy - w), dx, dy, viewport=size,
                                       tan_half_fov_y=math.tan(math.radians(fov) / 2), min_cos=0.0, max_reach=1e9, **kw)
        return got, (-true[0] / true[2] * 0.035, -true[1] / true[2] * 0.035), true, dx, dy

    def test_exact_view_matches_the_true_ray_everywhere(self):
        """With the camera known, the ray rebuilt from gl_FragCoord is the pixel's own: right across the frame, for floors,
        tilted planes and a wall that faces the camera, where the footprint alone reads head-on at the corner (34 degrees off)."""
        for tilt in (0, 20, 45, 60, 70):
            for spin in (0, 37, 200):
                at = self.plane(tilt, spin)
                for px in ((960, 540), (100, 60), (1800, 300), (100, 1000), (1810, 1020), (500, 540)):
                    if at(*px)[1] <= 0.0: continue                                             # above a floor's horizon
                    got, true_span, true, _, _ = self.exact(at, *px)
                    self.assertAlmostEqual(got['cos'], true[2], delta=2e-3, msg=(tilt, spin, px))
                    tol = 0.01 * max(math.hypot(*true_span), 0.035)
                    self.assertLess(math.dist(got['span'], true_span), tol, (tilt, spin, px, got['span'], true_span))
        got, true_span, _, _, _ = self.exact(self.plane(0, 0), 1800, 300)
        legacy = self.view(self.plane(0, 0), 1800, 300, min_cos=0.0)[0]
        self.assertAlmostEqual(legacy[2], 1.0, places=4)                                      # the footprint alone: no parallax there
        self.assertGreater(math.hypot(*got['span']), 0.5 * 0.035)                            # the pixel's ray: about 0.6 x scale of it

    def test_exact_view_follows_the_field_of_view(self):
        """A wrong field of view costs only the error in the ray's angle: 40 degrees taken as 45 stays within a fifth of the
        offset at the frame's corner, where leaving the camera out (the footprint estimate) misses all of it."""
        at = self.plane(0, 0, fov=40.0)
        right, true_span, _, _, _ = self.exact(at, 1800, 300, fov=40.0)
        wrong, _, _, _, _ = self.exact(at, 1800, 300, fov=45.0)
        self.assertLess(math.dist(right['span'], true_span), 1e-4)
        self.assertLess(math.dist(wrong['span'], true_span), 0.2 * math.hypot(*true_span))

    def test_exact_light_in_view_space(self):
        """The sun in view space becomes the uv the light ray travels per unit of depth: its side of the surface and its slope.
        Behind the surface it gives no self-shadow."""
        at = self.plane(60, 25)
        def gl(v): return (v[0], v[1], -v[2])                                                  # the test camera looks down +z, GL's down -z
        n = (0.0, math.sin(math.radians(60)), -math.cos(math.radians(60)))                     # the plane's normal, towards the camera
        for light in ((0.3, 0.8, -0.52), (-0.6, 0.6, -0.53), n):
            ln = math.sqrt(sum(c * c for c in light)); l = tuple(c / ln for c in light)
            got, _, _, _, _ = self.exact(at, 700, 400, light=gl(l))
            lz = sum(a * b for a, b in zip(l, n))
            self.assertAlmostEqual(got['lz'], lz, places=3)
            # the true light span: its tangential part over its height, in uv (tile 2, axes tu / tv as plane() builds them)
            t, sp = math.radians(60), math.radians(25)
            t0 = (1.0, 0.0, 0.0); b0 = (n[1] * t0[2] - n[2] * t0[1], n[2] * t0[0] - n[0] * t0[2], n[0] * t0[1] - n[1] * t0[0])
            tu = tuple(math.cos(sp) * a + math.sin(sp) * b for a, b in zip(t0, b0))
            tv = (n[1] * tu[2] - n[2] * tu[1], n[2] * tu[0] - n[0] * tu[2], n[0] * tu[1] - n[1] * tu[0])
            want = (sum(a * b for a, b in zip(l, tu)) / max(lz, 0.2) * 0.035, sum(a * b for a, b in zip(l, tv)) / max(lz, 0.2) * 0.035)
            self.assertLess(math.dist(got['lspan'], want), 1e-3 * 0.035 + 1e-3 * math.hypot(*want), (light, got['lspan'], want))
        got, _, _, _, _ = self.exact(at, 700, 400, light=gl(tuple(-c for c in n)))
        self.assertLess(got['lz'], 0.0)
        def groove(u, v): return 0.0 if 0.40 <= u % 1.0 < 0.50 else 1.0
        self.assertEqual(reference.pom_trace(groove, (0.41, 0.2), None, scale=0.035, exact=got)['shadow'], 1.0)

    def test_grazing_and_distant_relief_fades_out(self):
        """The sideways reach is capped at NXR_POM_MAX_REACH per unit of depth (no smears along the view), the relief fades
        between NXR_POM_FADE_COS, and with the height map's mip level between NXR_POM_FADE_LOD: far floors get none."""
        at = self.plane(80, 0)
        (uv, w, true), (ux, wx, _), (uy, wy, _) = at(960, 540), at(961, 540), at(960, 541)
        dx, dy = (ux[0] - uv[0], ux[1] - uv[1]), (uy[0] - uv[0], uy[1] - uv[1])
        capped = reference.pom_view_exact((960, 540, w), (wx - w, wy - w), dx, dy, viewport=(1920, 1080), tan_half_fov_y=math.tan(math.radians(22.5)))
        self.assertAlmostEqual(math.hypot(*capped['span']) / (1.5 * 0.035), 1.0, delta=0.01)   # (a one-pixel difference at 80 degrees)
        self.assertAlmostEqual(capped['cos'], true[2], places=3)
        self.assertEqual(reference.pom_fade(0.1, dx, dy, (16, 16)), 0.0)                       # grazing: none
        self.assertEqual(reference.pom_fade(0.6, (1 / 64, 0.0), (0.0, 1 / 64), (64, 64)), 1.0)    # facing, one texel a pixel: all
        self.assertAlmostEqual(reference.pom_fade(0.3, (1 / 64, 0.0), (0.0, 1 / 64), (64, 64)), 0.5, places=6)
        self.assertAlmostEqual(reference.pom_fade(1.0, (8 / 64, 0.0), (0.0, 1 / 64), (64, 64)), 0.5, places=6)   # 8 texels a pixel: mip 3
        self.assertEqual(reference.pom_fade(1.0, (16 / 64, 0.0), (0.0, 1 / 64), (64, 64)), 0.0)
        half = reference.pom_trace(lambda u, v: 0.0, (0.5, 0.5), None, exact=capped, fade=0.5)
        full = reference.pom_trace(lambda u, v: 0.0, (0.5, 0.5), None, exact=capped)
        self.assertAlmostEqual(math.hypot(*half['duv']), 0.5 * math.hypot(*full['duv']), places=9)

    def test_distance_lod(self):
        """Up to near nothing changes; layers fall linearly to 4 by mid; the relief fades out from mid to far with no step;
        past far there is no parallax. gl_FragCoord.w is 1 / view depth in centimetres (FE3H)."""
        w = lambda m: 1.0 / (m * 100.0)
        near = reference.pom_lod(w(3.0))
        self.assertAlmostEqual(near.pop('dist'), 3.0, places=9); self.assertEqual(near, {'t': 0.0, 'relief': 1.0, 'shadow': 1.0})
        self.assertEqual([reference.pom_layers(c, 16, reference.pom_lod(w(5.9))['t']) for c in (1.0, 0.5, 0.18)], [8, 12, 15])
        self.assertEqual([reference.pom_layers(c, 16, reference.pom_lod(w(9.0))['t']) for c in (1.0, 0.18)], [6, 10])
        self.assertEqual([reference.pom_layers(c, 16, reference.pom_lod(w(m))['t']) for c in (1.0, 0.18) for m in (12.0, 16.0)], [4, 4, 4, 4])
        self.assertEqual(reference.pom_layers(1.0, 4, 1.0, 8), 2)                                  # never more than the view angle asks for
        mid = reference.pom_lod(w(12.0))
        self.assertEqual((mid['relief'], mid['shadow']), (1.0, 0.0))
        self.assertAlmostEqual(reference.pom_lod(w(15.0))['relief'], 0.5, places=6)
        prev = 1.0
        for i in range(1, 600):                                                                     # smooth to zero: no pop line
            r = reference.pom_lod(w(12.0 + i * 0.01))
            self.assertLessEqual(r['relief'], prev); self.assertLess(prev - r['relief'], 0.005); prev = r['relief']
        self.assertLess(prev, 1e-4)
        self.assertIsNone(reference.pom_lod(w(18.0))); self.assertIsNone(reference.pom_lod(w(40.0)))
        self.assertEqual(reference.pom_lod(w(40.0), lod=(6.0, 12.0, 0.0))['relief'], 1.0)          # far 0: no LOD

    def test_layers_adapt_to_the_view_angle(self):
        self.assertEqual((reference.pom_layers(1.0), reference.pom_layers(0.18), reference.pom_layers(0.5)), (8, 15, 12))
        self.assertEqual((reference.pom_layers(1.0, 8), reference.pom_layers(0.0, 8)), (4, 8))
        self.assertEqual((reference.pom_layers(0.0, 100), reference.pom_layers(1.0, 1)), (32, 2))
        for cos_t in (1.0, 0.7, 0.4, 0.18):          # most height lookups a pixel: the start, the layers, the bisections, the shadow
            view = (math.sqrt(1 - cos_t * cos_t), 0.0, cos_t)
            r = reference.pom_trace(lambda u, v: 0.0, (0.3, 0.3), view)
            self.assertLessEqual(r['samples'], 1 + 16 + 2 + 4)

    def test_ray_meets_a_level_floor_where_it_should(self):
        """A surface at constant depth c is met at exactly c, and the uv moves away from the eye by c * tan(angle) * scale."""
        for cos_t in (1.0, 0.8, 0.5, 0.25):
            sin_t = math.sqrt(1 - cos_t * cos_t)
            for depth in (0.0, 0.2, 0.55, 1.0):
                r = reference.pom_trace(lambda u, v: 1.0 - depth, (0.5, 0.5), (0.6 * sin_t, 0.8 * sin_t, cos_t), scale=0.04)
                self.assertAlmostEqual(r['hit'], depth, places=5)
                self.assertAlmostEqual(r['duv'][0], -0.6 * sin_t / cos_t * 0.04 * depth, places=6)
                self.assertAlmostEqual(r['duv'][1], -0.8 * sin_t / cos_t * 0.04 * depth, places=6)
                self.assertEqual(r['shadow'], 1.0)                                         # nothing stands above a level floor
        self.assertEqual(reference.pom_trace(lambda u, v: 1.0, (0.5, 0.5), (0.9, 0.0, 0.436))['duv'], (0.0, 0.0))   # height 1 = the top: no offset

    def test_ray_stops_at_a_wall_and_refinement_finds_it(self):
        """A groove with vertical walls: looking across it, the ray meets the far wall, not the groove's floor behind it."""
        def groove(u, v): return 0.0 if 0.40 <= u % 1.0 < 0.50 else 1.0                    # depth 1 for u in [0.40, 0.50)
        view = (0.8, 0.0, 0.6)                                                             # eye towards +u: the ray travels towards -u
        r = reference.pom_trace(groove, (0.45, 0.2), view, scale=0.1, steps=16, shadow_strength=0.0)
        hit_u = 0.45 + r['duv'][0]
        self.assertLess(abs(hit_u - 0.40), 0.004)                                          # at the wall (u = 0.40), within a refined layer
        self.assertAlmostEqual(r['hit'], (0.45 - 0.40) / (0.8 / 0.6 * 0.1), delta=0.03)   # as deep as the wall is far
        layer_uv = 0.8 / 0.6 * 0.1 / reference.pom_layers(0.6)                              # uv covered by one layer: the error without refinement
        coarse = reference.pom_trace(groove, (0.45, 0.2), view, scale=0.1, steps=16, refine=0, shadow_strength=0.0)
        self.assertLess(abs(0.45 + coarse['duv'][0] - 0.40), layer_uv)
        self.assertLess(abs(hit_u - 0.40), layer_uv / 2)
        self.assertEqual(reference.pom_trace(groove, (0.7, 0.2), view, scale=0.1)['duv'], (0.0, 0.0))   # on top of the surface: untouched

    def test_self_shadow_is_soft_and_bounded(self):
        def groove(u, v): return 0.0 if 0.40 <= u % 1.0 < 0.50 else 1.0
        head_on = (0.0, 0.0, 1.0)
        lit = reference.pom_trace(groove, (0.41, 0.2), head_on, scale=0.1, light=(-0.5, 0.0, 0.5))      # light comes from -u ...
        dark = reference.pom_trace(groove, (0.41, 0.2), head_on, scale=0.1, light=(0.5, 0.0, 0.5))      # ... or from +u
        self.assertEqual((lit['hit'], dark['hit']), (1.0, 1.0))
        self.assertAlmostEqual(lit['shadow'], 1.0 - 0.35, places=6)      # beside the wall the light comes over: fully shadowed, by the strength and no more
        self.assertEqual(dark['shadow'], 1.0)                             # the same spot lit along the groove's open side
        self.assertEqual(reference.pom_trace(groove, (0.41, 0.2), head_on, scale=0.1, light=(-0.5, 0.0, 0.5), shadow_strength=0.0)['shadow'], 1.0)
        # a low step towards the light stands 0.05 over the light ray at its first sample: part shadow, 0.05 * 0.875 / 0.25 of the strength
        step = reference.pom_trace(lambda u, v: 0.2 if u < 0.22 else 0.45, (0.2, 0.0), head_on, scale=0.5, light=(0.3, 0.0, 0.954))
        self.assertAlmostEqual(step['hit'], 0.8, places=6); self.assertAlmostEqual(step['shadow'], 1.0 - 0.35 * 0.175, places=3)
        slope = reference.pom_trace(lambda u, v: min(max(u, 0.0), 1.0), (0.2, 0.0), head_on, scale=0.5, light=(0.3, 0.0, 0.954))
        self.assertEqual(slope['shadow'], 1.0)                            # a gentle slope never rises over the light ray

    def test_offset_carries_to_another_uv_set(self):
        """The offset leaves the shader in pixels. Applied along the albedo uv's own derivatives it is the ray's uv offset
        again; along a second uv set of the same surface (here the first, swapped and tiled 3x) it is that offset in that set."""
        at = self.plane(60, 25)
        got, _, _, dx, dy = self.view(at, 700, 400)
        r = reference.pom_trace(lambda u, v: 0.3, at(700, 400)[0], got)
        px = reference.pom_pixels(r['duv'], dx, dy)
        back = (dx[0] * px[0] + dy[0] * px[1], dx[1] * px[0] + dy[1] * px[1])
        self.assertAlmostEqual(back[0], r['duv'][0], places=9); self.assertAlmostEqual(back[1], r['duv'][1], places=9)
        dx2, dy2 = (3 * dx[1], 3 * dx[0]), (3 * dy[1], 3 * dy[0])
        other = (dx2[0] * px[0] + dy2[0] * px[1], dx2[1] * px[0] + dy2[1] * px[1])
        self.assertAlmostEqual(other[0], 3 * r['duv'][1], places=9); self.assertAlmostEqual(other[1], 3 * r['duv'][0], places=9)

    def test_non_square_texture(self):
        """A 2:1 texture on square texels has a uv footprint twice as tall as wide when seen head-on. With the texture's
        aspect that reads as head-on; without it, as a 60 degree tilt."""
        dx, dy, gw = (0.001, 0.0), (0.0, 0.002), (0.0, 1e-6)
        self.assertAlmostEqual(reference.pom_view(dx, dy, gw, aspect=0.5)[2], 1.0, places=6)
        self.assertAlmostEqual(reference.pom_view(dx, dy, gw, aspect=1.0)[2], 0.5, places=6)

    def test_recipe_and_module_agree_on_the_knobs(self):
        """pom_scale and pom_steps are in the recipe's env_pbr patch and reach the shader as defines. The module keeps its own defaults;
        the FE3H recipe's scale is the value tuned on the live Stable frame (docs/phase2.md)."""
        patch = next(p for p in json.loads((REPO / 'recipes/fire-emblem-three-houses/shader_patches.json').read_text())['patches'] if p['id'] == 'env_pbr')
        self.assertEqual((patch['params']['pom_scale'], patch['params']['pom_steps'], patch['members']['albedo']), (0.015, 16, 'sStage0'))
        module = (REPO / 'core/shaders/env_pbr_sample.metal').read_text()
        self.assertRegex(module, r'#ifndef NXR_POM_SCALE\n#define NXR_POM_SCALE 0\.035 ')
        self.assertRegex(module, r'#ifndef NXR_POM_STEPS\n#define NXR_POM_STEPS 16 ')
        self.assertRegex(module, r'#define NXR_POM_FLAT 0\.99 ')
        import inspect
        sig = inspect.signature(reference.pom_trace).parameters
        self.assertEqual((sig['scale'].default, sig['steps'].default, sig['refine'].default, sig['shadow_strength'].default), (0.035, 16, 2, 0.35))
        text, _ = patchers.apply(fixtures.env_gbuffer(), 'env_pbr', patch['patcher'], normal='fp_t_tcb_C', spec='fp_t_tcb_A', albedo='fp_t_tcb_8', **patch['params'])
        self.assertIn('#define NXR_POM_SCALE 0.015\n#define NXR_POM_STEPS 16\n', text)
        self.assertEqual((patch['params']['viewport'], patch['params']['view_matrix'], patch['defines']['NXR_POM_TAN_HALF_FOV_Y']), ([3840, 2160], 'mWV', '0.36397'))


class Classifier(unittest.TestCase):
    RULES = {'default': 'UNCLASSIFIED', 'roles': {}, 'rules': [
        {'role': 'CHAR_CEL', 'sub': 'gbuffer', 'when': {'family': ['PBB'], 'features_any': ['IndexedRamp'], 'features_all': ['GBuffer']}},
        {'role': 'ENV_WORLD', 'when': {'family': ['PBB']}},
        {'role': 'UI_2D', 'when': {'source_regex': '^main#BNSH'}},
        {'role': 'POST_PRE_UI', 'when': {'names_any': ['smplScene'], 'stage': ['ps']}}]}

    def fact(self, **kw):
        return {'key': 'k', 'stage': 'ps', 'source': '/DATA1.bin#1#GLSLC@0x0', 'technique': None, 'features': [], 'samplers': {}, 'uniforms': {}, **kw}

    def test_first_match_wins(self):
        s = {'a': self.fact(technique='PBB-ArGbIra6ln', features=['GBuffer', 'IndexedRamp']), 'b': self.fact(technique='PBB-GbNPt', features=['GBuffer']),
             'c': self.fact(source='main#BNSH@0x1#var0'), 'd': self.fact(samplers={'smplScene': 2}), 'e': self.fact(samplers={'smplScene': 2}, stage='vs'), 'f': self.fact()}
        r = classify.classify(s, self.RULES)
        self.assertEqual([r[k][0] for k in 'abcdef'], ['CHAR_CEL', 'ENV_WORLD', 'UI_2D', 'POST_PRE_UI', 'UNCLASSIFIED', 'UNCLASSIFIED'])
        self.assertEqual(r['a'][1], 'gbuffer')

    def test_fe3h_rules_and_roles_agree(self):
        rules = json.loads((REPO / 'recipes/fire-emblem-three-houses/classify_rules.json').read_text())
        roles = json.loads((REPO / 'recipes/fire-emblem-three-houses/shader_roles.json').read_text())
        for need in ('SHADOW_DEPTH', 'ENV_WORLD', 'CHAR_CEL', 'SKYBOX_FOG', 'POST_PRE_UI', 'UI_2D'):
            self.assertIn(need, rules['roles']); self.assertGreater(roles['roles'][need]['count'], 0)
        self.assertEqual(roles['roles']['UNCLASSIFIED']['count'], 0)
        self.assertEqual(roles['pass_dump_check']['conflicts'], [])
        self.assertEqual(roles['pass_dump_check']['composite_candidates'], ['1abcf3e67b889673'])
        self.assertEqual(sum(r['count'] for r in roles['roles'].values()), len(roles['shaders']))
        for s in roles['shaders'].values(): self.assertIn(s['role'], rules['roles'])


class KtglReflect(unittest.TestCase):
    def test_kt_gz_roundtrip(self):
        raw = bytes(range(256)) * 700                                   # 179,200 bytes: three chunks of 0x10000
        cs = 0x10000
        chunks = [raw[i:i + cs] for i in range(0, len(raw), cs)]
        packed = [struct.pack('<I', len(z)) + z for z in (zlib.compress(c) for c in chunks)]
        d = bytearray(struct.pack('<III', cs, len(chunks), len(raw)) + struct.pack(f'<{len(chunks)}I', *(len(p) for p in packed)))
        for p in packed:
            d += b'\0' * (-len(d) % 0x80); d += p
        self.assertEqual(ktgl_reflect.kt_gz(bytes(d)), raw)
        self.assertIsNone(ktgl_reflect.kt_gz(b'SPKG' + b'\0' * 60))

    def test_reflection_records(self):
        names = [b'GlobalsPS', b'fBloomWeight', b'smplScene', b'smplBloom']
        pool, offs = b'', []
        for n in names: offs.append(len(pool)); pool += n + b'\0'

        def rec(i, type_, block, off, binding):
            w = [0] * 41
            w[0], w[1], w[10], w[11], w[12], w[13], w[19] = offs[i], len(names[i]) + 1, type_, block, off, 1, binding
            return struct.pack('<41i', *w)
        blob = b'\x91\x68\x86\x19' + b'\0' * 60 + rec(1, 0x24, 0, 0x70, -1) + rec(2, 0x43, -1, -1, 2) + rec(3, 0x43, -1, -1, 4) + b'\0' * 16 + pool
        samplers, uniforms = ktgl_reflect.reflection(blob)
        self.assertEqual(samplers, {'smplScene': 2, 'smplBloom': 4})
        self.assertEqual(uniforms, {'fBloomWeight': (0, 0x70, 0x24, 1)})

    def test_texture_member(self):
        self.assertEqual([ktgl_reflect.texture_member(r) for r in (0, 1, 2, 4, 18)], ['fp_t_tcb_8', 'fp_t_tcb_A', 'fp_t_tcb_C', 'fp_t_tcb_10', 'fp_t_tcb_2C'])


class PassDump(unittest.TestCase):
    LINES = '''[pass] F1 P 10 c0 ser=16 fmt=71 1920x1080 ms1 lv0 sl0 load mtl=0x1
[pass] F1 P 10 c1 ser=26 fmt=90 1920x1080 ms1 lv0 sl0 load mtl=0x1
[pass] F1 P 10 c2 ser=36 fmt=70 1920x1080 ms1 lv0 sl0 load mtl=0x1
[pass] F1 P 10 d ser=6 fmt=260 1920x1080 clear
[pass] F1 j 10 draw-entry vs=aaaaaaaaaaaaaaaa_b fs=bbbbbbbbbbbbbbbb_b gs=- prim=5 count=3 instances=1 indexed=1 indirect=0 discard=0 feedback=0
[pass] F1 P 11 d ser=127 fmt=252 1024x1024 clear
[pass] F1 P 12 c0 ser=76 fmt=92 1920x1080 ms1 lv0 sl0 load mtl=0x1
[pass] F1 j 12 draw-entry vs=cccccccccccccccc_b fs=dddddddddddddddd_b gs=- prim=5 count=3 instances=1 indexed=0 indirect=0 discard=0 feedback=0
[pass] F1 P 13 c0 ser=2 fmt=71 1920x1080 ms1 lv0 sl0 load mtl=0x1
[pass] F1 P 13 d ser=6 fmt=260 1920x1080 load
[pass] F1 j 13 draw-entry vs=eeeeeeeeeeeeeeee_b fs=ffffffffffffffff_b gs=- prim=5 count=3 instances=1 indexed=0 indirect=0 discard=0 feedback=0
[pass] F1 P 14 c0 ser=2 fmt=70 1920x1080 ms1 lv0 sl0 load mtl=0x1
[pass] F1 P 14 d ser=6 fmt=260 1920x1080 load
[pass] F1 j 14 draw-entry vs=1111111111111111_b fs=2222222222222222_b gs=- prim=5 count=6 instances=1 indexed=0 indirect=0 discard=0 feedback=0
'''

    def test_kinds_and_composite(self):
        with tempfile.NamedTemporaryFile('w', suffix='.txt', delete=False) as f: f.write(self.LINES)
        try:
            p = passdump.parse(f.name)
        finally: os.unlink(f.name)
        fs = passdump.final_serial(p)
        self.assertEqual(fs, 2)
        self.assertEqual([x.kind(fs) for x in p.values()], ['gbuffer', 'depth_only', 'color', 'final', 'final'])
        self.assertEqual(p[11].size, (1024, 1024))
        self.assertEqual(passdump.first_final_pass(p)[1], [('eeeeeeeeeeeeeeee', 'ffffffffffffffff')])
        kinds, phase = passdump.shader_passes(p)
        self.assertEqual(dict(kinds['bbbbbbbbbbbbbbbb']), {'gbuffer': 1})
        self.assertEqual((phase['dddddddddddddddd'], phase['2222222222222222']), ('pre', 'post'))


class BinaryPatch(unittest.TestCase):
    def setUp(self):
        self.pb = load_patch_binary()
        self.img = bytearray(self.pb.SIZE)
        for table in self.pb.GROUPS.values():
            for off, (_, stock, _) in table.items(): self.img[off:off + len(stock) // 2] = bytes.fromhex(stock)

    def test_plan_apply_idempotent_revert(self):
        pb, img = self.pb, self.img
        stock = bytes(img)
        writes, problems = pb.plan(img, {'res4k': 'on', 'shadow': '4096'})
        self.assertEqual((len(writes), problems), (13, []))
        for off, new in writes: img[off:off + len(new)] = new
        self.assertEqual(pb.plan(img, {'res4k': 'on', 'shadow': '4096'}), ([], []))                 # second run: nothing to do
        self.assertEqual(struct.unpack_from('<II', img, 0x1a2f750), (3840, 2160))
        self.assertEqual(set(pb.state(img, pb.SHADOW).values()), {'4096'})
        writes, _ = pb.plan(img, {'shadow': '2048'})
        self.assertEqual(writes[0], (0x4c931c, bytes.fromhex('e80355b2'))); self.assertEqual(len(writes), 5)                            # 4096 → 2048 directly
        writes, _ = pb.plan(img, {'res4k': 'stock', 'shadow': 'stock'})
        for off, new in writes: img[off:off + len(new)] = new
        self.assertEqual(bytes(img), stock)

    def test_res4k_and_pools_apply_together(self):
        pb, img = self.pb, self.img
        stock = bytes(img)
        writes, problems = pb.plan(img, {'res4k': 'on', 'pools': 'on'})
        self.assertEqual((len(writes), problems), (12, []))
        for off, new in writes: img[off:off + len(new)] = new
        self.assertEqual(pb.plan(img, {'res4k': 'on', 'pools': 'on'}), ([], []))
        self.assertEqual(struct.unpack_from('<Q', img, 0x1a38fb8)[0], 0xdce00000)                     # the one 8-byte site
        self.assertEqual(set(pb.state(img, pb.POOLS).values()), {'on'})
        self.assertEqual(set(pb.state(img, pb.SHADOW).values()), {'stock'})                              # other groups untouched
        writes, _ = pb.plan(img, {'res4k': 'stock', 'pools': 'stock'})
        for off, new in writes: img[off:off + len(new)] = new
        self.assertEqual(bytes(img), stock)

    def test_pool_sizes_decode_and_nest(self):
        """movz wN, #imm16, lsl #16: each pool row is a size; the heap and region grow by what the pools grow."""
        def size(word):
            w = struct.unpack('<I', bytes.fromhex(word))[0]
            self.assertEqual(w & 0xffe00000, 0x52a00000)
            return ((w >> 5) & 0xffff) << 16
        grow = {}
        for off in (0x4c880c, 0x4c882c, 0x50d844):
            _, stock, choices = self.pb.POOLS[off]
            grow[off] = size(choices['on']) - size(stock)
        _, stock, choices = self.pb.POOLS[0x1a38fb8]
        region = [struct.unpack('<Q', bytes.fromhex(w))[0] for w in (stock, choices['on'])]
        self.assertEqual(grow[0x4c880c] + grow[0x4c882c], grow[0x50d844])
        self.assertEqual(region[1] - region[0], grow[0x50d844])

    def test_patch_table_tsv_matches_the_patcher(self):
        """res4k_patches.tsv (for core/patch_table.py) and patch_binary's res4k + pools groups are the same rows."""
        from core import patch_table
        tsv = {}
        for off, fmt, was, now, _ in patch_table.rows(REPO / 'recipes/fire-emblem-three-houses/res4k_patches.tsv'):
            tsv[off] = (struct.pack(fmt, was).hex(), struct.pack(fmt, now).hex())
        mine = {off: (stock, choices['on']) for t in (self.pb.RES4K, self.pb.POOLS) for off, (_, stock, choices) in t.items()}
        self.assertEqual(tsv, mine)

    def test_unknown_bytes_change_nothing(self):
        self.img[0x4c94e4:0x4c94e8] = b'\x1f\x20\x03\xd5'
        writes, problems = self.pb.plan(self.img, {'res4k': 'on'})
        self.assertEqual(len(problems), 1); self.assertIn('0x4c94e4', problems[0])
        self.assertEqual(self.pb.plan(bytearray(16), {'shadow': '4096'})[1][0][:7], 'file is')

    def test_shadow_words_are_one_bit_moves(self):
        """orr x8, xzr, #imm with N=1, imms=0: the set bit is 64 - immr. 1024 << 32 is bit 42, 2048 bit 43, 4096 bit 44."""
        _, stock, choices = self.pb.SHADOW[0x4c931c]
        for word, size in ((stock, 1024), (choices['2048'], 2048), (choices['4096'], 4096)):
            w = struct.unpack('<I', bytes.fromhex(word))[0]
            self.assertEqual(w & 0xffc003ff, 0xb24003e8)            # orr x8, xzr, #<64-bit mask>, N=1
            self.assertEqual((w >> 10) & 0x3f, 0)                   # imms 0: a single set bit
            self.assertEqual(1 << (64 - ((w >> 16) & 0x3f)), size << 32)

    def test_shadow_viewport_and_scissor_follow_the_size(self):
        """mov w1 / w2,#size (movz) for the fixed square object; the scissor is size - 2 on both axes."""
        for choice in ('2048', '4096'):
            for off, reg in ((0x4c9cd8, 1), (0x4c9cdc, 2)):
                w = struct.unpack('<I', bytes.fromhex(self.pb.SHADOW[off][2][choice]))[0]
                self.assertEqual((w & 0xffe0001f, (w >> 5) & 0xffff), (0x52800000 | reg, int(choice)))
            for off in (0xcb9c08, 0xcb9c0c):
                self.assertEqual(struct.unpack('<I', bytes.fromhex(self.pb.SHADOW[off][2][choice]))[0], int(choice) - 2)

    def test_clouds_and_grass_apply_and_revert(self):
        pb, img = self.pb, self.img
        stock = bytes(img)
        writes, problems = pb.plan(img, {'clouds': '2048', 'grass': 'far'})
        self.assertEqual((len(writes), problems), (3, []))
        for off, new in writes: img[off:off + len(new)] = new
        self.assertEqual(pb.plan(img, {'clouds': '2048', 'grass': 'far'}), ([], []))
        self.assertEqual(set(pb.state(img, pb.CLOUDS).values()), {'2048'})
        self.assertEqual(set(pb.state(img, pb.GRASS).values()), {'far'})
        writes, _ = pb.plan(img, {'clouds': 'stock', 'grass': 'stock'})
        for off, new in writes: img[off:off + len(new)] = new
        self.assertEqual(bytes(img), stock)

    def test_refuses_the_app_and_the_build(self):
        self.assertTrue(any(s in '/Applications/Fire Emblem Three Houses.app/Contents/Resources/dm/main.patched.bin' for s in self.pb.PROTECTED))
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'x_build' / 'main.patched.bin'; p.parent.mkdir(); p.write_bytes(self.img)
            self.assertEqual(self.pb.main([str(p), '--shadow', '4096']), 2)
            self.assertEqual(p.read_bytes(), bytes(self.img))


@unittest.skipUnless(HAVE_GAME, 'FE3H build not on this machine')
class Fe3hOffline(unittest.TestCase):
    """Against the game's stock MSL, read in place. Nothing is written anywhere."""

    @classmethod
    def setUpClass(cls):
        os.environ.setdefault('DM_GAME', TITLE)
        cls.roles = json.loads((REPO / 'recipes/fire-emblem-three-houses/shader_roles.json').read_text())
        cls.patches = json.loads((REPO / 'recipes/fire-emblem-three-houses/shader_patches.json').read_text())
        cls.report, cls.texts = apply_mod.run(TITLE, EXTRACT, LIB, cls.roles, cls.patches,
                                              only=[p['id'] for p in cls.patches['patches'] if p['id'] not in ('env_pbr_grass', 'env_pbr_lite', 'env_pbr_nopom', 'env_pbr_mid', 'sun_post_p5', 'env_light_p5', 'char_npr_p5', 'gtao_p5', 'env_pbr_p5', 'gtao_half', 'char_npr_p5f',
                                                    # Phase 6's patches (variants of the same hooks; core/tests/test_phase6_sets.py has them)
                                                    'sun_post_ag', 'adaptive_grade', 'grade_key', 'ssgi_bounce', 'env_sky_clouds', 'env_sky_clouds_lite', 'env_sky_clouds_quad',
                                                    'env_sky_clouds_march', 'char_npr_p6', 'char_npr_p6_crisp', 'char_mip_crisp', 'backlit_wrap_p6', 'env_pbr_hex', 'env_pbr_foliage', 'env_pbr_foliage_p6', 'gtao_p6h',
                                                    'char_ng_tag_hair', 'char_ng_tag_skin', 'char_ng_tag_metal', 'char_nextgen', 'water_surface_p6', 'water_light_p6', 'pcss', 'ssgi_bounce_half',
                                                    # Phase 7's
                                                    'rich_tone', 'env_light_p7', 'adaptive_grade_p7', 'char_npr_p7', 'scene_aa', 'rich_tone_show', 'char_npr_show', 'char_cloth_show', 'char_mip_show', 'env_light_show', 'env_leaf_show', 'water_light_show', 'env_sky_show')])   # alternatives, never with the patch they replace (Phase 5's: test_post_light.py)

    def test_shell_grass_goes_to_the_shaders_whose_colour_is_one_albedo(self):
        """env_pbr_grass patches what env_pbr does; the hook goes to the G-buffer shaders whose colour target is sStage0 alone, at
        its register, and to the terrain shaders (test_shell_grass_on_the_terrain). The first live case's shader (the Officers
        Academy lawn, docs/phase3.md) is one; the multi-material arrays are not, and get the env_pbr patch without it."""
        rep, texts = apply_mod.run(TITLE, EXTRACT, LIB, self.roles, self.patches, only=['env_pbr_grass'])
        r = rep['env_pbr_grass']
        self.assertEqual((r['selected'], r['patched'], dict(r['skipped'])), (119, 119, {}))
        self.assertEqual(sorted(r['keys']), sorted(self.report['env_pbr']['keys']))
        self.assertEqual((len(r['grass_keys']), r['hooks']['grass'], r['hooks']['grass_terrain']), (92, 92, 16)); self.assertIn('765f636b8206e97c', r['grass_keys'])
        self.assertEqual({k: n for k, n in r['notes'].items() if k.startswith('grass_off')},
                         {'grass_off: no albedo coordinate to grow blades from': 4, 'grass_off: the colour target blends other textures with the albedo': 20,
                          'grass_off: one land layer under a blend map: a layer drawn on its own, not the ground': 3})
        terrain = self.terrain_keys()
        for key in r['keys']:
            hooked = key in r['grass_keys']
            self.assertEqual('nxr_grass_c [[buffer(27)]]' in texts[key], hooked, key)
            if hooked and key not in terrain: self.assertRegex(texts[key], r'gl_FragCoord, nxr_grass_weight\(nxr_grass_c, \d+u\), spvDescriptorSet0\.fp_t_tcb_[0-9A-F]+\);')
        self.assertEqual(len([k for k in r['grass_keys'] if k not in terrain]), 76)             # the albedo shaders, as before the terrain path
        self.assertEqual(r['hooks']['grass_light'], 92)                                         # every hooked shader writes a baked light (sLit / sLightMap) to target 2's y
        self.assertIn('    if (nxr_grass_unlit(nxr_gh, out.m_48.y)) discard_fragment();\n    dm_blend0(out, dm_blend);\n    return out;\n', texts['765f636b8206e97c'])
        self.assertIn('nxr_grass_weight(nxr_grass_c, 0u)', texts['765f636b8206e97c'])          # its albedo is fp_t_tcb_8: register 0

    def terrain_keys(self):
        """The world G-buffer shaders drawn from land layers (sLand0, with or without sLand1 and sBlendMap) → {key: sampler names}."""
        from core import nxn
        src, smap = ktgl_reflect.Sources(EXTRACT), nxn.read_shader_map(TITLE)
        out = {}
        for key, role in self.roles['shaders'].items():
            if (role['role'], role.get('sub'), role['stage']) != ('ENV_WORLD', 'gbuffer', 'ps'): continue
            s = src.describe(smap[key]['source'])['samplers']
            if 'sLand0' in s: out[key] = s
        return out

    def test_shell_grass_on_the_terrain(self):
        """The battlefield ground (technique PBKTF-GbLmOfPtRtt2): 19 shaders. 12 blend sLand0 and sLand1 by sBlendMap and take
        nxr_grass2 with both layers; 4 have sLand0 alone under a far texture or the layer texture (sRtt) and take nxr_grass with
        its share; 3 draw one land layer times a blend map channel into the layer texture, not the ground, and take none."""
        from core import nxn
        rep, texts = apply_mod.run(TITLE, EXTRACT, LIB, self.roles, self.patches, only=['env_pbr_grass'])
        r, terrain, lib = rep['env_pbr_grass'], self.terrain_keys(), nxn.Library(LIB)
        self.assertEqual(len(terrain), 19)
        two = sorted(k for k, s in terrain.items() if 'sLand1' in s and 'sBlendMap' in s)
        one = sorted(k for k, s in terrain.items() if 'sLand1' not in s and 'sBlendMap' not in s)
        off = sorted(k for k, s in terrain.items() if 'sLand1' not in s and 'sBlendMap' in s)
        self.assertEqual((len(two), len(one), len(off)), (12, 4, 3))
        self.assertEqual(sorted(k for k in terrain if k in r['grass_keys']), sorted(two + one))
        reg = lambda s, n: patchers.texture_reg(ktgl_reflect.texture_member(s[n]))     # noqa: E731
        for k in two + one:
            s, m = terrain[k], Msl(lib.msl(k))
            lands = [ktgl_reflect.texture_member(s[n]) for n in ('sLand0', 'sLand1') if n in s]
            found, line = patchers.terrain_weights(m, lands)
            self.assertEqual(m.lines[line][:4] + m.lines[line][4:5].strip(), '    ' + m.lines[line][4:5], k)          # a statement of the body's top level
            for _, smp, w in found:
                self.assertRegex(w, r'^(_\d+|1\.0)$', k)                                # one scalar of the body (1: the layer is all of the colour)
                if 'sBlendMap' in s:                                                    # ... that comes from the blend map and from no land sample
                    d, seen, stack = m.deps(), set(), [w]
                    while stack:
                        x = stack.pop()
                        if x not in seen: seen.add(x); stack.extend(d.get(x, ()))
                    self.assertTrue(any(x.split('.')[0] == ktgl_reflect.texture_member(s['sBlendMap']) for x in seen), k)
                    self.assertFalse(any(x.split('.')[0] in lands for x in seen), k)
                # the colour's red is the layer's red times that weight, in so many words
                red = re.search(rf'float (_\d+) = {smp.var}\.x;', lib.msl(k))[1]
                if w != '1.0': self.assertRegex(lib.msl(k), rf'= (fma\({red}, {w}, _\d+\)|{w} \* {red});', k)
            if k in two:
                self.assertRegex(texts[k], rf'    nxr_grass_hit nxr_gh = nxr_grass2\(nxr_grass_c, gl_FragCoord, select\((_\d+), float2\(0\.0\), isnan\(\1\)\), nxr_grass_weight\(nxr_grass_c, {reg(s, "sLand0")}u\) \* \(_\d+\), spvDescriptorSet0\.{lands[0]}, '
                                           rf'select\((_\d+), float2\(0\.0\), isnan\(\2\)\), nxr_grass_weight\(nxr_grass_c, {reg(s, "sLand1")}u\) \* \(_\d+\), spvDescriptorSet0\.{lands[1]}\);\n    if \(nxr_gh\.kill\) discard_fragment\(\);\n')
            else:
                self.assertRegex(texts[k], rf'    nxr_grass_hit nxr_gh = nxr_grass\(nxr_grass_c, select\(.*gl_FragCoord, nxr_grass_weight\(nxr_grass_c, {reg(s, "sLand0")}u\) \* \((_\d+|1\.0)\), spvDescriptorSet0\.{lands[0]}\);\n')
            o = m.outputs[0][1]
            self.assertEqual(texts[k].count(f'    out.{o}.xyz = nxr_grass_albedo(nxr_gh, out.{o}.xyz);\n'), 1)
            self.assertLess(texts[k].index(f'    out.{o}.z = '), texts[k].index(f'    out.{o}.xyz = nxr_grass_albedo('))
        for k in off: self.assertNotIn('nxr_grass', texts[k])
        if HAVE_METAL:
            for k in two + one: self.assertEqual(apply_mod.metal_check(texts[k]), '', k)

    def test_reflection_matches_the_pass_dump_facts(self):
        """Phase 0 found by pass dump that the composite samples the HDR scene in slot 2, adapted luminance in 3, bloom in 4."""
        from core import nxn
        d = ktgl_reflect.Sources(EXTRACT).describe(nxn.read_shader_map(TITLE)['1abcf3e67b889673']['source'])
        self.assertEqual((d['samplers']['smplScene'], d['samplers']['smplAdaptedLumLast'], d['samplers']['smplBloom']), (2, 3, 4))
        self.assertEqual(d['uniforms']['fBloomWeight'][1], 0x70)

    def test_coverage(self):
        r = self.report
        self.assertEqual(sorted(r['agx_hdr']['keys']), ['1abcf3e67b889673', 'b62363f4324d97db', 'd173c968bf96d599'])
        self.assertEqual(sorted(r['gtao']['keys']), sorted(r['agx_hdr']['keys']))
        self.assertEqual(r['char_npr']['selected'], r['char_npr']['patched']); self.assertGreater(r['char_npr']['patched'], 100)
        self.assertEqual(r['char_npr']['hooks']['rim'], 9)
        self.assertEqual(r['env_pbr']['selected'], r['env_pbr']['patched']); self.assertGreater(r['env_pbr']['hooks']['normal_hooks'], 90)
        # parallax: every world material that samples sStage0 with a uv taken straight from its inputs
        self.assertEqual((r['env_pbr']['patched'], r['env_pbr']['hooks']['pom']), (119, 96)); self.assertGreater(r['env_pbr']['hooks']['pom_samples'], 240)
        # every shader that gets parallax reads its world-to-view matrix (mWV) from fp_c3 at the reflected rows: the sun is carried to view space
        self.assertEqual(dict(r['env_pbr']['notes']), {'pom_off: no albedo sample': 19, 'pom_off: the albedo coordinate is not a plain function of the shader inputs': 4,
                                                      'pom_light: world': 96})
        pom = [k for k in r['env_pbr']['keys'] if ' = nxr_env_pom(' in self.texts[k]]
        self.assertEqual(len(pom), 96)
        for k in pom:
            self.assertIn('#define NXR_POM_VIEWPORT float2(3840.0, 2160.0)\n', self.texts[k])
            self.assertIn('float3 nxr_lv = nxr_pom_light_view(float3(0.433, 0.5, 0.75), (*spvDescriptorSet0.fp_c3)._m0[', self.texts[k])
        # bloom: the two composite permutations that have a bloom texture (the sepia one has none)
        self.assertEqual(sorted(r['bloom_warm']['keys']), ['1abcf3e67b889673', 'd173c968bf96d599'])
        for rep in r.values(): self.assertEqual(sum(rep['skipped'].values()), 0, rep['skipped'])

    def test_roles_of_patched_shaders(self):
        want = {'agx_hdr': 'POST_PRE_UI', 'gtao': 'POST_PRE_UI', 'char_npr': 'CHAR_CEL', 'env_pbr': 'ENV_WORLD', 'bloom_warm': 'POST_PRE_UI',
                'env_light': 'ENV_WORLD', 'sun_post': 'POST_PRE_UI', 'sun_relay': 'POST_PRE_UI', 'bloom_bright': 'POST_PRE_UI'}
        for pid, rep in self.report.items():
            for k in rep['keys']: self.assertEqual(self.roles['shaders'][k]['role'], want[pid])

    def test_ui_shaders_never_selected(self):
        ui = {k for k, s in self.roles['shaders'].items() if s['role'] == 'UI_2D'}
        self.assertFalse(ui & set(self.texts))

    def test_shadow_texel_size_comes_from_a_uniform(self):
        """Every pixel shader that samples the shadow map takes its texel size and resolution from the scSM uniform: none
        carries a literal 1/1024 (or 1/512, 1/2048), and none asks the texture for its size. So a larger shadow map needs no
        shader patch, provided the engine fills scSM from the target's real size (a live check, playbooks/shadow_unlock.md)."""
        import re
        from core import nxn
        lib, src, smap = nxn.Library(LIB), ktgl_reflect.Sources(EXTRACT), nxn.read_shader_map(TITLE)
        literals = re.compile(r'(?<![\d.])(0\.0009765625|0\.001953125|0\.00048828125|1024\.0|512\.0|2048\.0)(?!\d)')
        n = 0
        for key, role in self.roles['shaders'].items():
            if role['stage'] != 'ps': continue
            d = src.describe(smap[key]['source'])
            if 'sShadow' not in d['samplers'] or 'scSM' not in d['uniforms']: continue
            text, member = lib.msl(key), ktgl_reflect.texture_member(d['samplers']['sShadow'])
            if f'{member}.sample(' not in text: continue
            n += 1
            self.assertIsNone(literals.search(text), key)
            self.assertNotIn(f'{member}.get_width', text, key)
            self.assertIn(f'_m0[{d["uniforms"]["scSM"][1] // 16}]', text, key)
        self.assertEqual(n, 241)

    def test_character_gbuffer_has_no_specular_or_metal(self):
        """Every character G-buffer shader writes constant 0 into target 0 alpha (metalness) and target 1 z (gloss)."""
        from core import nxn
        lib, n = nxn.Library(LIB), 0
        for key, role in self.roles['shaders'].items():
            if role['role'] == 'CHAR_CEL' and role.get('sub') == 'gbuffer' and role['stage'] == 'ps':
                m = Msl(lib.msl(key)); n += 1
                self.assertEqual((m.output_constant(0, 'w'), m.output_constant(1, 'z')), (0.0, 0.0), key)
        self.assertEqual(n, 134)

    def test_world_gbuffer_channels_read_as_gloss_and_metalness(self):
        """The world deferred lighting shader: target 1 z is gloss (specular exponent exp2(10 * z + c)); target 0 alpha is
        metalness (albedo * a is the specular colour, albedo - albedo * a the diffuse)."""
        import re
        from core import nxn
        key = 'f54830a75e07e14a'
        d = ktgl_reflect.Sources(EXTRACT).describe(nxn.read_shader_map(TITLE)[key]['source'])
        text = nxn.Library(LIB).msl(key); m = Msl(text)
        (_, g1, _, sw1), = m.reads(ktgl_reflect.texture_member(d['samplers']['sGBuf1']))
        (_, g0, _, sw0), = m.reads(ktgl_reflect.texture_member(d['samplers']['sGBuf0']))
        z = re.search(rf'float (_\d+) = {g1}\.{"xyzw"[sw1.index("z")]};', text)[1]
        power = re.search(rf'float (_\d+) = fma\({z}, 10\.0, _\d+\);', text)[1]
        self.assertRegex(text, rf'float _\d+ = exp2\({power}\);')
        a = re.search(rf'float (_\d+) = {g0}\.{"xyzw"[sw0.index("w")]};', text)[1]
        r = re.search(rf'float (_\d+) = {g0}\.x;', text)[1]
        self.assertRegex(text, rf'float _\d+ = {r} \* {a};')                                  # specular colour
        neg = re.search(rf'float (_\d+) = -{a};', text)[1]
        self.assertRegex(text, rf'float _\d+ = fma\({r}, {neg}, {r}\);')                     # diffuse = albedo * (1 - a)

    @unittest.skipUnless(HAVE_METAL, 'no Metal compiler')
    def test_one_of_each_compiles(self):
        picks = ['1abcf3e67b889673', 'b62363f4324d97db', 'd173c968bf96d599', '094a2d11253f126c', '765f636b8206e97c']
        picks += [next(k for k in self.report['char_npr']['keys'] if self.roles['shaders'][k].get('sub') == 'forward')]
        for k in picks: self.assertEqual(apply_mod.metal_check(self.texts[k]), '', k)


if __name__ == '__main__':
    unittest.main()
