"""Foliage V2 (core/shaders/foliage_v2.metal, core/shader_patcher/foliage_v2.py), offline. Run from the repository root:

    python3 -m unittest core.tests.test_foliage_v2 -v

The same three layers as test_core.py: always (the module's contract with the host and the patcher on a hand-written
fixture), with Xcode's Metal compiler (the patched fixture compiles; the preview harness builds, and on a Mac with a
Metal device runs its self-test), and with FE3H's nxnative build on this Mac (every real env_pbr G-buffer shader
patched and compiled, read in place, nothing written). No game is started by any of it.
"""
import copy, json, os, re, shutil, subprocess, sys, tempfile, unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
from core.shader_patcher import apply as apply_mod, foliage_v2, patchers   # noqa: E402
from core.shader_patcher.msl import PatchError                              # noqa: E402
from core.tests import fixtures                                             # noqa: E402
from core.tests.test_core import EXTRACT, HAVE_GAME, HAVE_METAL, LIB, TITLE  # noqa: E402

MOD = (REPO / 'core/shaders/foliage_v2.metal').read_text()
OLD = (REPO / 'core/shaders/shell_grass.metal').read_text()
POM = dict(normal='fp_t_tcb_C', spec='fp_t_tcb_A', albedo='fp_t_tcb_8', gloss_channel='x', pom_scale=0.035, pom_steps=16)
CAM = dict(viewport=[3840, 2160], defines={'NXR_POM_TAN_HALF_FOV_Y': '0.36397'})
FRAMEWORKS = ['Metal', 'Foundation', 'ImageIO', 'CoreGraphics', 'CoreText']


def function(name, text=MOD):
    """The text of one function of the module, from its signature to the closing brace in column 0."""
    at = text.index(name)
    return text[at:text.index('\n}\n', at)]


class Module(unittest.TestCase):
    def test_it_keeps_the_hosts_constants_and_the_shell_grass_calls(self):
        """A drop-in: the 48 bytes the host binds at fragment buffer 27, and every call the env_pbr patcher writes."""
        struct = r'struct nxr_grass_params\n\{\n.*?\n\};'
        self.assertEqual(re.search(struct, MOD, re.S)[0], re.search(struct, OLD, re.S)[0])
        for sig in ('static inline nxr_grass_hit nxr_grass(constant nxr_grass_params& g, float2 uv, float aspect, float4 frag, float weight, texture2d<float> albedo)',
                    'static inline float nxr_grass_weight(constant nxr_grass_params& g, uint reg)',
                    'static inline float3 nxr_grass_albedo(nxr_grass_hit hit, float3 albedo)',
                    'static inline bool nxr_grass_unlit(nxr_grass_hit hit, float baked)'):
            self.assertIn(sig, MOD); self.assertIn(sig, OLD)
        self.assertIn('static inline float3 nxr_foliage_albedo(nxr_grass_hit hit, float3 albedo, float3 light)', MOD)
        self.assertEqual(function('static inline bool nxr_grass_unlit('), function('static inline bool nxr_grass_unlit(', OLD))

    def test_mode_0_is_the_stock_shader(self):
        """Every draw that gets no shells: no discard asked for, the albedo returned as given, and every derivative taken
        before the first return (a derivative after a return that depends on a constant is undefined)."""
        fn = function('static inline nxr_grass_hit nxr_grass(')
        first = fn.index('    if (g.mode == 0u) return o;')
        self.assertIn('o.kill = false;', fn[:first])
        self.assertNotIn('return', fn[:first]); self.assertNotIn('dfdx', fn[first:]); self.assertNotIn('dfdy', fn[first:])
        alb = function('static inline float3 nxr_foliage_albedo(')
        self.assertTrue(alb.split('{\n', 1)[1].startswith('    if (hit.mode == 0u) return albedo;\n'))
        self.assertIn('return nxr_foliage_albedo(hit, albedo, float3(0.0));', function('static inline float3 nxr_grass_albedo('))

    def test_no_shell_fragment_past_the_far_distance(self):
        """The distance test is the first thing a grass draw's fragment meets: before the field, the wind and the loop. Past
        it a shell is discarded and the draw's own surface is the game's (mode 0 for the albedo call)."""
        fn = function('static inline nxr_grass_hit nxr_grass(')
        far = fn.index('if (dist >= float(NXR_FOL_LOD_FAR)) { o.kill = g.mode != 1u; o.mode = 0u; return o; }')
        for later in ('nxr_fol_field(', 'nxr_fol_wind(', 'for (int k = 0;', 'albedo.sample('): self.assertLess(far, fn.index(later), later)
        self.assertRegex(MOD, r'#define NXR_FOL_LOD_FAR 25\.0 ')
        self.assertIn('float dist = 1.0 / (frag.w * float(NXR_FOL_UNITS_PER_M));', fn)

    def test_the_four_features_are_in_the_blade(self):
        fn = function('static inline nxr_grass_hit nxr_grass(')
        field = function('static inline nxr_fol_place nxr_fol_field(')
        self.assertEqual(field.count('nxr_fol_noise('), 1); self.assertNotRegex(field, r'(?<!_)sin\(')     # one octave of hashes, the rest cheap waves: every shell fragment reads it
        for part in ('o.bare = ', 'o.cover = ', 'o.tall = ', 'o.dry = ', 'o.earth = '): self.assertIn(part, field)
        self.assertIn('if (here.cover <= 0.004 || g.shift_lo >= len * (here.tall + 0.15)) { o.kill = true; return o; }', fn)   # bare earth, and shells above the tallest blade here
        self.assertIn('for (int b = 0; b < blades; b++)', fn); self.assertIn('float(NXR_FOL_SPLAY)', fn)                     # a fan of blades a cell
        self.assertIn('float(NXR_FOL_TAPER)', fn); self.assertIn('float(NXR_FOL_SLENDER) * own_len * len', fn)               # a point, never a cone
        self.assertEqual(fn.count('albedo.sample('), 1); self.assertLess(fn.index('if (across >= half_px) continue;'), fn.index('albedo.sample('))   # one texture read, on a hit
        back = function('static inline float3 nxr_foliage_backlight(')
        self.assertIn('pow(saturate(dot(-lf, vf)), float(NXR_FOL_SSS_POWER))', back); self.assertIn('* hit.thin', back)
        self.assertIn('if (!(ll > 0.0) || !(hit.thin > 0.0)) return float3(1.0);', back)                                     # no light given: no backlight
        wind = function('static inline float2 nxr_fol_wind(')
        self.assertIn('nxr_fol_sin(along * f - phase + 1.2 * sw.x)', wind)                                                                 # a band that travels down the wind
        self.assertEqual(fn.count('nxr_fol_wind('), 1); self.assertEqual(fn.count('nxr_fol_field('), 1)                      # once a fragment, never a candidate

    def test_a_shell_fragment_is_cheap_until_it_is_on_a_blade(self):
        """The order that keeps it near shell_grass's cost: far distance, too short on screen, the field's early exit and
        the wind all come before the loop; in the loop a candidate costs one one-round hash; the view vectors and the
        texture read wait for a hit."""
        fn = function('static inline nxr_grass_hit nxr_grass(')
        order = ['if (dist >= float(NXR_FOL_LOD_FAR))', 'if (!(far > 0.0) || abs(det) < 1e-24 || !(len > 0.0))', 'nxr_fol_field(a0)', 'if (here.cover <= 0.004',
                 'nxr_fol_wind(a0', 'for (int k = 0;', 'nxr_fol_lattice(cell', 'if (across >= half_px) continue;', 'albedo.sample(', 'o.view = normalize(-ray);']
        at = [fn.index(x) for x in order]
        self.assertEqual(at, sorted(at))
        loop = fn[fn.index('for (int k = 0;'):]
        self.assertEqual(loop.count('nxr_fol_lattice('), 1); self.assertNotIn('nxr_fol_field(', loop); self.assertNotIn('nxr_fol_wind(', loop); self.assertNotIn('sin(', loop)
        self.assertNotIn('nxr_grass_hash', MOD)                                                                              # every hash is the one-round one
        self.assertRegex(MOD, r'#define NXR_FOL_BLADES 1 '); self.assertRegex(MOD, r'#define NXR_GRASS_SUBSTEPS 3 ')


class Patcher(unittest.TestCase):
    def test_env_pbr_foliage_is_env_pbr_grass_with_the_module_and_the_albedo_line_changed(self):
        new, rep = patchers.apply(fixtures.env_gbuffer(), 'env', 'env_pbr_foliage', **POM, **CAM)
        old, orep = patchers.apply(fixtures.env_gbuffer(), 'env', 'env_pbr', **POM, **CAM, grass=True)
        self.assertEqual(rep, {**orep, 'foliage': True, 'foliage_light': 'none: no light_world'})
        self.assertIn('// nxr:module foliage_v2\n#define NXR_FOL_TAN_HALF_FOV_Y 0.36397\n#define NXR_FOL_VIEWPORT float2(3840.0, 2160.0)\n// Foliage V2', new)
        self.assertNotIn('nxr:module shell_grass', new)
        self.assertIn('    _60.xyz = nxr_foliage_albedo(nxr_gh, _60.xyz, float3(0.0));\n', new)
        strip = lambda t: re.sub(r'// nxr:module (shell_grass|foliage_v2)\n.*?// nxr:end \1\n', '', t, flags=re.S)   # noqa: E731
        self.assertEqual(strip(new).replace('nxr_foliage_albedo(nxr_gh, _60.xyz, float3(0.0))', 'nxr_grass_albedo(nxr_gh, _60.xyz)'), strip(old))
        self.assertIn('constant nxr_grass_params& nxr_grass_c [[buffer(27)]]', new)
        with self.assertRaises(PatchError): patchers.apply(new, 'env', 'env_pbr_foliage', **POM)             # its mark refuses a second pass

    def test_the_sun_reaches_the_blades_where_the_shader_reads_the_view_matrix(self):
        """view_matrix + light_world: nxr_lv, env_pbr's own when parallax runs, this patcher's line when it does not."""
        uni = {'mWV': (0, 0, 'float4', 4)}
        sees = fixtures.env_gbuffer().replace('    float _55 = in.m_39.x;', '    float4 _50 = (*spvDescriptorSet0.fp_c3)._m0[0].xyzw + (*spvDescriptorSet0.fp_c3)._m0[1].xyzw + (*spvDescriptorSet0.fp_c3)._m0[2].xyzw;\n    float _55 = in.m_39.x;')
        kw = dict(view_matrix='mWV', light_world=[0.433, 0.5, 0.75], uniforms=uni)
        for pom in (POM, {**POM, 'pom_scale': 0}):
            text, rep = patchers.apply(sees, 'env', 'env_pbr_foliage', **pom, **CAM, **kw)
            self.assertEqual(rep['foliage_light'], 'world', pom['pom_scale'])
            self.assertEqual(text.count('    float3 nxr_lv = nxr_pom_light_view(float3(0.433, 0.5, 0.75), (*spvDescriptorSet0.fp_c3)._m0[0], (*spvDescriptorSet0.fp_c3)._m0[1], (*spvDescriptorSet0.fp_c3)._m0[2]);\n'), 1)
            self.assertLess(text.index('float3 nxr_lv = '), text.index('nxr_foliage_albedo(nxr_gh, _60.xyz, nxr_lv);'))
        text, rep = patchers.apply(fixtures.env_gbuffer(), 'env', 'env_pbr_foliage', **POM, **CAM, **kw)      # the rows are not read: no light, and it says so
        self.assertEqual(rep['foliage_light'], 'none: no mWV rows read from the uniform buffer'); self.assertNotIn('float3 nxr_lv', text)

    def test_recipe_values_and_the_shaders_that_take_no_grass(self):
        text, rep = patchers.apply(fixtures.env_gbuffer(), 'env', 'env_pbr_foliage', **POM, grass_dark=0.1, foliage={'NXR_FOL_BALD': 0.4, 'NXR_GRASS_SUBSTEPS': 6})
        self.assertIn('// nxr:module foliage_v2\n#define NXR_FOL_BALD 0.4\n#define NXR_GRASS_DARK 0.1\n#define NXR_GRASS_SUBSTEPS 6\n// Foliage V2', text)
        with self.assertRaises(PatchError): patchers.apply(fixtures.env_gbuffer(), 'env', 'env_pbr_foliage', **POM, foliage={'NXR_POM_SCALE': 1})
        none, rep = patchers.apply(fixtures.env_gbuffer(), 'env', 'env_pbr_foliage', **{**POM, 'albedo': None})                # nothing to grow blades from: env_pbr alone
        self.assertIn('grass_off', rep); self.assertNotIn('foliage', rep); self.assertNotIn('nxr_grass', none); self.assertNotIn('foliage_v2', none)
        self.assertEqual(none, patchers.apply(fixtures.env_gbuffer(), 'env', 'env_pbr', **{**POM, 'albedo': None})[0])

    @unittest.skipUnless(HAVE_METAL, 'no Metal compiler')
    def test_the_patched_fixture_compiles(self):
        uni = {'mWV': (0, 0, 'float4', 4)}
        sees = fixtures.env_gbuffer().replace('    float _55 = in.m_39.x;', '    float4 _50 = (*spvDescriptorSet0.fp_c3)._m0[0].xyzw + (*spvDescriptorSet0.fp_c3)._m0[1].xyzw + (*spvDescriptorSet0.fp_c3)._m0[2].xyzw;\n    float _55 = in.m_39.x;')
        lit = sees.replace('    out.m_44.y = 0.0;', '    out.m_44.y = _116;')
        for fx, kw in ((fixtures.env_gbuffer(), {}), (sees, dict(view_matrix='mWV', light_world=[0.433, 0.5, 0.75], uniforms=uni)),
                       (lit, dict(view_matrix='mWV', light_world=[0.433, 0.5, 0.75], uniforms=uni, grass_light=[2, 'y'], grass_dark=0.06, foliage={'NXR_FOL_BLADES': 1, 'NXR_FOL_LOD_FAR': '0.0'}))):
            text, _ = patchers.apply(fx, 'env', 'env_pbr_foliage', **POM, **CAM, **kw)
            self.assertEqual(apply_mod.metal_check(text), '')


@unittest.skipUnless(HAVE_METAL and shutil.which('clang'), 'no compiler')
class Preview(unittest.TestCase):
    def test_the_harness_builds_and_its_self_test_passes(self):
        """core/shaders/preview/foliage_preview.m: built into a scratch folder; on a Mac with a Metal device its self-test
        draws the terrain and checks mode 0 (bit for bit the stock picture), shells (blades are drawn) and the far
        distance (nothing is)."""
        with tempfile.TemporaryDirectory() as w:
            exe = Path(w) / 'foliage_preview'
            r = subprocess.run(['clang', '-O1', '-fobjc-arc', '-o', str(exe), str(REPO / 'core/shaders/preview/foliage_preview.m'), *[a for f in FRAMEWORKS for a in ('-framework', f)]], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr[:800])
            r = subprocess.run([str(exe), str(REPO / 'core/shaders'), w, 'selftest=1', 'w=640', 'h=360'], capture_output=True, text=True)
            if 'no Metal device' in r.stderr: self.skipTest('no Metal device')
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr[:800])
            self.assertRegex(r.stdout, r'selftest: mode 0 identical, shells change \d+\.\d% of the pixels, past the far distance 0 pixels')


@unittest.skipUnless(HAVE_GAME, 'FE3H build not on this machine')
class Fe3hOffline(unittest.TestCase):
    """Against the game's stock MSL, read in place. Nothing is written anywhere and no game is started."""

    @classmethod
    def setUpClass(cls):
        os.environ.setdefault('DM_GAME', TITLE)
        cls.roles = json.loads((REPO / 'recipes/fire-emblem-three-houses/shader_roles.json').read_text())
        recipe = json.loads((REPO / 'recipes/fire-emblem-three-houses/shader_patches.json').read_text())
        cls.patch = copy.deepcopy(next(p for p in recipe['patches'] if p['id'] == 'env_pbr_grass'))      # the handoff's entry: env_pbr_grass with the patcher changed
        cls.patch.update(id='env_pbr_foliage', patcher='env_pbr_foliage')
        cls.report, cls.texts = apply_mod.run(TITLE, EXTRACT, LIB, cls.roles, {'patches': [cls.patch]}, compile_=HAVE_METAL)
        cls.r = cls.report['env_pbr_foliage']

    def test_it_goes_where_shell_grass_goes(self):
        r = self.r
        self.assertEqual((r['selected'], r['patched'], dict(r['skipped'])), (119, 119, {}))
        self.assertEqual((len(r['grass_keys']), r['hooks']['grass'], r['hooks']['foliage'], r['hooks']['grass_light']), (76, 76, 76, 76))
        self.assertEqual(r['notes']['foliage_light: world'], 76)                                          # every hooked shader reads mWV's rows: all get the sun
        self.assertIn('765f636b8206e97c', r['grass_keys'])                                                # the Officers Academy lawn (docs/phase3.md)
        for key in r['keys']:
            text, hooked = self.texts[key], key in r['grass_keys']
            self.assertEqual('// nxr:module foliage_v2\n' in text, hooked, key); self.assertNotIn('nxr:module shell_grass', text)
            self.assertEqual(len(re.findall(r' = nxr_foliage_albedo\(nxr_gh, \S+, nxr_lv\);', text)) > 0, hooked, key)
            self.assertNotIn(' = nxr_grass_albedo(nxr_gh', text)
            if hooked: self.assertIn('#define NXR_FOL_TAN_HALF_FOV_Y 0.36397\n#define NXR_FOL_VIEWPORT float2(3840.0, 2160.0)\n#define NXR_GRASS_DARK 0.06\n', text)
        lawn = self.texts['765f636b8206e97c']
        self.assertIn('    _60.xyz = nxr_foliage_albedo(nxr_gh, _60.xyz, nxr_lv);\n', lawn)
        self.assertIn('    if (nxr_grass_unlit(nxr_gh, out.m_48.y)) discard_fragment();\n    dm_blend0(out, dm_blend);\n    return out;\n', lawn)

    @unittest.skipUnless(HAVE_METAL, 'no Metal compiler')
    def test_every_patched_shader_compiles(self):
        """All 119 env_pbr G-buffer shaders through `xcrun metal` with the chain's flags (apply.metal_check): the 76 with
        Foliage V2 and the 43 patched as env_pbr alone."""
        self.assertEqual(self.r['compile_errors'], {})


if __name__ == '__main__':
    unittest.main()
