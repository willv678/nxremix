"""soft_light over made-up scenes: a flat surface never shades itself, a corner is as closed as ray casting says (docs/added_passes.md)."""
import math
import shutil
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
MODULE = HERE.parents[0] / 'passes/soft_light.metal'
W, H, HALF_Y = 640, 360, 0.4663                              # the picture; the steps run at half of it
HALF_X = HALF_Y * W / H
NEAR, FAR = 0.1, 25000.0
# How open a 90 degree corner is, by casting 512 rays a point as long as the pass looks: distance to the edge as a share of that length, openness
CORNER = ((0.0, 0.04, 0.66), (0.2, 0.38, 0.756), (0.38, 0.77, 0.868), (1.1, 3.0, 1.0))


def plane(nx, ny, nz, d): return (nx, ny, nz), d             # view space, the camera at 0 looking along -z: n.p = d


def across(turn, z=6.0): a = math.radians(turn); return plane(math.sin(a), 0.0, math.cos(a), -z * math.cos(a))


class Runner:
    def __init__(self, folder):
        self.d = Path(folder); self.exe = self.d / 'kernel_run'
        r = subprocess.run(['clang', '-O1', '-fobjc-arc', '-o', str(self.exe), str(HERE / 'kernel_run.m'), '-framework', 'Metal', '-framework', 'Foundation'], capture_output=True, text=True)
        self.why = r.stderr[-500:] if r.returncode else ''

    def kernel(self, name, w, h, iw, ih, inputs):
        args = [f'tex={tw}x{th}:{self.d / f}' for f, tw, th in inputs] + [f'buf={self.d / "camera"}']
        r = subprocess.run([str(self.exe), str(self.d / 'm.metal'), name, str(self.d / name), str(w), str(h), str(iw), str(ih), *args], capture_output=True, text=True)
        if r.returncode == 2: raise unittest.SkipTest('no Metal device here')
        if r.returncode: raise RuntimeError(r.stderr[-1500:])
        return struct.unpack(f'<{w * h * 4}f', (self.d / name).read_bytes())

    def openness(self, planes, **defines):
        """→ rows of (openness, x, distance) at half size, for the nearest of these planes at each pixel"""
        (self.d / 'm.metal').write_text(''.join(f'#define {k} {v}\n' for k, v in {'NXR_NORMALS': 3, **defines}.items()) + MODULE.read_text())
        dist, normals = [], []
        for y in range(H):
            for x in range(W):
                r = ((2 * (x + 0.5) / W - 1) * HALF_X, -(2 * (y + 0.5) / H - 1) * HALF_Y, -1.0); best, face = FAR, (0.0, 0.0, 1.0)
                for n, d in planes:
                    k = n[0] * r[0] + n[1] * r[1] + n[2] * r[2]; t = d / k if k else -1.0
                    if 0.0 < t < best: best, face = t, n
                z = (best - NEAR) / (FAR - NEAR); dist += [z, z, z, 1.0]; normals += [round((c * 0.5 + 0.5) * 255) / 255 for c in face] + [1.0]    # eight bits, as games keep them
        for name, v in (('distance', dist), ('normals', normals), ('scene', [0.4] * (W * H * 4))): (self.d / name).write_bytes(struct.pack(f'<{len(v)}f', *v))
        cam = [0.0] * 256; cam[14 * 4:14 * 4 + 2] = NEAR, FAR; cam[17 * 4:17 * 4 + 2] = HALF_X, HALF_Y; (self.d / 'camera').write_bytes(struct.pack('<256f', *cam))
        w, h = W // 2, H // 2
        small = self.kernel('sl_small', w, h, W, H, [('distance', W, H), ('normals', W, H)])
        self.kernel('sl_gather', w, h, W, H, [('scene', W, H), ('sl_small', w, h)])
        soft = self.kernel('sl_smooth', w, h, w, h, [('sl_gather', w, h), ('sl_small', w, h)])
        return [[(soft[(y * w + x) * 4 + 3], (2 * (x + 0.5) / w - 1) * HALF_X * small[(y * w + x) * 4 + 2], small[(y * w + x) * 4 + 2]) for x in range(w)] for y in range(h)]


@unittest.skipUnless(shutil.which('clang') and shutil.which('xcrun'), 'needs a Mac with clang')
class SoftLight(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(); cls.addClassCleanup(cls.tmp.cleanup); cls.run_ = Runner(cls.tmp.name)
        if cls.run_.why: raise unittest.SkipTest('kernel_run does not build: ' + cls.run_.why)

    def test_a_flat_surface_has_no_shade(self):
        for name, p in (('facing the camera', across(0)), ('turned 30', across(30)), ('turned 60', across(60)), ('turned -60', across(-60)), ('floor to the horizon', plane(0.0, 1.0, 0.0, -1.6))):
            for more in ({}, {'NXR_SL_REACH': 2.5, 'NXR_SL_THICK': 0.8, 'NXR_SL_WIDE': 0.2}):
                with self.subTest(surface=name, settings=more):
                    o = [v[0] for row in self.run_.openness([p], **more) for v in row]
                    self.assertGreater(sum(o) / len(o), 0.995); self.assertGreater(min(o), 0.93)

    def test_a_corner_is_as_closed_as_rays_say(self):
        rows = self.run_.openness([across(45), across(-45)])[50:130]
        for lo, hi, true in CORNER:
            for side in (-1, 1):
                got = [o for row in rows for o, x, z in row if x * side > 0 and lo <= abs(x) * math.sqrt(2) / (0.14 * 2 * HALF_Y * z) < hi]
                with self.subTest(share=(lo, hi), side=side): self.assertGreater(len(got), 20); self.assertAlmostEqual(sum(got) / len(got), true, delta=0.06)


    def test_one_matrix_from_the_world_gives_the_same_camera(self):
        """The distance and the direction in the small picture, from near and far with view directions, and from a turned world matrix with world directions"""
        right, up, back = (0.8, 0.0, -0.6), (0.36, 0.8, 0.48), (0.48, -0.6, 0.64); eye = (120.0, 7.0, -40.0); r = self.run_; planes = [across(30), plane(0.0, 1.0, 0.0, -1.6)]
        r.openness(planes); w, h = W // 2, H // 2; want = r.kernel('sl_small', w, h, W, H, [('distance', W, H), ('normals', W, H)])
        far = struct.unpack(f'<{W * H * 4}f', (r.d / 'distance').read_bytes()); n = struct.unpack(f'<{W * H * 4}f', (r.d / 'normals').read_bytes()); dot = lambda a, b: sum(x * y for x, y in zip(a, b))
        for turned in (False, True):
            for lies in (False, True):
                a, b = (-(FAR + NEAR) / (FAR - NEAR), 2 * FAR * NEAR / (FAR - NEAR)) if turned else ((FAR + NEAR) / (FAR - NEAR), -2 * FAR * NEAR / (FAR - NEAR))        # -1 to 1; turned: near is 1
                row = lambda v, k: [*(c * k for c in v), -k * dot(v, eye)]; fw = row(back, -1.0); m = [row(right, 1 / HALF_X), row(up, 1 / HALF_Y), [a * c for c in fw[:3]] + [a * fw[3] + b], fw]
                if lies: m = [list(x) for x in zip(*m)]
                (r.d / 'camera').write_bytes(struct.pack('<256f', *sum(m, []), *[0.0] * 240)); depth, world = [], []
                for i in range(0, len(far), 4):
                    z = far[i] * (FAR - NEAR) + NEAR; d = 1.0 - far[i] if turned and far[i] == 1.0 else (a + b / z) * 0.5 + 0.5; depth += [d, d, d, 1.0]
                    v = [c * 2 - 1 for c in n[i:i + 3]]; world += [(v[0] * right[k] + v[1] * up[k] + v[2] * back[k]) * 0.5 + 0.5 for k in range(3)] + [1.0]
                (r.d / 'depth').write_bytes(struct.pack(f'<{len(depth)}f', *depth)); (r.d / 'world').write_bytes(struct.pack(f'<{len(world)}f', *world))
                (r.d / 'm.metal').write_text(f'#define NXR_NORMALS 4\n#define NXR_CAM_WORLD 1\n#define NXR_CAM_PROJ 0\n#define NXR_CAM_GL 1\n#define NXR_CAM_ACROSS {int(lies)}\n' + MODULE.read_text())
                got = r.kernel('sl_small', w, h, W, H, [('depth', W, H), ('world', W, H)])
                with self.subTest(turned=turned, across=lies):
                    off = [(abs(got[i + 2] / want[i + 2] - 1), abs(got[i] - want[i]) + abs(got[i + 1] - want[i + 1])) for i in range(0, len(want), 4) if want[i + 2] < 100]
                    self.assertGreater(len(off), 500); self.assertLess(max(o[0] for o in off), 0.01); self.assertLess(max(o[1] for o in off), 0.01)
                    self.assertEqual([i for i in range(2, len(want), 4) if (want[i] > 50000) != (got[i] > 50000)], [])


if __name__ == '__main__':
    unittest.main()
