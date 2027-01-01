"""core/scanner/frame_inputs.py on a made-up frame: what it finds, and that it says when a dump is not a full one."""
import math
import struct
import tempfile
import unittest
from pathlib import Path

from core.scanner import frame_inputs as fi

SURF, LIGHT, FOG, TONE, VS = ('%016x' % n for n in (0xa1, 0xa2, 0xa3, 0xa4, 0xb1))
NEAR, FAR = 0.1, 1000.0


def pack(*rows): return b''.join(struct.pack('<4f', *r) for r in rows)


def camera(gl=True, across=False, say=True):
    """near and far, half the view, the projection, a turn with a place, one layer of the sun's shadow map"""
    f, n = FAR, NEAR; a, b = (-(f + n) / (f - n), -2 * f * n / (f - n)) if gl else (-f / (f - n), -f * n / (f - n))
    proj = [(1.0, 0, 0, 0), (0, 16 / 9, 0, 0), (0, 0, a, b), (0, 0, -1.0, 0)]
    if across: proj = [tuple(r[c] for r in proj) for c in range(4)]
    c, s = math.cos(0.5), math.sin(0.5)
    return pack((n, f, 1 / f, 0) if say else (0, 0, 0, 0), (1.0, 9 / 16, 0, 0), *proj, (c, 0, s, 12), (s * s, c, -s * c, 3), (-s * c, s, c * c, 40),
                (0.02 * c, 0, 0.02 * s, 0.5), (0, 0.02, 0, 0.5), (-0.001 * s, 0, 0.001 * c, 0.1), (0, 0, 0, 1))


def log(blocks):
    """A frame that keeps surfaces, lights them, adds fog and maps the tones; `blocks`: {(shader, stage): (slot, size)}"""
    out, tid = [], 0
    def target(p, *t): out.extend(f'[pass] F9 P {p} {n} ser={s} fmt={f} {w}x{h} load' for n, s, f, w, h in t)
    def draw(p, fs, tex=(), n=1):
        for _ in range(n): out.append(f'[pass] F9 j {p} draw-entry vs={VS}_b fs={fs}_b prim=4 n=3')
        for st, k in ((0, VS), (1, fs)):
            out.append(f'[pass] F9 K {p} st{st} key={k}_b nb=2')
            if st: out.extend(f'[pass] F9 B {p} st1 tex reg{r} tid=1 real ser={s} fmt={f} {w}x{h}x1 mips=1 array={a}' for r, s, f, w, h, a in tex)
            if (k, st) in blocks: out.append(f'[pass] F9 B {p} st{st} cb reg{blocks[k, st][0]} addr=0x{abs(hash((p, k))) % 4096:x} size={blocks[k, st][1]}')
    target(1, ('d', 30, 250, 2048, 2048)); out.append(f'[pass] F9 j 1 draw-entry vs={VS}_b fs=- prim=4 n=3')
    target(2, ('c0', 10, 70, 1280, 720), ('c1', 11, 71, 1280, 720), ('c2', 12, 70, 1280, 720), ('d', 13, 252, 1280, 720)); draw(2, SURF, n=30)
    target(3, ('c0', 20, 92, 1280, 720))
    draw(3, LIGHT, ((0, 10, 70, 1280, 720, 1), (1, 11, 71, 1280, 720, 1), (3, 40, 25, 1280, 720, 1), (6, 30, 250, 2048, 2048, 4)))
    target(4, ('c0', 20, 92, 1280, 720)); draw(4, FOG, ((0, 13, 252, 1280, 720, 1),))
    target(5, ('c0', 50, 90, 1280, 720)); draw(5, TONE, ((2, 20, 92, 1280, 720, 1),))
    return '\n'.join(out) + '\n'


class FrameInputs(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup); self.tmp = Path(t.name)

    def frame(self, name='log', blocks=(), data=b''):
        """→ (Frame, folder): every named block holds `data`"""
        f = self.tmp / f'{name}.txt'; f.write_text(log({k: (1, len(data)) for k in blocks})); fr = fi.Frame(f); d = self.tmp / name; d.mkdir()
        for slots in fr.blocks.values():
            for _, file in slots.values(): (d / file).write_bytes(data)
        return fr, d

    def test_the_parts_of_a_frame(self):
        d = fi.inputs(self.frame()[0])
        self.assertEqual((d['size'], d['lights'], d['scene'], d['after']), ((1280, 720), [LIGHT], 20, FOG))
        self.assertEqual([(k, r) for k, r, _ in d['tone']], [(TONE, 2)]); self.assertEqual([(k, r, t['n']) for k, r, t in d['shadow']], [(LIGHT, 6, 4)])
        self.assertEqual({(k, r) for k, r, _ in d['distance']}, {(LIGHT, 3), (FOG, 0)})

    def test_the_camera_is_named_by_row(self):
        text = '\n'.join(fi.tell(*self.frame(blocks=[(LIGHT, 1)], data=camera())))
        for want in (f'{LIGHT} fragment slot 1', 'NXR_CAM_RANGE 0', 'NXR_CAM_VIEW 1', 'NXR_CAM_PROJ 2', 'rows 6 to 8: a turn with a place (12, 3, 40)', 'rows 9 to 12: a place in a flat box'): self.assertIn(want, text)
        self.assertNotIn('WARNING', text)

    def test_depth_and_matrix_order(self):
        has = lambda want, **kw: self.assertIn(want, '\n'.join(fi.describe(camera(**kw), 16 / 9)))
        has('depth from -1 to 1 (NXR_CAM_GL 1): near is 0.1'); has('depth from 0 to 1: near is 0.1', gl=False)
        has('lying across (NXR_CAM_ACROSS 1)', across=True); has('near is 0.1 if depth runs from -1 to 1', say=False)

    def test_a_dump_of_first_draws_only_says_so(self):
        f, _ = self.frame(); f.tex = {k: v for k, v in f.tex.items() if k == TONE}
        self.assertIn('WARNING     most draws have no slots', '\n'.join(fi.tell(f)))

    def test_the_number_only_rain_has(self):
        rain = self.frame('rain', [(LIGHT, 1)], pack((1, 5, 0, 0), (0, 0, 0, 0.8))); dry = [self.frame(n, [(LIGHT, 1)], pack((1, 5, 0, 0), (0, 0, 0, 0))) for n in ('noon', 'night')]
        self.assertEqual(len(said := fi.wet([rain, *dry])), 1); self.assertIn('slot 1, 32 bytes, row 1 w: 0.8 in rain', said[0]); self.assertIn(LIGHT, said[0])

    def test_the_wind_is_told_from_other_directions(self):
        pair = lambda here, y=0.0: pack((8, 40, 240, 0), (0, 1, here, 1), (0.6, y, -0.8, 2.5), (0, 0, 0, 0))
        self.assertEqual(fi.wind_rows(pair(2.0)), 2)
        for other in (pair(9.0), pair(0.0), pair(-1.0), pair(2.0, 0.1), camera()): self.assertIsNone(fi.wind_rows(other))

    def test_no_3d(self):
        f = self.tmp / 'x.txt'; f.write_text('nothing\n'); self.assertIn('No 3D pass', fi.tell(fi.Frame(f))[0])


if __name__ == '__main__':
    unittest.main()
