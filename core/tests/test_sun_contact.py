"""sun_contact over made-up scenes: open ground stays in the sun, a small post casts its shadow away from it, and cloud, moonlight and a roof switch it off (docs/added_passes.md)."""
import math
import shutil
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
MODULE = HERE.parents[0] / 'passes/sun_contact.metal'
W, H, HALF_Y = 640, 360, 0.4663
HALF_X = HALF_Y * W / H
NEAR, FAR = 0.1, 25000.0
GROUND = -1.6                                                # the camera is at 0, looking along -z
POST = ((-0.03, 0.03), (GROUND, GROUND + 0.35), (-5.03, -4.97))
CLEAR = (4.77, 4.5, 4.0)


def ground(r): return (GROUND / r[1], (0.0, 1.0, 0.0)) if r[1] < 0 else None


def wall(turn, z=6.0):
    n = (math.sin(math.radians(turn)), 0.0, math.cos(math.radians(turn)))
    def hit(r): k = n[0] * r[0] + n[2] * r[2]; t = -z * n[2] / k if k else -1.0; return (t, n) if t > 0 else None
    return hit


def ball(cx, cy, cz, rad):
    def hit(r):
        a = sum(c * c for c in r); b = r[0] * cx + r[1] * cy + r[2] * cz; q = b * b - a * (cx * cx + cy * cy + cz * cz - rad * rad)
        if q < 0: return None
        t = (b - math.sqrt(q)) / a; return t, tuple((t * r[i] - (cx, cy, cz)[i]) / rad for i in range(3))
    return hit


def post(r):
    lo, hi, face = 0.0, FAR, None
    for i, (a, b) in enumerate(POST):
        if r[i] == 0.0:
            if a <= 0 <= b: continue
            return None
        t, u = sorted((a / r[i], b / r[i]))
        if t > lo: lo = t; face = tuple(-math.copysign(1.0, r[i]) if k == i else 0.0 for k in range(3))
        hi = min(hi, u)
    return (lo, face) if face and lo < hi else None


class Runner:
    def __init__(self, folder):
        self.d = Path(folder); self.exe = self.d / 'kernel_run'
        r = subprocess.run(['clang', '-O1', '-fobjc-arc', '-o', str(self.exe), str(HERE / 'kernel_run.m'), '-framework', 'Metal', '-framework', 'Foundation'], capture_output=True, text=True)
        self.why = r.stderr[-500:] if r.returncode else ''

    def kernel(self, name, inputs, blocks=()):
        args = [f'tex={W}x{H}:{self.d / f}' for f in inputs] + [f'buf={self.d / b}' for b in blocks]
        r = subprocess.run([str(self.exe), str(self.d / 'm.metal'), name, str(self.d / name), str(W), str(H), str(W), str(H), *args], capture_output=True, text=True)
        if r.returncode == 2: raise unittest.SkipTest('no Metal device here')
        if r.returncode: raise RuntimeError(r.stderr[-1500:])
        return struct.unpack(f'<{W * H * 4}f', (self.d / name).read_bytes())

    def shade(self, things, sun, light=CLEAR, full=4.77):
        """→ {(column, row): how much of the sun is covered}, and the place on each pixel's ray; `sun`: the way to it"""
        (self.d / 'm.metal').write_text('#define NXR_NORMALS 3\n' + MODULE.read_text()); dist, normals, at = [], [], {}
        for y in range(H):
            for x in range(W):
                r = ((2 * (x + 0.5) / W - 1) * HALF_X, -(2 * (y + 0.5) / H - 1) * HALF_Y, -1.0); hits = [h for h in (t(r) for t in things) if h]
                t, n = min(hits) if hits else (FAR, (0.0, 0.0, 1.0)); t = min(t, FAR); z = (t - NEAR) / (FAR - NEAR)
                dist += [z, z, z, 1.0]; normals += [round((c * 0.5 + 0.5) * 255) / 255 for c in n] + [1.0]; at[x, y] = (t * r[0], t * r[1], -t)
        for name, v in (('distance', dist), ('normals', normals)): (self.d / name).write_bytes(struct.pack(f'<{len(v)}f', *v))
        cam = [0.0] * 256; cam[56:58] = NEAR, FAR; cam[68:70] = HALF_X, HALF_Y; cam[232:236] = 8.7, 31.0, 120.0, 450.0
        k = math.sqrt(sum(c * c for c in sun)); s = [0.0] * 256; s[0:4] = [-c / k for c in sun] + [full]; s[4:7] = light
        (self.d / 'camera').write_bytes(struct.pack('<256f', *cam)); (self.d / 'sun').write_bytes(struct.pack('<256f', *s))
        self.kernel('sc_march', ['distance', 'normals'], ['camera', 'sun']); v = self.kernel('sc_smooth', ['sc_march'])
        return {(x, y): v[(y * W + x) * 4] for y in range(H) for x in range(W)}, at


@unittest.skipUnless(shutil.which('clang') and shutil.which('xcrun'), 'needs a Mac with clang')
class SunContact(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(); cls.addClassCleanup(cls.tmp.cleanup); cls.run_ = Runner(cls.tmp.name)
        if cls.run_.why: raise unittest.SkipTest('kernel_run does not build: ' + cls.run_.why)

    def test_open_ground_and_round_things_stay_in_the_sun(self):
        for name, things in (('ground', [ground]), ('wall', [wall(0)]), ('wall turned 60', [wall(60)]), ('ball', [ball(0.0, 0.0, -4.0, 1.0)])):
            for sun in ((0.4, 0.8, 0.4), (0.9, 0.2, 0.2), (-0.9, 0.12, -0.3), (0.1, 0.25, -0.95)):
                with self.subTest(surface=name, sun=sun): self.assertLess(max(self.run_.shade(things, sun)[0].values()), 0.02)

    def test_a_small_post_casts_its_shadow_away_from_the_sun(self):
        for side in (1, -1):
            v, at = self.run_.shade([ground, post], (side * 0.8, 0.6, 0.0)); near = [(p[0] * side, v[q]) for q, p in at.items() if abs(p[1] - GROUND) < 0.002 and abs(p[2] + 5.0) < 0.03 and 0.05 < abs(p[0]) < 0.7]
            shaded = [s for x, s in near if -0.3 < x < -0.05]; lit = [s for x, s in near if x > 0.05]
            with self.subTest(side=side): self.assertGreater(sum(shaded) / len(shaded), 0.5); self.assertLess(max(lit), 0.05)

    def test_cloud_and_moonlight_switch_it_off(self):
        for name, light, full in (('cloud', (2.13, 2.93, 2.72), 4.77), ('moon', (1.0, 1.06, 1.0), 1.06)):
            with self.subTest(name): self.assertEqual(max(self.run_.shade([ground, post], (0.8, 0.6, 0.0), light, full)[0].values()), 0.0)

    def test_the_rules_that_let_it_rest_are_there(self):
        rules = [l for l in MODULE.read_text().splitlines() if l.startswith('// idle:')]; self.assertEqual(len(rules), 3); self.assertTrue(any('weather' in r for r in rules))


if __name__ == '__main__':
    unittest.main()
