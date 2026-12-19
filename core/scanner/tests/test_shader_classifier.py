"""Scanner tests: features and roles on hand-written MSL, drafts, validation maths, and the truth map's integrity.

  python3 -m unittest discover -s core/scanner/tests -t .

All offline and deterministic. One extra test measures the classifier on the real FE3H shader library;
it runs only when NXREMIX_FE3H_LIBRARY points at a built library with MSL sources (about 20 s).
"""
import io, json, os, tempfile, unittest
from collections import Counter
from contextlib import redirect_stdout
from pathlib import Path

from core.scanner import msl_features as F, shader_classifier as C
from core.scanner.tests import fixtures as X
from core.shader_classify import passdump

TRUTH = Path(__file__).resolve().parents[1] / 'truth/010055D009F78000.json'
SHADERS = {'GBUF_WORLD': X.GBUF_WORLD, 'GBUF_CHAR': X.GBUF_CHAR, 'DEFERRED_LIGHT': X.DEFERRED_LIGHT, 'CHAR_NPR': X.CHAR_NPR,
           'FORWARD_LIT': X.FORWARD_LIT, 'COMPOSITE_TONEMAP': X.COMPOSITE, 'BLOOM_CHAIN': X.BLOOM, 'POST_FX': X.POST_FX,
           'SKYBOX': X.SKY, 'SHADOW_CAST': X.SHADOW_PS, 'UI_2D': X.UI}


def feats(): return {role: F.extract(text) for role, text in SHADERS.items()}


class Features(unittest.TestCase):
    def test_stage_from_entry_and_reflection(self):
        self.assertEqual(F.extract(X.GBUF_WORLD)['stage'], 'ps')
        self.assertEqual(F.extract(X.VS_WORLD)['stage'], 'vs')
        self.assertEqual(F.extract(X.COMPUTE)['stage'], 'cs')
        self.assertEqual(F.extract(X.COMPUTE, {'stage': 'gs'})['stage'], 'gs')

    def test_interface_counts(self):
        f = F.extract(X.GBUF_WORLD)
        self.assertEqual((f['colors'], f['inputs'], f['textures']), (3, 4, 2))
        self.assertFalse(f['depth_out'])
        f = F.extract(X.DEFERRED_LIGHT)
        self.assertEqual(f['texture_kinds'], {'texture2d': 7, 'texturecube': 1, 'texture2d_array': 1})
        self.assertTrue(f['fragcoord']); self.assertEqual(f['loops'], 1)

    def test_tap_coordinate_classes(self):
        f = F.extract(X.COMPOSITE)
        self.assertEqual(f['tap_coords'], {'varying': 1, 'const': 1}); self.assertEqual(f['const_taps'], 1)
        f = F.extract(X.DEFERRED_LIGHT)
        self.assertEqual(f['tap_ops'], {'read': 2, 'sample': 2})
        self.assertEqual(f['tap_coords'].get('screen'), 2)          # the two G-buffer reads by pixel position
        self.assertEqual(f['tap_coords'].get('dependent'), 2)       # coordinates computed from those reads
        self.assertEqual(F.extract(X.CHAR_NPR)['dependent_2d_taps'], 2)
        self.assertEqual(F.extract(X.BLOOM)['max_taps_one_texture'], 4)

    def test_border_wrapper_counts_once(self):
        body = '    float4 _11 = dm_bs(spvDescriptorSet0.fp_t_tcb_8.sample(spvDescriptorSet0.fp_t_tcb_8Smplr, in.m_39.xy), spvDescriptorSet0.dm_border, 0u, spvDescriptorSet0.fp_t_tcb_8, spvDescriptorSet0.fp_t_tcb_8Smplr, in.m_39.xy).xyzw;\n    out.m_40 = _11;'
        f = F.extract(X.pixel(body))
        self.assertEqual((f['taps'], f['tap_coords']), (1, {'varying': 1}))

    def test_literal_and_computed_channels(self):
        f = F.extract(X.GBUF_WORLD)
        self.assertEqual(f['literal_channels'], {'0': '', '1': 'zw', '2': 'yzw'})
        self.assertEqual(f['computed_channels'], {'0': 4, '1': 2, '2': 1})
        self.assertEqual(F.extract(X.GBUF_CHAR)['literal_channels']['2'], '')

    def test_tone_markers(self):
        self.assertEqual(F.extract(X.COMPOSITE)['tone'], ['hable_folded'])
        self.assertEqual(F.extract(X.BLOOM)['tone'], [])
        tone, srgb, luma = F.literal_markers([2.51, 0.03, 2.43, 0.59, 0.14, 1.055, 0.0031308, 0.2126, 0.7152, 0.0722])
        self.assertEqual((tone, srgb, luma), (['aces_fit'], ['srgb_encode'], ['rec709']))
        self.assertEqual(F.literal_markers([0.3, 1.0, 2.0]), ([], [], []))
        body = '\n'.join(f'    float _{20 + i} = _1{i} / (1.0 + _1{i});' for i in range(3))
        self.assertEqual(F.extract(X.pixel(body))['reinhard'], 3)

    def test_dynamic_uniform_index(self):
        self.assertTrue(F.extract(X.GBUF_CHAR)['uniform_dynamic_index'])
        self.assertFalse(F.extract(X.GBUF_WORLD)['uniform_dynamic_index'])

    def test_vertex_position(self):
        self.assertEqual(F.extract(X.VS_QUAD)['position_w'], 'input')
        self.assertEqual(F.extract(X.VS_WORLD)['position_w'], 'computed')
        self.assertEqual(F.extract(X.vertex('    out.gl_Position.x = in.m_20.x;'))['position_w'], 'literal')
        f = F.extract(X.VS_SHADOW)
        self.assertEqual((f['inputs'], f['int_inputs'], f['varyings_out']), (4, 1, 1))     # dm_pad outputs are not varyings
        self.assertEqual(F.extract(X.VS_WORLD, {'vertex_inputs': [{'msl_type': 'uint4'}] * 6})['int_inputs'], 6)

    def test_unknown_text_does_not_raise(self):
        for text in ('', 'not a shader', '{{{', 'struct main0_out { float4 a [[color(0)]]; };', 'fragment float4 main0() { return float4(0.0); }'):
            f = F.extract(text)
            self.assertEqual(f['taps'], 0); self.assertIn('stage', f)

    def test_helpers(self):
        self.assertEqual(F.split_args('a, f(b, c), float2(d, e)'), ['a', 'f(b, c)', 'float2(d, e)'])
        self.assertEqual(F.call_args('x.sample(s, f(a, b)).xy', 8), ('s, f(a, b)', 20))
        self.assertEqual(json.loads(json.dumps(F.extract(X.CHAR_NPR)))['colors'], 1)        # features are plain JSON


class Roles(unittest.TestCase):
    def test_each_fixture_gets_its_role(self):
        res = C.classify(feats())
        for role in SHADERS:
            with self.subTest(role=role):
                self.assertEqual(res[role]['role'], role, res[role])
                self.assertGreater(res[role]['confidence'], 0.3)
                self.assertTrue(all(w.startswith('msl: ') for w in res[role]['why']))

    def test_vertex_and_compute(self):
        res = C.classify({'quad': F.extract(X.VS_QUAD), 'shadow': F.extract(X.VS_SHADOW), 'world': F.extract(X.VS_WORLD),
                          'ui': F.extract(X.VS_UI), 'cs': F.extract(X.COMPUTE)})
        self.assertEqual({k: v['role'] for k, v in res.items()}, {'quad': 'OTHER', 'shadow': 'SHADOW_CAST', 'world': 'OTHER', 'ui': 'UI_2D', 'cs': 'OTHER'})
        self.assertEqual((res['quad']['sub'], res['world']['sub'], res['cs']['sub']), ('screen_quad_vs', 'geometry_vs', 'compute'))

    def test_empty_shader_is_other_with_low_confidence(self):
        r = C.classify({'x': F.extract('')})['x']
        self.assertEqual(r['role'], 'OTHER')
        r = C.classify({'x': F.extract(X.pixel('    out.m_40 = float4(1.0);', textures=()))})['x']
        self.assertIn(r['role'], ('OTHER', 'SHADOW_CAST')); self.assertLess(r['confidence'], 0.5)   # a constant-colour shader says little

    def test_decide(self):
        sc = C.Scores(); sc.add('UI_2D', 1.0, 'msl', 'weak')
        self.assertEqual(C.decide(sc)[0], 'OTHER')                                           # under the floor
        sc = C.Scores(); sc.add('SKYBOX', 8.0, 'msl', 'strong')
        role, conf, why, _ = C.decide(sc)
        self.assertEqual((role, conf), ('SKYBOX', 1.0)); self.assertEqual(why, ['msl: strong (+8.0)'])
        sc.add('UI_2D', 7.0, 'msl', 'close second')
        self.assertLess(C.decide(sc)[1], 0.7)                                                # a close runner-up lowers confidence
        self.assertEqual(C.decide(sc)[3], 'UI_2D')

    def test_source_hints(self):
        f = {'a': F.extract(X.UI), 'b': F.extract(X.UI)}
        res = C.classify(f, {'a': '/Layout/title.bflyt#BNSH@0x40', 'b': '/Effect/Particle/fire.ptcl#BNSH@0x40'})
        self.assertEqual((res['a']['role'], res['b']['role']), ('UI_2D', 'OTHER'))
        self.assertGreater(res['a']['confidence'], C.classify(f)['a']['confidence'])
        self.assertTrue(any(w.startswith('source: ') for w in res['a']['why']))
        off = C.classify(f, {'b': '/Effect/Particle/fire.ptcl#BNSH@0x40'}, use_source=False)
        self.assertEqual(off['b']['role'], 'UI_2D')                                          # the layer can be switched off

    def test_tone_package_lifts_bloom_and_blocks_ui(self):
        f = {'comp': F.extract(X.COMPOSITE), 'blur': F.extract(X.BLOOM), 'blit': F.extract(X.UI)}
        src = {'comp': '/DATA.bin#5#GLSLC@0x10', 'blur': '/DATA.bin#5#GLSLC@0x20', 'blit': '/DATA.bin#5#GLSLC@0x30'}
        res = C.classify(f, src)
        self.assertEqual(res['blur']['role'], 'BLOOM_CHAIN')
        self.assertGreater(res['blur']['confidence'], C.classify(f)['blur']['confidence'])
        self.assertNotEqual(res['blit']['role'], 'UI_2D')
        self.assertEqual(C.package_of('/DATA.bin#5#GLSLC@0x10'), '/DATA.bin#5')
        self.assertEqual(C.package_of('/Shaders/map.bfsha.zst#BNSH@0x100#var3'), '/Shaders/map.bfsha.zst')

    def passes(self):
        with tempfile.NamedTemporaryFile('w', suffix='.txt', delete=False) as t: t.write(X.PASSDUMP)
        self.addCleanup(os.unlink, t.name)
        return passdump.parse(t.name)

    def test_pass_evidence(self):
        ev, pairs = C.pass_evidence(self.passes())
        self.assertEqual(ev['bbbbbbbbbbbbbbb1']['kinds'], {'gbuffer': 1})
        self.assertTrue(ev['bbbbbbbbbbbbbbb2']['square_depth']); self.assertTrue(ev['aaaaaaaaaaaaaaa2']['square_depth'])
        self.assertTrue(ev['bbbbbbbbbbbbbbb3']['small']); self.assertFalse(ev['bbbbbbbbbbbbbbb4']['small'])
        self.assertTrue(ev['bbbbbbbbbbbbbbb4']['composite']); self.assertFalse(ev['bbbbbbbbbbbbbbb5']['composite'])
        self.assertEqual((ev['bbbbbbbbbbbbbbb3']['phase'], ev['bbbbbbbbbbbbbbb5']['phase']), ('pre', 'post'))
        self.assertEqual(pairs[('aaaaaaaaaaaaaaa2', 'bbbbbbbbbbbbbbb2')], 1)

    def test_pass_layer_decides_what_structure_cannot(self):
        # the same short blit shader in three places of the frame, and a caster vertex shader structure calls plain geometry
        f = {'bbbbbbbbbbbbbbb2': F.extract(X.SHADOW_PS), 'aaaaaaaaaaaaaaa2': F.extract(X.VS_WORLD),
             'bbbbbbbbbbbbbbb3': F.extract(X.BLOOM), 'bbbbbbbbbbbbbbb4': F.extract(X.UI), 'bbbbbbbbbbbbbbb5': F.extract(X.UI),
             'bbbbbbbbbbbbbbb1': F.extract(X.GBUF_WORLD), 'aaaaaaaaaaaaaaa1': F.extract(X.VS_WORLD)}
        res = C.classify(f, passes=self.passes())
        self.assertEqual(res['bbbbbbbbbbbbbbb4']['role'], 'COMPOSITE_TONEMAP')              # first pass into the frame output
        self.assertEqual(res['bbbbbbbbbbbbbbb5']['role'], 'UI_2D')                           # only after it
        self.assertEqual(res['bbbbbbbbbbbbbbb3']['role'], 'BLOOM_CHAIN')
        self.assertEqual(res['aaaaaaaaaaaaaaa2']['role'], 'SHADOW_CAST')
        self.assertEqual(res['aaaaaaaaaaaaaaa1']['role'], 'OTHER')                           # a vertex shader keeps its own role ...
        self.assertEqual(res['aaaaaaaaaaaaaaa1']['paired_role'], 'GBUF_WORLD')               # ... and records its pixel shaders'
        self.assertTrue(any(w.startswith('pass: ') for w in res['bbbbbbbbbbbbbbb4']['why']))
        two = C.classify(f, passes=[self.passes(), self.passes()])                           # several dumps add up
        self.assertEqual({k: v['role'] for k, v in two.items()}, {k: v['role'] for k, v in res.items()})


class Drafts(unittest.TestCase):
    def setUp(self): self.res = C.classify(feats())

    def test_roles_draft_is_what_the_patcher_reads(self):
        d = C.draft_roles(self.res, '0100000000000000', '/x/b-abc')
        self.assertTrue(d['draft']); self.assertEqual(set(d['roles']), set(C.ROLES))
        self.assertEqual(d['roles']['GBUF_WORLD']['count'], 1)
        row = d['shaders']['GBUF_WORLD']
        self.assertEqual((row['stage'], row['role']), ('ps', 'GBUF_WORLD')); self.assertIn('confidence', row)
        from core.shader_patcher.apply import selected
        sel = C.draft_patches(self.res)['patches']
        pbr = next(p for p in sel if p['id'] == 'env_pbr')
        self.assertTrue(selected(pbr['select'], 'GBUF_WORLD', d['shaders']['GBUF_WORLD'], {}))
        self.assertFalse(selected(pbr['select'], 'GBUF_CHAR', d['shaders']['GBUF_CHAR'], {}))

    def test_patches_draft(self):
        d = C.draft_patches(self.res, 'Some Game', min_confidence=0.0)
        ids = {p['id']: p for p in d['patches']}
        self.assertEqual(set(ids), {'agx_hdr', 'gtao', 'env_pbr', 'env_light', 'char_npr', 'bloom_bright'})
        self.assertEqual(ids['agx_hdr']['select']['keys'], ['COMPOSITE_TONEMAP']); self.assertEqual(ids['gtao']['select']['keys'], ['COMPOSITE_TONEMAP'])
        self.assertEqual(ids['char_npr']['select']['keys'], ['CHAR_NPR'])
        from core.shader_patcher import patchers
        for p in d['patches']:
            self.assertTrue(p['status'].startswith('draft')); self.assertIn('todo', p)
            self.assertNotIn('members', p)
        self.assertIn(ids['agx_hdr']['patcher'], patchers.PATCHERS)
        strict = C.draft_patches(self.res, min_confidence=1.1)
        self.assertTrue(all(p['select']['keys'] == [] for p in strict['patches']))
        self.assertEqual(next(p for p in strict['patches'] if p['id'] == 'env_pbr')['scanner']['held_back_low_confidence'], ['GBUF_WORLD'])

    def test_drafts_hold_no_shader_text(self):
        blob = json.dumps([C.draft_roles(self.res), C.draft_patches(self.res)])
        for needle in ('spvDescriptorSet', 'fp_t_tcb', 'float4', '.sample('): self.assertNotIn(needle, blob)


class Validation(unittest.TestCase):
    def test_score_against(self):
        res = {'a': {'stage': 'ps', 'role': 'UI_2D'}, 'b': {'stage': 'ps', 'role': 'UI_2D'}, 'c': {'stage': 'ps', 'role': 'OTHER'},
               'd': {'stage': 'vs', 'role': 'UI_2D'}}
        truth = {'a': 'UI_2D', 'b': 'OTHER', 'c': 'UI_2D', 'd': 'UI_2D', 'gone': 'UI_2D'}
        s = C.score_against(res, truth, 'ps')
        self.assertEqual(s['UI_2D'], {'tp': 1, 'fp': 1, 'fn': 1, 'precision': 0.5, 'recall': 0.5})
        self.assertEqual(s['accuracy'], {'n': 3, 'correct': 1, 'value': 0.333})
        self.assertEqual(C.score_against(res, truth, 'vs')['UI_2D']['precision'], 1.0)
        self.assertEqual(C.score_against(res, truth, None)['accuracy']['n'], 4)

    def test_truth_map(self):
        truth, t = C.load_truth(TRUTH)
        self.assertEqual(len(truth), 1372)
        self.assertEqual(sum(len(v) for v in t['roles'].values()), 1372)                    # no key in two roles
        self.assertLessEqual(set(t['roles']), set(C.ROLES)); self.assertLessEqual(set(t['thresholds']), set(C.ROLES))
        self.assertTrue(all(len(k) == 16 and int(k, 16) >= 0 for k in truth))
        c = Counter(truth.values())
        self.assertEqual((c['COMPOSITE_TONEMAP'], c['DEFERRED_LIGHT'], c['CHAR_NPR'], c['GBUF_WORLD'], c['BLOOM_CHAIN']), (3, 8, 127, 133, 7))

    def test_truth_agrees_with_the_recipe_roles(self):
        """The map is derived from the FE3H recipe: every key is the recipe's, and the role groups line up."""
        recipe = Path(__file__).resolve().parents[3] / 'recipes/fire-emblem-three-houses/shader_roles.json'
        if not recipe.is_file(): self.skipTest('no FE3H recipe in this checkout')
        roles = json.loads(recipe.read_text())['shaders']
        truth, _ = C.load_truth(TRUTH)
        self.assertEqual(set(truth), set(roles))
        for k, role in truth.items():
            r = roles[k]
            if role == 'GBUF_WORLD': self.assertEqual((r['role'], r.get('sub'), r['stage']), ('ENV_WORLD', 'gbuffer', 'ps'))
            if role == 'DEFERRED_LIGHT': self.assertEqual((r['role'], r.get('sub')), ('ENV_WORLD', 'deferred_light'))
            if role == 'CHAR_NPR': self.assertEqual(r['role'], 'CHAR_CEL')
            if role == 'UI_2D': self.assertEqual(r['role'], 'UI_2D')
            if r['stage'] in ('cs', 'gs'): self.assertEqual(role, 'OTHER')

    def test_print_scores(self):
        out = io.StringIO()
        with redirect_stdout(out): C.print_scores('t', C.score_against({'a': {'stage': 'ps', 'role': 'UI_2D'}}, {'a': 'UI_2D'}))
        self.assertIn('accuracy 1/1 = 1.0', out.getvalue())

    def test_nintendo_epd_source_hints_and_shader_map(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / 'shader_map.tsv'
            p.write_text(
                'ps_shaderdata.bin\t1\tpixel\t0123456789abcdef\t/ShaderData/alHdrCompose.szs/alHdrCompose.sharcb#BAHS@0x10\n'
                'ps_shaderdata.bin\t2\tpixel\tfedcba9876543210\t/ShaderData/alPrepassLight.szs/alPrepassLight.sharcb#BAHS@0x20\n'
                'ps_shaderdata.bin\t3\tpixel\t1111222233334444\t/ShaderData/alRenderFog.szs/alRenderFog.sharcb#BAHS@0x30\n'
            )
            smap = C.load_shader_map(p)
            self.assertEqual(len(smap), 3)
            empty_f = C.msl_features.extract('fragment main0_out main0() { main0_out o; return o; }')
            res = C.classify(
                {k: empty_f for k in smap},
                smap,
            )
            self.assertEqual(res['0123456789abcdef']['role'], 'COMPOSITE_TONEMAP')
            self.assertEqual(res['fedcba9876543210']['role'], 'DEFERRED_LIGHT')
            self.assertEqual(res['1111222233334444']['role'], 'POST_FX')

    @unittest.skipUnless(os.environ.get('NXREMIX_FE3H_LIBRARY'), 'set NXREMIX_FE3H_LIBRARY to a built FE3H shader library to measure the classifier on it')
    def test_fe3h_library_meets_the_thresholds(self):
        out = io.StringIO()
        with redirect_stdout(out): rc = C.main(['--library', os.environ['NXREMIX_FE3H_LIBRARY'], '--truth', str(TRUTH)])
        self.assertEqual(rc, 0, out.getvalue())


if __name__ == '__main__':
    unittest.main()
