"""Tests for tools/metal_replay (the offline Metal replayer and bench.py). No game, no host, standard library only.

    python3 -m unittest tools/tests/test_metal_replay.py

The GPU tests build the native tool (about 2 s, into a temporary folder) and draw at tiny sizes with two frames each,
so the whole file keeps the GPU busy for well under a second. They are skipped where there is no Metal (not macOS).
Every output goes to a temporary folder outside the repository.
"""
import json, math, os, struct, subprocess, sys, tempfile, unittest, zlib
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / 'tools/metal_replay'))
import bench                                                     # noqa: E402
import tunables                                                  # noqa: E402

MAC = sys.platform == 'darwin'


def png_write(path, w, h, rgba: bytes):
    def chunk(t, d): return struct.pack('>I', len(d)) + t + d + struct.pack('>I', zlib.crc32(t + d))
    raw = b''.join(b'\0' + rgba[y * w * 4:(y + 1) * w * 4] for y in range(h))
    Path(path).write_bytes(b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 6, 0, 0, 0)) + chunk(b'IDAT', zlib.compress(raw)) + chunk(b'IEND', b''))


def png_read(path):
    """-> (w, h, channels, rows of bytes). 8-bit, non-interlaced, any filter."""
    d = Path(path).read_bytes()
    assert d[:8] == b'\x89PNG\r\n\x1a\n', 'not a PNG'
    pos, idat, head = 8, b'', None
    while pos < len(d):
        n, t = struct.unpack('>I4s', d[pos:pos + 8]); body = d[pos + 8:pos + 8 + n]; pos += 12 + n
        if t == b'IHDR': head = struct.unpack('>IIBBBBB', body)
        elif t == b'IDAT': idat += body
    w, h, depth, ctype, _, _, interlace = head
    assert depth == 8 and interlace == 0
    ch = {0: 1, 2: 3, 4: 2, 6: 4}[ctype]
    raw, stride, rows, prev = zlib.decompress(idat), w * ch, [], bytearray(w * ch)
    for y in range(h):
        f, line = raw[y * (stride + 1)], bytearray(raw[y * (stride + 1) + 1:(y + 1) * (stride + 1)])
        for i in range(stride):
            a = line[i - ch] if i >= ch else 0; b = prev[i]; c = prev[i - ch] if i >= ch else 0
            if f == 1: line[i] = (line[i] + a) & 255
            elif f == 2: line[i] = (line[i] + b) & 255
            elif f == 3: line[i] = (line[i] + ((a + b) >> 1)) & 255
            elif f == 4:
                p = a + b - c; pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                line[i] = (line[i] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 255
        rows.append(bytes(line)); prev = line
    return w, h, ch, rows


def ktx2_rgba8(path, levels):
    """A plain KTX2 (vkFormat 37, no supercompression) from [(w, h, rgba bytes)], largest first."""
    w, h = levels[0][0], levels[0][1]
    head = bytes([0xAB, 0x4B, 0x54, 0x58, 0x20, 0x32, 0x30, 0xBB, 0x0D, 0x0A, 0x1A, 0x0A])
    head += struct.pack('<9I', 37, 1, w, h, 0, 0, 1, len(levels), 0) + struct.pack('<4I2Q', 0, 0, 0, 0, 0, 0)
    off, index, data = 80 + 24 * len(levels), b'', b''
    for lw, lh, px in levels:
        index += struct.pack('<3Q', off + len(data), len(px), len(px)); data += px
    Path(path).write_bytes(head + index + data)


class PureTest(unittest.TestCase):
    """What needs no GPU: the manifest, parameter names, sweep planning, the recipe's defines."""

    def test_manifest_files_exist(self):
        for name, h in bench.manifest().items():
            self.assertTrue((bench.HERE / h['shader']).is_file(), name)
            for m in h['modules']: self.assertTrue((REPO / m).is_file(), m)
            for p in h.get('patchers', []): self.assertIn(p, tunables.PATCHER_MODULES)
            for target in h.get('aliases', {}).values(): self.assertIn(target, bench.known_defines(h), f'{name}: alias target {target}')
        for wanted in ('sun_post', 'agx_hdr', 'env_pbr', 'env_light'): self.assertIn(wanted, bench.manifest())

    def test_resolve_param(self):
        h = bench.harness('composite')
        self.assertEqual(bench.resolve_param(h, 'NXR_SUN_HAZE_START'), 'NXR_SUN_HAZE_START')
        self.assertEqual(bench.resolve_param(h, 'haze_start'), 'NXR_SUN_HAZE_START')
        self.assertEqual(bench.resolve_param(h, 'bloom_threshold'), 'NXR_SUN_BLOOM_THRESHOLD')
        self.assertEqual(bench.resolve_param(h, 'gtao_radius'), 'NXR_GTAO_RADIUS')
        self.assertEqual(bench.resolve_param(h, 'ssr_strength'), 'NXR_PL_SSR_STRENGTH')
        self.assertEqual(bench.resolve_param(bench.harness('env_light'), 'sun_mult'), 'NXR_SUN_GAIN')
        self.assertEqual(bench.resolve_param(bench.harness('env_pbr'), 'pom_scale'), 'NXR_POM_SCALE')
        self.assertEqual(bench.resolve_param(bench.harness('agx_hdr'), 'exposure'), 'NXR_AGX_EXPOSURE')
        with self.assertRaises(bench.BenchError) as e: bench.resolve_param(h, 'strength')
        self.assertIn('ambiguous', str(e.exception))
        with self.assertRaises(bench.BenchError): bench.resolve_param(h, 'no_such_thing')

    def test_split_values_and_names(self):
        self.assertEqual(bench.split_values('0.1, float2(0.2, 0.45),3'), ['0.1', 'float2(0.2, 0.45)', '3'])
        n = bench.variant_name([('NXR_POM_FADE_COS', 'float2(0.2, 0.45)')])
        self.assertNotIn('=', n); self.assertNotIn(';', n); self.assertNotIn(' ', n); self.assertNotIn('/', n)

    def test_sweep_variants(self):
        h = bench.harness('sun_post')
        v = bench.sweep_variants(h, [('NXR_SUN_HAZE_START', ['1500', '3000']), ('NXR_SUN_BLOOM_THRESHOLD', ['0.9', '1.2'])], {})
        names = [n for n, _ in v]
        self.assertEqual(names[0], 'base')
        self.assertEqual(len(v), 3, names)             # 1500.0 and 0.9 are the module's defaults: the base already shows them
        self.assertEqual(len(set(names)), len(names))
        x = bench.sweep_variants(h, [('NXR_SUN_HAZE_START', ['2000', '3000']), ('NXR_SUN_BLOOM_THRESHOLD', ['1.0', '1.2'])], {}, cross=True)
        self.assertEqual(len(x), 5)
        self.assertEqual(x[1][1], {'NXR_SUN_HAZE_START': '2000', 'NXR_SUN_BLOOM_THRESHOLD': '1.0'})

    def test_recipe_defines_are_read_from_the_recipe(self):
        d = bench.recipe_defines(bench.harness('composite'), 'fire-emblem-three-houses', 'phase5')
        patches = {p['id']: p for p in json.loads((REPO / 'recipes/fire-emblem-three-houses/shader_patches.json').read_text())['patches']}
        self.assertEqual(d['NXR_PL_SSR_STRENGTH'], patches['sun_post_p5']['defines']['NXR_PL_SSR_STRENGTH'])
        self.assertEqual(d['NXR_GTAO_QUAD'], patches['gtao_p5']['defines']['NXR_GTAO_QUAD'])
        self.assertEqual(d['NXR_AGX_EXPOSURE'], patches['agx_hdr']['defines']['NXR_AGX_EXPOSURE'])
        e = bench.recipe_defines(bench.harness('env_pbr'), 'fire-emblem-three-houses', 'phase5')
        self.assertEqual(float(e['NXR_POM_SCALE']), patches['env_pbr_p5']['params']['pom_scale'])
        self.assertEqual(float(e['NXR_POM_LOD_FAR']), patches['env_pbr_p5']['params']['pom_lod'][2])
        self.assertNotIn('NXR_POM_VIEWPORT', e)
        with self.assertRaises(bench.BenchError): bench.recipe_defines(bench.harness('composite'), 'fire-emblem-three-houses', 'no-such-set')

    def test_tunables(self):
        d = {x['name']: x for x in tunables.module_defines(REPO / 'core/shaders/sun_post.metal')}
        self.assertEqual(d['NXR_SUN_HAZE_START']['value'], 1500.0)
        self.assertEqual(d['NXR_SUN_BLOOM_TINT']['kind'], 'vector')
        self.assertTrue(d['NXR_SUN_BLOOM_STRENGTH']['comment'])
        self.assertEqual(tunables.parse_value('float2(0.2, 0.45)'), ('vector', [0.2, 0.45]))
        self.assertEqual(tunables.parse_value('NXR_POM_LOD_MID')[0], 'other')
        self.assertEqual(tunables.format_value('number', 14.0, '16'), '14')
        self.assertEqual(tunables.format_value('number', 2.0, '0.5'), '2.0')
        self.assertEqual(tunables.format_value('vector', [1, 0.5]), 'float2(1.0, 0.5)')
        for v, name in ((0.78, ''), (4500.0, ''), (0.015, ''), (16, 'NXR_POM_STEPS'), (0.0, ''), (-0.25, '')):
            lo, hi, step = tunables.slider_range(v, name)
            self.assertLessEqual(lo, v); self.assertGreaterEqual(hi, v); self.assertGreater(step, 0)
        self.assertLessEqual(tunables.slider_range(0.015)[1], 0.1)

    def test_output_never_in_the_repository(self):
        with self.assertRaises(bench.BenchError): bench.check_out(REPO / 'out')
        with self.assertRaises(bench.BenchError): bench.check_out(REPO)
        self.assertFalse(REPO in bench.default_out('x').resolve().parents)


@unittest.skipUnless(MAC, 'Metal needs macOS')
class GpuTest(unittest.TestCase):
    SIZE = ['96x54']

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.t = Path(cls.tmp.name)
        cls.build = cls.t / 'build'
        try: cls.exe = bench.binary(cls.build)
        except bench.BenchError as e: raise unittest.SkipTest(f'the native tool did not build: {e}')
        r = subprocess.run([str(cls.exe), 'info'], capture_output=True, text=True)
        if r.returncode != 0: raise unittest.SkipTest('no Metal device: ' + r.stderr.strip())
        cls.device = json.loads(r.stdout)['device']

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def run_h(self, name, out, **kw):
        kw.setdefault('sizes', self.SIZE); kw.setdefault('frames', 2); kw.setdefault('budget_ms', 200)
        return bench.replay(name, out_dir=self.t / out, build_dir=self.build, **kw)

    def check_result(self, r, w, h):
        g = r['gpu_ms']
        for k in ('min', 'median', 'mean', 'max'):
            self.assertTrue(math.isfinite(g[k]), g); self.assertGreater(g[k], 0.0, g); self.assertLess(g[k], 2000.0, g)
        self.assertLessEqual(g['min'], g['median']); self.assertLessEqual(g['median'], g['max'])
        self.assertEqual(len(r['samples_ms']), r['frames']); self.assertGreaterEqual(r['frames'], 1)
        self.assertEqual((r['width'], r['height']), (w, h))

    def test_built_and_device(self):
        self.assertTrue(self.exe.is_file()); self.assertTrue(os.access(self.exe, os.X_OK)); self.assertTrue(self.device)

    def test_every_harness_compiles_draws_and_times(self):
        for name in bench.manifest():
            with self.subTest(harness=name):
                res = self.run_h(name, f'h_{name}')
                self.assertEqual(res['device'], self.device)
                (r,) = res['results']
                self.check_result(r, 96, 54)
                w, h, ch, rows = png_read(r['png'])
                self.assertEqual((w, h), (96, 54))
                flat = b''.join(rows)
                self.assertGreater(len(set(flat[0::ch])), 4, 'the picture is one flat colour')

    def test_every_harness_compiles_with_the_recipe_defines(self):
        for name in bench.manifest():
            for shader_set in ('phase4', 'phase5'):
                with self.subTest(harness=name, set=shader_set):
                    h = bench.harness(name)
                    res = self.run_h(name, 'recipe', defines=bench.recipe_defines(h, 'fire-emblem-three-houses', shader_set), png=False, frames=1)
                    self.check_result(res['results'][0], 96, 54)

    def test_deterministic_output(self):
        a = self.run_h('composite', 'det_a')['results'][0]
        b = self.run_h('composite', 'det_b')['results'][0]
        self.assertEqual(a['pixel_sha256'], b['pixel_sha256'])
        self.assertEqual(Path(a['png']).read_bytes(), Path(b['png']).read_bytes())

    def test_a_define_changes_the_picture(self):
        res = self.run_h('agx_hdr', 'defs', variants=[('base', {}), ('dark', {'NXR_AGX_EXPOSURE': '0.2'}), ('same', {})])
        by = {r['variant']: r for r in res['results']}
        self.assertNotEqual(by['base']['pixel_sha256'], by['dark']['pixel_sha256'])
        self.assertEqual(by['base']['pixel_sha256'], by['same']['pixel_sha256'])
        def mean(r): return sum(sum(row) for row in png_read(r['png'])[3])
        self.assertLess(mean(by['dark']), mean(by['base']))
        self.assertTrue(Path(by['dark']['png']).name.endswith('_dark_96x54.png'))

    def test_three_default_sizes(self):
        res = bench.replay('agx_hdr', png=False, frames=2, budget_ms=200, build_dir=self.build)
        self.assertEqual([(r['width'], r['height']) for r in res['results']], [(2560, 1440), (3200, 1800), (3840, 2160)])
        for r, (w, h) in zip(res['results'], [(2560, 1440), (3200, 1800), (3840, 2160)]): self.check_result(r, w, h)
        self.assertIsNone(res['out']); self.assertNotIn('png', res['results'][0])

    def test_compile_error_is_reported(self):
        with self.assertRaises(bench.BenchError) as e:
            self.run_h('agx_hdr', 'bad', defines={'NXR_AGX_EXPOSURE': 'not_a_symbol'})
        self.assertIn('did not compile', str(e.exception)); self.assertIn('not_a_symbol', str(e.exception))

    def test_file_texture_passes_through_exactly(self):
        w, h = 8, 4
        px = bytes(v for y in range(h) for x in range(w) for v in (x * 30, y * 60, (x + y) * 20, 255 - x * 9))
        png_write(self.t / 'in.png', w, h, px)
        fs = self.t / 'copy.metal'
        fs.write_text('fragment float4 replay_fs(ReplayV in [[stage_in]], texture2d<float> t [[texture(3)]]) { float4 c = t.read(uint2(in.pos.xy)); return float4(c.xyz * (c.w > 0.0 ? 1.0 : 0.0), 1.0); }\n')
        r = subprocess.run([str(self.exe), 'run', '--json', '--shader', str(fs), '--tex', f'3={self.t / "in.png"}', '--size', f'{w}x{h}', '--target', 'rgba8',
                            '--encode', 'linear', '--frames', '1', '--warmup', '0', '--out', str(self.t / 'copy')], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        res = json.loads(r.stdout)['results'][0]
        ow, oh, ch, rows = png_read(res['png'])
        self.assertEqual((ow, oh), (w, h))
        got = [tuple(rows[y][x * ch:x * ch + 3]) for y in range(h) for x in range(w)]
        want = [tuple(px[i * 4:i * 4 + 3]) for i in range(w * h)]
        self.assertEqual(got, want)                       # not premultiplied by the alpha, not gamma-shifted

    def test_cli_errors(self):
        for args in (['run'], ['run', '--shader', str(self.t / 'missing.metal')], ['run', '--shader', str(bench.HERE / 'harness/agx_hdr.metal'), '--size', 'huge'], ['nope']):
            r = subprocess.run([str(self.exe), *args], capture_output=True, text=True)
            self.assertNotEqual(r.returncode, 0, args); self.assertTrue(r.stderr.strip(), args)

    def test_thumb_png_and_ktx2(self):
        px = bytes(v for y in range(32) for x in range(64) for v in (200, 40, 90, 255))
        png_write(self.t / 'big.png', 64, 32, px)
        r = subprocess.run([str(self.exe), 'thumb', str(self.t / 'big.png'), str(self.t / 'big_t.png'), '--max', '16'], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        meta = json.loads(r.stdout)
        self.assertEqual((meta['width'], meta['height'], meta['src_width'], meta['src_height']), (16, 8, 64, 32))
        w, h, ch, rows = png_read(self.t / 'big_t.png')
        self.assertEqual((w, h), (16, 8)); self.assertEqual(tuple(rows[3][5 * ch:5 * ch + 3]), (200, 40, 90))
        # KTX2: level 0 red 8x8, level 1 green 4x4, level 2 blue 2x2 with alpha 77
        ktx2_rgba8(self.t / 'a.ktx2', [(8, 8, bytes([255, 0, 0, 255]) * 64), (4, 4, bytes([0, 255, 0, 255]) * 16), (2, 2, bytes([0, 0, 255, 77]) * 4)])
        for maxdim, want, size in ((8, (255, 0, 0), 8), (4, (0, 255, 0), 4), (2, (0, 0, 255), 2)):
            r = subprocess.run([str(self.exe), 'thumb', str(self.t / 'a.ktx2'), str(self.t / 'k.png'), '--max', str(maxdim)], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            meta = json.loads(r.stdout); self.assertEqual((meta['vk_format'], meta['levels'], meta['src_width']), (37, 3, 8))
            w, h, ch, rows = png_read(self.t / 'k.png')
            self.assertEqual((w, h), (size, size)); self.assertEqual(tuple(rows[0][:3]), want)
        r = subprocess.run([str(self.exe), 'thumb', str(self.t / 'a.ktx2'), str(self.t / 'ka.png'), '--max', '2', '--channel', 'a'], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(tuple(png_read(self.t / 'ka.png')[3][0][:3]), (77, 77, 77))
        (self.t / 'bad.ktx2').write_bytes(b'not a ktx2 file at all' * 8)
        r = subprocess.run([str(self.exe), 'thumb', str(self.t / 'bad.ktx2'), str(self.t / 'bad.png')], capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0); self.assertIn('not a KTX2', r.stderr)

    def test_sweep_cli_writes_grid_and_table(self):
        out = self.t / 'sweep'
        import contextlib, io
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = bench.main(['sweep', 'sun_post', '--param', 'haze_start=500,1500', '--param', 'bloom_threshold=0.5', '--size', '96x54', '--size', '64x36',
                             '--frames', '2', '--budget-ms', '200', '--out', str(out)])
        self.assertEqual(rc, 0)
        text = buf.getvalue()
        for s in ('base', 'sun_haze_start-500', 'sun_bloom_threshold-0.5', '96x54', '64x36'): self.assertIn(s, text)
        self.assertNotIn('sun_haze_start-1500', text)          # the default: the base
        res = json.loads((out / 'result.json').read_text())
        self.assertEqual(len(res['results']), 6)
        page = (out / 'index.html').read_text()
        for r in res['results']:
            self.assertTrue(Path(r['png']).is_file()); self.assertIn(Path(r['png']).name, page)
        for s in ('96x54', '64x36'):
            w, h, _, _ = png_read(out / f'sheet_{s}.png'); self.assertGreater(w, 96); self.assertGreater(h, 36)

    def grey_frame(self, name, w=48, h=27):
        px = bytes(v for y in range(h) for x in range(w) for v in ((x * 5) % 256, (x * 5) % 256, (x * 5) % 256, 255))
        d = self.t / 'captures'; d.mkdir(exist_ok=True)
        png_write(d / name, w, h, px)
        return d / name

    def test_input_png_round_trips_through_agx(self):
        f = self.grey_frame('ramp.png'); before = f.read_bytes()
        look = (0.78, 1.12, 1.25)
        defs = {'NXR_AGX_EXPOSURE': '0.78', 'NXR_AGX_SLOPE': '1.12', 'NXR_AGX_POWER': '1.25'}
        res = self.run_h('agx_hdr', 'cap', sizes=['48x27'], defines=defs, variants=[('base', {}), ('bright', {'NXR_AGX_EXPOSURE': '1.4'})], capture=dict(path=str(f), look=look))
        self.assertEqual((res['input']['curve'], res['input']['look'], res['input']['depth']), ('agx', [0.78, 1.12, 1.25], 'none'))
        by = {r['variant']: png_read(r['png']) for r in res['results']}
        w, h, ch, rows = by['base']
        worst = max(abs(rows[10][x * ch] - (x * 5) % 256) for x in range(w))
        self.assertLessEqual(worst, 2, 'the frame through its own look is not the frame')                  # greys: exact up to rounding
        self.assertGreater(sum(by['bright'][3][10]), sum(rows[10]))
        self.assertEqual(f.read_bytes(), before); self.assertEqual([p.name for p in f.parent.iterdir()], ['ramp.png'])     # read only, nothing beside it

    def test_input_png_cli_sun_post_and_guards(self):
        import contextlib, io
        f = self.grey_frame('ramp.png')
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = bench.main(['sweep', 'sun_post', '--input-png', str(f), '--set', 'phase4', '--param', 'bloom_threshold=0.2', '--input-depth', 'plane', '--size', '96x54',
                             '--frames', '2', '--json', '--out', str(self.t / 'cap_sun')])
            self.assertEqual(rc, 0, err.getvalue())
            res = json.loads(out.getvalue())                                                               # --json: the whole result, nothing else on stdout
            self.assertEqual([r['variant'] for r in res['results']], ['base', 'sun_bloom_threshold-0.2'])
            self.assertEqual(res['input']['look'], [0.78, 1.12, 1.25]); self.assertEqual(res['input']['depth'], 'plane')      # the recipe's AgX values
            self.assertNotEqual(res['results'][0]['pixel_sha256'], res['results'][1]['pixel_sha256'])
            self.assertTrue((self.t / 'cap_sun/index.html').is_file())
            self.assertEqual(bench.main(['run', 'agx_hdr', '--input-png', str(f), '--input-curve', 'linear', '--size', '48x27', '--frames', '1', '--no-png', '--json']), 0)
            self.assertEqual(bench.main(['run', 'gtao', '--input-png', str(f), '--size', '48x27']), 1)                       # no capture input for this harness
            self.assertEqual(bench.main(['run', 'agx_hdr', '--input-png', str(f), '--size', '48x27', '--out', str(f.parent / 'out')]), 1)
            self.assertEqual(bench.main(['run', 'agx_hdr', '--input-png', str(self.t / 'missing.png'), '--size', '48x27']), 1)
            self.assertEqual(bench.main(['run', 'agx_hdr', '--input-png', str(f), '--input-look', '1/2', '--size', '48x27']), 1)
            self.assertEqual(bench.main(['run', 'sun_post', '--input-png', str(f), '--input-depth', str(self.t / 'no_depth.png'), '--size', '48x27']), 1)
        for word in ('does not take a captured frame', "capture's folder", 'no such frame', 'EXPOSURE/SLOPE/POWER', 'no such file'): self.assertIn(word, err.getvalue())
        self.assertFalse((f.parent / 'out').exists())

    def test_json_listing(self):
        import contextlib, io
        out = io.StringIO()
        with contextlib.redirect_stdout(out): self.assertEqual(bench.main(['list', '--json']), 0)
        d = json.loads(out.getvalue())
        self.assertEqual(sorted(n for n, h in d.items() if h['capture']), ['agx_hdr', 'sun_post'])
        out = io.StringIO()
        with contextlib.redirect_stdout(out): self.assertEqual(bench.main(['params', 'composite', '--set', 'phase5', '--json']), 0)
        p = {x['define']: x for x in json.loads(out.getvalue())}
        self.assertEqual((p['NXR_PL_SSR_STRENGTH']['value'], p['NXR_PL_SSR_STRENGTH']['set'], p['NXR_PL_SSR_STRENGTH']['alias']), ('2.0', True, 'ssr_strength'))

    def test_cli_refuses_repo_output_and_unknown_harness(self):
        import contextlib, io
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(bench.main(['run', 'agx_hdr', '--size', '32x18', '--out', str(REPO / 'replay_out')]), 1)
            self.assertEqual(bench.main(['run', 'no_such', '--size', '32x18']), 1)
        self.assertIn('inside the repository', err.getvalue()); self.assertFalse((REPO / 'replay_out').exists())


if __name__ == '__main__':
    unittest.main()
