"""Python reference of core/shaders/temporal_reproject.metal and of the camera block a host hook would fill
(core/shaders/nxr_camera.metal; docs/temporal_pipeline_spec.md, hook H1).

Pure Python. `camera_block()` is the host's part: this frame's and last frame's world-to-clip matrices in, the 160
bytes of struct nxr_camera out, multiplied out in double precision. `fe3h_camera()` builds a world-to-clip matrix in
the shape FE3H's own has (core/shader_classify/camera_layout.py found it in the constant-buffer dumps), so the tests
need no dump. The rest mirrors the module function by function.
"""
import math, re, struct
from pathlib import Path

from core.shader_classify.camera_layout import apply as mat_apply, inverse, mul

METAL = Path(__file__).with_name('temporal_reproject.metal')
CAMERA_METAL = Path(__file__).with_name('nxr_camera.metal')
CAMERA_BYTES = 160
DEFAULTS = {'MAX_FRAMES': 16.0, 'GAMMA': 1.25, 'DEPTH_TOL': 0.03, 'CLIP_FORGET': 0.5, 'SKY_DEPTH': 0.0002, 'DEPTH_NEAR': 25.004, 'DEPTH_OFFSET': 0.0001667}
IDENTITY = tuple(tuple(1.0 if r == c else 0.0 for c in range(4)) for r in range(4))


def metal_defaults(text=None):
    return {n: float(v) for n, v in re.findall(r'#ifndef NXR_TR_(\w+)\n#define NXR_TR_\1 +([-0-9.e]+)', text or METAL.read_text())}


# ---- the camera ----------------------------------------------------------------------------------------------------
def fe3h_view(eye, yaw=0.0, pitch=0.0):
    """World-to-view rows (3x4, KTGL mWV: view x right, y up, z towards the viewer) of a camera at `eye` turned `yaw`
    about the world's y and then `pitch` about its own x (radians; pitch > 0 looks down). No roll, as the game's."""
    cy, sy, cp, sp = math.cos(yaw), math.sin(yaw), math.cos(pitch), math.sin(pitch)
    r = ((cy, 0.0, -sy), (-sp * sy, cp, -sp * cy), (cp * sy, sp, cp * cy))        # rows: the camera's right, up and backward axes in the world
    return tuple(tuple(row) + (-sum(row[k] * eye[k] for k in range(3)),) for row in r)


def fe3h_projection(tan_half_fov_y=0.36397, aspect=16 / 9, near=25.0, far=150000.0):
    """View-to-clip rows: OpenGL-shaped (clip w = -z_view) with the depth range turned round (ndc z +1 near, -1 far)."""
    a = -(far + near) / (far - near)             # ndc z = a + b / d, d the view depth: +1 at near, -1 at far
    b = 2.0 * far * near / (far - near)
    return ((1.0 / (tan_half_fov_y * aspect), 0.0, 0.0, 0.0), (0.0, 1.0 / tan_half_fov_y, 0.0, 0.0), (0.0, 0.0, -a, b), (0.0, 0.0, -1.0, 0.0))


def fe3h_camera(eye, yaw=0.0, pitch=0.0, **proj):
    """→ (mW2P rows, mWV rows 3x4)."""
    wv = fe3h_view(eye, yaw, pitch)
    return mul(fe3h_projection(**proj), wv + ((0.0, 0.0, 0.0, 1.0),)), wv


def f32(m):
    """A matrix as the game holds it: every entry rounded to a float."""
    return tuple(tuple(struct.unpack('<f', struct.pack('<f', x))[0] for x in row) for row in m)


def view_from_w2p(w2p):
    """mW2P alone → (mWV rows 3x4, eye, tan_half_fov_y, aspect): what the host needs beside the matrix it captured.
    P's rows scale the view's rows (x by 1 / (tan * aspect), y by 1 / tan) and its last row is minus the view's z row,
    so the view's rows are mW2P's rows 0 and 1 brought to unit length and row 3 negated; the eye is where they vanish."""
    sx = math.sqrt(sum(x * x for x in w2p[0][:3])); sy = math.sqrt(sum(x * x for x in w2p[1][:3]))
    wv = (tuple(x / sx for x in w2p[0]), tuple(x / sy for x in w2p[1]), tuple(-x for x in w2p[3]))
    eye = tuple(-sum(wv[r][c] * wv[r][3] for r in range(3)) for c in range(3))
    return wv, eye, 1.0 / sy, sy / sx


def reprojection(prev_w2p, cur_w2p):
    """This frame's ndc → last frame's clip: prev mW2P * inverse(this mW2P), in double. Equal matrices give the identity itself."""
    if prev_w2p == cur_w2p: return IDENTITY
    return mul(prev_w2p, inverse(cur_w2p))


def camera_block(cur_w2p=None, prev_w2p=None, wv=None, eye=None, jitter=(0.0, 0.0), prev_jitter=(0.0, 0.0), frame=0, cut=False):
    """The bytes of struct nxr_camera, as the host hook fills it. cur_w2p None: no camera this frame (every field 0).
    prev_w2p None or cut: reproj is the identity and flags.y is 0."""
    if cur_w2p is None: return bytes(CAMERA_BYTES)
    usable = prev_w2p is not None and not cut
    still = usable and prev_w2p == cur_w2p
    r = reprojection(prev_w2p, cur_w2p) if usable else IDENTITY
    wv = wv or ((1.0, 0.0, 0.0, 0.0), (0.0, 1.0, 0.0, 0.0), (0.0, 0.0, 1.0, 0.0))
    eye = tuple(eye[:3]) if eye else (0.0, 0.0, 0.0)
    f = [r[row][col] for col in range(4) for row in range(4)]                     # float4x4: column-major
    f += [x for row in wv for x in row] + [*eye, 1.0] + [*jitter, *prev_jitter] + [1.0, 1.0 if usable else 0.0, 1.0 if still else 0.0, float(frame % (1 << 24))]
    out = struct.pack('<40f', *f)
    assert len(out) == CAMERA_BYTES
    return out


def unpack_block(b):
    f = struct.unpack('<40f', b)
    return {'reproj': tuple(tuple(f[4 * c + r] for c in range(4)) for r in range(4)), 'wv': tuple(f[16 + 4 * r:20 + 4 * r] for r in range(3)),
            'eye': f[28:32], 'jitter': f[32:36], 'flags': f[36:40]}


def raw_depth(view_depth, P=DEFAULTS): return P['DEPTH_NEAR'] / view_depth - P['DEPTH_OFFSET']
def view_depth(raw, P=DEFAULTS): return P['DEPTH_NEAR'] / max(raw + P['DEPTH_OFFSET'], 1e-7)


def project(w2p, world):
    """A world point → (u, v, raw depth) on that camera's screen, or None behind it."""
    c = mat_apply(w2p, (*world, 1.0))
    if c[3] <= 0.0: return None
    return (0.5 + 0.5 * c[0] / c[3], 0.5 - 0.5 * c[1] / c[3], 0.5 + 0.5 * c[2] / c[3])


def unproject(w2p, uv, raw):
    """(u, v, raw depth) → the world point."""
    w = mat_apply(inverse(w2p), (uv[0] * 2.0 - 1.0, 1.0 - uv[1] * 2.0, raw * 2.0 - 1.0, 1.0))
    return tuple(x / w[3] for x in w[:3])


# ---- the module ----------------------------------------------------------------------------------------------------
def prev(uv, raw, block):
    """nxr_tr_prev."""
    cam = unpack_block(block) if isinstance(block, (bytes, bytearray)) else block
    if cam['flags'][2] > 0.5: return (uv[0], uv[1], raw)
    c = mat_apply(cam['reproj'], (uv[0] * 2.0 - 1.0, 1.0 - uv[1] * 2.0, raw * 2.0 - 1.0, 1.0))
    w = c[3] if abs(c[3]) > 1e-12 else 1e-12
    return (0.5 + 0.5 * c[0] / w, 0.5 - 0.5 * c[1] / w, 0.5 + 0.5 * c[2] / w)


def clip(history, mean, dev, P=DEFAULTS):
    """nxr_tr_clip → ((r, g, b), how far it was moved in box half-widths)."""
    half = [max(d * P['GAMMA'], 1e-5) for d in dev]
    d = [h - m for h, m in zip(history, mean)]
    m = max(abs(x) / hb for x, hb in zip(d, half))
    if m > 1.0: return tuple(mm + x / m for mm, x in zip(mean, d)), m - 1.0
    return tuple(history), 0.0


def resolve(current, history, count, P=DEFAULTS):
    """nxr_tr_resolve → ((r, g, b), new count)."""
    n = min(max(count, 0.0), P['MAX_FRAMES'])
    if n <= 0.0: return tuple(current), 1.0
    a = 1.0 / (n + 1.0)
    return tuple(h + (c - h) * a for c, h in zip(current, history)), min(n + 1.0, P['MAX_FRAMES'])


def moments(signal, x, y):
    """nxr_tr_moments on rows of (r, g, b), clamped to the edge → (mean, dev)."""
    h, w = len(signal), len(signal[0])
    m1, m2 = [0.0] * 3, [0.0] * 3
    for j in (-1, 0, 1):
        for i in (-1, 0, 1):
            c = signal[min(max(y + j, 0), h - 1)][min(max(x + i, 0), w - 1)]
            for k in range(3): m1[k] += c[k]; m2[k] += c[k] * c[k]
    mean = [v / 9.0 for v in m1]
    return mean, [math.sqrt(max(m2[k] / 9.0 - mean[k] * mean[k], 0.0)) for k in range(3)]


def _bilinear(tex, uv):
    h, w = len(tex), len(tex[0])
    fx, fy = uv[0] * w - 0.5, uv[1] * h - 0.5
    x0, y0 = math.floor(fx), math.floor(fy); ax, ay = fx - x0, fy - y0
    def at(x, y): return tex[min(max(y, 0), h - 1)][min(max(x, 0), w - 1)]
    return tuple((at(x0, y0)[k] * (1 - ax) + at(x0 + 1, y0)[k] * ax) * (1 - ay) + (at(x0, y0 + 1)[k] * (1 - ax) + at(x0 + 1, y0 + 1)[k] * ax) * ay for k in range(4))


def valid(p, prev_depth, block, P=DEFAULTS):
    """nxr_tr_valid. prev_depth: rows of raw depths, or None (the 1x1 stand-in)."""
    cam = unpack_block(block) if isinstance(block, (bytes, bytearray)) else block
    if cam['flags'][1] < 0.5: return 0.0
    if p[0] < 0.0 or p[1] < 0.0 or p[0] > 1.0 or p[1] > 1.0 or p[2] <= 0.0 or p[2] > 1.0: return 0.0
    if prev_depth is None: return 1.0
    h, w = len(prev_depth), len(prev_depth[0])
    want = view_depth(p[2], P)
    bx, by = math.floor(p[0] * w - 0.5), math.floor(p[1] * h - 0.5)
    for j in (0, 1):
        for i in (0, 1):
            z = view_depth(prev_depth[min(max(by + j, 0), h - 1)][min(max(bx + i, 0), w - 1)], P)
            if abs(z - want) <= P['DEPTH_TOL'] * want: return 1.0
    return 0.0


def accumulate(signal, history, depth, prev_depth, block, P=DEFAULTS):
    """nxr_tr_accumulate for a whole frame. signal: rows of (r, g, b); history: rows of (r, g, b, count) or None;
    depth, prev_depth: rows of raw depths (prev_depth may be None) → rows of (r, g, b, count)."""
    cam = unpack_block(block)
    h, w = len(signal), len(signal[0])
    out = []
    for y in range(h):
        row = []
        for x in range(w):
            cur, raw = signal[y][x], depth[y][x]
            if history is None or raw <= P['SKY_DEPTH']: row.append((*cur, 1.0)); continue
            p = prev(((x + 0.5) / w, (y + 0.5) / h), raw, cam)
            v = valid(p, prev_depth, cam, P)
            hs = _bilinear(history, p)
            mean, dev = moments(signal, x, y)
            c, moved = clip(hs[:3], mean, dev, P)
            n = hs[3] * v * (1.0 - P['CLIP_FORGET'] * min(max(moved, 0.0), 1.0))
            rgb, cnt = resolve(cur, c, n, P)
            row.append((*rgb, cnt))
        out.append(row)
    return out
