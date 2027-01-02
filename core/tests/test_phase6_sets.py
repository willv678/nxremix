"""Offline tests of the Phase 6 integration: every patcher registered, the proposal files merged into the recipe as they
were, the two patchers that were extended for it (scene_ao's half_ao_slot, env_pbr_foliage's hex), the set checker
(core/shader_patcher/verify_sets.py) on hand-written text, and the checker on FE3H's build when it is on this Mac.

    python3 -m unittest core.tests.test_phase6_sets -v

The whole-set compile (every shader of every phase6 set through the Metal compiler, about a minute on three cores) is
`python3 -m core.shader_patcher.verify_sets`; here the static checks run on every shader and the compiler on a sample.
"""
import json, unittest
from pathlib import Path

from core.shader_patcher import apply as apply_mod, patchers, verify_sets as V
from core.shader_patcher.msl import PatchError
from core.tests import fixtures
from core.tests.test_core import HAVE_GAME, HAVE_METAL, REPO

RECIPE = REPO / 'recipes/fire-emblem-three-houses'
POM = dict(normal='fp_t_tcb_C', spec='fp_t_tcb_A', albedo='fp_t_tcb_8', gloss_channel='x', pom_scale=0.015, pom_steps=14, pom_lod=[2.5, 6.0, 10.0])
HOST_AO = Path.home() / 'dev/nxnative/.claude/worktrees/nxr-one/dm/gfx/nvn/nvn_remix_ao.metal'
HOST_GI = HOST_AO.with_name('nvn_remix_gi.metal')
PHASE6 = ['phase6', 'phase6_1800p', 'phase6_1440p', 'phase6g', 'phase6h', 'phase6_gi', 'phase6_ng', 'phase6_water', 'phase6_fast', 'phase6_fast_1440p', 'phase6g_fast', 'phase6_nopcss', 'phase7_1440p']
COMPOSITES = ['1abcf3e67b889673', 'b62363f4324d97db', 'd173c968bf96d599']


class Wiring(unittest.TestCase):
    def test_every_patcher_is_registered_by_patchers_itself(self):
        want = {'filmic_to_agx', 'scene_ao', 'char_npr', 'env_pbr', 'bloom_warm', 'env_light', 'sun_post', 'sun_relay', 'bloom_bright',
                'ssgi_bounce', 'sky_clouds', 'char_npr_p6', 'backlit_wrap', 'adaptive_grade', 'grade_key', 'env_pbr_hex', 'env_pbr_foliage',
                'char_tag', 'char_nextgen', 'water_surface', 'water_light', 'pcss', 'universal_post', 'cas_sharpen', 'epd_agx', 'epd_bloom', 'detail_layers',
                'clear_tone', 'corner_light', 'ssr_fx', 'god_rays_fx', 'sun_rays', 'aa_cas', 'edge_aa',
                'showcase_light', 'showcase_leaf', 'showcase_cloth', 'pixel_scale'}
        self.assertEqual(set(patchers.PATCHERS), want)

    def test_the_recipe_names_only_registered_patchers_and_known_patches(self):
        doc = json.loads((RECIPE / 'shader_patches.json').read_text())
        ids = [p['id'] for p in doc['patches']]
        self.assertEqual(len(ids), len(set(ids)))
        for p in doc['patches']: self.assertIn(p['patcher'], patchers.PATCHERS, p['id'])
        sets = json.loads((RECIPE / 'game.json').read_text())['shaders']['sets']
        for name, members in sets.items(): self.assertLessEqual(set(members), set(ids), name)
        self.assertLessEqual(set(PHASE6), set(sets))

    def test_the_proposal_files_are_in_the_recipe_as_they_were(self):
        by = {p['id']: p for p in json.loads((RECIPE / 'shader_patches.json').read_text())['patches']}
        for f in ('shader_patches_p6.json', 'adaptive_grade_patches.json', 'char_nextgen_patches.json', 'water_p6_patches.json'):
            for p in json.loads((RECIPE / f).read_text())['patches']: self.assertEqual(by.get(p['id']), p, (f, p['id']))

    def test_a_patch_with_hook_slots_says_which_host(self):
        by = {p['id']: p for p in json.loads((RECIPE / 'shader_patches.json').read_text())['patches']}
        for pid in ('env_pbr_hex', 'env_pbr_foliage', 'env_pbr_foliage_p6', 'gtao_p6h', 'sun_post_ag', 'ssgi_bounce', 'ssgi_bounce_half', 'backlit_wrap_p6'):
            self.assertTrue(by[pid].get('needs_host'), pid)
        self.assertIn('DM_HALF_RES_AO=1', by['gtao_p6h']['needs_host'])
        self.assertEqual(by['gtao_p6h']['params'], {'depth_slot': 1, 'half_ao_slot': 5})
        self.assertEqual({k: v for k, v in by['gtao_p6h'].items() if k in ('select', 'members', 'defines')},
                         {k: v for k, v in by['gtao_p5'].items() if k in ('select', 'members', 'defines')})          # the same look when the slot is empty
        hexp = {k: v for k, v in by['env_pbr_hex'].items() if k in ('select', 'members', 'params', 'defines')}
        self.assertEqual(hexp, {k: v for k, v in by['env_pbr_p5'].items() if k in hexp})                           # env_pbr_p5 with another patcher
        f6 = by['env_pbr_foliage_p6']['params']
        self.assertEqual({k: v for k, v in f6.items() if k in by['env_pbr_p5']['params']}, by['env_pbr_p5']['params'])
        self.assertEqual((f6['grass'], f6['hex'], f6['foliage']),
                         (True, True, {'NXR_FOL_LOD_NEAR': 19.0, 'NXR_FOL_LOD_FAR': 24.0, 'NXR_FOL_DENSITY': 1.25, 'NXR_GRASS_SUBSTEPS': 2}))

    def test_phase7_is_the_look_in_use_with_five_changes(self):
        """docs/phase7.md: a look beside the one in use, which stays the default."""
        sh = json.loads((RECIPE / 'game.json').read_text())['shaders']
        old, new = sh['sets']['phase6_fast_1440p'], sh['sets']['phase7_1440p']
        swap = {'agx_hdr': 'rich_tone', 'env_light_p5': 'env_light_p7', 'adaptive_grade': 'adaptive_grade_p7', 'char_npr_p6_crisp': 'char_npr_p7'}
        self.assertEqual(new, [swap.get(i, i) for i in old] + ['scene_aa'])
        hosts = sh.get('set_host', {}); self.assertEqual(hosts.get('phase7_1440p'), hosts.get('phase6_fast_1440p'))
        self.assertEqual(sh['set_env']['phase7_1440p'], sh['set_env']['phase6_fast_1440p'])
        self.assertEqual([p['id'] for p in json.loads((RECIPE / 'shader_patches.json').read_text())['patches']][-1], 'scene_aa')      # behind the rest: its sample runs first

    def test_the_bold_look_is_phase7_with_its_own_light_and_leaves(self):
        """docs/phase7_showcase.md: same host and settings as phase7_1440p, never the default; what it replaces is gone from the set."""
        sh = json.loads((RECIPE / 'game.json').read_text())['shaders']
        base, bold = sh['sets']['phase7_1440p'], sh['sets']['phase7_showcase']
        swap = {'rich_tone': 'rich_tone_show', 'char_npr_p7': 'char_npr_show', 'char_mip_crisp': 'char_mip_show', 'env_light_p7': 'env_light_show'}
        added = ['char_cloth_show', 'env_leaf_show', 'water_light_show', 'env_sky_show']
        self.assertEqual([i for i in bold if i not in added], [swap.get(i, i) for i in base])
        self.assertEqual(len(bold), len(base) + len(added)); self.assertNotEqual(sh.get('default'), 'phase7_showcase')
        for k in ('set_host', 'set_env'): self.assertEqual(sh.get(k, {}).get('phase7_showcase'), sh.get(k, {}).get('phase7_1440p'), k)

    def test_pcss_is_the_handoffs_entry_narrowed_to_what_it_patches(self):
        """docs/pcss_handoff.md, section 5: the entry, full_size off (the five full-size shaders stay stock). By key, because
        apply stops on a shader a patcher refuses, and the handoff's selection reaches those five."""
        by = {p['id']: p for p in json.loads((RECIPE / 'shader_patches.json').read_text())['patches']}
        p = by['pcss']
        self.assertEqual(p['params'], {'full_size': False})
        self.assertEqual(p['members'], {'shadow_map': 'sShadow', 'shadow': 'sShadowBuffer', 'depth': 'sDepth'})
        self.assertEqual({k: v for k, v in p['select'].items() if k != 'keys'},
                         {'role': ['SHADOW_DEPTH', 'ENV_WORLD', 'CHAR_CEL'], 'sub': ['shadow_resolve', 'deferred_light'], 'stage': 'ps', 'has_samplers_any': ['sShadow', 'sShadowBuffer']})
        self.assertEqual(len(p['select']['keys']), 7); self.assertIn('7b35ad356a867f43', p['select']['keys'])        # the resolve
        order = list(by)                                                        # patches run in the order of this file, not of the set: the light's shadow power must
        for light in ('env_light_p5', 'env_light_p7', 'env_light_show'): self.assertLess(order.index(light), order.index('pcss'), light)      # get the filtered value
        sets = json.loads((RECIPE / 'game.json').read_text())['shaders']['sets']
        for name, ids in sets.items():
            if name.startswith('phase6') and name != 'phase6_nopcss':
                self.assertEqual(ids.index('pcss'), ids.index('env_light_p5') + 1, name)                          # right after env_light_p5
            elif name == 'phase7_1440p': self.assertEqual(ids.index('pcss'), ids.index('env_light_p7') + 1)
            elif name == 'phase7_showcase': self.assertEqual(ids.index('pcss'), ids.index('env_light_show') + 1)
            else: self.assertNotIn('pcss', ids, name)                                                                # Phase 3, 4, 5 and the A/B set
        self.assertEqual(sets['phase6_nopcss'], [i for i in sets['phase6'] if i != 'pcss'])
        order = [x['id'] for x in json.loads((RECIPE / 'shader_patches.json').read_text())['patches']]
        self.assertLess(order.index('env_light_p5'), order.index('pcss'))                                          # and behind it in the file, which is what chains

    @unittest.skipUnless(HOST_GI.is_file(), 'nxnative nxremaster-one is not on this machine')
    def test_half_gi_read_is_the_hosts_file(self):
        ours = (REPO / 'core/shaders/half_gi_read.metal').read_text()
        self.assertTrue(ours.endswith(HOST_GI.read_text()))
        self.assertTrue(all(l.startswith('//') for l in ours[:-len(HOST_GI.read_text())].splitlines()))

    @unittest.skipUnless(HOST_AO.is_file(), 'nxnative nxremaster-one is not on this machine')
    def test_half_ao_read_is_the_hosts_file(self):
        ours = (REPO / 'core/shaders/half_ao_read.metal').read_text()
        self.assertTrue(ours.endswith(HOST_AO.read_text()))
        self.assertTrue(all(l.startswith('//') for l in ours[:-len(HOST_AO.read_text())].splitlines()))


class HalfAo(unittest.TestCase):
    P5 = {'NXR_GTAO_RADIUS': '0.12', 'NXR_GTAO_STRENGTH': '1.0', 'NXR_GTAO_POWER': '1.6', 'NXR_GTAO_QUAD': '1', 'NXR_GTAO_STEPS': '3'}

    def patch(self, **kw):
        return patchers.apply(fixtures.composite(), 'ao', 'scene_ao', scene='fp_t_tcb_C', defines=self.P5, **kw)

    def test_the_read_goes_ahead_of_the_shaders_own_occlusion(self):
        text, rep = self.patch(half_ao_slot=5)
        self.assertEqual(rep, {'hooks': 1, 'half_ao': True})
        self.assertIn('    if (nxr_vis < 0.0 && nxr_half_ao_has(nxr_half_ao)) nxr_vis = nxr_half_ao_read(nxr_half_ao, nxr_scene_depth, gl_FragCoord.xy);\n'
                      '    nxr_vis = nxr_gtao_once(nxr_vis, nxr_scene_depth, select(_1322, float2(0.0), isnan(_1322)));\n    _64.xyz = nxr_gtao_shade(_64.xyz, nxr_vis);\n', text)
        entry = next(l for l in text.splitlines() if l.startswith('fragment '))
        for decl in ('depth2d<float> nxr_scene_depth [[texture(1)]]', 'texture2d<float> nxr_half_ao [[texture(5)]]', 'float4 gl_FragCoord [[position]]'):
            self.assertIn(decl, entry)
        self.assertEqual(list(V.modules(text)), ['gtao', 'half_ao_read'])

    def test_without_the_slot_the_text_is_what_it_was(self):
        plain, rep = self.patch()
        self.assertEqual(rep, {'hooks': 1}); self.assertNotIn('half_ao', plain); self.assertNotIn('texture(5)', plain)
        with_slot = self.patch(half_ao_slot=5)[0]
        # only additions: the hook line, the module, and two parameters on the body, its call and the entry point
        sig = lambda l: 'nxr_scene_depth' in l and ('dm_body_main0(' in l or l.startswith('fragment '))
        gone = [l for l in with_slot.splitlines() if 'nxr_half_ao_has(nxr_half_ao)' not in l]
        self.assertEqual([l for l in plain.splitlines() if not sig(l)], [l for l in V_strip(gone, 'half_ao_read') if not sig(l)])
        self.assertEqual(len([l for l in plain.splitlines() if sig(l)]), 3)

    def test_one_half_size_pass_at_most(self):
        with self.assertRaises(PatchError): self.patch(half_ao_slot=5, half_slot=5)

    def test_the_sharpness_define_goes_to_the_reader_only(self):
        text, _ = patchers.apply(fixtures.composite(), 'ao', 'scene_ao', scene='fp_t_tcb_C', defines={**self.P5, 'NXR_AO_SHARP': '20.0'}, half_ao_slot=5)
        m = V.modules(text)
        self.assertIn('#define NXR_AO_SHARP 20.0', m['half_ao_read']); self.assertNotIn('NXR_AO_SHARP', m['gtao'])

    @unittest.skipUnless(HAVE_METAL, 'no Metal compiler')
    def test_it_compiles(self):
        self.assertEqual(V.metal_strict(self.patch(half_ao_slot=5)[0]), '')
        self.assertEqual(V.metal_strict('#include <metal_stdlib>\nusing namespace metal;\n' + (REPO / 'core/shaders/half_ao_read.metal').read_text()), '')


class HalfGi(unittest.TestCase):
    """ssgi_bounce's half_gi_slot: the host's half-size bounce in slot 7 in place of the composite's own rays."""
    def base(self):
        return patchers.apply(fixtures.composite(), 'sun', 'sun_post', scene='fp_t_tcb_C', depth_slot=1, gbuf_slot=4, post_light=True, bloom='fp_t_tcb_10')[0]

    def test_one_read_in_place_of_the_gather(self):
        text, rep = patchers.apply(self.base(), 'gi', 'ssgi_bounce', half_gi_slot=7, defines={'NXR_SSGI_STRENGTH': '1.0'})
        self.assertEqual(rep, {'bounce': True, 'gbuf': True, 'view': False, 'half_gi': True})
        entry = next(l for l in text.splitlines() if l.startswith('fragment '))
        self.assertIn('texture2d<float> nxr_half_gi [[texture(7)]]', entry); self.assertIn('float4 gl_FragCoord [[position]]', entry)
        body = text[text.index('main0_out dm_body_main0('):]
        self.assertEqual(body.count('nxr_half_gi_read(nxr_half_gi, gl_FragCoord.xy)'), 1)
        self.assertIn('    if (nxr_half_gi_has(nxr_half_gi)) nxr_gi_hdr = nxr_ssgi_bounce_from(nxr_gi_hdr, nxr_half_gi_read(nxr_half_gi, gl_FragCoord.xy) * ', body)
        self.assertNotIn('nxr_ssgi_bounce(', body); self.assertNotIn('nxr_ssgi_gather(', body)        # no rays in the composite
        lines = body.splitlines()
        self.assertLess(next(i for i, l in enumerate(lines) if 'nxr_ssgi_bounce_from(' in l), next(i for i, l in enumerate(lines) if 'float3 nxr_sun_hdr = nxr_sun_post(' in l))
        self.assertEqual(V.check_symbols(text), []); self.assertIn('half_gi_read', V.modules(text))

    def test_the_receivers_side_is_ssgi_bounces_own(self):
        src = (REPO / 'core/shaders/ssgi_bounce.metal').read_text()
        fn = src[src.index('static inline float3 nxr_ssgi_bounce_from('):]
        self.assertIn('nxr_ssgi_apply(hdr, gathered, nxr_gi_z(depth.sample(nxr_gi_pt, uv, level(0))), sky)', fn)
        self.assertIn('if (NXR_SSGI_STRENGTH <= 0.0 || depth.get_width() <= 1u) return hdr;', fn)

    def test_refusals(self):
        with self.assertRaises(PatchError): patchers.apply(self.base(), 'gi', 'ssgi_bounce', half_gi_slot=7, camera_buffer=26)
        with self.assertRaises(PatchError): patchers.apply(fixtures.composite(), 'gi', 'ssgi_bounce', half_gi_slot=7)      # no post_light hook

    def test_without_the_slot_the_patcher_is_what_it_was(self):
        text, rep = patchers.apply(self.base(), 'gi', 'ssgi_bounce', defines={'NXR_SSGI_STRENGTH': '1.0'})
        self.assertEqual(rep, {'bounce': True, 'gbuf': True, 'view': False}); self.assertNotIn('nxr_half_gi', text); self.assertNotIn('texture(7)', text)

    @unittest.skipUnless(HAVE_METAL, 'no Metal compiler')
    def test_it_compiles_with_the_half_size_occlusion_beside_it(self):
        text = patchers.apply(self.base(), 'ao', 'scene_ao', scene='fp_t_tcb_C', defines=HalfAo.P5, half_ao_slot=5)[0]
        text = patchers.apply(text, 'gi', 'ssgi_bounce', half_gi_slot=7, defines={'NXR_SSGI_STRENGTH': '1.0'})[0]
        self.assertEqual(V.metal_strict(text), ''); self.assertEqual(V.check_symbols(text), [])
        slots = {(k, i): n for k, i, _, n in V.entry_slots(text)}
        self.assertEqual({i: slots[('texture', i)] for i in (1, 4, 5, 7)}, {1: 'nxr_scene_depth', 4: 'nxr_scene_gbuf', 5: 'nxr_half_ao', 7: 'nxr_half_gi'})


def V_strip(lines, module):
    """`lines` without one module's block (its marker lines, its text and the blank line after)."""
    out, skip = [], False
    for l in lines:
        if l == f'{V.MARK}module {module}': skip = True
        if not skip: out.append(l)
        if l == f'{V.MARK}end {module}': skip = 'blank'
        elif skip == 'blank': skip = False
    return out


class HexFoliage(unittest.TestCase):
    def test_hex_true_is_env_pbr_hex_with_the_foliage_module(self):
        both, rep = patchers.apply(fixtures.env_gbuffer(), 'g', 'env_pbr_foliage', **POM, hex=True)
        hexg, _ = patchers.apply(fixtures.env_gbuffer(), 'g', 'env_pbr_hex', **POM, grass=True)
        self.assertTrue(rep['hex'] and rep['foliage'] and rep['grass'])
        self.assertEqual(sorted(V.modules(both)), ['env_hextile', 'env_pbr_sample', 'foliage_v2'])
        self.assertEqual(sorted(V.modules(hexg)), ['env_hextile', 'env_pbr_sample', 'shell_grass'])
        body = lambda t, drop: [l for l in V_strip(t.splitlines(), drop) if 'nxr_grass_albedo(' not in l and 'nxr_foliage_albedo(' not in l]
        self.assertEqual(body(both, 'foliage_v2'), body(hexg, 'shell_grass'))                                 # the module and the albedo line are the difference
        lines = both.splitlines()
        self.assertLess(next(i for i, l in enumerate(lines) if 'nxr_hex_albedo(' in l and l.startswith('    if ')),
                        next(i for i, l in enumerate(lines) if l.startswith('    ') and ' = nxr_foliage_albedo(nxr_gh, ' in l))        # the blades colour the hex-tiled ground
        self.assertEqual(V.check_symbols(both), [])

    def test_without_hex_it_is_the_handoffs_patcher(self):
        plain, rep = patchers.apply(fixtures.env_gbuffer(), 'g', 'env_pbr_foliage', **POM)
        self.assertNotIn('hex', rep); self.assertNotIn('nxr_hex', plain)
        with self.assertRaises(PatchError): patchers.apply(fixtures.env_gbuffer(), 'g', 'env_pbr_foliage', **POM, hex_mode='free')

    @unittest.skipUnless(HAVE_METAL, 'no Metal compiler')
    def test_it_compiles(self):
        for kw in ({}, {'hex_mode': 'free'}, {'foliage': {'NXR_FOL_BLADES': 2}}):
            with self.subTest(kw): self.assertEqual(V.metal_strict(patchers.apply(fixtures.env_gbuffer(), 'g', 'env_pbr_foliage', **POM, hex=True, **kw)[0]), '')


class Checker(unittest.TestCase):
    ENTRY = ('fragment main0_out main0(main0_in in [[stage_in]], constant spvDescriptorSetBuffer0& spvDescriptorSet0 [[buffer(0)]], '
             'constant dm_blend_state& dm_blend [[buffer(28)]]{})\n{{\n}}\n')

    def test_entry_slots(self):
        t = self.ENTRY.format(', depth2d<float> nxr_scene_depth [[texture(1)]], texture2d<float> nxr_scene_gbuf [[texture(4)]]')
        self.assertEqual(V.entry_slots(t), [('buffer', 0, 'constant spvDescriptorSetBuffer0&', 'spvDescriptorSet0'), ('buffer', 28, 'constant dm_blend_state&', 'dm_blend'),
                                            ('texture', 1, 'depth2d<float>', 'nxr_scene_depth'), ('texture', 4, 'texture2d<float>', 'nxr_scene_gbuf')])
        self.assertEqual(V.check_slots(t, self.ENTRY.format('')), [])

    def test_slot_problems_are_named(self):
        stock = self.ENTRY.format('')
        two = self.ENTRY.format(', depth2d<float> nxr_scene_depth [[texture(1)]], texture2d<float> nxr_other [[texture(1)]]')
        self.assertTrue(any('texture(1) is declared twice' in p for p in V.check_slots(two, stock)))
        wrong = self.ENTRY.format(', texture2d<float> nxr_scene_depth [[texture(1)]]')
        self.assertTrue(any('the contract says `depth2d<float> nxr_scene_depth`' in p for p in V.check_slots(wrong, stock)))
        off = self.ENTRY.format(', texture2d<float> nxr_new [[texture(9)]]')
        self.assertTrue(any('not a slot of the contract' in p for p in V.check_slots(off, stock)))
        own = self.ENTRY.format(', texture2d<float> game_tex [[texture(9)]]')
        self.assertEqual(V.check_slots(own, own), [])                                             # the game's own parameter is not ours to judge

    def test_symbol_problems_are_named(self):
        def mod(name, code): return f'{V.MARK}module {name}\n{code}\n{V.MARK}end {name}\n\n'
        a = mod('a', '#ifndef NXR_X\n#define NXR_X 1.0   // one\n#endif\nstatic inline float nxr_f(float x) { return x; }')
        self.assertEqual(V.check_symbols(a + mod('b', '#ifndef NXR_X\n#define NXR_X 1.0\n#endif\nstatic inline float nxr_g(float x) { return x; }')), [])
        p = V.check_symbols(a + mod('b', '#ifndef NXR_X\n#define NXR_X 2.0\n#endif\nstatic inline float nxr_f(float2 x) { return x.x; }'))
        self.assertEqual(len(p), 2)
        self.assertTrue(any('`nxr_f` is defined by module a and by module b' in x for x in p))
        self.assertTrue(any('tunable `NXR_X` defaults to `1.0` in module a and to `2.0` in module b' in x for x in p))

    def test_the_contract_covers_slots_json(self):
        slots = json.loads((REPO / 'core/shaders/slots.json').read_text())['textures']
        for s in slots.values():
            typ, name = s['declaration'].split(' [[')[0].rsplit(' ', 1)
            self.assertIn((typ, name), V.SLOTS[('texture', s['slot'])])


class FastSets(unittest.TestCase):
    """phase6_fast / phase6g_fast: the switches of nxnative's half-size passes (docs/phase6_host_handoff.md there)."""
    CFG = json.loads((RECIPE / 'game.json').read_text())

    def test_the_sets(self):
        s = self.CFG['shaders']['sets']
        self.assertEqual(s['phase6_fast'], [('gtao_p6h' if i == 'gtao_p5' else i) for i in s['phase6']] + ['ssgi_bounce_half'])
        want_crisp = lambda ids: [x for i in ids if i != 'env_sky_clouds_quad'
                                  for x in (('char_npr_p6_crisp', 'char_mip_crisp') if i == 'char_npr_p6' else (i,))]
        self.assertEqual(s['phase6_fast_1440p'], want_crisp(s['phase6_fast']))
        self.assertEqual(s['phase6g_fast'], want_crisp([('gtao_p6h' if i == 'gtao_p5' else i) for i in s['phase6g']] + ['ssgi_bounce_half']))
        self.assertEqual(s['phase6h'], [('gtao_p6h' if i == 'gtao_p5' else i) for i in s['phase6']])     # the occlusion alone
        for name, ids in s.items(): self.assertFalse('ssgi_bounce' in ids and 'ssgi_bounce_half' in ids, name)

    def test_switches_host_and_table(self):
        sh = self.CFG['shaders']
        for name in ('phase6_fast', 'phase6_fast_1440p', 'phase6g_fast'):
            env = sh['set_env'][name]
            self.assertEqual({k: env[k] for k in ('DM_HALF_RES_AO', 'DM_CAMERA_BLOCK', 'DM_HALF_RES_TEMPORAL')}, {'DM_HALF_RES_AO': '1', 'DM_CAMERA_BLOCK': '1', 'DM_HALF_RES_TEMPORAL': '1'})
            expected_table = '{recipe}/camera_uniforms_grass.tsv' if name == 'phase6g_fast' else '{recipe}/camera_uniforms.tsv'
            self.assertEqual(env['DM_CAMERA_BLOCK_TABLE'], expected_table)
            self.assertEqual(env['DM_HALF_RES_AO_TUNE'], 'radius=0.12,power=1.6,fov=0.36397')                # the host handoff's section 4: the exploration camera
            self.assertEqual((env['DM_HALF_RES_SSGI'], env['DM_HALF_RES_SSGI_TUNE']), ('1', 'zoff=0.0001667,normal=0'))
            self.assertTrue(V.has_half_passes(sh.get('set_host', {}).get(name) or self.CFG['host']), name)
        self.assertEqual(sh['set_env']['phase6_fast_1440p']['DM_PRESENT_UPSCALE'], 'metalfx')
        self.assertNotIn('DM_PRESENT_UPSCALE', sh['set_env']['phase6_fast'])
        self.assertEqual(sh['set_env']['phase6g_fast']['DM_SHELL_GRASS_LAYERS'], '6')
        self.assertEqual(sh['set_env']['phase6g_fast']['DM_SHELL_GRASS_CULL'], '1')
        self.assertEqual(sh['set_env']['phase6g_fast']['DM_PRESENT_UPSCALE'], 'metalfx')
        self.assertEqual(self.CFG['grass']['set_params']['phase6g_fast'], {'reach': 0.03, 'stand': 0.08, 'lod': '800 2400 0.55 0.60'})
        self.assertEqual((self.CFG['env']['DM_EXPOSE_SCENE_DEPTH'], self.CFG['env']['DM_EXPOSE_SCENE_GBUF']), ('1', '1'))
        self.assertEqual(sh['set_env']['phase6h'], {'DM_HALF_RES_AO': '1', 'DM_HALF_RES_AO_FS': sh['set_env']['phase6_fast']['DM_HALF_RES_AO_FS'], 'DM_HALF_RES_AO_TUNE': 'radius=0.12,power=1.6'})
        pl = (REPO / 'core/shaders/post_light.metal').read_text()
        self.assertIn('#define NXR_PL_DEPTH_OFFSET 0.0001667', pl); self.assertIn('#define NXR_PL_TAN_HALF_FOV_Y 0.36397', pl)   # the same camera
        rows = [r.split('\t') for r in (RECIPE / 'camera_uniforms.tsv').read_text().splitlines() if r and not r.startswith('#')]
        self.assertEqual(len(rows), 121)                                                    # the 121 G-buffer vertex shaders
        for r in rows:
            self.assertRegex(r[0], '^[0-9a-f]{16}$'); self.assertEqual((r[1], r[4]), ('vs', 'mW2P')); self.assertIn(int(r[3]), (0, 16, 32))
        grows = [r.split('\t') for r in (RECIPE / 'camera_uniforms_grass.tsv').read_text().splitlines() if r and not r.startswith('#')]
        self.assertGreater(len(grows), 121)
        self.assertTrue(any(r[4] == 'aPos' for r in grows) and any(r[4] == 'mL2W' for r in grows))

    def test_the_contract_has_the_new_slots(self):
        self.assertEqual(V.SLOTS[('texture', 6)], [('texture2d<float>', 'nxr_half_prev')])
        self.assertEqual(V.SLOTS[('texture', 7)], [('texture2d<float>', 'nxr_half_gi')])
        self.assertEqual(V.SLOTS[('buffer', 26)], [('constant nxr_camera&', 'nxr_cam')])
        doc = json.loads((REPO / 'core/shaders/slots.json').read_text())
        self.assertEqual((doc['textures']['half_prev']['slot'], doc['buffers']['camera']['slot'], doc['buffers']['grass']['slot']), (6, 26, 27))
        for b in doc['buffers'].values():
            typ, name = b['declaration'].split(' [[')[0].rsplit(' ', 1)
            self.assertIn((typ, name), V.SLOTS[('buffer', b['slot'])])
        self.assertIn('struct nxr_camera', (REPO / 'core/shaders/nxr_camera.metal').read_text())


@unittest.skipUnless(HAVE_GAME, 'FE3H build not on this machine')
class HostRules(unittest.TestCase):
    """The checker refuses a fast set whose switches the host would not take (a broken copy of the recipe in a temporary folder)."""
    def broken(self, change):
        import shutil, tempfile
        d = Path(tempfile.mkdtemp(prefix='nxr_p6_')); self.addCleanup(shutil.rmtree, d, True)
        shutil.copytree(RECIPE, d / 'g')
        cfg = json.loads((d / 'g/game.json').read_text()); change(cfg, d / 'g'); (d / 'g/game.json').write_text(json.dumps(cfg))
        return V.verify('g', ['phase6_fast'], compile_=False, recipes=d, log=lambda *_: None)['phase6_fast']['problems']

    def test_the_recipe_as_it_is_passes(self): self.assertEqual(self.broken(lambda c, d: None), [])

    def test_history_without_the_camera_block(self):
        self.assertTrue(any('DM_HALF_RES_TEMPORAL=1 needs' in p for p in self.broken(lambda c, d: c['shaders']['set_env']['phase6_fast'].pop('DM_CAMERA_BLOCK'))))

    def test_camera_block_without_its_table(self):
        self.assertTrue(any('needs its table' in p for p in self.broken(lambda c, d: (d / 'camera_uniforms.tsv').unlink())))
        self.assertTrue(any('no mW2P row' in p for p in self.broken(lambda c, d: (d / 'camera_uniforms.tsv').write_text('# empty\n'))))

    def test_slot_7_without_its_switch(self):
        self.assertTrue(any('DM_HALF_RES_SSGI=1 is not in' in p for p in self.broken(lambda c, d: c['shaders']['set_env']['phase6_fast'].pop('DM_HALF_RES_SSGI'))))
        self.assertTrue(any('no shader reads slot 7' in p for p in self.broken(lambda c, d: c['shaders']['sets']['phase6_fast'].remove('ssgi_bounce_half'))))

    def test_slot_5_without_the_switch_or_the_host(self):
        self.assertTrue(any('DM_HALF_RES_AO=1 is not in' in p for p in self.broken(lambda c, d: c['shaders']['set_env']['phase6_fast'].update(DM_HALF_RES_AO='0'))))
        def on(host, **sets): return lambda c, d: (c.update(host=host), c['shaders'].update(set_host=sets))
        old, one = '~/nxnative/.claude/worktrees/nxremix-gbuf/dm/host/gen/010055D009F78000/dmhost', '~/nxnative/dm/host/gen/dmhost'
        self.assertTrue(any('half-size passes' in p for p in self.broken(on(old))))
        self.assertEqual(self.broken(on(one)), [])                                                    # the one engine: no set names a host of its own
        self.assertTrue(any('half-size passes' in p for p in self.broken(on(one, phase6_fast=old))))
        self.assertTrue(any('DM_HALF_RES_AO_FS names' in p for p in self.broken(lambda c, d: c['shaders']['set_env']['phase6_fast'].update(DM_HALF_RES_AO_FS='1abcf3e67b889673'))))


@unittest.skipUnless(HAVE_GAME, 'FE3H build not on this machine')
class Fe3h(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        keys = COMPOSITES + ['9d57cbd5a45eb396', 'aaf44c8c56ed0efb', '765f636b8206e97c', '7b35ad356a867f43', '094a2d11253f126c']   # composites, adaptation pass, sky, the Academy lawn, the shadow resolve, character lighting
        cls.res = V.verify(sets=PHASE6, compile_=HAVE_METAL, jobs=3, log=lambda *_: None, compile_keys=keys)

    def test_no_problem_in_any_phase6_set(self):
        for name in PHASE6: self.assertEqual(self.res[name]['problems'], [], name)

    def test_coverage(self):
        want = {'agx_hdr': [3, 3], 'gtao_p5': [3, 3], 'char_npr_p6': [127, 127], 'env_pbr_hex': [119, 119], 'bloom_warm': [2, 2], 'env_light_p5': [8, 8], 'pcss': [7, 7],
                'sun_post_ag': [3, 3], 'sun_relay': [1, 1], 'bloom_bright': [1, 1], 'adaptive_grade': [3, 3], 'grade_key': [1, 1], 'env_sky_clouds_quad': [4, 4]}
        self.assertEqual(self.res['phase6']['patches'], want)
        self.assertEqual(self.res['phase6_1800p'], self.res['phase6'])
        for name in PHASE6: self.assertEqual(self.res[name]['shaders'], {'phase6_ng': 331, 'phase6_water': 266, 'phase6_nopcss': 264, 'phase6_fast_1440p': 407, 'phase6g_fast': 407, 'phase7_1440p': 407}.get(name, 265), name)
        ng, wa = self.res['phase6_ng'], self.res['phase6_water']
        self.assertEqual([ng['patches'][i] for i in ('char_ng_tag_hair', 'char_ng_tag_skin', 'char_ng_tag_metal', 'char_nextgen')], [[44, 44], [10, 10], [12, 12], [71, 71]])
        self.assertEqual((ng['modules']['char_nextgen'], ng['modules']['char_backlit_rim']), (71, 127))      # behind char_npr_p6, in the same shaders
        self.assertEqual((wa['patches']['water_surface_p6'], wa['patches']['water_light_p6'], wa['modules']['env_water_p6']), ([1, 1], [1, 1], 2))
        self.assertEqual(self.res['phase6g']['patches']['env_pbr_foliage_p6'], [119, 119])
        self.assertEqual(self.res['phase6h']['patches']['gtao_p6h'], [3, 3]); self.assertEqual(self.res['phase6_gi']['patches']['ssgi_bounce'], [3, 3])
        self.assertEqual((self.res['phase6g']['modules']['foliage_v2'], self.res['phase6g']['modules']['env_hextile']), (76, 96))

    def test_slot_map(self):
        base = {'texture(1) depth2d<float> nxr_scene_depth', 'texture(2) texture2d<float> nxr_normal', 'texture(3) texture2d<float> nxr_rough',
                'texture(4) texture2d<float> nxr_scene_gbuf'}
        for name in ('phase6', 'phase6_1800p', 'phase6_1440p', 'phase6_gi', 'phase6_ng', 'phase6_water', 'phase6_nopcss'): self.assertEqual(set(self.res[name]['slots']), base, name)
        fast = {'texture(5) texture2d<float> nxr_half_ao', 'texture(7) texture2d<float> nxr_half_gi'}
        for name in ('phase6_fast', 'phase6_fast_1440p'): self.assertEqual(set(self.res[name]['slots']), base | fast, name)
        self.assertEqual(set(self.res['phase6g_fast']['slots']), base | fast | {'buffer(27) constant nxr_grass_params& nxr_grass_c'})
        for name in ('phase6_fast', 'phase6_fast_1440p', 'phase6g_fast'): self.assertEqual((self.res[name]['modules']['half_gi_read'], self.res[name]['modules']['half_ao_read'], self.res[name]['modules']['ssgi_bounce']), (3, 3, 3), name)
        self.assertEqual(set(self.res['phase6g']['slots']), base | {'buffer(27) constant nxr_grass_params& nxr_grass_c'})
        self.assertEqual(set(self.res['phase6h']['slots']), base | {'texture(5) texture2d<float> nxr_half_ao'})

    def test_the_half_ao_switch_names_the_shaders_that_read_slot_5(self):
        for name in ('phase6h', 'phase6_fast', 'phase6_fast_1440p', 'phase6g_fast'):
            env = json.loads((RECIPE / 'game.json').read_text())['shaders']['set_env'][name]
            self.assertEqual(env['DM_HALF_RES_AO_FS'].split(','), COMPOSITES, name)
        self.assertEqual(self.res['phase6']['modules']['env_pcss'], 7); self.assertNotIn('env_pcss', self.res['phase6_nopcss']['modules'])
        self.assertEqual({k: v for k, v in self.res['phase6_fast']['patches'].items() if k != 'ssgi_bounce_half'}, self.res['phase6h']['patches'])
        self.assertEqual(self.res['phase6_fast']['patches']['ssgi_bounce_half'], [3, 3])                        # verify() compared it with the patched texts

    def test_phase5_is_untouched_by_the_merge(self):
        """The Phase 5 sets patch the shaders they patched, with the patches they had (the A/B baseline)."""
        res = V.verify(sets=['phase5', 'phase5_1440p', 'phase5_1800p', 'phase5g', 'phase5h'], compile_=False, log=lambda *_: None)
        for name, r in res.items(): self.assertEqual(r['problems'], [], name)
        self.assertEqual(res['phase5']['patches'], {'agx_hdr': [3, 3], 'gtao_p5': [3, 3], 'char_npr_p5': [9, 9], 'char_npr_p5f': [118, 118], 'env_pbr_p5': [119, 119], 'bloom_warm': [2, 2],
                                                   'env_light_p5': [8, 8], 'sun_post_p5': [3, 3], 'sun_relay': [1, 1], 'bloom_bright': [1, 1]})
        self.assertEqual(set(res['phase5']['modules']), {'agx_hdr', 'bloom_bright', 'bloom_warm', 'char_npr_upgrade', 'env_light', 'env_pbr_sample', 'gtao', 'post_light', 'sun_post'})


if __name__ == '__main__':
    unittest.main()
