"""The clouds see the same sky whether a game keeps its camera in parts or as one matrix from the world to the screen, and its sun in the view or in the world (docs/added_passes.md)."""
import math
import shutil
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path

from core.tests.test_soft_light import Runner

MODULE = Path(__file__).resolve().parents[1] / 'passes/clouds.metal'
W, H, HX, HY, NEAR, FAR = 96, 54, 0.829, 0.4663, 0.5, 30000.0
TURN, TILT = math.radians(36.9), math.radians(14.0); EYE = (1200.0, 70.0, -400.0)
RIGHT = (math.cos(TURN), 0.0, -math.sin(TURN)); BACK = (math.sin(TURN) * math.cos(TILT), -math.sin(TILT), math.cos(TURN) * math.cos(TILT)); UP = (math.sin(TURN) * math.sin(TILT), math.cos(TILT), math.cos(TURN) * math.sin(TILT))
SUN = (-0.383, -0.643, -0.663); LIGHT = (3.0, 2.9, 2.85)                                                    # the way its light goes, in the world
dot = lambda a, b: sum(x * y for x, y in zip(a, b))


@unittest.skipUnless(shutil.which('clang') and shutil.which('xcrun'), 'needs a Mac with clang')
class CloudCamera(unittest.TestCase):
    def sky(self, defines, camera, sun, far):
        r = self.r; (r.d / 'm.metal').write_text(''.join(f'#define {k} {v}\n' for k, v in {'NXR_CL_COVER': 0.8, **defines}.items()) + MODULE.read_text())
        for name, rows in (('camera', camera), ('sun', sun)): v = sum((list(x) for x in rows), []); (r.d / name).write_bytes(struct.pack('<256f', *v, *[0.0] * (256 - len(v))))
        v = [0.5 if y > H * 3 // 4 else far for y in range(H) for x in range(W) for _ in range(4)]; (r.d / 'depth').write_bytes(struct.pack(f'<{len(v)}f', *v))      # land below, open sky above
        out = []
        for name, w, h, tex in (('cl_board', 940, 540, [('depth', W, H), ('depth', W, H)]), ('cl_camera', 16, 1, [('depth', W, H)]), ('cl_march', W, H, [('depth', W, H), ('cl_board', 940, 540)])):
            args = [f'tex={a}x{b}:{r.d / f}' for f, a, b in tex] + [f'buf={r.d / "camera"}', f'buf={r.d / "sun"}']
            q = subprocess.run([str(r.exe), str(r.d / 'm.metal'), name, str(r.d / name), str(w), str(h), str(W), str(H), *args], capture_output=True, text=True)
            if q.returncode == 2: self.skipTest('no Metal device here')
            self.assertEqual(q.returncode, 0, q.stderr[-1500:]); out.append(struct.unpack(f'<{w * h * 4}f', (r.d / name).read_bytes()))
        return out[1][:44:4], out[2]

    def test_one_matrix_shows_the_same_clouds(self):
        with tempfile.TemporaryDirectory() as d:
            self.r = Runner(d)
            if self.r.why: self.skipTest('kernel_run does not build: ' + self.r.why)
            parts = [[0.0] * 4 for _ in range(18)]; parts[14] = [NEAR, FAR, 0.0, 0.0]; parts[17] = [HX, HY, 0.0, 0.0]
            for i in range(3): parts[11 + i] = [RIGHT[i], UP[i], BACK[i], EYE[i]]
            view = [dot(RIGHT, SUN), dot(UP, SUN), dot(BACK, SUN)]; n = dot(view, view) ** 0.5; haze = [c * 1.0 for c in (0.50, 0.62, 0.80)]
            cam, want = self.sky({'NXR_SUN_HAZE': 2}, parts, [[c / n for c in view] + [8.0], [c / 3.0 * 8.0 for c in LIGHT] + [0.0], haze + [0.0]], 1.0)
            self.assertGreater(sum(want[i] < 0.5 for i in range(3, len(want), 4)), 300)                      # there are clouds to compare
            a, b = -(FAR + NEAR) / (FAR - NEAR), 2 * FAR * NEAR / (FAR - NEAR)                               # reversed: 1 is near
            row = lambda v, k: [*(c * k for c in v), -k * dot(v, EYE)]; fw = row(BACK, -1.0); m = [row(RIGHT, 1 / HX), row(UP, 1 / HY), [-a * -c for c in fw[:3]] + [a * fw[3] + b], fw]
            for lies in (0, 1):
                with self.subTest(across=lies):
                    got_cam, got = self.sky({'NXR_CAM_WORLD': 1, 'NXR_CAM_GL': 1, 'NXR_CAM_ACROSS': lies, 'NXR_CAM_ROOM': 0, 'NXR_SUN_WORLD': 1, 'NXR_SUN_HAZE': -1}, zip(*m) if lies else m, [SUN + (0.0,), LIGHT + (0.0,)], 0.0)
                    self.assertLess(max(abs(x - y) for x, y in zip(cam, got_cam)), 1e-3)
                    off = sorted(abs(x - y) for x, y in zip(want, got)); self.assertLess(off[int(len(off) * 0.98)], 0.03); self.assertLess(sum(off) / len(off), 0.01)


if __name__ == '__main__':
    unittest.main()
