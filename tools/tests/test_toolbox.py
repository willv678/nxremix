"""The stand-in for Xcode's shader compiler (tools/toolbox/xcrun.m). Needs clang, so it runs where the app is built."""
import os
import shutil
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / 'toolbox/xcrun.m'
SHADER = """#include <metal_stdlib>
#include <simd/simd.h>
using namespace metal;
struct set0 { texture2d<float> a [[id(0)]]; texturecube<float> b [[id(1)]]; depth2d_array<float> c [[id(2)]]; sampler s [[id(3)]]; };
fragment float4 main0(float4 p [[position]], constant set0& t [[buffer(0)]])
{
    return t.a.sample(t.s, p.xy) * %s + t.b.sample(t.s, p.xyz) + t.c.sample(t.s, p.xy, 1u);
}
"""
FLAGS = ['-c', '-O1', '-fpreserve-invariance', '-fwrapv', '-fmetal-math-mode=relaxed', '-fbracket-depth=1024']


@unittest.skipUnless(shutil.which('xcrun') and os.uname().machine == 'arm64', 'needs an Apple silicon Mac with clang')
class Toolbox(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.t = Path(tempfile.mkdtemp(suffix=' with space')).resolve(); cls.addClassCleanup(shutil.rmtree, cls.t)
        r = subprocess.run(['xcrun', 'clang', '-fobjc-arc', '-framework', 'Metal', '-framework', 'Foundation', '-o', cls.t / 'metal', SRC], capture_output=True, text=True)
        if r.returncode: raise unittest.SkipTest('no clang: ' + r.stderr[:200])
        if subprocess.run([cls.t / 'metal', '--version'], capture_output=True).returncode: raise unittest.SkipTest('this macOS does not write compiled shaders')

    def one(self, text, out, **env):
        return subprocess.run([self.t / 'metal', *FLAGS, '-x', 'metal', '-', '-o', self.t / out], input=text.encode(), capture_output=True, env={**os.environ, **env})

    def test_ready_made_classes_change_nothing(self):
        for i, k in enumerate(('1.0', '0.5')):
            r = self.one(SHADER % k, 'a', NXR_METAL_TELL='1'); self.assertEqual(r.returncode, 0); self.assertNotIn(b'compiled again', r.stderr); self.assertEqual(self.one(SHADER % k, 'b', NXR_METAL_PLAIN='1').returncode, 0)
            self.assertEqual((self.t / 'a').read_bytes(), (self.t / 'b').read_bytes())

    def test_sizes_as_xcode_writes_them(self):
        """nxnative's dmsh_side.py cuts a library by its functions, and reads each one's metadata by its size, which does not count the size field."""
        two = SHADER.replace('fragment float4 main0', 'constant bool k [[function_constant(0)]];\nfragment float4 other(float4 p [[position]]) { return k ? p : p * 2; }\nfragment float4 main0') % '1.0'
        self.assertEqual(self.one(two, 'm').returncode, 0); self.assertEqual(subprocess.run([self.t / 'metal', *FLAGS, '-o', self.t / 'n', '/dev/null'], capture_output=True).returncode, 1)
        b = (self.t / 'm').read_bytes(); sec = struct.unpack_from('<8Q', b, 0x18)
        for at, size in (sec[2:4], sec[4:6]):
            p = at
            for _ in range(2): n = struct.unpack_from('<I', b, p)[0]; self.assertEqual(b[p + n:p + 4 + n], b'ENDT'); p += 4 + n
            self.assertLessEqual(p, at + size)

    def test_one_that_stays(self):
        p = subprocess.Popen([self.t / 'metal', '--serve'], stdin=subprocess.PIPE, stdout=subprocess.PIPE); self.addCleanup(p.stdout.close)
        def ask(args, text):
            a = [os.fsencode(x) for x in args]; p.stdin.write(b'%d %d\n' % (len(a), len(text)) + b''.join(b'%d\n' % len(x) + x for x in a) + text); p.stdin.flush()
            rc, n = map(int, p.stdout.readline().split()); return rc, p.stdout.read(n).decode()
        text = (SHADER % '0.25').encode(); self.one(text.decode(), 'x')
        self.assertEqual(ask(['metal', *FLAGS, '-x', 'metal', '-', '-o', self.t / 'y'], text)[0], 0); self.assertEqual((self.t / 'x').read_bytes(), (self.t / 'y').read_bytes())
        rc, said = ask(['metal', *FLAGS, '-x', 'metal', '-', '-o', self.t / 'z'], text.replace(b'p.xyz', b'nothing')); self.assertEqual(rc, 1); self.assertIn('nothing', said)
        self.assertEqual(ask(['metallib', self.t / 'y', '-o', self.t / 'w'], b'')[0], 0); self.assertEqual((self.t / 'w').read_bytes(), (self.t / 'y').read_bytes())
        p.stdin.close(); self.assertEqual(p.wait(10), 0)


if __name__ == '__main__': unittest.main()
