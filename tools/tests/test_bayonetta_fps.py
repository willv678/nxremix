"""Bayonetta's 120 fps patch in an emulator, with no game file: every corrected place is run at both speeds, on both kinds of
frame, inside and outside a gated subsystem, and compared with what the original instruction should do there. The original
words are in the recipe's own table."""
import importlib.util
import random
import struct
import unittest
from pathlib import Path

try:
    import unicorn as uc
    import unicorn.arm64_const as reg
except ImportError:
    uc = None

HERE = Path(__file__).resolve().parents[2] / 'recipes' / 'bayonetta' / 'fps_patches.py'
spec = importlib.util.spec_from_file_location('bayonetta_fps', HERE)
fps = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fps)

FLOATS = fps.FRACTIONS + fps.TIMERS + fps.STEPS + fps.LEAF_TIMERS + tuple(
    (site, word, field) for (word, field), sites in fps.MORE_STEPS.items() for site in sites)
MOVES = tuple((site, word, field) for (word, field), sites in fps.MOVES.items() for site in sites)
DAMPED = tuple((site, word) for word, sites in fps.DAMPED.items() for site in sites)
DOWN = fps.COUNTDOWNS + fps.LEAF_COUNTDOWNS
LEAVES = {r[0] for r in fps.LEAF_TIMERS + fps.LEAF_COUNTDOWNS + fps.COUNTUPS[:1]}
ALL32 = 0xffffffff


class Table(unittest.TestCase):
    def test_fits_and_no_place_twice(self):
        places = [r[0] for r in FLOATS + MOVES + DAMPED + DOWN + fps.COUNTUPS]
        self.assertEqual(len(places), len(set(places)))
        self.assertLessEqual(max(o for o in fps.FPS if o < fps.WANT), fps.CODE_END - 4)

    def test_the_original_word_is_the_step_it_says(self):
        for site, old, field in FLOATS:
            self.assertIn(old & 0xffe0ec00, (0x1e202800,), hex(site))             # fadd or fsub of two floats
            self.assertIn(field, ((old >> 5) & 31, (old >> 16) & 31), hex(site))
        for site, old, field in MOVES:
            self.assertEqual(old & 0xffe0fc00, 0x4e20d400, hex(site))             # fadd of four floats
            self.assertIn(field, ((old >> 5) & 31, (old >> 16) & 31), hex(site))
        for site, old in DAMPED:
            self.assertEqual(old >> 22, 0x2f5, hex(site))                         # ldr s, [x, #n]
        for site, old in DOWN:
            self.assertEqual(old & 0xdffffc00, 0x51000400, hex(site))             # sub or subs, #1


@unittest.skipIf(uc is None, 'needs the unicorn package')
class Emulated(unittest.TestCase):
    def setUp(self):
        self.u = u = uc.Uc(uc.UC_ARCH_ARM64, uc.UC_MODE_ARM)
        u.mem_map(0, 0x5000000)
        for place, (_, _, new) in fps.FPS.items():
            u.mem_write(place, bytes.fromhex(new['120']))
        u.reg_write(reg.UC_ARM64_REG_CPACR_EL1, 3 << 20)
        self.frames = 0x4900000
        u.mem_write(fps.FRAMES, struct.pack('<Q', self.frames))
        self.x = [reg.UC_ARM64_REG_X0 + i for i in range(29)] + [reg.UC_ARM64_REG_X29, reg.UC_ARM64_REG_X30]
        self.s = [reg.UC_ARM64_REG_S0 + i for i in range(32)]

    def put(self, at, value): self.u.mem_write(at, struct.pack('<f', value))
    def get(self, at): return struct.unpack('<f', self.u.mem_read(at, 4))[0]
    def floats(self): return [struct.unpack('<f', struct.pack('<I', self.u.reg_read(q) & ALL32))[0] for q in self.s]

    def each(self, site, old, count):
        """Runs one place in every situation; yields (step, odd frame, registers before, after, floats before, after)."""
        n = (old >> 5) & 31
        for step in (1.0, .5):
            for frame in (6, 7):
                for first in (0, 1, 2, None):
                    self.put(fps.SPEED, .5); self.put(fps.STEP, step)              # a gate sets STEP only
                    self.u.mem_write(self.frames, struct.pack('<II', frame + 1, frame))
                    g = [random.getrandbits(32) for _ in self.x]
                    if count and first is not None: g[n] = first
                    for q, v in zip(self.x, g): self.u.reg_write(q, v)
                    for q in self.s: self.u.reg_write(q, struct.unpack('<I', struct.pack('<f', random.uniform(-90, 90)))[0])
                    v = self.floats()
                    self.u.emu_start(site, site + 4, count=60)
                    self.assertEqual(self.u.reg_read(reg.UC_ARM64_REG_PC), site + 4, hex(site))
                    yield step, frame & 1, g, [self.u.reg_read(q) for q in self.x], v, self.floats()

    def untouched(self, site, g, after, d=None):
        free = {9} if site in fps.WITH_X9 else {16, 17} if site in LEAVES else {16}
        if site not in LEAVES: free.add(30)
        self.assertEqual([i for i in range(31) if after[i] != g[i] and i not in free and i != d], [], hex(site))

    def test_steps(self):
        for site, old, field in FLOATS:
            d, n, m = old & 31, (old >> 5) & 31, (old >> 16) & 31
            for step, _, g, after, v, w in self.each(site, old, False):
                want = v[field] + (-1 if old >> 12 & 1 else 1) * step * v[m if field == n else n]
                self.assertAlmostEqual(w[d], want, 3, hex(site))
                self.assertEqual([i for i in range(31) if w[i] != v[i] and i != d], [], hex(site))
                self.untouched(site, g, after)

    def test_moves(self):
        q = [reg.UC_ARM64_REG_Q0 + i for i in range(32)]
        for site, old, field in MOVES:
            d, n, m = old & 31, (old >> 5) & 31, (old >> 16) & 31
            for step in (1.0, .5):
                v = [[random.uniform(-90, 90) for _ in range(4)] for _ in q]
                for r, x in zip(q, v): self.u.reg_write(r, int.from_bytes(struct.pack('<4f', *x), 'little'))
                self.put(fps.STEP, step); self.u.emu_start(site, site + 4, count=60)
                w = [struct.unpack('<4f', self.u.reg_read(r).to_bytes(16, 'little')) for r in q]
                for i in range(4): self.assertAlmostEqual(w[d][i], v[field][i] + step * v[m if field == n else n][i], 3, hex(site))
                for i in range(31):
                    if i != d: self.assertEqual(w[i], struct.unpack('<4f', struct.pack('<4f', *v[i])), hex(site))

    def test_fixed_speed(self):
        self.u.mem_write(fps.MASTER, struct.pack('<Q', fps.SPEED))
        for site, r in fps.FIXED:
            for speed in (1.0, .5):
                self.put(fps.SPEED, speed)
                for x in self.x: self.u.reg_write(x, 5)
                self.u.emu_start(site, site + 4, count=20)
                self.assertEqual(self.u.reg_read(self.x[r]), struct.unpack('<I', struct.pack('<f', speed))[0], hex(site))
                self.assertEqual([i for i in range(30) if self.u.reg_read(self.x[i]) != 5 and i != r], [], hex(site))

    def test_damping(self):
        """Two frames at half speed take off what one did."""
        for site, old in DAMPED:
            d, n, at = old & 31, (old >> 5) & 31, 0x4a00000
            self.put(at + (((old >> 10) & 0xfff) << 2), .9)
            for step, want in ((1.0, .9), (.5, .9 ** .5)):
                for r in self.x: self.u.reg_write(r, 5)
                for r in self.s: self.u.reg_write(r, 7)
                self.u.reg_write(self.x[n], at); self.put(fps.STEP, step); self.u.emu_start(site, site + 4, count=60)
                got = [self.u.reg_read(r) & ALL32 for r in self.s]
                self.assertAlmostEqual(struct.unpack('<f', struct.pack('<I', got[d]))[0], want, 6, hex(site))
                self.assertEqual([i for i in range(32) if got[i] != 7 and i != d], [], hex(site))
                self.assertEqual([i for i in range(30) if self.u.reg_read(self.x[i]) != (at if i == n else 5) and i != 16], [], hex(site))

    def test_counts(self):
        for rows, way in ((DOWN, -1), (fps.COUNTUPS, 1)):
            for site, old in rows:
                d, n = old & 31, (old >> 5) & 31
                for step, odd, g, after, v, w in self.each(site, old, True):
                    one = 1 if step == 1 or odd or (way < 0 and g[n] == 0) else 0   # at 0 a countdown always goes on
                    want = (g[n] + way * one) & ALL32
                    if d != 31: self.assertEqual(after[d], want, hex(site))
                    self.assertEqual(v, w); self.untouched(site, g[:17] + after[17:18] + g[18:], after, d)     # x17 is free too
                    if old >> 29 & 1:
                        flags = self.u.reg_read(reg.UC_ARM64_REG_NZCV) >> 28
                        self.assertEqual((flags >> 3 & 1, flags >> 2 & 1), (want >> 31, int(want == 0)), hex(site))

    def test_gates_and_controller(self):
        targets, seen, read = {t for t, _ in fps.GATED}, [], 0x8a8084
        for t in targets | {read}: self.u.mem_write(t, struct.pack('<I', fps.RET))
        self.u.hook_add(uc.UC_HOOK_CODE, lambda u, at, size, data: seen.append((at, self.get(fps.STEP))) if at in targets | {read} else None)
        stack = 0x4f00000
        for slot in (0x104e8e8, 0x1050f80, 0x1056df8, 0x10515b0): self.u.mem_write(slot, struct.pack('<Q', 0x4a00000))
        for speed in (1.0, .5):
            for frame in (6, 7):
                self.put(fps.WANT, speed); self.put(fps.SPEED, speed); self.u.mem_write(self.frames, struct.pack('<II', frame, frame))
                seen.clear(); self.u.reg_write(reg.UC_ARM64_REG_SP, stack); self.u.emu_start(0xd7108, 0xd710c, count=400)
                self.assertEqual(bool(seen), speed == 1 or frame == 7)
                self.assertAlmostEqual(self.get(fps.STEP), speed, 5); self.assertAlmostEqual(self.get(fps.SPEED), speed, 5)
                for target, sites in fps.GATED:
                    for site in sites:
                        for step in (speed, 1.0):                                       # 1.0: called from inside another gate
                            self.put(fps.STEP, step); seen.clear()
                            self.u.reg_write(reg.UC_ARM64_REG_SP, stack); self.u.reg_write(reg.UC_ARM64_REG_X0, 77)
                            self.u.emu_start(site, site + 4, count=60)
                            self.assertEqual(seen, [(target, 1.0)] if step == 1 or frame == 6 else [], hex(site))
                            self.assertEqual((self.get(fps.STEP), self.u.reg_read(reg.UC_ARM64_REG_SP), self.u.reg_read(reg.UC_ARM64_REG_X0)), (step, stack, 77))


if __name__ == '__main__':
    unittest.main()
