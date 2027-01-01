"""finish on single colours: `NXR_FN_LEAF` turns dull grass toward green and leaves wood, skin, clear yellow and green alone (docs/added_passes.md)."""
import shutil
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
MODULE = HERE.parents[0] / 'passes/finish.metal'
COLOURS = {'grass': (0.38, 0.34, 0.21), 'wood': (0.30, 0.25, 0.20), 'skin': (0.45, 0.36, 0.31), 'stone': (0.49, 0.46, 0.39), 'yellow': (0.95, 0.80, 0.05), 'green': (0.10, 0.60, 0.10), 'blue': (0.2, 0.3, 0.7)}   # the first four as Pikmin 1 shows them


@unittest.skipUnless(shutil.which('clang') and shutil.which('xcrun'), 'needs a Mac with clang')
class Leaf(unittest.TestCase):
    def test_only_dull_grass_turns_green(self):
        with tempfile.TemporaryDirectory() as t:
            d = Path(t); exe = d / 'kernel_run'
            r = subprocess.run(['clang', '-O1', '-fobjc-arc', '-o', str(exe), str(HERE / 'kernel_run.m'), '-framework', 'Metal', '-framework', 'Foundation'], capture_output=True, text=True)
            if r.returncode: self.skipTest('kernel_run does not build')

            def run(colour, leaf):
                (d / 'm.metal').write_text(f'#define NXR_FN_GRAIN 0.0\n#define NXR_FN_LEAF {leaf}\n' + MODULE.read_text()); (d / 'in').write_bytes(struct.pack('<4f', *colour, 1.0) * 64)
                r = subprocess.run([str(exe), str(d / 'm.metal'), 'fn_make', str(d / 'out'), '8', '8', '8', '8', f'tex=8x8:{d / "in"}'], capture_output=True, text=True)
                if r.returncode == 2: self.skipTest('no Metal device here')
                self.assertEqual(r.returncode, 0, r.stderr[-800:]); return struct.unpack('<4f', (d / 'out').read_bytes()[:16])[:3]

            light = lambda c: 0.299 * c[0] + 0.587 * c[1] + 0.114 * c[2]
            for name, c in COLOURS.items():
                off, on = run(c, 0.0), run(c, 1.0)
                with self.subTest(colour=name):
                    if name == 'grass': self.assertGreater(off[0], off[1]); self.assertLess(on[0], on[1]); self.assertAlmostEqual(light(on), light(off), delta=0.01)
                    else: self.assertLess(max(abs(a - b) for a, b in zip(on, off)), 0.02)


if __name__ == '__main__': unittest.main()
