"""Python reference of core/shaders/ssgi_bounce.metal: the same steps in the same order, on a frame held in lists.

Pure Python (no numpy), so the tests run anywhere. It is slow: meant for frames of a few thousand pixels, which is
what core/tests/test_ssgi_bounce.py compares with the shader itself (run by core/shaders/preview/fx_run.m).

A Frame is what the shader is given: the raw scene depth (reversed, as the game writes it), the lit scene colour, and
optionally the G-buffer's world normal. `room()` builds one from three planes: a floor, a back wall and a left wall.
"""
import math, re
from pathlib import Path

METAL = Path(__file__).with_name('ssgi_bounce.metal')

DEFAULTS = {
    'STRENGTH': 0.0, 'ALBEDO': 0.6, 'RAYS': 1, 'STEPS': 5, 'REFINE': 1, 'QUAD': 1, 'QUAD_DEPTH': 0.03, 'REACH': 500.0, 'REACH_Z': 0.6,
    'BIAS': 0.004, 'CONE': 0.9, 'SRC': (0.30, 0.75), 'CLAMP': 3.0, 'RECV': (0.45, 1.10), 'INDOOR': 0.5, 'MAX': 0.35, 'EDGE': 0.04,
    'MAXZ': 12000.0, 'GBUF': 1, 'DEBUG': 0, 'SKY_DEPTH': 0.0002, 'TAN_HALF_FOV_Y': 0.36397, 'DEPTH_NEAR': 25.004, 'DEPTH_OFFSET': 0.0001667}


def metal_defaults(text=None):
    """The #define defaults in the .metal → {name without NXR_SSGI_: value} (float2(a, b) as a tuple)."""
    out = {}
    for name, val in re.findall(r'#ifndef NXR_SSGI_(\w+)\n#define NXR_SSGI_\1 +([^/\n]+)', text or METAL.read_text()):
        val = val.strip()
        m = re.fullmatch(r'float2\(([^,]+), *([^)]+)\)', val)
        out[name] = (float(m[1]), float(m[2])) if m else (int(val) if re.fullmatch(r'\d+', val) else float(val))
    return out


def defines(params):
    """{name: value} → the patcher's `defines` ({'NXR_SSGI_STRENGTH': '1.0', ...})."""
    def fmt(v):
        if isinstance(v, tuple): return f'float2({float(v[0])!r}, {float(v[1])!r})'
        return str(v) if isinstance(v, int) else repr(float(v))
    return {f'NXR_SSGI_{k}': fmt(v) for k, v in params.items()}


# ---- small vector helpers ------------------------------------------------------------------------------------------
def add(a, b): return tuple(x + y for x, y in zip(a, b))
def sub(a, b): return tuple(x - y for x, y in zip(a, b))
def scale(a, k): return tuple(x * k for x in a)
def dot(a, b): return sum(x * y for x, y in zip(a, b))
def cross(a, b): return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])
def normalize(a): return scale(a, 1.0 / math.sqrt(dot(a, a)))
def saturate(x): return min(max(x, 0.0), 1.0)
def luma(c): return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]
def fract(x): return x - math.floor(x)


def smoothstep(e0, e1, x):
    t = saturate((x - e0) / (e1 - e0))
    return t * t * (3.0 - 2.0 * t)


def ign(x, y):
    """nxr_gi_ign: interleaved gradient noise."""
    return fract(52.9829189 * fract(x * 0.06711056 + y * 0.00583715))


def oct_decode(e):
    fx, fy = e[0] * 2.0 - 1.0, e[1] * 2.0 - 1.0
    n = [fx, fy, 1.0 - abs(fx) - abs(fy)]
    if n[2] < 0.0:
        ox = (1.0 - abs(n[1])) * (1.0 if n[0] >= 0.0 else -1.0)
        oy = (1.0 - abs(n[0])) * (1.0 if n[1] >= 0.0 else -1.0)
        n[0], n[1] = ox, oy
    return normalize(tuple(n))


def oct_encode(n):
    """The inverse of oct_decode: a unit vector → the two channels the G-buffer holds."""
    s = abs(n[0]) + abs(n[1]) + abs(n[2])
    x, y, z = n[0] / s, n[1] / s, n[2] / s
    if z < 0.0:
        x, y = (1.0 - abs(y)) * (1.0 if x >= 0.0 else -1.0), (1.0 - abs(x)) * (1.0 if y >= 0.0 else -1.0)
    return (x * 0.5 + 0.5, y * 0.5 + 0.5)


def view_matrix(wv0, wv1, wv2):
    """nxr_ssgi_view: the game's mWV rows → the three rows of world to this module's view space (x right, y down, z forward)."""
    return (tuple(wv0[:3]), tuple(-x for x in wv1[:3]), tuple(-x for x in wv2[:3]))


def to_view(view, n): return tuple(dot(r, n) for r in view)


def hemisphere_dir(n, u1, u2):
    """nxr_gi_dir: a direction with density cos / pi about n."""
    a = (0.0, 1.0, 0.0) if abs(n[1]) < 0.9 else (1.0, 0.0, 0.0)
    t = normalize(cross(a, n)); b = cross(n, t)
    phi, s = 6.2831853 * u1, math.sqrt(u2)
    return add(add(scale(t, math.cos(phi) * s), scale(b, math.sin(phi) * s)), scale(n, math.sqrt(1.0 - u2)))


# ---- the frame -----------------------------------------------------------------------------------------------------
class Frame:
    def __init__(self, w, h, depth, scene, gbuf=None, params=None):
        """depth: h rows of w raw depths; scene: h rows of w (r, g, b); gbuf: h rows of w (octahedral x, y) or None."""
        self.p = {**DEFAULTS, **(params or {})}
        self.w, self.h, self.depth, self.scene, self.gbuf = w, h, depth, scene, gbuf if self.p['GBUF'] else None
        self.aspect = w / h

    def _texel(self, uv):
        return min(max(int(math.floor(uv[0] * self.w)), 0), self.w - 1), min(max(int(math.floor(uv[1] * self.h)), 0), self.h - 1)

    def raw(self, uv):
        x, y = self._texel(uv); return self.depth[y][x]

    def normal_world(self, uv):
        x, y = self._texel(uv); return oct_decode(self.gbuf[y][x])

    def colour(self, uv):
        """Bilinear, clamped to the edge."""
        fx, fy = uv[0] * self.w - 0.5, uv[1] * self.h - 0.5
        x0, y0 = math.floor(fx), math.floor(fy); ax, ay = fx - x0, fy - y0
        def at(x, y): return self.scene[min(max(y, 0), self.h - 1)][min(max(x, 0), self.w - 1)]
        top = add(scale(at(x0, y0), 1.0 - ax), scale(at(x0 + 1, y0), ax)); bot = add(scale(at(x0, y0 + 1), 1.0 - ax), scale(at(x0 + 1, y0 + 1), ax))
        return add(scale(top, 1.0 - ay), scale(bot, ay))

    def z(self, raw): return self.p['DEPTH_NEAR'] / max(raw + self.p['DEPTH_OFFSET'], 1e-7)

    def pos(self, uv, z):
        t = self.p['TAN_HALF_FOV_Y']
        return ((uv[0] * 2.0 - 1.0) * t * self.aspect * z, (uv[1] * 2.0 - 1.0) * t * z, z)

    def uv(self, p):
        t = self.p['TAN_HALF_FOV_Y']
        return (p[0] / (p[2] * t * self.aspect) * 0.5 + 0.5, p[1] / (p[2] * t) * 0.5 + 0.5)

    def pos_at(self, uv): return self.pos(uv, self.z(self.raw(uv)))

    def normal_depth(self, uv, p):
        px, py = 1.0 / self.w, 1.0 / self.h
        l, r = self.pos_at((uv[0] - px, uv[1])), self.pos_at((uv[0] + px, uv[1]))
        u, b = self.pos_at((uv[0], uv[1] - py)), self.pos_at((uv[0], uv[1] + py))
        dx = sub(p, l) if abs(l[2] - p[2]) < abs(r[2] - p[2]) else sub(r, p)
        dy = sub(p, u) if abs(u[2] - p[2]) < abs(b[2] - p[2]) else sub(b, p)
        n = normalize(cross(dx, dy))
        return scale(n, -1.0) if dot(n, p) > 0.0 else n

    # ---- the module ------------------------------------------------------------------------------------------------
    def t(self, i, jit):
        u = (i + 0.35 + 0.65 * jit) / self.p['STEPS']
        return u * u

    def trace(self, p, n, d, reach, jit, n_world, view, exposure=1.0):
        """nxr_gi_trace → (r, g, b)."""
        P = self.p
        o = add(p, scale(n, P['BIAS'] * p[2]))
        t_prev = 0.0
        for i in range(P['STEPS']):
            t = self.t(i, jit)
            q = add(o, scale(d, reach * t))
            if q[2] < P['DEPTH_NEAR'] * 2.0: break
            s = self.uv(q)
            if s[0] < 0.0 or s[1] < 0.0 or s[0] > 1.0 or s[1] > 1.0: break
            zs = self.z(self.raw(s))
            dz = q[2] - zs
            if dz <= 0.0: t_prev = t; continue
            lo, hi, hs = t_prev, t, s
            for _ in range(P['REFINE']):
                m = 0.5 * (lo + hi)
                qm = add(o, scale(d, reach * m))
                sm = self.uv(qm); zm = self.z(self.raw(sm))
                if qm[2] > zm: hi, hs, zs = m, sm, zm
                else: lo = m
            v = sub(self.pos(hs, zs), o)
            ln = math.sqrt(dot(v, v))
            if dot(v, d) < P['CONE'] * ln or ln > reach * 1.1: break
            L = tuple(max(c * exposure, 0.0) for c in self.colour(hs))
            lum = luma(L)
            L = scale(L, min(1.0, P['CLAMP'] / max(lum, 1e-6)))
            w = smoothstep(P['SRC'][0], P['SRC'][1], lum)
            w *= 1.0 - smoothstep(0.75, 1.0, ln / reach)
            w *= smoothstep(0.0, P['EDGE'], min(hs[0], 1.0 - hs[0], hs[1], 1.0 - hs[1]))
            if self.gbuf is not None:
                ne = self.normal_world(hs)
                if view is not None: w *= saturate(-dot(to_view(view, ne), d) * 4.0)
                else: w *= 1.0 - smoothstep(0.7, 0.95, dot(ne, n_world))
            return scale(L, w)
        return (0.0, 0.0, 0.0)

    def own(self, x, y, view=None, exposure=1.0):
        """One pixel's own rays → (on, z, normal, mean radiance): what nxr_ssgi_gather has before the quad shares it."""
        P = self.p
        uv = ((x + 0.5) / self.w, (y + 0.5) / self.h)
        quad = bool(P['QUAD'])
        lane = float((x & 1) + 2 * (y & 1)) if quad else 0.0
        cx, cy = (x // 2, y // 2) if quad else (x, y)
        j1, j2, j3 = ign(cx, cy), ign(cx + 17.0, cy + 43.0), ign(cx + 71.0, cy + 5.0)
        raw = self.raw(uv); z = self.z(raw)
        nw = self.normal_world(uv) if self.gbuf is not None else (0.0, 1.0, 0.0)
        n, acc = (0.0, 0.0, -1.0), (0.0, 0.0, 0.0)
        on = raw > P['SKY_DEPTH'] and z < P['MAXZ']
        if on:
            p = self.pos(uv, z)
            n = normalize(to_view(view, nw)) if self.gbuf is not None and view is not None else self.normal_depth(uv, p)
            reach = min(P['REACH'], P['REACH_Z'] * z)
            lanes = 4.0 if quad else 1.0
            for k in range(P['RAYS']):
                slot, total = lane + lanes * k, lanes * P['RAYS']
                u1 = (slot + j1) / total
                u2 = (math.fmod(slot * 2.0 + 1.0, total) + j2) / total
                acc = add(acc, self.trace(p, n, hemisphere_dir(n, u1, min(u2, 0.999)), reach, j3, nw, view, exposure))
            acc = scale(acc, 1.0 / P['RAYS'])
        return on, z, n, acc

    def gather(self, view=None, exposure=1.0):
        """nxr_ssgi_gather for the whole frame → h rows of w (r, g, b)."""
        P = self.p
        own = [[self.own(x, y, view, exposure) for x in range(self.w)] for y in range(self.h)]
        if not P['QUAD']: return [[o[3] for o in row] for row in own]
        out = []
        for y in range(self.h):
            row = []
            for x in range(self.w):
                on, z, n, _ = own[y][x]
                s, ws = (0.0, 0.0, 0.0), 0.0
                for qy in (y & ~1, y | 1):
                    for qx in (x & ~1, x | 1):
                        if qy >= self.h or qx >= self.w: continue
                        _, zi, ni, ai = own[qy][qx]
                        w = max(1.0 - abs(zi - z) / (P['QUAD_DEPTH'] * z), 0.0) * saturate(dot(ni, n) * 4.0 - 3.0)
                        s = add(s, scale(ai, w)); ws += w
                row.append(scale(s, 1.0 / ws) if on and ws > 0.0 else (0.0, 0.0, 0.0))
            out.append(row)
        return out

    def apply(self, hdr, gathered, z, sky=1.0):
        """nxr_ssgi_apply → the bounce (r, g, b)."""
        return apply(hdr, gathered, z, sky, self.p)

    def bounce(self, hdr=None, view=None, sky=1.0, exposure=1.0):
        """The bounce alone (NXR_SSGI_DEBUG 1) for the whole frame; hdr defaults to the scene itself (point-sampled)."""
        g = self.gather(view, exposure)
        hdr = hdr or self.scene
        return [[self.apply(hdr[y][x], g[y][x], self.z(self.depth[y][x]), sky) for x in range(self.w)] for y in range(self.h)]


def apply(hdr, gathered, z, sky=1.0, params=None):
    P = {**DEFAULTS, **(params or {})}
    c = tuple(max(v, 0.0) for v in hdr)
    top = max(c)
    albedo = scale(tuple(v / top for v in c) if top > 1e-4 else (1.0, 1.0, 1.0), min(P['ALBEDO'], 1.0))
    k = P['STRENGTH']
    k *= 1.0 - smoothstep(P['RECV'][0], P['RECV'][1], luma(c))
    k *= P['INDOOR'] + (1.0 - P['INDOOR']) * smoothstep(0.02, 0.25, sky)
    k *= 1.0 - smoothstep(P['MAXZ'] * 0.7, P['MAXZ'], z)
    b = tuple(a * max(g, 0.0) * k for a, g in zip(albedo, gathered))
    return scale(b, min(1.0, P['MAX'] / max(luma(b), 1e-6)))


# ---- a made-up scene -----------------------------------------------------------------------------------------------
def room(w=64, h=40, floor_y=150.0, back_z=700.0, left_x=-260.0, lit=(1.0, 0.78, 0.45), shade=(0.07, 0.075, 0.09), lit_from_x=-120.0, params=None,
         floor_colour=None):
    """A floor (y = floor_y below the eye), a back wall (z = back_z) and a left wall (x = left_x), seen by a level camera.
    The floor is `lit` where x > lit_from_x (a sunlit patch) and `shade` elsewhere; the walls are `shade`.
    floor_colour(x, z) → rgb replaces that rule. World axes: x right, y up, z towards the viewer (the game's view space
    with no rotation), so the matching mWV rows are the identity: IDENTITY_WV.
    → Frame (with the world normals in its G-buffer)."""
    P = {**DEFAULTS, **(params or {})}
    t, aspect = P['TAN_HALF_FOV_Y'], w / h
    depth, scene, gbuf = [], [], []
    for y in range(h):
        dr, sr, gr = [], [], []
        for x in range(w):
            rx, ry = ((x + 0.5) / w * 2.0 - 1.0) * t * aspect, ((y + 0.5) / h * 2.0 - 1.0) * t      # the ray is (rx, ry, 1) * z
            hits = [(back_z, 'back')]
            if ry > 1e-6: hits.append((floor_y / ry, 'floor'))
            if rx < -1e-6: hits.append((left_x / rx, 'left'))
            z, what = min(hits)
            dr.append(P['DEPTH_NEAR'] / z - P['DEPTH_OFFSET'])
            if what == 'floor':
                sr.append(floor_colour(rx * z, z) if floor_colour else (lit if rx * z > lit_from_x else shade)); gr.append(oct_encode((0.0, 1.0, 0.0)))
            elif what == 'back': sr.append(shade); gr.append(oct_encode((0.0, 0.0, 1.0)))
            else: sr.append(shade); gr.append(oct_encode((1.0, 0.0, 0.0)))
        depth.append(dr); scene.append(sr); gbuf.append(gr)
    return Frame(w, h, depth, scene, gbuf, params)


IDENTITY_WV = ((1.0, 0.0, 0.0, 0.0), (0.0, 1.0, 0.0, 0.0), (0.0, 0.0, 1.0, 0.0))
