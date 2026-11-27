"""Offline tests. Run from the repository root:

    python3 -m unittest discover -s core/tests -v

Three layers:
* always: parsers, rule engine, patchers on hand-written fixtures, the binary patch logic, colour math;
* when Xcode's Metal compiler is present: every module and every patched fixture compiles;
* when FE3H's nxnative build is on this Mac (NXR_FE3H_BUILD, default ~/games/FE3H-nxnative/010055D009F78000_build):
  the patchers against the game's stock MSL, read in place, compiled, nothing written.
"""
import importlib.util, json, os, shutil, struct, subprocess, sys, tempfile, unittest, zlib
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
        self.assertEqual(s[0].coord, 'select(_421, float2(0.0), isnan(_421))')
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
        self.assertIn('_88.xy = nxr_env_normal(_88.xy, nxr_normal, select(_421, float2(0.0), isnan(_421)));', text)
        self.assertIn('_106.x = nxr_env_gloss(_106.x, nxr_rough,', text)
        self.assertIn('texture2d<float> nxr_normal [[texture(2)]], texture2d<float> nxr_rough [[texture(3)]])', text)
        with self.assertRaises(PatchError): patchers.apply(fixtures.composite(), 'env', 'env_pbr', normal='fp_t_tcb_1E', spec=None)

    def test_stock_statements_untouched(self):
        """A patch only adds lines: every stock line survives, in order (entry signatures and body calls gain a parameter)."""
        for fx, args in ((fixtures.composite(), ('gtao', 'scene_ao', {'scene': 'fp_t_tcb_C'})), (fixtures.char_light(), ('npr', 'char_npr', {'ramp': 'fp_t_tcb_A', 'depth': 'fp_t_tcb_E'}))):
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
        cls.report, cls.texts = apply_mod.run(TITLE, EXTRACT, LIB, cls.roles, cls.patches)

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
        for rep in r.values(): self.assertEqual(sum(rep['skipped'].values()), 0, rep['skipped'])

    def test_roles_of_patched_shaders(self):
        want = {'agx_hdr': 'POST_PRE_UI', 'gtao': 'POST_PRE_UI', 'char_npr': 'CHAR_CEL', 'env_pbr': 'ENV_WORLD'}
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
