#!/usr/bin/env python3
"""Offline preview of core/shaders/sun_post.metal on a finished frame (numpy reference of the same math).

    <work>/venv/bin/python -I core/shaders/preview/sun_post_preview.py <frame.png> <out dir> \\
        [--sun X Y] [--define NAME=VALUE]... [--depth depth.npy] [--name tag]

The frame is a final 8-bit picture (sRGB of AgX display light), so the HDR the composite had is
recovered by inverting AgX on the neutral axis per channel (exact for unchanged pixels, approximate in
hue), the module's math is applied in those HDR units, and the result goes back through the same curve.
Without a depth file the depth is a rough stand-in: sky from colour and position (raw 0), the rest a
ground plane seen by the exploration camera (pitch 12 degrees, tan half fov 0.36397), far walls capped.
The game's light-shaft buffer is emulated: the scene past its far-depth gate at a quarter size, blurred.
The defaults are read from the module's own #defines, so the preview follows the shader.
--sun X Y: the sun's NDC (y up), as vLightShaftLightPos holds it. Without it there are no shafts.

Writes <name>_after.png, <name>_before.png, <name>_diff.png (added light, x4) and a side-by-side
crop sheet into <out dir>, which must be outside the repository (game frames are game-derived).
"""
import argparse, re, sys
from pathlib import Path

import numpy as np
from PIL import Image

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO))
from core.shaders import reference                                             # noqa: E402

LUMA = np.array([0.2126, 0.7152, 0.0722], np.float32)
GOLDEN = 2.39996323


def module_defaults(path=REPO / 'core/shaders/sun_post.metal'):
    out = {}
    for name, v in re.findall(r'^#define (NXR_SUN_\w+) ([^/\n]+?)\s*(?://.*)?$', path.read_text(), re.M):
        v = v.strip()
        m = re.fullmatch(r'float3\(([^)]*)\)', v)
        out[name] = np.array([float(x) for x in m[1].split(',')], np.float32) if m else float(v)
    return out


def recipe_agx():
    import json
    for p in json.loads((REPO / 'recipes/fire-emblem-three-houses/shader_patches.json').read_text())['patches']:
        if p['id'] == 'agx_hdr':
            d = p.get('defines', {})
            return dict(exposure=float(d.get('NXR_AGX_EXPOSURE', 0.53)), slope=float(d.get('NXR_AGX_SLOPE', 1.0)),
                        power=float(d.get('NXR_AGX_POWER', 1.10)), saturation=float(d.get('NXR_AGX_SATURATION', 1.15)))
    return {}


class Curve:
    """AgX on the neutral axis as a per-channel lookup, both ways."""

    def __init__(self, look):
        self.x = np.geomspace(1e-5, 200.0, 4096).astype(np.float64)
        self.y = np.array([reference.agx((v, v, v), **look)[1] for v in self.x])
        self.y = np.maximum.accumulate(self.y)

    def forward(self, hdr): return np.interp(np.clip(hdr, 0, None), self.x, self.y).astype(np.float32)

    def inverse(self, lin):
        y, i = np.unique(self.y, return_index=True)
        return np.interp(lin, y, self.x[i]).astype(np.float32)


def srgb_decode(c): return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)
def srgb_encode(c): c = np.clip(c, 0, 1); return np.where(c <= 0.0031308, c * 12.92, 1.055 * c ** (1 / 2.4) - 0.055)


def smoothstep(e0, e1, x):
    t = np.clip((x - e0) / (e1 - e0), 0.0, 1.0)
    return t * t * (3 - 2 * t)


def ign(px, py): return np.modf(52.9829189 * np.modf(px * 0.06711056 + py * 0.00583715)[0])[0]


def bilinear(img, u, v):
    """Sample img (H, W, C) at uv (0..1, top-left), clamp to edge, texel centres at (i + 0.5) / size."""
    h, w = img.shape[:2]
    x = np.clip(u * w - 0.5, 0, w - 1); y = np.clip(v * h - 0.5, 0, h - 1)
    x0 = np.floor(x).astype(np.int32); y0 = np.floor(y).astype(np.int32)
    x1 = np.minimum(x0 + 1, w - 1); y1 = np.minimum(y0 + 1, h - 1)
    fx = (x - x0)[..., None]; fy = (y - y0)[..., None]
    a = img[y0, x0] * (1 - fx) + img[y0, x1] * fx
    b = img[y1, x0] * (1 - fx) + img[y1, x1] * fx
    return a * (1 - fy) + b * fy


def point(img, u, v):
    h, w = img.shape[:2]
    return img[np.clip((v * h).astype(np.int32), 0, h - 1), np.clip((u * w).astype(np.int32), 0, w - 1)]


def bright(c, t, k, cap):
    c = np.maximum(c, 0.0)
    l = c @ LUMA
    soft = np.clip(l - t + k, 0.0, 2 * k); soft = soft * soft / (4 * k + 1e-5)
    kept = np.maximum(soft, l - t)
    w = kept / np.maximum(l, 1e-4)
    w = w * np.where(kept > cap, cap / np.maximum(kept, 1e-6), 1.0)
    return c * w[..., None]


def unit_tint(t): return t / max(float(t @ LUMA), 1e-4)


def sun_screen(sun, D):
    if sun is None or not (0.0 < sun[2] < 1.0): return None
    edge = max(abs(sun[0]), abs(sun[1]))
    on = 1.0 - float(smoothstep(1.0, 1.0 + D['NXR_SUN_SHAFT_EDGE'], np.float32(edge)))
    return (0.5 + 0.5 * sun[0], 0.5 - 0.5 * sun[1], on) if on > 0 else None


def bloom(scene, D, exposure=1.0):
    h, w = scene.shape[:2]
    v, u = np.mgrid[0:h, 0:w].astype(np.float32)
    turn = ign(u + 0.5, v + 0.5) * 6.2831853 * D['NXR_SUN_BLOOM_NOISE']
    u = (u + 0.5) / w; v = (v + 0.5) / h
    r = np.array([D['NXR_SUN_BLOOM_RADIUS'] * h / w, D['NXR_SUN_BLOOM_RADIUS']], np.float32)
    t_, k_, cap = D['NXR_SUN_BLOOM_THRESHOLD'], D['NXR_SUN_BLOOM_KNEE'], D['NXR_SUN_BLOOM_CLAMP']
    core = np.zeros_like(scene); wide = np.zeros_like(scene); wc = ww = 0.0
    n = int(D['NXR_SUN_BLOOM_CORE_TAPS'])
    for i in range(n):
        t = (i + 0.5) / n; a = i * GOLDEN + turn; rr = np.sqrt(t) * D['NXR_SUN_BLOOM_CORE']; wt = np.exp(-2.0 * t)
        core += bright(bilinear(scene, u + np.cos(a) * rr * r[0], v + np.sin(a) * rr * r[1]) * exposure, t_, k_, cap) * wt; wc += wt
    n = int(D['NXR_SUN_BLOOM_TAPS'])
    for i in range(n):
        t = (i + 0.5) / n; a = i * GOLDEN + turn + 1.3; rr = D['NXR_SUN_BLOOM_CORE'] + (1 - D['NXR_SUN_BLOOM_CORE']) * np.sqrt(t)
        wt = np.exp(-2.5 * rr * rr)
        wide += bright(bilinear(scene, u + np.cos(a) * rr * r[0], v + np.sin(a) * rr * r[1]) * exposure, t_, k_, cap) * wt; ww += wt
    s = D['NXR_SUN_BLOOM_CORE_SHARE']
    return (wide / ww * (1 - s) + core / wc * s) * (D['NXR_SUN_BLOOM_STRENGTH'] * unit_tint(D['NXR_SUN_BLOOM_TINT']))


def shafts(shaft_buf, depth, sun_uv, D, exposure=1.0):
    h, w = depth.shape
    out = np.zeros((h, w, 3), np.float32)
    if sun_uv is None or D['NXR_SUN_SHAFT_STRENGTH'] <= 0: return out
    v, u = np.mgrid[0:h, 0:w].astype(np.float32)
    jit = ign(u + 0.5, v + 0.5)
    u = (u + 0.5) / w; v = (v + 0.5) / h
    aspect = w / h
    du, dv = sun_uv[0] - u, sun_uv[1] - v
    dist = np.hypot(du * aspect, dv)
    fall = 1.0 - smoothstep(0.0, D['NXR_SUN_SHAFT_REACH'], dist)
    su, sv = du * D['NXR_SUN_SHAFT_LENGTH'], dv * D['NXR_SUN_SHAFT_LENGTH']
    ln = np.hypot(su * aspect, sv)
    k = np.where(ln > D['NXR_SUN_SHAFT_MAX'], D['NXR_SUN_SHAFT_MAX'] / np.maximum(ln, 1e-6), 1.0)
    n = int(D['NXR_SUN_SHAFT_TAPS'])
    su, sv = su * k / n, sv * k / n
    pu, pv = u + su * jit, v + sv * jit
    acc = np.zeros_like(out); wt, wsum = 1.0, 0.0
    t = D['NXR_SUN_SHAFT_THRESHOLD']
    for _ in range(n):
        sky = (point(depth, pu, pv) <= D['NXR_SUN_SHAFT_SKY_DEPTH']).astype(np.float32)
        acc += bright(bilinear(shaft_buf, pu, pv) * exposure, t, t * 0.5, D['NXR_SUN_BLOOM_CLAMP']) * (sky * wt)[..., None]
        wsum += wt; wt *= D['NXR_SUN_SHAFT_DECAY']; pu = pu + su; pv = pv + sv
    return acc / wsum * (fall * fall * sun_uv[2] * D['NXR_SUN_SHAFT_STRENGTH'])[..., None] * unit_tint(D['NXR_SUN_SHAFT_TINT'])


def haze(hdr, depth, sun_uv, D):
    h, w = depth.shape
    z = D['NXR_SUN_DEPTH_NEAR'] / np.maximum(depth + D['NXR_SUN_DEPTH_OFFSET'], 1e-7)
    f = smoothstep(D['NXR_SUN_HAZE_START'], D['NXR_SUN_HAZE_END'], z) * D['NXR_SUN_HAZE_STRENGTH']
    f = np.where(depth <= D['NXR_SUN_SHAFT_SKY_DEPTH'], f * D['NXR_SUN_HAZE_SKY'], f)
    toward = np.zeros_like(f)
    if sun_uv is not None:
        v, u = np.mgrid[0:h, 0:w].astype(np.float32)
        d = np.hypot((sun_uv[0] - (u + 0.5) / w) * w / h, sun_uv[1] - (v + 0.5) / h)
        toward = sun_uv[2] * (1.0 - smoothstep(0.0, D['NXR_SUN_SHAFT_REACH'], d)) ** 2
    air = (D['NXR_SUN_HAZE_AIR'] * (1.0 + D['NXR_SUN_HAZE_SUN'] * toward))[..., None] * unit_tint(D['NXR_SUN_HAZE_TINT'])
    return hdr + (air - hdr) * f[..., None]


def standin_depth(img_lin, near=25.004, offset=0.0001667, pitch_deg=12.0, tan_half=0.36397, cam_h=300.0, wall=2500.0, sky_box=None):
    """Raw reversed depth guessed from the picture: sky (bright, blue-leaning, upper half, inside sky_box x0 y0 x1 y1 when
    given) 0; the rest a ground plane, walls above the horizon at `wall`."""
    h, w = img_lin.shape[:2]
    l = img_lin @ LUMA
    r, g, b = img_lin[..., 0], img_lin[..., 1], img_lin[..., 2]
    vv = (np.arange(h, dtype=np.float32)[:, None] + 0.5) / h
    sky = (l > 0.35) & (b >= r * 0.95) & (vv < 0.5) & ((np.max(img_lin, -1) - np.min(img_lin, -1)) < 0.5)
    if sky_box:
        x0, y0, x1, y1 = sky_box
        box = np.zeros((h, w), bool); box[y0:y1, x0:x1] = True
        sky &= box
    ndc_y = 1.0 - 2.0 * vv
    th = np.radians(pitch_deg)
    den = np.sin(th) - ndc_y * tan_half * np.cos(th)
    z = np.where(den > 1e-3, cam_h / np.maximum(den, 1e-3), wall)
    z = np.minimum(z, wall) * np.ones((1, w), np.float32)
    raw = near / z - offset
    return np.where(sky, 0.0, raw).astype(np.float32)


def emulate_shaft_buffer(hdr, depth, gate=0.0413):
    """The game's smplLightShaftLinWork2: scene where depth <= gate, at a quarter size, lightly blurred."""
    h, w = depth.shape
    m = (depth <= gate).astype(np.float32)[..., None]
    s = hdr * m
    q = s[: h // 4 * 4, : w // 4 * 4].reshape(h // 4, 4, w // 4, 4, 3).mean((1, 3))
    p = np.pad(q, ((1, 1), (1, 1), (0, 0)), mode='edge')
    return (p[:-2, 1:-1] + p[2:, 1:-1] + p[1:-1, :-2] + p[1:-1, 2:] + 4 * p[1:-1, 1:-1]) / 8.0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('frame'); ap.add_argument('out')
    ap.add_argument('--sun', nargs=2, type=float); ap.add_argument('--define', action='append', default=[])
    ap.add_argument('--depth'); ap.add_argument('--name'); ap.add_argument('--crop', nargs=4, type=int, help='x y w h of the 1:1 crop')
    ap.add_argument('--sky-box', nargs=4, type=int, help='x0 y0 x1 y1: the stand-in sky is only inside this box')
    a = ap.parse_args()
    out = Path(a.out).expanduser().resolve()
    if REPO == out or REPO in out.parents: raise SystemExit('the out dir must be outside the repository')
    out.mkdir(parents=True, exist_ok=True)
    D = module_defaults()
    for kv in a.define:
        k, v = kv.split('=', 1)
        m = re.fullmatch(r'float3\(([^)]*)\)', v.strip())
        D[k] = np.array([float(x) for x in m[1].split(',')], np.float32) if m else float(v)
    name = a.name or Path(a.frame).stem
    src = np.asarray(Image.open(a.frame).convert('RGB'), np.float32) / 255.0
    lin = srgb_decode(src).astype(np.float32)
    curve = Curve(recipe_agx())
    hdr = curve.inverse(lin)
    depth = np.load(a.depth).astype(np.float32) if a.depth else standin_depth(lin, sky_box=a.sky_box)
    sun = (a.sun[0], a.sun[1], 0.0413) if a.sun else None
    sun_uv = sun_screen(sun, D)
    add_b = bloom(hdr, D)
    add_s = shafts(emulate_shaft_buffer(hdr, depth), depth, sun_uv, D)
    res = haze(hdr, depth, sun_uv, D) + add_b + add_s
    after = srgb_encode(curve.forward(res))
    before = srgb_encode(curve.forward(hdr))
    Image.fromarray((after * 255 + 0.5).astype(np.uint8)).save(out / f'{name}_after.png')
    Image.fromarray((before * 255 + 0.5).astype(np.uint8)).save(out / f'{name}_before.png')
    diff = np.clip((after - before) * 4.0 + 0.0, 0, 1)
    Image.fromarray((diff * 255 + 0.5).astype(np.uint8)).save(out / f'{name}_diff.png')
    Image.fromarray(((depth <= D['NXR_SUN_SHAFT_SKY_DEPTH']) * 255).astype(np.uint8)).save(out / f'{name}_sky.png')
    h, w = depth.shape
    x, y, cw, ch = a.crop or (0, 0, w // 2, h // 2)
    sheet = Image.new('RGB', (cw * 2, ch))
    sheet.paste(Image.fromarray((before[y:y + ch, x:x + cw] * 255 + 0.5).astype(np.uint8)), (0, 0))
    sheet.paste(Image.fromarray((after[y:y + ch, x:x + cw] * 255 + 0.5).astype(np.uint8)), (cw, 0))
    sheet.save(out / f'{name}_crop.png')
    lb = add_b @ LUMA; ls = add_s @ LUMA; l0 = hdr @ LUMA
    print(f'{name}: hdr luminance p50 {np.percentile(l0, 50):.3f} p99 {np.percentile(l0, 99):.3f} max {l0.max():.2f}; '
          f'over bloom threshold {100 * (l0 > D["NXR_SUN_BLOOM_THRESHOLD"]).mean():.2f}% ; sky {100 * (depth <= D["NXR_SUN_SHAFT_SKY_DEPTH"]).mean():.1f}%')
    print(f'  bloom added luminance mean {lb.mean():.4f} p99 {np.percentile(lb, 99):.4f} max {lb.max():.3f}; shafts mean {ls.mean():.4f} max {ls.max():.3f}')
    d8 = np.abs(after - before).max(-1) * 255
    print(f'  8-bit change: mean {d8.mean():.2f}, pixels changed by >2 levels {100 * (d8 > 2).mean():.1f}%, >8 levels {100 * (d8 > 8).mean():.1f}%')


if __name__ == '__main__':
    main()
