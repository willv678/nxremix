"""Tests for tools/studio (the local web studio): every API route, against a stand-in recipe and work folder.

    python3 -m unittest tools/tests/test_studio.py

Standard library only. Nothing here reads the real work folder or starts a game: the recipe, the texture dumps, the
KTX2 cache, the reports and the run log are small files made in a temporary folder, and the server listens on a free
port of 127.0.0.1 for the length of the test class. The two tests that draw (KTX2 previews, the offline replay) need
the native Metal tool and are skipped where it cannot be built.
"""
import hashlib, json, re, shutil, struct, subprocess, sys, tempfile, threading, unittest, urllib.error, urllib.request, zlib
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPO / 'tools/studio'), str(REPO / 'tools/metal_replay')]
import model                                                     # noqa: E402
import server                                                    # noqa: E402

H_ENV, H_ENV2, H_CHAR, H_UI, H_SKIP, H_NEW = '010d82eaf8758958', '0283f153fe04620d', '11e7b2f1ff405b78', '2222222222222222', '05371e2d70afc44c', '0fffffffffffffff'
RULES = f'''# stand-in rules
version: 1
game: "0100000000000000"
counts: {{UI_FONT: 1, ANIME_CHAR: 1, ENV_PBR: 3}}
textures:
  "{H_ENV}": {{class: ENV_PBR, source: manual, normal_strength: 0.6, relief: 0.3}}
  "{H_ENV2}": {{class: ENV_PBR, source: vlm}}
  "{H_SKIP}": {{class: ENV_PBR, source: manual, skip: true, note: cutout or mask}}
  "{H_CHAR}": {{class: ANIME_CHAR, source: vlm}}
  "{H_UI}": {{class: UI_FONT, source: vlm}}
'''
PATCHES = {'game': 'stand-in', 'patches': [
    {'id': 'agx_hdr', 'patcher': 'filmic_to_agx', 'what': 'AgX', 'defines': {'NXR_AGX_EXPOSURE': '0.78'}, 'status': 'ok'},
    {'id': 'env_pbr', 'patcher': 'env_pbr', 'what': 'PBR', 'defines': {'NXR_ENV_NORMAL_STRENGTH': '0.7'},
     'params': {'pom_scale': 0.015, 'pom_steps': 14, 'viewport': [3840, 2160], 'pom_lod': [2.5, 6.0, 10.0]}},
    {'id': 'sun_post', 'patcher': 'sun_post', 'what': 'sun', 'defines': {'NXR_SUN_HAZE_START': '4500.0', 'NXR_PL_SSR_STRENGTH': '2.0'}, 'params': {'post_light': True}, 'needs_host': 'hooks'},
    {'id': 'gtao', 'patcher': 'scene_ao', 'what': 'ao', 'defines': {'NXR_GTAO_RADIUS': '0.12'}},
    {'id': 'unused', 'patcher': 'bloom_bright', 'what': 'bright', 'defines': {'NXR_BB_THRESHOLD': '1.3'}}]}
CRITIC = {'compared_at': [64, 36], 'detail': {'hf_ratio': 1.5}, 'gate': {'reasons': [], 'strict_ui': True, 'ui_tolerance': 0, 'verdict': 'PASS'}, 'identical': False,
          'inputs': {'stock': {'name': 's.png'}, 'candidate': {'name': 'c.png'}, 'mask': {'name': 'ui_masks.json'}},
          'scene_3d': {'psnr_db': 22.2, 'mean_diff': 17.0, 'changed_pct': 96.0, 'mean_luma_delta': -4.2},
          'tone': {'stock': {'mean_luma': 96.7, 'p50': 105}, 'candidate': {'mean_luma': 92.4, 'p50': 103}, 'delta': {'mean_luma': -4.3, 'p50': -2},
                   'hist16_pct': {'stock': [6.25] * 16, 'candidate': [12.5] * 8 + [0.0] * 8}, 'hist_emd_levels': 5.4},
          'ui': {'changed_pixels': 0, 'max_diff': 0, 'pixels': 1000, 'boxes': [{'name': 'minimap', 'changed_pixels': 0, 'max_diff': 0}]}}
LOG = '''[dm] boot
[dm] [nvn-mtl] DM_NVN_GPUPROF: one frame in every 300 profiled
[dm] [nvn-mtl] [gpuprof] F300    0   1000.0 us render pass 1 3840x2160 colors 4 depth 1 loads 0 draws 150 start +0.0 seg 0 load 0 KB store 1 KB fmt 71/260
[dm] [nvn-mtl] [gpuprof] F300    1   9000.0 us render pass 2 3840x2160 colors 1 depth 1 loads 1 draws 1 start +1.0 seg 0 load 0 KB store 1 KB fmt 92/260
[dm] [nvn-mtl] [gpuprof] F300    2    250.0 us compute / copy after pass 2 start +2.0 seg 0 copies 0 (uniform updates 0) dispatches 2
[dm] [nvn-mtl] [gpuprof] frame 300: render 10.00 ms, compute / copy 0.25 ms over 3 encoders (2 render passes, attachments load 1.0 MB store 1.0 MB), first start to last end 12.00 ms
[dm] [nvn-mtl] [gpuprof] F600    0   3000.0 us render pass 9 3840x2160 colors 4 depth 1 loads 0 draws 170 start +0.0 seg 0 load 0 KB store 1 KB fmt 71/260
[dm] [nvn-mtl] [gpuprof] F600    1  11000.0 us render pass 10 3840x2160 colors 1 depth 1 loads 1 draws 1 start +1.0 seg 0 load 0 KB store 1 KB fmt 92/260
[dm] [nvn-mtl] [gpuprof] frame 600: render 14.00 ms, compute / copy 0.00 ms over 2 encoders (2 render passes, attachments load 1.0 MB store 1.0 MB), first start to last end 16.00 ms
'''


def png_bytes(w, h, rgba):
    def chunk(t, d): return struct.pack('>I', len(d)) + t + d + struct.pack('>I', zlib.crc32(t + d))
    raw = b''.join(b'\0' + bytes(rgba) * w for _ in range(h))
    return b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 6, 0, 0, 0)) + chunk(b'IDAT', zlib.compress(raw)) + chunk(b'IEND', b'')


def ktx2_bytes(w, h, rgba):
    head = bytes([0xAB, 0x4B, 0x54, 0x58, 0x20, 0x32, 0x30, 0xBB, 0x0D, 0x0A, 0x1A, 0x0A]) + struct.pack('<9I', 37, 1, w, h, 0, 0, 1, 1, 0) + struct.pack('<4I2Q', 0, 0, 0, 0, 0, 0)
    px = bytes(rgba) * (w * h)
    return head + struct.pack('<3Q', 104, len(px), len(px)) + px


def png_dims(data): return struct.unpack('>II', data[16:24])


def sha(path): return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def make_world(t: Path):
    """A recipe folder, a work folder and a docs file under t. -> (recipes, work, doc)"""
    rec, work = t / 'recipes/demo-game', t / 'work'
    rec.mkdir(parents=True)
    (rec / 'game.json').write_text(json.dumps({'name': 'Demo Game 1.0', 'title_id': '0100000000000000', 'app': str(t / 'Demo.app'), 'work': str(work), 'build': str(t / 'build'),
                                               'shaders': {'patches': 'shader_patches.json', 'sets': {'stock': [], 'look': ['agx_hdr', 'gtao'], 'full': ['agx_hdr', 'gtao', 'env_pbr', 'sun_post']}},
                                               'pbr_cache': 'pbr-cache-b'}, indent=1) + '\n')
    (rec / 'texture_rules.yaml').write_text(RULES)
    (rec / 'shader_patches.json').write_text(json.dumps(PATCHES, indent=1, ensure_ascii=False) + '\n')
    scene, other = work / 'texdump_scene', work / 'texdump_hall'
    scene.mkdir(parents=True); other.mkdir()
    for h, colour in ((H_ENV, (200, 150, 90, 255)), (H_ENV2, (90, 90, 90, 255)), (H_SKIP, (0, 200, 0, 0)), (H_CHAR, (250, 220, 210, 255))):
        (scene / f'{h}.png').write_bytes(png_bytes(64, 32, colour))
    (scene / 'manifest.tsv').write_text(f'hash\twidth\theight\tlevels\tnvn_format\tmetal_format\tsrgb\n{H_ENV}\t64\t32\t7\t0x42\t130\t0\n')
    (scene / 'notes.txt').write_text('not a texture')
    (other / f'{H_ENV}.png').write_bytes(png_bytes(8, 8, (1, 2, 3, 255)))
    (other / f'{H_NEW}.png').write_bytes(png_bytes(16, 16, (9, 9, 200, 255)))
    for cache, hashes in (('pbr-cache', [H_ENV]), ('pbr-cache-b', [H_ENV, H_ENV2])):
        d = work / cache; d.mkdir()
        for h in hashes:
            (d / f'{h}_albedo.ktx2').write_bytes(ktx2_bytes(8, 8, (10, 200, 30, 255)))
            (d / f'{h}_normal.ktx2').write_bytes(ktx2_bytes(8, 8, (128, 128, 255, 77)))
            (d / f'{h}_rough.ktx2').write_bytes(ktx2_bytes(8, 8, (140, 140, 140, 255)))
        (d / 'cache_manifest.json').write_text(json.dumps({'textures': {h: {'src_size': [64, 32], 'out_size': [256, 128], 'pbr': 'learned'} for h in hashes}}))
    (work / 'pbr-cache-empty').mkdir()
    gal = work / 'report/morning'; (gal / 'img').mkdir(parents=True)
    (gal / 'index.html').write_text('<!doctype html><title>Demo showcase</title><img src="img/a.png">')
    (gal / 'img/a.png').write_bytes(png_bytes(4, 4, (1, 1, 1, 255)))
    fin = work / 'report/final'; fin.mkdir()
    (fin / 'ui_stable.json').write_text(json.dumps(CRITIC)); (fin / 'ui_stable.png').write_bytes(png_bytes(4, 4, (5, 5, 5, 255)))
    bad = json.loads(json.dumps(CRITIC)); bad['gate'].update(verdict='FAIL', reasons=['strict-ui: UI max diff 86 > 0']); bad['ui'].update(changed_pixels=7337, max_diff=86)
    (fin / 'ui_minimap.json').write_text(json.dumps(bad))
    (fin / 'spec.json').write_text(json.dumps({'title': 'not a critic result'})); (fin / 'broken.json').write_text('{nope')
    (work / 'report/secret.bin').write_bytes(b'\0\1\2')
    run = work / 'runs/prof1'; run.mkdir(parents=True)
    (run / 'env.txt').write_text('DM_NVN_GPUPROF=every:300\nDM_MSL_DIR=/x/cli/shaders/full/msl\nDM_SAVE=/x/save\n'); (run / 'log.txt').write_text(LOG)
    plain = work / 'runs/plain'; plain.mkdir()
    (plain / 'env.txt').write_text('DM_WINDOW=1\n'); (plain / 'log.txt').write_text('[dm] boot\n')
    doc = t / 'brief.md'
    doc.write_text('# Brief\n\n## Performance (GPU ms)\n\n| scene | 4K | 1440p |\n|---|---|---|\n| Stable | 26.1 (38) | |\n| Cathedral | 28.8 (35) | 13.2 (60) |\n\n## What landed\n\n| what | where |\n|---|---|\n| a | b |\n')
    return t / 'recipes', work, doc


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.t = Path(cls.tmp.name).resolve()
        cls.recipes, cls.work, cls.doc = make_world(cls.t)
        cls.rec = cls.recipes / 'demo-game'
        cls.studio = model.Studio(cls.recipes, docs=[cls.doc], replay_build=cls.t / 'replay-build')
        cls.httpd = server.serve(cls.studio, 0)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True); cls.thread.start()
        cls.stage = cls.work / 'studio'
        cls.frozen = {f: sha(f) for f in cls.rec.iterdir()}

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown(); cls.httpd.server_close(); cls.thread.join(5); cls.tmp.cleanup()

    def setUp(self):
        self.req('DELETE', '/api/games/demo-game/rules')

    def tearDown(self):
        for f, digest in self.frozen.items(): self.assertEqual(sha(f), digest, f'the recipe file {f.name} was changed')
        self.assertEqual({f.name for f in self.rec.iterdir()}, {f.name for f in self.frozen}, 'a file appeared in the recipe folder')

    def req(self, method, path, body=None, headers=None, raw=False):
        """-> (status, parsed JSON or bytes, headers)"""
        data = json.dumps(body).encode() if body is not None else None
        hd = {'Content-Type': 'application/json'} if body is not None else {}
        hd.update(headers or {})
        r = urllib.request.Request(f'http://127.0.0.1:{self.port}{path}', data=data, method=method, headers=hd)
        try:
            with urllib.request.urlopen(r, timeout=60) as resp: status, payload, rh = resp.status, resp.read(), resp.headers
        except urllib.error.HTTPError as e:
            status, payload, rh = e.code, e.read(), e.headers; e.close()
        if raw or not (rh.get('Content-Type') or '').startswith('application/json'): return status, payload, rh
        return status, json.loads(payload), rh

    def get(self, path, expect=200):
        status, data, _ = self.req('GET', path)
        self.assertEqual(status, expect, data)
        return data

    def post(self, path, body, expect=200):
        status, data, _ = self.req('POST', path, body)
        self.assertEqual(status, expect, data)
        return data

    G = '/api/games/demo-game'


class ShellRoutes(Base):
    def test_index_and_static(self):
        status, page, hd = self.req('GET', '/', raw=True)
        self.assertEqual(status, 200); self.assertIn('text/html', hd['Content-Type']); self.assertIn(b'NXRemix Studio', page)
        for name in re.findall(rb'(?:src|href)="/static/([^"]+)"', page):
            s, body, _ = self.req('GET', '/static/' + name.decode(), raw=True)
            self.assertEqual(s, 200, name); self.assertGreater(len(body), 100)
        self.assertNotIn(b'http://', page.replace(b'http://www.w3.org', b'')); self.assertNotIn(b'https://', page)     # nothing from the network
        self.get('/static/nope.js', 404); self.get('/static/..%2fserver.py', 400); self.get('/nothing/here', 404); self.get('/api/games/no-such-game', 404)

    def test_games_and_summary(self):
        games = self.get('/api/games')['games']
        self.assertEqual([g['name'] for g in games], ['demo-game'])
        g = self.get(self.G)
        self.assertEqual(g['title'], 'Demo Game 1.0'); self.assertTrue(g['work_found'])
        self.assertEqual(g['caches'], ['pbr-cache', 'pbr-cache-b']); self.assertEqual(g['dump_folders'], ['texdump_scene', 'texdump_hall'])
        self.assertEqual(g['sets'], ['stock', 'look', 'full']); self.assertEqual(Path(g['stage']), self.stage)

    def test_only_local_requests_and_only_json_changes(self):
        s, d, _ = self.req('GET', '/api/games', headers={'Host': 'evil.example'}); self.assertEqual(s, 403)
        body = {'hash': H_ENV, 'set': {'skip': True}}
        s, d, _ = self.req('POST', self.G + '/rules', body, headers={'Origin': 'http://evil.example'}); self.assertEqual(s, 403)
        s, d, _ = self.req('POST', self.G + '/rules', body, headers={'Content-Type': 'text/plain'}); self.assertEqual(s, 415)
        s, d, _ = self.req('DELETE', self.G + '/rules', headers={'Origin': 'http://evil.example'}); self.assertEqual(s, 403)
        r = urllib.request.Request(f'http://127.0.0.1:{self.port}{self.G}/rules', data=b'{not json', method='POST', headers={'Content-Type': 'application/json'})
        with self.assertRaises(urllib.error.HTTPError) as e: urllib.request.urlopen(r, timeout=10)
        self.assertEqual(e.exception.code, 400); e.exception.close()
        s, d, _ = self.req('POST', self.G + '/rules', body, headers={'Origin': f'http://127.0.0.1:{self.port}'}); self.assertEqual(s, 200)
        self.assertEqual(self.get(self.G + '/rules')['count'], 1)
        self.get(self.G + '/nothing', 404); self.assertEqual(self.req('POST', self.G + '/textures', {})[0], 404)

    def test_the_studio_has_no_way_to_start_a_game(self):
        for f in (REPO / 'tools/studio').glob('*.py'):
            text = f.read_text()
            for word in ('nxremix', 'nxr.py', 'dmhost', 'Popen', 'os.system'): self.assertNotIn(word, text.replace('nxremix.py apply', ''), f'{f.name} mentions {word}')
        self.assertEqual(len(re.findall(r'subprocess\.run\(', (REPO / 'tools/studio/model.py').read_text())), 1)       # the thumbnail tool, nothing else

    def test_stage_is_never_inside_the_repository(self):
        g = model.Studio(self.recipes, stage=REPO / 'studio-stage').game('demo-game')
        with self.assertRaises(model.StudioError) as e: g.edit_rule(H_ENV, {'skip': True})
        self.assertEqual(e.exception.status, 403); self.assertFalse((REPO / 'studio-stage').exists())
        with self.assertRaises(model.StudioError): g.export_preset('x', 'look', {'agx_hdr': {'NXR_AGX_EXPOSURE': '0.9'}})
        for bad in (self.t / 'Demo.app/Contents/x', self.t / 'build/y', model.REAL_DATA / 'z'):
            with self.assertRaises(model.StudioError): self.studio.game('demo-game').guard(bad)


class TextureRoutes(Base):
    def test_list_and_facets(self):
        d = self.get(self.G + '/textures')
        by = {t['hash']: t for t in d['textures']}
        self.assertEqual(set(by), {H_ENV, H_ENV2, H_SKIP, H_CHAR, H_UI, H_NEW})
        self.assertEqual(d['facets'], {'classes': {'ENV_PBR': 3, 'ANIME_CHAR': 1, 'UI_FONT': 1}, 'skip': 1, 'staged': 0, 'unclassified': 1, 'with_maps': 2, 'total': 6})
        self.assertEqual(d['cache'], 'pbr-cache-b'); self.assertEqual(d['caches'], ['pbr-cache', 'pbr-cache-b']); self.assertEqual(d['classes'][:3], ['UI_FONT', 'ANIME_CHAR', 'ENV_PBR'])
        e = by[H_ENV]
        self.assertEqual((e['class'], e['source'], e['skip'], e['size'], e['out_size'], e['pbr']), ('ENV_PBR', 'manual', False, [64, 32], [256, 128], 'learned'))
        self.assertEqual(e['rule'], {'normal_strength': 0.6, 'relief': 0.3}); self.assertEqual(e['maps'], ['albedo', 'normal', 'rough']); self.assertEqual(e['folders'], ['texdump_scene', 'texdump_hall'])
        self.assertTrue(by[H_SKIP]['skip']); self.assertEqual(by[H_SKIP]['rule'], {'note': 'cutout or mask'})
        self.assertIsNone(by[H_NEW]['class']); self.assertFalse(by[H_UI]['dump']); self.assertEqual(by[H_NEW]['folders'], ['texdump_hall'])

    def test_filters(self):
        def hashes(q): return {t['hash'] for t in self.get(self.G + '/textures?' + q)['textures']}
        self.assertEqual(hashes('class=ENV_PBR'), {H_ENV, H_ENV2, H_SKIP}); self.assertEqual(hashes('class=UI_FONT'), {H_UI})
        self.assertEqual(hashes('class=UNCLASSIFIED'), {H_NEW}); self.assertEqual(hashes('skip=true'), {H_SKIP}); self.assertEqual(hashes('class=ENV_PBR&skip=false'), {H_ENV, H_ENV2})
        self.assertEqual(hashes('maps=true'), {H_ENV, H_ENV2}); self.assertEqual(hashes('maps=true&cache=pbr-cache'), {H_ENV})
        self.assertEqual(hashes('q=0283'), {H_ENV2}); self.assertEqual(hashes('q=cutout'), {H_SKIP}); self.assertEqual(hashes('q=anime_char'), {H_CHAR}); self.assertEqual(hashes('q=zzz'), set())
        self.assertEqual(hashes('folder=texdump_hall'), {H_ENV, H_NEW}); self.assertEqual(hashes('staged=true'), set())
        self.get(self.G + '/textures?skip=maybe', 400)

    def test_one_texture(self):
        t = self.get(f'{self.G}/textures/{H_ENV}')
        self.assertEqual(set(t['caches']), {'pbr-cache', 'pbr-cache-b'}); self.assertEqual(t['caches']['pbr-cache-b']['out_size'], [256, 128])
        self.assertEqual(self.get(f'{self.G}/textures/{H_CHAR}')['size'], [64, 32])               # no manifest row: read from the PNG
        self.get(f'{self.G}/textures/ffffffffffffffff', 404); self.get(f'{self.G}/textures/nothex', 400)

    def test_stock_thumb(self):
        s, data, hd = self.req('GET', f'{self.G}/thumb?hash={H_ENV}&kind=stock&size=16', raw=True)
        self.assertEqual(s, 200); self.assertEqual(hd['Content-Type'], 'image/png'); self.assertEqual(data[:8], b'\x89PNG\r\n\x1a\n')
        if self.studio.game('demo-game').native(): self.assertEqual(png_dims(data), (16, 8))
        else: self.assertEqual(png_dims(data), (64, 32))                                               # the dump itself
        self.get(f'{self.G}/thumb?hash={H_UI}&kind=stock', 404); self.get(f'{self.G}/thumb?hash={H_ENV}&kind=weird', 400)
        self.get(f'{self.G}/thumb?hash=xyz', 400); self.get(f'{self.G}/thumb?hash={H_ENV}&size=big', 400)
        self.get(f'{self.G}/thumb?hash={H_CHAR}&kind=albedo', 404); self.get(f'{self.G}/thumb?hash={H_ENV2}&kind=normal&cache=pbr-cache', 404)

    def test_ktx2_thumbs(self):
        if not self.studio.game('demo-game').native(): self.skipTest('needs the native Metal tool')
        sys.path.insert(0, str(REPO / 'tools/tests'))
        from test_metal_replay import png_read
        for kind, want in (('albedo', (10, 200, 30)), ('normal', (128, 128, 255)), ('rough', (140, 140, 140)), ('height', (77, 77, 77))):
            s, data, hd = self.req('GET', f'{self.G}/thumb?hash={H_ENV}&kind={kind}&size=64', raw=True)
            self.assertEqual(s, 200, data); self.assertEqual(png_dims(data), (8, 8))
            f = self.t / f'thumb_{kind}.png'; f.write_bytes(data)
            self.assertEqual(tuple(png_read(f)[3][0][:3]), want, kind)
        self.assertTrue((self.stage / 'thumbs/pbr-cache-b-albedo-64' / f'{H_ENV}.png').is_file())
        first = (self.stage / 'thumbs/pbr-cache-b-albedo-64' / f'{H_ENV}.png').stat().st_mtime_ns
        self.req('GET', f'{self.G}/thumb?hash={H_ENV}&kind=albedo&size=64', raw=True)
        self.assertEqual((self.stage / 'thumbs/pbr-cache-b-albedo-64' / f'{H_ENV}.png').stat().st_mtime_ns, first)        # served from the cache


class RuleRoutes(Base):
    def staged(self): return (self.stage / 'texture_rules.staged.yaml').read_text()

    def test_toggle_skip_writes_a_one_line_diff(self):
        info = self.post(self.G + '/rules', {'hash': H_ENV2, 'set': {'skip': True}})
        self.assertEqual(info['count'], 1); self.assertEqual(info['hashes'], [H_ENV2])
        base, new = RULES.split('\n'), self.staged().split('\n')
        self.assertEqual(len(base), len(new))
        changed = [(a, b) for a, b in zip(base, new) if a != b]
        self.assertEqual(changed, [(f'  "{H_ENV2}": {{class: ENV_PBR, source: vlm}}', f'  "{H_ENV2}": {{class: ENV_PBR, source: manual, skip: true}}')])
        diff = (self.stage / 'texture_rules.staged.diff').read_text()
        self.assertEqual(diff, info['diff'])
        self.assertEqual(len([l for l in diff.split('\n') if l.startswith('+') and not l.startswith('+++')]), 1)
        self.assertEqual(len([l for l in diff.split('\n') if l.startswith('-') and not l.startswith('---')]), 1)
        t = {x['hash']: x for x in self.get(self.G + '/textures?staged=true')['textures']}
        self.assertEqual(set(t), {H_ENV2}); self.assertTrue(t[H_ENV2]['skip']); self.assertEqual(t[H_ENV2]['base'], {'class': 'ENV_PBR', 'source': 'vlm'})
        self.assertEqual(self.get(self.G + '/textures')['facets']['skip'], 2)

    def test_the_diff_applies_to_the_recipe_file(self):
        if not shutil.which('git'): self.skipTest('no git')
        self.post(self.G + '/rules', {'hash': H_ENV, 'set': {'relief': 0.5, 'class': 'ANIME_CHAR'}})
        self.post(self.G + '/rules', {'hash': H_NEW, 'set': {'class': 'SKYBOX'}})
        d = self.t / 'apply'; shutil.rmtree(d, ignore_errors=True); d.mkdir()
        (d / 'texture_rules.yaml').write_text(RULES)
        r = subprocess.run(['git', 'apply', '-p1', str(self.stage / 'texture_rules.staged.diff')], cwd=d, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((d / 'texture_rules.yaml').read_text(), self.staged())

    def test_reclassify_moves_the_counts_by_one(self):
        self.post(self.G + '/rules', {'hash': H_CHAR, 'set': {'class': 'ENV_PBR'}})
        text = self.staged()
        self.assertIn('counts: {UI_FONT: 1, ANIME_CHAR: 0, ENV_PBR: 4}', text); self.assertIn(f'"{H_CHAR}": {{class: ENV_PBR, source: manual}}', text)
        self.assertEqual(self.get(self.G + '/textures')['facets']['classes'], {'ENV_PBR': 4, 'UI_FONT': 1})

    def test_overrides_merge_and_unset(self):
        self.post(self.G + '/rules', {'hash': H_ENV, 'set': {'rough_base': 0.5}})
        self.post(self.G + '/rules', {'hash': H_ENV, 'set': {'relief': 0.5, 'note': 'kerb, by the gate'}})
        self.assertIn(f'"{H_ENV}": {{class: ENV_PBR, source: manual, normal_strength: 0.6, relief: 0.5, rough_base: 0.5, note: "kerb, by the gate"}}', self.staged())
        self.assertEqual(model.Rules(self.staged()).entries[H_ENV]['note'], 'kerb, by the gate')            # reads back what was written
        info = self.post(self.G + '/rules', {'hash': H_ENV, 'unset': ['normal_strength', 'rough_base']})
        self.assertIn(f'"{H_ENV}": {{class: ENV_PBR, source: manual, relief: 0.5, note: "kerb, by the gate"}}', self.staged()); self.assertEqual(info['count'], 1)

    def test_an_edit_back_to_the_recipe_value_is_no_edit(self):
        self.post(self.G + '/rules', {'hash': H_ENV, 'set': {'relief': 0.9}})
        info = self.post(self.G + '/rules', {'hash': H_ENV, 'set': {'relief': 0.3}})
        self.assertEqual(info['count'], 0); self.assertEqual(info['diff'], '')
        for name in ('texture_rules.staged.yaml', 'texture_rules.staged.diff', 'texture_rules.edits.json'): self.assertFalse((self.stage / name).exists(), name)
        self.post(self.G + '/rules', {'hash': H_SKIP, 'set': {'skip': False}})
        self.assertIn(f'"{H_SKIP}": {{class: ENV_PBR, source: manual, note: cutout or mask}}', self.staged())
        self.assertEqual(self.post(self.G + '/rules', {'hash': H_SKIP, 'set': {'skip': True}})['count'], 0)

    def test_new_entry_for_an_unclassified_dump(self):
        self.get(self.G + '/rules')
        s, d, _ = self.req('POST', self.G + '/rules', {'hash': H_NEW, 'set': {'skip': True}}); self.assertEqual(s, 400); self.assertIn('class', d['error'])
        self.post(self.G + '/rules', {'hash': H_NEW, 'set': {'class': 'ENV_PBR', 'skip': True}})
        lines = self.staged().split('\n')
        i = lines.index(f'  "{H_NEW}": {{class: ENV_PBR, source: manual, skip: true}}')
        self.assertIn(H_SKIP, lines[i - 1]); self.assertIn(H_CHAR, lines[i + 1])                             # in hash order
        self.assertIn('ENV_PBR: 4', self.staged())

    def test_validation(self):
        for body in ({'hash': 'nope', 'set': {'skip': True}}, {'hash': H_ENV, 'set': {'skip': 'yes'}}, {'hash': H_ENV, 'set': {'class': 'env pbr'}}, {'hash': H_ENV, 'set': {'pom_scale': 5}},
                     {'hash': H_ENV, 'set': {'relief': 'deep'}}, {'hash': H_ENV, 'set': {'source': 'vlm'}}, {'hash': H_ENV, 'set': {'note': 'a}\n"x": {'}}, {'hash': H_ENV, 'unset': ['class']},
                     {'hash': H_ENV, 'set': {'relief': True}}, {'hash': H_ENV, 'set': {'pom_scale': 0.02}}, {'hash': H_ENV, 'set': {'relief': 9}}):
            s, d, _ = self.req('POST', self.G + '/rules', body)
            self.assertEqual(s, 400, body); self.assertTrue(d['error'])
        self.assertEqual(self.get(self.G + '/rules')['count'], 0); self.assertFalse((self.stage / 'texture_rules.staged.yaml').exists())

    def test_depth_control_is_relief_which_the_asset_factory_reads(self):
        keys = self.get(self.G + '/textures')['rule_keys']
        self.assertIn('relief', keys); self.assertNotIn('pom_scale', keys)
        factory = (REPO / 'core/assets/build_pbr_cache.py').read_text()
        for k, kind in model.RULE_KEYS.items():
            if k not in ('class', 'skip', 'note', 'tag'): self.assertIn(f"rule.get('{k}'", factory, f'{k} is not read by build_pbr_cache.py')
        self.post(self.G + '/rules', {'hash': H_ENV2, 'set': {'relief': 0.25}})
        self.assertIn(f'"{H_ENV2}": {{class: ENV_PBR, source: manual, relief: 0.25}}', self.staged())

    def test_revert_one_and_all(self):
        self.post(self.G + '/rules', {'hash': H_ENV, 'set': {'skip': True}}); self.post(self.G + '/rules', {'hash': H_CHAR, 'set': {'skip': True}})
        s, info, _ = self.req('DELETE', f'{self.G}/rules?hash={H_ENV}'); self.assertEqual((s, info['hashes']), (200, [H_CHAR]))
        self.assertNotIn('normal_strength: 0.6, relief: 0.3, skip', self.staged())
        self.assertEqual(self.req('DELETE', f'{self.G}/rules?hash=bad')[0], 400)
        s, info, _ = self.req('DELETE', self.G + '/rules'); self.assertEqual(info['count'], 0)
        self.assertFalse((self.stage / 'texture_rules.edits.json').exists())

    def test_real_rules_file_round_trips(self):
        text = (REPO / 'recipes/fire-emblem-three-houses/texture_rules.yaml').read_text()
        r = model.Rules(text)
        self.assertGreater(len(r.entries), 400)
        for h, e in r.entries.items(): self.assertEqual(f'{r.indent}"{h}": {{{model.format_flow(e)}}}', r.lines[r.at[h]])
        self.assertEqual(r.text(), text)


class ShaderRoutes(Base):
    def test_sets_patches_and_tunables(self):
        d = self.get(self.G + '/shaders')
        self.assertEqual(list(d['sets']), ['stock', 'look', 'full']); self.assertIn('composite', d['harnesses'])
        by = {p['id']: p for p in d['patches']}
        tun = lambda pid: {t['define']: t for t in by[pid]['tunables']}
        a = tun('agx_hdr')['NXR_AGX_EXPOSURE']
        self.assertEqual((a['value'], a['default'], a['kind'], a['number'], a['set_by_recipe'], a['label']), ('0.78', '0.53', 'number', 0.78, True, 'exposure'))
        self.assertLessEqual(a['min'], 0.78); self.assertGreaterEqual(a['max'], 0.78); self.assertGreater(a['step'], 0); self.assertTrue(a['comment'])
        self.assertFalse(tun('agx_hdr')['NXR_AGX_SATURATION']['set_by_recipe']); self.assertEqual(tun('agx_hdr')['NXR_AGX_SATURATION']['value'], '1.15')
        e = tun('env_pbr')
        self.assertEqual((e['NXR_POM_SCALE']['value'], e['NXR_POM_SCALE']['param'], e['NXR_POM_SCALE']['label']), ('0.015', 'pom_scale', 'pom_scale'))
        self.assertEqual((e['NXR_POM_STEPS']['value'], e['NXR_POM_STEPS']['integer']), ('14', True)); self.assertEqual(e['NXR_POM_LOD_FAR']['value'], '10.0')
        self.assertEqual(e['NXR_POM_FADE_COS']['kind'], 'vector'); self.assertEqual(e['NXR_POM_LOD_SHADOW']['kind'], 'other')
        s = tun('sun_post')
        self.assertEqual(by['sun_post']['modules'], ['sun_post.metal', 'post_light.metal']); self.assertTrue(by['sun_post']['needs_host'])
        self.assertEqual((s['NXR_SUN_HAZE_START']['value'], s['NXR_SUN_HAZE_START']['label']), ('4500.0', 'haze_start')); self.assertEqual(s['NXR_PL_SSR_STRENGTH']['label'], 'ssr_strength')
        self.assertEqual(by['gtao']['in_sets'], ['look', 'full']); self.assertEqual(by['unused']['in_sets'], [])
        for want in ('exposure', 'sun_mult', 'haze_start', 'bloom_threshold', 'ssr_strength', 'pom_scale', 'rim_strength'): self.assertIn(want, d['featured'].values())

    def test_export_preset(self):
        changes = {'agx_hdr': {'NXR_AGX_EXPOSURE': '0.9'}, 'env_pbr': {'NXR_POM_SCALE': '0.03', 'NXR_POM_STEPS': '8', 'NXR_POM_LOD_FAR': '14.0', 'NXR_POM_FADE_COS': 'float2(0.2, 0.5)'},
                   'sun_post': {'NXR_SUN_HAZE_START': '1500.0', 'NXR_SUN_HAZE_END': '9000'}, 'unused': {'NXR_BB_THRESHOLD': '1.1'}}
        p = self.post(self.G + '/presets', {'name': 'warm-evening', 'set': 'full', 'changes': changes}, 201)
        d = self.stage / 'presets/warm-evening'
        self.assertEqual(Path(p['folder']), d); self.assertEqual(p['not_in_set'], ['unused']); self.assertEqual(p['touches_set'], ['agx_hdr', 'env_pbr', 'sun_post'])
        doc = {x['id']: x for x in json.loads((d / 'shader_patches.json').read_text())['patches']}
        self.assertEqual(doc['agx_hdr']['defines']['NXR_AGX_EXPOSURE'], '0.9')
        self.assertEqual(doc['env_pbr']['params']['pom_scale'], 0.03); self.assertEqual(doc['env_pbr']['params']['pom_steps'], 8); self.assertEqual(doc['env_pbr']['params']['pom_lod'], [2.5, 6.0, 14.0])
        self.assertEqual(doc['env_pbr']['defines'], {'NXR_ENV_NORMAL_STRENGTH': '0.7', 'NXR_POM_FADE_COS': 'float2(0.2, 0.5)'}); self.assertEqual(doc['env_pbr']['params']['viewport'], [3840, 2160])
        self.assertEqual(doc['sun_post']['defines'], {'NXR_SUN_HAZE_START': '1500.0', 'NXR_PL_SSR_STRENGTH': '2.0', 'NXR_SUN_HAZE_END': '9000'})
        self.assertEqual(doc['gtao'], PATCHES['patches'][3])                                               # untouched patches are as in the recipe
        self.assertEqual(p['effective']['env_pbr']['NXR_POM_SCALE'], {'from': '0.015', 'to': '0.03'})
        self.assertEqual(p['base_sha256'], sha(self.rec / 'shader_patches.json'))
        self.assertIn('nxremix.py apply --game demo-game --shaders full', p['apply'][1])
        if shutil.which('git'):
            a = self.t / 'apply_p'; shutil.rmtree(a, ignore_errors=True); a.mkdir(); shutil.copy(self.rec / 'shader_patches.json', a)
            r = subprocess.run(['git', 'apply', '-p1', str(d / 'shader_patches.diff')], cwd=a, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr); self.assertEqual((a / 'shader_patches.json').read_text(), (d / 'shader_patches.json').read_text())
        listed = self.get(self.G + '/presets')['presets']
        self.assertEqual([(x['name'], x['set'], x['changes']) for x in listed], [('warm-evening', 'full', changes)])

    def test_export_validation(self):
        ok = {'agx_hdr': {'NXR_AGX_EXPOSURE': '0.9'}}
        for body in ({'name': '../up', 'set': 'full', 'changes': ok}, {'name': '', 'set': 'full', 'changes': ok}, {'name': 'a', 'set': 'nope', 'changes': ok},
                     {'name': 'a', 'set': 'full', 'changes': {'ghost': {'NXR_X_Y': '1'}}}, {'name': 'a', 'set': 'full', 'changes': {'agx_hdr': {'NXR_AGX_EXPOSURE': '1.0; discard_fragment()'}}},
                     {'name': 'a', 'set': 'full', 'changes': {'agx_hdr': {'bad name': '1'}}}, {'name': 'a', 'set': 'full', 'changes': {'agx_hdr': {'NXR_AGX_EXPOSURE': 'nxr_evil(1)'}}},
                     {'name': 'a', 'set': 'full', 'changes': ['x']}, {'name': 'a', 'set': 'full', 'changes': {'agx_hdr': {'NXR_AGX_EXPOSURE': True}}}):
            s, d, _ = self.req('POST', self.G + '/presets', body)
            self.assertEqual(s, 400, body)
        self.assertFalse((self.stage / 'presets/a').exists()); self.assertFalse((self.work / 'up').exists())

    def test_offline_replay(self):
        if not self.studio.game('demo-game').native(): self.skipTest('needs the native Metal tool')
        r = self.post(self.G + '/replay', {'harness': 'agx_hdr', 'set': 'look', 'changes': {'agx_hdr': {'NXR_AGX_EXPOSURE': '0.2'}, 'gtao': {'NXR_GTAO_RADIUS': '0.3'}}, 'size': '720p'})
        self.assertEqual(r['delta'], {'NXR_AGX_EXPOSURE': '0.2'})                                          # the gtao change does not reach this harness
        self.assertEqual([x['variant'] for x in r['results']], ['recipe', 'edited'])
        self.assertNotEqual(r['results'][0]['pixel_sha256'], r['results'][1]['pixel_sha256'])
        for x in r['results']:
            self.assertGreater(x['gpu_ms']['min'], 0); self.assertEqual((x['width'], x['height']), (1280, 720))
            s, data, hd = self.req('GET', x['file'], raw=True)
            self.assertEqual((s, hd['Content-Type'], png_dims(data)), (200, 'image/png', (1280, 720)))
            self.assertIn(self.stage, Path(x['png']).parents)
        same = self.post(self.G + '/replay', {'harness': 'agx_hdr', 'set': 'look', 'changes': {}, 'size': '720p'})
        self.assertEqual(len(same['results']), 1); self.assertTrue(same['note'])
        self.assertEqual(same['results'][0]['pixel_sha256'], r['results'][0]['pixel_sha256'])                # the same recipe values, the same picture
        self.assertEqual(self.get(self.G + '/reports')['replays'], [])                                      # a studio replay is a preview, not a kept sweep
        import bench, contextlib, io
        with contextlib.redirect_stdout(io.StringIO()):                                                     # a bench.py sweep written to the stage folder is listed
            self.assertEqual(bench.main(['sweep', 'agx_hdr', '--param', 'exposure=0.3', '--size', '64x36', '--frames', '1', '--out', str(self.stage / 'replay/agx-sweep')]), 0)
        (row,) = self.get(self.G + '/reports')['replays']
        self.assertEqual((row['name'], row['harness'], [x['variant'] for x in row['rows']]), ('agx-sweep', 'agx_hdr', ['base', 'agx_exposure-0.3']))
        s, page, _ = self.req('GET', row['page'], raw=True); self.assertEqual(s, 200); self.assertIn(b'agx_hdr_base_64x36.png', page)
        self.assertEqual(self.req('GET', '/work/demo-game/studio/replay/agx-sweep/agx_hdr_base_64x36.png', raw=True)[0], 200)

    def test_captures_and_replay_on_a_captured_frame(self):
        cap = self.work / 'captures/phase9'; cap.mkdir(parents=True, exist_ok=True)
        (cap / 'frame.png').write_bytes(png_bytes(64, 36, (120, 120, 120, 255))); (self.work / 'captures/notes.txt').write_text('x')
        before = sha(cap / 'frame.png')
        self.assertEqual(self.get(self.G + '/captures')['captures'], [{'path': 'captures/phase9/frame.png', 'size': [64, 36]}])
        self.assertTrue(self.get(self.G + '/shaders')['harnesses']['agx_hdr']['capture']); self.assertFalse(self.get(self.G + '/shaders')['harnesses']['gtao']['capture'])
        for body in ({'capture': '../recipes/demo-game/game.json'}, {'capture': 'report/final/ui_stable.png'}, {'capture': 'captures/notes.txt'}, {'capture': 'captures/nope.png'},
                     {'capture': 'captures/phase9/frame.png', 'curve': 'hable'}, {'capture': 'captures/phase9/frame.png', 'harness': 'gtao'}):
            s, d, _ = self.req('POST', self.G + '/replay', {'harness': 'agx_hdr', 'set': 'look', 'size': '720p', **body})
            self.assertIn(s, (400, 404), body)
        if not self.studio.game('demo-game').native(): self.skipTest('needs the native Metal tool')
        r = self.post(self.G + '/replay', {'harness': 'agx_hdr', 'set': 'look', 'changes': {'agx_hdr': {'NXR_AGX_EXPOSURE': '0.39'}}, 'size': '720p', 'capture': 'captures/phase9/frame.png'})
        self.assertEqual((r['input']['png'], r['input']['curve'], r['input']['look'][0]), ('captures/phase9/frame.png', 'agx', 0.78))
        sys.path.insert(0, str(REPO / 'tools/tests'))
        from test_metal_replay import png_read
        grey = {x['variant']: png_read(x['png'])[3][20][30 * png_read(x['png'])[2]] for x in r['results']}
        self.assertLessEqual(abs(grey['recipe'] - 120), 2)                                                  # the frame's own look gives the frame back
        self.assertLess(grey['edited'], grey['recipe'] - 10)                                                # half the exposure is darker
        self.assertEqual(sha(cap / 'frame.png'), before); self.assertEqual(sorted(p.name for p in cap.iterdir()), ['frame.png'])

    def test_replay_validation(self):
        for body in ({'harness': 'nope', 'set': 'look'}, {'harness': 'agx_hdr', 'set': 'nope'}, {'harness': 'agx_hdr', 'set': 'look', 'size': '16k'},
                     {'harness': 'agx_hdr', 'set': 'look', 'changes': {'agx_hdr': {'NXR_AGX_EXPOSURE': 'x'}}}):
            self.assertEqual(self.req('POST', self.G + '/replay', body)[0], 400, body)


class ReportRoutes(Base):
    def test_reports(self):
        d = self.get(self.G + '/reports')
        self.assertEqual(d['summary'], {'critics': 2, 'pass': 1, 'fail': 1, 'strict': 2, 'strict_zero': 1, 'galleries': 1})
        (g,) = d['galleries']
        self.assertEqual((g['name'], g['title'], g['images'], g['url']), ('morning', 'Demo showcase', 1, '/work/demo-game/report/morning/index.html'))
        by = {c['name']: c for c in d['critics']}
        self.assertEqual(set(by), {'ui_stable', 'ui_minimap'})                                             # spec.json and broken.json are not critic results
        ok, bad = by['ui_stable'], by['ui_minimap']
        self.assertEqual((ok['verdict'], ok['strict_ui'], ok['ui_changed_pixels'], ok['ui_max_diff'], ok['ui_pixels'], ok['group']), ('PASS', True, 0, 0, 1000, 'report/final'))
        self.assertEqual(ok['hist16'], CRITIC['tone']['hist16_pct']); self.assertEqual(ok['tone']['delta']['mean_luma'], -4.3); self.assertEqual(ok['hf_ratio'], 1.5)
        self.assertEqual(ok['sheet'], '/work/demo-game/report/final/ui_stable.png'); self.assertIsNone(bad['sheet'])
        self.assertEqual((bad['verdict'], bad['ui_changed_pixels'], bad['reasons']), ('FAIL', 7337, ['strict-ui: UI max diff 86 > 0']))
        self.assertEqual([(p['title'], p['header'], len(p['rows']), p['source']) for p in d['perf']], [('Performance (GPU ms)', ['scene', '4K', '1440p'], 2, 'brief.md')])
        self.assertEqual(d['perf'][0]['rows'][1], ['Cathedral', '28.8 (35)', '13.2 (60)'])
        self.assertEqual(d['gpuprof_runs'], ['prof1'])

    def test_gpuprof(self):
        p = self.get(self.G + '/gpuprof?run=prof1')
        self.assertEqual((p['frames'], p['steady_frames'], p['render_ms'], p['span_ms']), (2, 1, 14.0, 16.0))    # the later half of the profiled frames
        self.assertEqual([(r['ms'], r['size'], r['colors'], r['draws'], r['fmt']) for r in p['passes']], [(11.0, '3840x2160', '1', 1, '92/260'), (3.0, '3840x2160', '4', 170, '71/260')])
        self.assertEqual(p['env'], {'DM_NVN_GPUPROF': 'every:300', 'DM_MSL_DIR': '/x/cli/shaders/full/msl'})
        self.get(self.G + '/gpuprof?run=nope', 404); self.get(self.G + '/gpuprof?run=..', 400); self.get(self.G + '/gpuprof', 400)
        self.assertEqual(self.get(self.G + '/gpuprof?run=plain')['frames'], 0)

    def test_work_files(self):
        s, page, hd = self.req('GET', '/work/demo-game/report/morning/index.html', raw=True)
        self.assertEqual(s, 200); self.assertIn(b'Demo showcase', page)
        s, img, hd = self.req('GET', '/work/demo-game/report/morning/img/a.png', raw=True)
        self.assertEqual((s, hd['Content-Type']), (200, 'image/png'))
        self.get('/work/demo-game/report/secret.bin', 403)                                                 # only pages, pictures and text
        self.get('/work/demo-game/report/nope.png', 404); self.get('/work/demo-game/..%2f..%2frecipes/demo-game/game.json', 400)
        self.get('/work/demo-game/%2e%2e/brief.md', 400); self.get('/work/no-such-game/report/x.png', 404)
        (self.t / 'outside.txt').write_text('x'); link = self.work / 'report/link.txt'
        if not link.exists(): link.symlink_to(self.t / 'outside.txt')
        self.get('/work/demo-game/report/link.txt', 404)                                                   # a link out of the work folder is not followed
        self.get(self.G + '/file?path=../report/final/ui_stable.png', 404); self.get(self.G + '/file?path=nope.png', 404)

    def test_missing_work_folder(self):
        g = model.Studio(self.recipes, work=self.t / 'not-there').game('demo-game')
        self.assertFalse(g.summary()['work_found'])
        d = g.textures()
        self.assertEqual(d['facets']['total'], 5); self.assertEqual(d['caches'], [])
        self.assertEqual(g.reports()['summary']['critics'], 0); self.assertEqual(g.gpuprof_runs(), [])


class ParserTest(unittest.TestCase):
    def test_flow(self):
        d = model.parse_flow('class: ENV_PBR, source: manual, skip: true, relief: 0.25, scale: 4, note: "a, b: c", hero: crafted')
        self.assertEqual(d, {'class': 'ENV_PBR', 'source': 'manual', 'skip': True, 'relief': 0.25, 'scale': 4, 'note': 'a, b: c', 'hero': 'crafted'})
        self.assertEqual(model.parse_flow(model.format_flow(d)), d)
        self.assertEqual(model.format_scalar('true'), '"true"'); self.assertEqual(model.format_scalar(2.0), '2.0'); self.assertEqual(model.format_scalar('cutout or mask'), 'cutout or mask')

    def test_md_tables(self):
        t = model.md_tables('## A\n\n| x | y |\n|---|:--|\n| 1 | 2 |\n| 3 | 4 |\ntext | not a table\n\n### B\n| lone |\n')
        self.assertEqual(t, [{'title': 'A', 'header': ['x', 'y'], 'rows': [['1', '2'], ['3', '4']]}])

    def test_gpuprof_parser(self):
        p = model.parse_gpuprof(LOG)
        self.assertEqual(p['frames'], 2); self.assertEqual(p['compute_ms'], 0.0)
        self.assertEqual(model.parse_gpuprof('nothing here'), {'frames': 0, 'steady_frames': 0, 'render_ms': None, 'compute_ms': None, 'span_ms': None, 'passes': [], 'other_passes': 0})

    def test_real_recipe_reads(self):
        g = model.Studio(work=tempfile.gettempdir() + '/nxremix-studio-no-such-work').game('fire-emblem-three-houses')
        d = g.shaders()
        labels = {t['label'] for p in d['patches'] for t in p['tunables'] if t['label']}
        for want in ('exposure', 'sun_mult', 'haze_start', 'bloom_threshold', 'ssr_strength', 'pom_scale', 'rim_strength'): self.assertIn(want, labels)
        self.assertEqual(json.dumps(g.patched_doc({}), indent=1, ensure_ascii=False) + '\n', g.patches_path.read_text())      # an empty preset is the recipe's file, byte for byte
        self.assertGreater(g.textures()['facets']['total'], 400)


if __name__ == '__main__':
    unittest.main()
