"""The judging part of tools/bayonetta_speed_test.py, on made-up runs: nothing is started."""
import json
import struct
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import bayonetta_speed_test as t

bits = lambda x: struct.unpack('<I', struct.pack('<f', x))[0]


def cell(*words): return ' '.join(f'{struct.unpack("<f", struct.pack("<I", w))[0]:g}' for w in words) + ' ' + ' '.join(f'{w:08x}' for w in words)


def write(d, name, fps, secs, clock=1.0, hits=0.0, pose=1.0, at=lambda t: (100, 5, 0)):
    """A run with the game's clock at `clock` times real time, that many hits a second, and Bayonetta at at(t)."""
    out = []
    for i in range(int(secs * fps)):
        s = i / fps; c = s * 60 * clock; n = int(c)
        out.append(f'{s:.4f}\t' + '\t'.join((cell(i, 0, 0, 0), cell(n, i, bits(c), 0), cell(bits(60 / fps), 0, 0, 0), cell(*map(bits, at(s)), 0),
                                             cell(4000 - 10 * int(s * hits), 0, 0, 0), cell(bits(s * 60 * pose % 90), 0, 0, 0), cell(18000 - n, 300, 0, 0))))
    (d / f'{name}.tsv').write_text('\n'.join(out) + '\n0.5\tcut')


MARKS = []; at = 1.0
for i in range(t.ROUNDS):
    for name, _, _, secs in t.MOVES: MARKS.append([name, at, at + secs - .1]); at += secs


def moving(speed, blocked=()):
    """Her place while the marked moves are made. The attempts in `blocked` are run into something halfway."""
    def where(s):
        x, y = 100.0, 5.0; seen = {}
        for name, t0, _ in MARKS:
            k = seen[name] = seen.get(name, 0) + 1; u = s - t0 - .05
            if u < 0: break
            slow = .4 if (name, k) in blocked else 1
            if name == 'run': x += min(u, 1.1) * 6 * speed * slow * (1 if k % 2 else -1)
            if name == 'dodge': x += min(u, .4) * 12 * speed * slow
            if name == 'jump' and u * speed < 1: y += slow * (4 - 16 * (u * speed - .5) ** 2)
        return x, y, 0
    return where


class Judge(unittest.TestCase):
    def run_of(self, fps, clock=1.0, hits=1.0, moves=1.0, enemies=(6, 7), bad=0, up=True, pose=1.0, blocked=(), hurt=0.0):
        d = Path(tempfile.mkdtemp(dir=self.tmp.name))
        write(d, 'still', fps, 12, clock); write(d, 'moves', fps, t.MOVES_SECS + 2, clock, hurt, pose, moving(moves, blocked)); write(d, 'fight', fps, 30, clock, hits, pose)
        (d / 'speed_marks.json').write_text(json.dumps({'version': 2, 'moves': MARKS, 'enemies': enemies, 'bad': bad, 'up': up}))
        return t.measure(d)

    def setUp(self): self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup); self.at60 = self.run_of(60)

    def test_same_speed_passes(self):
        c = t.compare(self.at60, self.run_of(120)); self.assertEqual(t.failures(c), set())
        self.assertEqual({k for k in c if k[0] != '_'}, set(t.LIMITS))
        for k in t.LIMITS: self.assertAlmostEqual(c[k][0], 1, 1, k)

    def test_each_double_speed_fails(self):
        for kw, names in (({'clock': 2}, {'game clock', 'countdown'}), ({'pose': 2}, {'animation', 'punch'}), ({'hits': 2}, {'health lost'}), ({'moves': 2}, {'jump time', 'run', 'dodge'}), ({'enemies': (12, 14)}, {'enemies'})):
            self.assertEqual(t.failures(t.compare(self.at60, self.run_of(120, **kw))), names, kw)

    def test_counts_as_failure(self):
        for b, word in ((self.run_of(120, bad=2), 'error lines'), (self.run_of(120, up=False), 'closed'), (self.run_of(60), 'only 60 fps')):
            self.assertTrue(any(word in f for f in t.failures(t.compare(self.at60, b))), word)
        a, b = ({k: v for k, v in r.items() if k[0] == '_'} for r in (self.at60, self.run_of(120)))
        self.assertIn('too little could be measured', t.failures(t.compare(a, b)))

    def test_few_hits_say_nothing(self):
        c = t.compare(self.run_of(60, hits=.1), self.run_of(120, hits=.13)); self.assertEqual(c['health lost'][1], 'few'); self.assertEqual(t.failures(c), set())

    def test_played_again(self):
        good, hits, clock = self.run_of(120), self.run_of(120, hits=2), self.run_of(120, clock=2)
        a = self.at60
        self.assertTrue(t.table({2: [(a, hits), (a, good)]})[1])                  # chance in a fight
        self.assertFalse(t.table({2: [(a, clock), (a, clock)]})[1])
        self.assertTrue(t.table({2: [(a, clock), (a, hits)]})[1])                 # two different things, each once
        self.assertFalse(t.table({2: [(a, self.run_of(120, bad=1)), (a, good)]})[1])
        self.assertFalse(t.table({})[1])
        text = t.table({2: [(a, clock), (a, clock)]})[0]; self.assertIn('2.00!', text); self.assertIn('FAIL', text)

    def test_moves_need_three_that_agree(self):
        one = self.run_of(60, blocked={('run', 2), ('jump', 3)}); self.assertAlmostEqual(one['run'], 6, 1); self.assertIn('jump height', one)
        two = self.run_of(60, blocked={('run', 2), ('run', 3)}); self.assertNotIn('run', two); self.assertIn('dodge', two)
        c = t.compare(two, self.run_of(120)); self.assertEqual(c['run'], (None, 'few')); self.assertEqual(t.failures(c), set())
        hurt = self.run_of(60, hurt=1.0); self.assertFalse(set(t.MOVED) & set(hurt))                 # hit in every attempt
        self.assertFalse(t.table({1: [(hurt, self.run_of(120))]})[1]); self.assertTrue(t.table({2: [(hurt, self.run_of(120))]})[1])

    def test_calm_places_together(self):
        few = lambda fps, **kw: self.run_of(fps, blocked={('run', 2), ('run', 3)}, **kw)                # two good runs a place: none settles it
        ways = {p: [(few(60), few(120))] for p in (1, 5, 6)}; self.assertNotIn('run', ways[1][0][0]); self.assertIsNone(t.pooled(sum((p[0][0]['_tries']['run'] for p in ways.values()), [])))
        self.assertIsNone(t.pooled([6, 6, 6, 6])); self.assertEqual(t.pooled([6, 6, 6, 6, 6, 6, 6, 3, 9]), 6); self.assertIsNone(t.pooled([3, 6, 9, 12, 15]))
        once = lambda fps, v: {**{k: 1.0 for k in ('game clock', 'animation', 'jump height', 'jump time', 'punch', 'dodge')}, 'game clock': 60.0, '_tries': {'run': v}, '_hits': 0, '_fps': fps, '_bad': 0, '_up': True}
        table = lambda fast: t.table({p: [(once(60, [6, 6]), once(120, [fast, fast]))] for p in (1, 5, 6)})
        self.assertTrue(table(6)[1], table(6)[0]); self.assertIn('run, calm places together: 1.00', table(6)[0]); self.assertFalse(table(12)[1]); self.assertIn('2.00 (6 and 6 attempts) FAIL', table(12)[0])

    def test_host(self):
        d = Path(self.tmp.name); (d / 'dmhost').touch(); t.check_host(d / 'dmhost')
        (d / 'game_profile.h').write_text('#define DM_GAME_FPS_MAX 120\n'); (d / 'dmhost').write_bytes(b'host'); t.check_host(d / 'dmhost')
        (d / 'game_profile.h').write_text('#define DM_GAME_FPS_MAX 60\n'); (d / 'dmhost').write_bytes(b'an older host')
        with self.assertRaises(t.Stop): t.check_host(d / 'dmhost')

    def test_counter_set_anew(self):
        rows = [{'t': i / 60, 'x': i if i < 300 else i + 9000} for i in range(600)]
        self.assertAlmostEqual(t.rate(rows, 'x'), 60, 1)

    def test_a_scene_loaded_while_measuring(self):
        def rows(speed, end=0):         # 5 s of play, 1.5 s that stand still, then on from `end`
            c = lambda s: 60 * speed * s if s < 5 else 300 * speed if s < 6.5 else end + 60 * speed * (s - 6.5)
            return [{'t': i / 60, 'clock': c(i / 60)} for i in range(720)]
        self.assertAlmostEqual(t.rate(rows(1), 'clock'), 60, 0); self.assertAlmostEqual(t.rate(rows(2), 'clock'), 120, 0)
        self.assertLess(t.rate(rows(1, end=300), 'clock'), 54)                                      # stood still and went on: that is a fault

    def test_records(self):
        b = bytearray(t.RECORD * t.COUNT)
        for i, (group, used) in enumerate(((1, 1), (1, 0), (2, 1), (1, 1))): struct.pack_into('<I', b, i * t.RECORD, group); struct.pack_into('<I', b, i * t.RECORD + 8, used)
        self.assertEqual(t.count_records(bytes(b)), 2)


if __name__ == '__main__': unittest.main()
