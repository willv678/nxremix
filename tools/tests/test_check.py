"""tools/check.py: what it says about a run. No game is started."""
import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import check
import launcher
import nxremix


def tsv(d, dts, gpu=8.0):
    f, t = Path(d) / 'frames.tsv', 0.0
    with open(f, 'w') as o:
        o.write('# kind\nframe\tname\tvalue\n')
        for i, dt in enumerate(dts): t += dt; o.write(f'{i}\t@t_s\t{t:.4f}\n{i}\t@gpu_ms\t{gpu}\n{i}\tnvnQueueFlush\t3\n')
        o.write('99999\t@t_')                                           # cut short, as while the game writes
    return f


GOOD = {'ran_s': 60, 'stayed_up': True, 'speed': {'fps': 60.0, 'seconds': [60] * 20, 'gpu_ms': 8.0}, 'red': [], 'shot': '/x.png', 'blank': False, 'save_same': True, 'tail': ''}


class TestCheck(unittest.TestCase):
    def test_speed_is_of_the_last_seconds_only(self):
        with tempfile.TemporaryDirectory() as d:
            s = check.speed(check.frame_times(tsv(d, [1 / 20] * 200 + [1 / 60] * 1200)), 10)
        self.assertAlmostEqual(s['fps'], 60, delta=0.5); self.assertEqual(s['gpu_ms'], 8.0)
        self.assertTrue(all(59 <= x <= 61 for x in s['seconds']))

    def test_no_frames(self):
        self.assertIsNone(check.speed(check.frame_times(Path('/nowhere/frames.tsv')), 10))

    def test_speed_from_a_vulkan_log(self):
        s = check.speed_from_log('[vk] frame 60: 20.0 fps, GPU time 30.00 ms a frame\n' + '[vk] frame 120: 60.0 fps, GPU time 12.50 ms a frame\n' * 12, 10)
        self.assertEqual((s['fps'], s['gpu_ms'], len(s['seconds'])), (60.0, 12.5, 10))
        self.assertIsNone(check.speed_from_log('no frames', 10))

    def test_blank_picture(self):
        import os, struct, zlib
        def png(rows):
            c = lambda k, d: struct.pack('>I', len(d)) + k + d + struct.pack('>I', zlib.crc32(k + d))
            return b'\x89PNG\r\n\x1a\n' + c(b'IHDR', struct.pack('>IIBBBBB', 640, 360, 8, 0, 0, 0, 0)) + c(b'IDAT', zlib.compress(b''.join(b'\0' + r for r in rows))) + c(b'IEND', b'')
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / 'a.png'
            f.write_bytes(png([bytes(640)] * 360)); self.assertTrue(check.blank(f))
            f.write_bytes(png([os.urandom(640) for _ in range(360)])); self.assertFalse(check.blank(f))

    def test_red_lines_are_grouped(self):
        r = check.red_lines('[dm] fine\n[dm] [RED] fault at 0x12\n[dm] [RED] fault at 0x99\n[RED] other\n')
        self.assertEqual([c for c, _ in r], [2, 1]); self.assertIn('0x12', r[0][1])

    def words(self, **kw): return dict((s, k) for k, s in check.verdict({**GOOD, **kw}, 60))

    def test_a_good_run(self): self.assertEqual(set(self.words().values()), {'ok'})

    def test_faults_are_named(self):
        self.assertIn('bad', self.words(stayed_up=False).values())
        self.assertIn('bad', self.words(speed=None).values())
        self.assertIn('bad', self.words(save_same=False).values())
        self.assertIn('bad', self.words(blank=True).values())
        self.assertIn('look', self.words(draws=90).values()); self.assertNotIn('look', self.words(draws=1400).values())      # a menu also runs at 60
        self.assertIn(check.HANG, self.words(hang=True))
        self.assertIn('look', self.words(red=[(3, '[RED] x')]).values())
        self.assertIn('look', self.words(speed={'fps': 45.0, 'seconds': [45] * 20, 'gpu_ms': 20.0}).values())


class TestPicture(unittest.TestCase):
    """nxremix.py check: the first good run of a game gives the launcher its picture; later ones leave it alone."""
    def check(self, work, **run):
        g = SimpleNamespace(work=Path(work), title='0', guard=lambda p: p)
        a = SimpleNamespace(secs=1, over=1, target=60, name='check', env=[], window=False, new_save=False, json=True)
        with mock.patch.object(check, 'run', return_value={**GOOD, 'log': 'log', 'verdict': [], **run}), mock.patch.object(launcher, 'set_picture') as put, \
             contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            put.side_effect = self.fault; self.assertEqual(nxremix.cmd_check(g, a), 0)
        return put.call_count
    fault = None

    def test_only_a_first_good_run(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual((self.check(d), self.check(d, blank=True), self.check(d, stayed_up=False), self.check(d, shot=None)), (1, 0, 0, 0))
            self.fault = nxremix.RemixError('not a picture'); self.assertEqual(self.check(d), 1)      # said, not fatal
            (Path(d) / 'hero.jpg').touch(); self.assertEqual(self.check(d), 0)


class TestAlive(unittest.TestCase):
    def test_a_child_that_ended_is_not_alive(self):
        import subprocess, time
        import nxremix
        p = subprocess.Popen([sys.executable, '-c', 'pass'])
        end = time.time() + 10
        while nxremix.alive(p.pid) and time.time() < end: time.sleep(0.05)
        self.assertFalse(nxremix.alive(p.pid))


if __name__ == '__main__': unittest.main()
