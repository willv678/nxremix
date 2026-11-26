#!/usr/bin/env python3
"""Apply an NXRemix grade snippet to a pixel shader's translated MSL.

  patch_msl.py <snippet.metal> <in.metal> <out.metal>

The snippet defines `float3 nxr_grade(float3)`. It goes in before the first `struct main0_out`,
and the shader body's single write of colour output 0 (`out.m_42.x/y/z = as_type<float>(_n);`)
is routed through it. The patch is a rule, not a diff of game code, so the recipe holds no MSL from
the game. Fails if the anchors are not found exactly once.
"""
import re, sys
from pathlib import Path

OUT = re.compile(r'(?P<i>[ \t]*)out\.m_42\.x = as_type<float>\((?P<x>_\d+)\);\n'
                 r'[ \t]*out\.m_42\.y = as_type<float>\((?P<y>_\d+)\);\n'
                 r'[ \t]*out\.m_42\.z = as_type<float>\((?P<z>_\d+)\);\n')


def main():
    snippet, src, dst = sys.argv[1:4]
    msl, code = Path(src).read_text(), Path(snippet).read_text()
    if msl.count('struct main0_out\n') < 1: sys.exit('no `struct main0_out`')
    m = list(OUT.finditer(msl))
    if len(m) != 1: sys.exit(f'colour output write found {len(m)} times, expected 1')
    m = m[0]; i = m['i']
    repl = (f'{i}float3 nxr_c = nxr_grade(float3(as_type<float>({m["x"]}), as_type<float>({m["y"]}), as_type<float>({m["z"]})));\n'
            f'{i}out.m_42.x = nxr_c.x;\n{i}out.m_42.y = nxr_c.y;\n{i}out.m_42.z = nxr_c.z;\n')
    msl = msl[:m.start()] + repl + msl[m.end():]
    msl = msl.replace('struct main0_out\n', code + 'struct main0_out\n', 1)
    Path(dst).write_text(msl)
    print(f'patched → {dst}')


if __name__ == '__main__':
    main()
