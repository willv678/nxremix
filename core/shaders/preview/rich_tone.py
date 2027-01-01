#!/usr/bin/env python3
"""See core/shaders/rich_tone.metal (and edge_aa.metal before it) on pictures already taken, without the game.

    <python with numpy and Pillow> core/shaders/preview/rich_tone.py --out <folder outside the repository> PICTURE[:outdoor share]...
        [--define NAME=VALUE]... [--shade 1.3] [--size 1600] [--mask <ui_masks.json>:<scene>]

A picture made with agx_hdr and adaptive_grade is taken back to the scene's light (the exact inverse of both, per pixel), then goes
through the module itself on the GPU. Left: as it was. Right: the new tone. What the old curve cut to 0 is gone from an 8-bit
picture, so the darkest parts look worse here than they will in the game, never better.
--shade: how much brighter the light patch makes what the sun does not reach (the ratio of its ambient gains); a guess at the light
side of a set, which only the game can show. --mask: the interface's boxes are left as they were.
"""
import argparse, json, subprocess, sys, tempfile
from pathlib import Path

import numpy as np
from PIL import Image

REPO = Path(__file__).resolve().parents[3]
W = np.array([.2126, .7152, .0722])
TO = np.array([[0.842479062253094, 0.0423282422610123, 0.0423756549057051], [0.0784335999999992, 0.878468636469772, 0.0784336], [0.0792237451477643, 0.0791661274605434, 0.879142973793104]]).T
FROM = np.array([[1.19687900512017, -0.0528968517574562, -0.0529716355144438], [-0.0980208811401368, 1.15190312990417, -0.0980434501171241], [-0.0990297440797205, -0.0989611768448433, 1.15107367264116]]).T
MIN, MAX = -12.47393, 4.026069


def sigmoid(x): return 15.5 * x**6 - 40.14 * x**5 + 31.96 * x**4 - 6.868 * x**3 + 0.4298 * x**2 + 0.1191 * x - 0.00232
def decode(x): return np.where(x <= .04045, x / 12.92, ((x + .055) / 1.055) ** 2.4)
def encode(x): x = np.clip(x, 0, 1); return np.where(x <= .0031308, 12.92 * x, 1.055 * x ** (1 / 2.4) - .055)


def old_scene(display, outdoor, exposure=.78, slope=1.12, power=1.25, saturation=1.15, shadow=.22):
    """Linear display light of the old look → scene light before its grade (exterior shadow part) and its tone curve."""
    v = np.maximum(display, 0) ** (1 / 2.2) @ np.linalg.inv(FROM).T
    l = (v @ W)[..., None]
    v = np.maximum(l + (v - l) / saturation, 0) ** (1 / power) / slope
    t = np.linspace(0, 1, 8192); s = np.maximum.accumulate(sigmoid(t))
    hdr = np.maximum(2 ** (np.interp(v, s, t) * (MAX - MIN) + MIN) @ np.linalg.inv(TO).T, 0) / exposure
    x = np.linspace(-14, 8, 8192); k = np.maximum(1 - ((x + 3.2) / 2.8) ** 2, 0); y = x - shadow * outdoor * k * k
    now = np.log2(np.maximum(hdr @ W, 1e-7) / .18)
    return hdr * (2 ** (np.interp(now, y, x) - now))[..., None]


def kernel(defines):
    text = '#include <metal_stdlib>\nusing namespace metal;\n' + ''.join(f'#define {k} {v}\n' for k, v in defines.items())
    for m in ('edge_aa', 'rich_tone'): text += (REPO / f'core/shaders/{m}.metal').read_text() + '\n'
    return text + '''kernel void tone(texture2d<float, access::write> out [[texture(0)]], texture2d<float> in [[texture(1)]], uint2 p [[thread_position_in_grid]])
{
    if (p.x >= out.get_width() || p.y >= out.get_height()) return;
    constexpr sampler s(coord::normalized, address::clamp_to_edge, filter::linear);
    float2 uv = (float2(p) + 0.5) / float2(in.get_width(), in.get_height());
    float3 c = nxr_edge_aa(in, s, uv, in.sample(s, uv).xyz);
    out.write(float4(nxr_agx(c), 1.0), p);
}
'''


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('pictures', nargs='+'); ap.add_argument('--out', required=True); ap.add_argument('--define', action='append', default=[])
    ap.add_argument('--shade', type=float, default=1.0); ap.add_argument('--size', type=int, default=1600); ap.add_argument('--mask'); ap.add_argument('--tag', default='')
    a = ap.parse_args(); out = Path(a.out).resolve(); out.mkdir(parents=True, exist_ok=True)
    if out == REPO or REPO in out.parents: raise SystemExit('--out is inside the repository: game pictures stay outside git')
    with tempfile.TemporaryDirectory() as t:
        t = Path(t); (t / 'k.metal').write_text(kernel(dict(d.split('=', 1) for d in a.define)))
        subprocess.run(['clang', '-O1', '-fobjc-arc', '-o', str(t / 'run'), str(REPO / 'core/tests/kernel_run.m'), '-framework', 'Metal', '-framework', 'Foundation'], check=True)
        for spec in a.pictures:
            path, _, share = spec.partition(':'); im = Image.open(path).convert('RGB'); w, h = im.size
            old = np.asarray(im) / 255.0; lin = decode(old); hdr = old_scene(lin, float(share or 0))
            if a.shade != 1:
                y = np.log2(np.maximum(hdr @ W, 1e-7) / .18); hdr = hdr * (a.shade ** (1 - np.clip((y + 1.5) / 2, 0, 1)))[..., None]
            np.dstack([hdr, np.ones((h, w))]).astype('<f4').tofile(t / 'in.f32')
            subprocess.run([str(t / 'run'), str(t / 'k.metal'), 'tone', str(t / 'out.f32'), str(w), str(h), str(w), str(h), f'tex={w}x{h}:{t / "in.f32"}'], check=True)
            new = encode(np.fromfile(t / 'out.f32', '<f4').reshape(h, w, 4)[..., :3])
            if a.mask:
                f, scene = a.mask.rsplit(':', 1)
                for b in json.loads(Path(f).read_text())['scenes'][scene]['boxes']:
                    ys, xs = slice(int(b['y'] * h), int((b['y'] + b['h']) * h) + 1), slice(int(b['x'] * w), int((b['x'] + b['w']) * w) + 1); new[ys, xs] = old[ys, xs]
            name = '_'.join(Path(path).parts[-3::2]).replace('.png', '') + (f'_{a.tag}' if a.tag else '')
            new = Image.fromarray((np.clip(new, 0, 1) * 255 + .5).astype('u1')); new.save(out / f'{name}_new.png')
            s = (a.size // 2, round(a.size / 2 * h / w)); pair = Image.new('RGB', (s[0] * 2 + 6, s[1]), 'white')
            pair.paste(im.resize(s, Image.LANCZOS), (0, 0)); pair.paste(new.resize(s, Image.LANCZOS), (s[0] + 6, 0)); pair.save(out / f'{name}_pair.png')
            q = lambda p: ' '.join('%3d' % v for v in np.percentile(np.asarray(p.convert('L')), (1, 10, 25, 50, 75, 95, 99)))
            dark = lambda p: 100 * float((np.asarray(p.convert('L')) < 16).mean())
            print(f'{name}: brightness at 1 10 25 50 75 95 99%: {q(im)} -> {q(new)}; nearly black {dark(im):.1f}% -> {dark(new):.1f}%')


if __name__ == '__main__': sys.exit(main())
