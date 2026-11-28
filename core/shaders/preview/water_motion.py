#!/usr/bin/env python3
"""Error against a supersampled picture and flicker of the water module over consecutive frames, offline, through water_preview.

  <work>/venv/bin/python -I core/shaders/preview/water_motion.py <water_preview binary> core/shaders/env_water_p6.metal <scratch dir> [--frames 8]

For each of a few frames 1/60 s apart (the low camera towards the sun, water to the horizon: `flat=1 cam=2`) the
picture is drawn at 960 x 540 and at 3840 x 2160, and the large one is averaged down 4 x 4: that is what the small
one should be if every pixel were the true average of what it covers. Two numbers per side, on the tonemapped
picture (0..255), for the far water (the band under the horizon) and the near water:

  error    RMS of (small picture - averaged large picture), mean over the frames. It counts noise the pixel grid
           made up and also detail the module's filter took out that a true average would have kept (ripples a few
           pixels long), so by itself it does not say which; a high-contrast reflection raises it either way
  flicker  RMS of (the small picture's change between two frames - the averaged large picture's change): what
           changes on screen that the scene's motion does not explain. This is the number for shimmer

Three sides: the stock stand-in, P6, and P6 with its octave filter switched off (NXR_WATER_AA nearly 0), which shows
what the filter is worth. Needs numpy and Pillow (the work folder's venv). Writes only into the scratch dir.
"""
import argparse, subprocess, sys
from pathlib import Path

import numpy as np
from PIL import Image

SIDES = (('stock', 'stock', []), ('P6', 'p6', []), ('P6, filter off', 'p6', ['NXR_WATER_AA=0.001']))
BANDS = (('far', 0.52, 0.66), ('near', 0.80, 1.00))


def draw(binary, module, out, t, w, h, extra):
    subprocess.run([binary, module, str(out), 'cam=2', 'flat=1', 'bench=0', f't={t:.6f}', f'w={w}', f'h={h}', *extra], check=True, capture_output=True)


def load(path): return np.asarray(Image.open(path).convert('RGB'), dtype=np.float32)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('binary'); ap.add_argument('module'); ap.add_argument('out'); ap.add_argument('--frames', type=int, default=8)
    a = ap.parse_args()
    out = Path(a.out).expanduser().resolve()
    repo = Path(__file__).resolve().parents[3]
    if out == repo or repo in out.parents: raise SystemExit(f'{out} is inside the repository')
    out.mkdir(parents=True, exist_ok=True)
    w, h, k = 960, 540, 4
    small, ref = {}, {}
    for i in range(a.frames):
        for n, (_, pic, extra) in enumerate(SIDES):
            tag = out / f'm{n}_{i}'
            draw(a.binary, a.module, f'{tag}_s', 3.0 + i / 60.0, w, h, extra)
            draw(a.binary, a.module, f'{tag}_l', 3.0 + i / 60.0, w * k, h * k, extra)
            small[n, i] = load(f'{tag}_s_{pic}.png')
            ref[n, i] = load(f'{tag}_l_{pic}.png').reshape(h, k, w, k, 3).mean(axis=(1, 3))
            for f in out.glob(f'm{n}_{i}_*.png'): f.unlink()
    rms = lambda x: float(np.sqrt(np.mean(x * x)))                                           # noqa: E731
    print(f'{a.frames} frames 1/60 s apart, {w} x {h} against {w * k} x {h * k} averaged down; RMS on 0..255')
    print(f'{"":16s}' + ''.join(f'{b[0] + " error":>12s}{b[0] + " flicker":>14s}' for b in BANDS))
    for n, (name, _, _) in enumerate(SIDES):
        row = f'{name:16s}'
        for _, y0, y1 in BANDS:
            r0, r1 = int(h * y0), int(h * y1)
            alias = np.mean([rms(small[n, i][r0:r1] - ref[n, i][r0:r1]) for i in range(a.frames)])
            flick = np.mean([rms((small[n, i + 1][r0:r1] - small[n, i][r0:r1]) - (ref[n, i + 1][r0:r1] - ref[n, i][r0:r1])) for i in range(a.frames - 1)])
            row += f'{alias:12.2f}{flick:14.2f}'
        print(row)
    return 0


if __name__ == '__main__':
    sys.exit(main())
