"""The compute kernel nxnative runs at half size for the composite (DM_NXR_HALF_KERNEL, fragment texture slot 5).

    python3 -m core.shader_patcher.half_kernel <out.metal> [--define NAME=VALUE ...]

Writes core/shaders/gtao.metal with the recipe's GTAO defines, plus `kernel void nxr_half(depth [[texture(0)]],
out [[texture(1)]], gid)`: each half-size texel gets the full GTAO (all slices, before NXR_GTAO_POWER) and its linear
depth (nxr_gtao_half_texel). The composite reads it with nxr_gtao_once_h (scene_ao's half_slot). Our own code, no game
data: the file may live anywhere; nxremix.py apply writes it into the set folder.
"""
import argparse, sys
from pathlib import Path

if __package__ in (None, ''): sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from core.shader_patcher.patchers import module_text   # noqa: E402

KERNEL = '''
kernel void nxr_half(depth2d<float> depth [[texture(0)]], texture2d<float, access::write> out [[texture(1)]],
                     uint2 gid [[thread_position_in_grid]])
{
    nxr_gtao_half_texel(depth, out, gid);
}
'''


def kernel_text(defines=None):
    return '#include <metal_stdlib>\nusing namespace metal;\n\n' + module_text('gtao.metal', defines) + KERNEL


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('out'); ap.add_argument('--define', action='append', default=[])
    a = ap.parse_args()
    Path(a.out).write_text(kernel_text(dict(d.split('=', 1) for d in a.define)))
    print(a.out)


if __name__ == '__main__':
    main()
