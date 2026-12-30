"""core/scanner/draft_light.py on cut-down dumps of six games (core/scanner/tests/frames, made by shrink_dump.py): what it finds, and that it goes by what
draws do and not by their names. The answers are the ones that were proven in the games by hand."""
import hashlib
import json
import re
import struct
import tempfile
import unittest
import zlib
from pathlib import Path

from core import added_passes
from core.scanner import draft_light as dl, shrink_dump
from core.scanner.draw_list import Frame, Tex

FRAMES = Path(__file__).parent / 'frames'
# game: (place, shader, what the picture is read as, distances, camera's rows, NXR_NORMALS, slots of directions and colours, settings that must be there)
KNOWN = {
    'tears-of-the-kingdom': ('before', '23d54406e7d3b34c', 'target', 4, None, 3, (1, 0), {}),          # the game packs them (0): the dump cannot tell, see test_pictures_tell_packing
    'breath-of-the-wild': ('before', '3e8567da37eb28a1', 'scene', 3, (14, 17), 3, (1, 0), {}),
    'super-mario-odyssey': ('after', 'a5b0455ab4d891c3', 'target', 3, (22, 23), 1, (2, 0), {'NXR_UNIT': 0.01, 'NXR_CAM_TURN': 0}),
    'xenoblade-chronicles-de': ('before', '275876ab14e220fd', 'target', 'depth', 'projection', 3, (2, 1), {'NXR_CAM_GL': 1}),
    'bayonetta': ('before', '4d1def5067e3f418', 'scene', 'depth', 'projection', 2, None, {'NXR_SL_GAMMA': 1}),
    'pikmin-1': ('before', '8ea179e76be77671', 'scene', 'depth', 'projection', 2, None, {'NXR_SL_GAMMA': 1}),
}


class Base(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup); self.tmp = Path(t.name)

    def draft(self, game, text=None, **kw):
        log = self.tmp / f'{game}.txt'; log.write_text(text or (FRAMES / log.name).read_text()); side = FRAMES / f'{game}.json'
        if side.is_file(): log.with_suffix('.json').write_text(side.read_text())
        shrink_dump.unpack(log, self.tmp / game); return dl.draft(log, self.tmp / game if side.is_file() else None, **kw)


class Known(Base):
    def test_the_answers_found_by_hand(self):
        for game, (at, key, scene, far, camera, normals, slots, settings) in KNOWN.items():
            with self.subTest(game):
                d = self.draft(game).doc; p = d['passes'][0]; w, s = d['watch'], p['defines']
                self.assertEqual((p.get(at), p['steps'][-1]['onto'], s['NXR_NORMALS']), (key, scene, normals))
                self.assertEqual(w['distance'].get('texture', 'depth'), far); self.assertEqual({k: s.get(k) for k in settings}, settings)
                if slots: self.assertEqual((w['normals']['texture'], w['colour']['texture']), slots)
                if isinstance(camera, tuple): self.assertEqual((s['NXR_CAM_RANGE'], s['NXR_CAM_VIEW']), camera)
                elif camera: self.assertEqual((s['NXR_CAM_PROJ'], w['camera']['bytes']), (0, 64))
                if camera: added_passes.steps_file(d, ['soft_light'])

    def test_no_shader_is_known_by_name(self):
        other = lambda k: hashlib.sha256(k.encode()).hexdigest()[:16]
        for game in KNOWN:
            with self.subTest(game):
                a = self.draft(game).doc; b = self.draft(game, re.sub(r'\b[0-9a-f]{16}\b', lambda m: other(m[0]), (FRAMES / f'{game}.txt').read_text())).doc
                for w in (*a['watch'].values(), *b['watch'].values()): w['keys'] = sorted(w['keys'])
                want = json.loads(re.sub(r'"([0-9a-f]{16})"', lambda m: f'"{other(m[1])}"', json.dumps(a)))
                for w in want['watch'].values(): w['keys'] = sorted(w['keys'])
                self.assertEqual({k: v for k, v in want.items() if k != 'watch'}, {k: v for k, v in b.items() if k != 'watch'})
                for k, w in want['watch'].items(): self.assertEqual({x: y for x, y in w.items() if x != 'keys'}, {x: y for x, y in b['watch'][k].items() if x != 'keys'})

    def test_a_depth_copy_is_never_the_picture(self):
        """Pikmin 1 copies its depth buffer with a draw over the whole picture, before it copies the picture"""
        d = self.draft('pikmin-1'); self.assertNotIn('5509bb4ab4668c3d', [o.value['key'] for o in d.parts['place']]); f = d.facts['world'].f
        for o in d.parts['place']: self.assertEqual(f.draws[o.value['draw']].tex[o.value['reads']].kind, dl.COLOUR)
        self.assertEqual((d.doc['watch']['distance']['crop'], d.doc['watch']['scene']['crop']), ('draw', 'distance'))       # the world fills a part of the buffer

    def test_the_small_dumps_hold_no_more_than_they_should(self):
        for f in FRAMES.iterdir():
            self.assertLess(f.stat().st_size, 80_000, f.name)
            if f.suffix == '.txt':
                for l in f.read_text().splitlines(): self.assertRegex(l, r'^\[pass\] F9 |^\[dm\] \[nvn\] depth mode near=')


class Choices(Base):
    def test_every_choice_says_how_sure_and_why(self):
        for game in KNOWN:
            d = self.draft(game)
            for part, options in d.parts.items(): self.assertTrue(options[0].why and options[0].sure in (dl.SURE, dl.LIKELY, dl.GUESS), f'{game} {part}') if options else None
            self.assertIn('Prove it before you judge a picture', '\n'.join(dl.tell(d, game)))
        self.assertEqual([c['define']['NXR_SL_SHOW'] for c in d.checks][:2], [4, 3])

    def test_pick_takes_the_alternative(self):
        d = self.draft('breath-of-the-wild', picks={'normals': 2}); self.assertEqual(d.doc['passes'][0]['defines']['NXR_NORMALS'], 0)
        d = self.draft('breath-of-the-wild', picks={'normals': 3}); self.assertEqual(d.doc['passes'][0]['defines']['NXR_NORMALS'], 2); self.assertNotIn('normals', d.doc['watch'])
        with self.assertRaises(dl.NoDraft): self.draft('breath-of-the-wild', picks={'normals': 99})
        with self.assertRaises(dl.NoDraft): dl.read_picks(['wetness=1'])

    def test_a_dump_that_is_not_full_is_refused(self):
        text = '\n'.join(l for l in (FRAMES / 'bayonetta.txt').read_text().splitlines() if ' K ' not in l and ' B ' not in l)
        with self.assertRaisesRegex(dl.NoDraft, 'DM_NVN_PASSDUMP_ALL'): self.draft('bayonetta', text)
        with self.assertRaisesRegex(dl.NoDraft, 'no pass dump'): self.draft('bayonetta', 'nothing\n')

    def test_a_second_place_adds_its_shaders(self):
        a, b = self.draft('super-mario-odyssey'), self.draft('super-mario-odyssey', (FRAMES / 'super-mario-odyssey.txt').read_text().replace('a5b0455ab4d891c3', 'f' * 16))
        dl.join(a, [('cave', b)]); self.assertEqual(a.doc['passes'][0]['after'], ['a5b0455ab4d891c3', 'f' * 16]); self.assertEqual(a.doc['watch']['distance']['keys'], ['a5b0455ab4d891c3', 'f' * 16])

    def test_a_file_of_variants_is_taken_whole_unless_it_does_other_jobs(self):
        many = {f'{i:016x}': {'stage': 'pixel', 'source': '/x/light.sharcb#1'} for i in range(30)} | {'a5b0455ab4d891c3': {'stage': 'pixel', 'source': '/x/light.sharcb#2'}}
        d = self.draft('super-mario-odyssey', shader_map=many).doc; self.assertEqual((d['passes'][0]['after'], d['watch']['colour']['program']), ({'program': 'light.sharcb'}, 'light.sharcb'))
        d = self.draft('super-mario-odyssey', shader_map={**many, '5ad440c473fa05dd': many['a5b0455ab4d891c3']}).doc; self.assertEqual(d['passes'][0]['after'], 'a5b0455ab4d891c3')


class Pictures(Base):
    def png(self, pixel, w=80, h=60):
        raw = b''.join(b'\0' + b''.join(bytes(pixel(x, y)) for x in range(w)) for y in range(h)); chunk = lambda k, d: struct.pack('>I', len(d)) + k + d + struct.pack('>I', zlib.crc32(k + d))
        (self.tmp / '700.png').write_bytes(b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 2, 0, 0, 0)) + chunk(b'IDAT', zlib.compress(raw)) + chunk(b'IEND', b''))
        return dl.picture(self.tmp, Tex('7', 'metal', 70, w, h))

    def test_pictures_tell_packing(self):
        def way(x, y): a, b = x / 80 - 0.5, y / 60 - 0.5; return a, b, (1 - a * a - b * b) ** 0.5
        self.assertEqual(dl.packing(self.png(lambda x, y: [round((c + 1) * 127.5) for c in way(x, y)]))[0], 3)
        self.assertEqual(dl.packing(self.png(lambda x, y: [round(abs(c) * 0.7 * 255) for c in way(x, y)[:2]] + [x % 4]))[0], 0)
        self.assertIsNone(dl.packing(self.png(lambda x, y: (9, 9, 9)))[0]); self.assertIsNone(dl.picture(self.tmp, Tex('8', 'metal', 70, 1, 1)))


class Numbers(unittest.TestCase):
    def matrix(self, a, b): return b''.join(struct.pack('<4f', *r) for r in ((1, 0, 0, 0), (0, 16 / 9, 0, 0), (0, 0, a, b), (0, 0, -1, 0)))

    def test_near_and_far_of_a_projection(self):
        n, f = 0.1, 1000.0; near = lambda a, b: dl.projections(self.matrix(a, b), 16 / 9)[0]
        self.assertAlmostEqual(near(-(f + n) / (f - n), -2 * f * n / (f - n))['near_gl'], n, 4); self.assertAlmostEqual(near(-f / (f - n), -f * n / (f - n))['near'], n, 4)
        x = near(n / (f - n), f * n / (f - n)); self.assertTrue(x['turned']); self.assertAlmostEqual(x['near'], n, 4); self.assertAlmostEqual(x['far'], f, 1)       # near is 1, far is 0
        self.assertEqual(dl.projections(self.matrix(-1.0, -0.2), 1.0), [])                        # a square view: a shadow or a mirror

    def test_vulkan_and_nvn_read_alike(self):
        a, b = Frame(FRAMES / 'pikmin-1.txt'), Frame(FRAMES / 'bayonetta.txt'); self.assertEqual((a.api, b.api), ('vulkan', 'metal'))
        for f in (a, b): self.assertTrue(f.full and all(d.write is not None and d.n for d in f.draws))


if __name__ == '__main__':
    unittest.main()
