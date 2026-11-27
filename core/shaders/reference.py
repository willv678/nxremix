"""Python reference of the math in core/shaders, for offline tests and calibration.

Mirrors agx_hdr.metal (same constants, same order of operations) and the Hable curve FE3H's
composite uses, so a tunable can be checked or solved for without running a game; and the parallax
occlusion mapping in env_pbr_sample.metal, so its view direction and ray march can be checked
against a camera that is known.
"""
import math

AGX_IN = ((0.842479062253094, 0.0423282422610123, 0.0423756549057051),     # columns, as in the .metal
          (0.0784335999999992, 0.878468636469772, 0.0784336),
          (0.0792237451477643, 0.0791661274605434, 0.879142973793104))
AGX_OUT = ((1.19687900512017, -0.0528968517574562, -0.0529716355144438),
           (-0.0980208811401368, 1.15190312990417, -0.0980434501171241),
           (-0.0990297440797205, -0.0989611768448433, 1.15107367264116))
MIN_EV, MAX_EV = -12.47393, 4.026069


def _mul(m, v): return tuple(sum(m[c][r] * v[c] for c in range(3)) for r in range(3))


def _sigmoid(x):
    x2 = x * x; x4 = x2 * x2
    return 15.5 * x4 * x2 - 40.14 * x4 * x + 31.96 * x4 - 6.868 * x2 * x + 0.4298 * x2 + 0.1191 * x - 0.00232


def agx(rgb, exposure=0.53, slope=1.0, power=1.10, saturation=1.15, peak=1.0):
    """Scene-linear HDR → linear display light (nxr_agx)."""
    v = _mul(AGX_IN, tuple(max(c * exposure, 0.0) for c in rgb))
    v = tuple(_sigmoid((min(max(math.log2(max(c, 1e-10)), MIN_EV), MAX_EV) - MIN_EV) / (MAX_EV - MIN_EV)) for c in v)
    v = tuple(max(c * slope, 0.0) ** power for c in v)
    luma = 0.2126 * v[0] + 0.7152 * v[1] + 0.0722 * v[2]
    v = _mul(AGX_OUT, tuple(luma + saturation * (c - luma) for c in v))
    return tuple(min(max(c, 0.0), 1.0) ** 2.2 * peak for c in v)


def hable(x, a=0.22, b=0.30, c=0.10, d=0.20, e=0.01, f=0.30):
    """The filmic curve in FE3H's composite (constants from its c1 bank: A 0.22, D*F 0.06, D*E 0.002, -E/F -0.0333)."""
    return (x * (a * x + c * b) + d * e) / (x * (a * x + b) + d * f) - e / f


def hable_display(x, white_point=11.2):
    """Hable with the usual white-point scale: what the stock composite writes for scene value x."""
    return hable(x) / hable(white_point)


def solve_exposure(target, grey=0.18, **look):
    """The NXR_AGX_EXPOSURE that maps scene `grey` to linear display value `target`."""
    lo, hi = 1e-3, 64.0
    for _ in range(60):
        mid = math.sqrt(lo * hi)
        if agx((grey,) * 3, exposure=mid, **look)[1] < target: lo = mid
        else: hi = mid
    return math.sqrt(lo * hi)


# ---- parallax occlusion mapping (env_pbr_sample.metal: nxr_env_pom) ---------------------------
# The same steps in the same order, on plain floats, so the geometry can be checked against a
# camera that is known: the shader itself only ever sees derivatives.

def pom_view(dx, dy, gw, aspect=1.0, min_cos=0.18):
    """Tangent-space view direction (x along +u, y along +v, z out of the surface) from screen derivatives.

    dx, dy: d(uv)/d(pixel x), d(uv)/d(pixel y); gw: the gradient of gl_FragCoord.w (1 / view depth) in pixels;
    aspect: texture height / width. → (vx, vy, cos) with vx² + vy² + cos² = 1, or None where the shader gives up."""
    ax, ay = (dx[0], dx[1] * aspect), (dy[0], dy[1] * aspect)
    k = max(abs(ax[0]), abs(ax[1]), abs(ay[0]), abs(ay[1]))
    det = dx[0] * dy[1] - dy[0] * dx[1]
    if not k > 0.0 or not abs(det) > 0.0: return None
    ax, ay = (ax[0] / k, ax[1] / k), (ay[0] / k, ay[1] / k)
    m00, m01, m11 = ax[0] * ax[0] + ay[0] * ay[0], ax[0] * ax[1] + ay[0] * ay[1], ax[1] * ax[1] + ay[1] * ay[1]
    mean = 0.5 * (m00 + m11)
    spread = math.sqrt(max(mean * mean - (m00 * m11 - m01 * m01), 0.0))
    l1, l2 = mean + spread, max(mean - spread, 0.0)
    cos_t = min(max(math.sqrt(l2 / l1), min_cos), 1.0)
    e = (l1 - m11, m01) if m00 >= m11 else (m01, l1 - m00)
    el = math.hypot(*e)
    e = (e[0] / el, e[1] / el) if el > 0.0 else (1.0, 0.0)
    toward = e[0] * (ax[0] * gw[0] + ay[0] * gw[1]) + e[1] * (ax[1] * gw[0] + ay[1] * gw[1])
    s = math.sqrt(1.0 - cos_t * cos_t) * (1.0 if toward > 0.0 else -1.0 if toward < 0.0 else 0.0)
    return e[0] * s, e[1] * s, cos_t


def _sub(a, b): return tuple(x - y for x, y in zip(a, b))
def _scale(a, k): return tuple(x * k for x in a)
def _dot(a, b): return sum(x * y for x, y in zip(a, b))
def _cross(a, b): return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def pom_to_uv(d, pu, pv):
    """A vector in the surface's plane → its uv coordinates through the tangent frame pu = dP/du, pv = dP/dv."""
    uu, uv, vv = _dot(pu, pu), _dot(pu, pv), _dot(pv, pv)
    g = uu * vv - uv * uv
    b = (_dot(pu, d), _dot(pv, d))
    return ((vv * b[0] - uv * b[1]) / g, (uu * b[1] - uv * b[0]) / g) if g > 0.0 else (0.0, 0.0)


def pom_view_exact(frag, gw, dx, dy, viewport=(3840, 2160), tan_half_fov_y=0.4142, min_cos=0.18, scale=0.035, light=None, max_reach=1.5):
    """nxr_env_pom's NXR_POM_VIEW_EXACT path: the uv the ray travels over the full depth, from the pixel's own ray.

    frag: gl_FragCoord (x, y, w), w = 1 / view depth; gw: the gradient of w in pixels; dx, dy: d(uv)/d(pixel x / y);
    light: view-space direction towards the light (GL view space: x right, y up, the eye looks down -z), or None.
    → {'span', 'cos' (unclamped cos of the view angle), 'cos_c', 'lspan', 'lz', 'normal', 'pu', 'pv'} or None where the shader gives up."""
    det = dx[0] * dy[1] - dy[0] * dx[1]
    if not abs(det) > 0.0: return None
    pa = 2.0 * tan_half_fov_y / viewport[1]
    c = (frag[0] - 0.5 * viewport[0], frag[1] - 0.5 * viewport[1])
    r = (pa * c[0], -pa * c[1], -1.0)
    w = frag[2]
    if not w > 0.0: return None
    ex = _sub((pa, 0.0, 0.0), _scale(r, gw[0] / w))
    ey = _sub((0.0, -pa, 0.0), _scale(r, gw[1] / w))
    pu = _scale(_sub(_scale(ex, dy[1]), _scale(ey, dx[1])), 1.0 / det)
    pv = _scale(_sub(_scale(ey, dx[0]), _scale(ex, dy[0])), 1.0 / det)
    v = _scale(r, -1.0 / math.sqrt(_dot(r, r)))
    n = _cross(ex, ey)
    nl, pul = math.sqrt(_dot(n, n)), math.sqrt(_dot(pu, pu))
    if not nl > 0.0 or not pul > 0.0: return None
    n = _scale(n, (-1.0 if _dot(n, v) < 0.0 else 1.0) / nl)
    cos_v = min(max(_dot(n, v), 0.0), 1.0)
    vt = _sub(v, _scale(n, _dot(n, v)))
    vtl = math.sqrt(_dot(vt, vt))
    cos_c = min(max(cos_v, min_cos), 1.0)
    reach = min(math.sqrt(1.0 - cos_c * cos_c) / cos_c, max_reach)
    depth = scale * pul
    span = pom_to_uv(_scale(vt, -reach * depth / vtl), pu, pv) if vtl > 1e-7 else (0.0, 0.0)
    lspan, lz = None, 0.0
    if light is not None:
        lz = _dot(light, n)
        lspan = pom_to_uv(_scale(_sub(light, _scale(n, lz)), depth / max(lz, 0.2)), pu, pv) if lz > 0.0 else (0.0, 0.0)
    return {'span': span, 'cos': cos_v, 'cos_c': cos_c, 'lspan': lspan, 'lz': lz, 'normal': n, 'pu': pu, 'pv': pv}


def _smoothstep(e0, e1, x):
    t = min(max((x - e0) / (e1 - e0), 0.0), 1.0)
    return t * t * (3.0 - 2.0 * t)


def pom_fade(cos_v, dx, dy, size, fade_cos=(0.15, 0.45), fade_lod=(2.0, 4.0)):
    """The relief's fade: towards grazing views and with the height map's mip level (size: its width, height)."""
    tx, ty = (dx[0] * size[0], dx[1] * size[1]), (dy[0] * size[0], dy[1] * size[1])
    lod = 0.5 * math.log2(max(_dot(tx, tx), _dot(ty, ty), 1e-12))
    return _smoothstep(*fade_cos, cos_v) * (1.0 - _smoothstep(*fade_lod, lod))


def pom_lod(frag_w, lod=(6.0, 12.0, 18.0), units_per_m=100.0, shadow_end=None):
    """The distance LOD of nxr_env_pom for gl_FragCoord.w (1 / view depth in world units; FE3H: centimetres).
    → None past the far distance (no parallax at all), else {'dist': metres, 't': 0..1 from near to mid (layers fall to
    NXR_POM_LOD_LAYERS), 'relief': the fade from mid to far, 'shadow': self-shadow's factor (near to shadow_end, default mid)}."""
    near, mid, far = lod
    dist = 1.0 / (frag_w * units_per_m) if frag_w > 0.0 else 0.0
    if far > 0.0 and dist >= far: return None
    if not far > 0.0: return {'dist': dist, 't': 0.0, 'relief': 1.0, 'shadow': 1.0}
    end = mid if shadow_end is None else shadow_end
    return {'dist': dist, 't': min(max((dist - near) / max(mid - near, 1e-4), 0.0), 1.0),
            'relief': 1.0 - _smoothstep(mid, max(far, mid + 1e-4), dist), 'shadow': 1.0 - _smoothstep(near, max(end, near + 1e-4), dist)}


def pom_layers(cos_t, steps=16, lod_t=0.0, lod_layers=4):
    most = min(max(float(steps), 2.0), 32.0)
    n = math.ceil(most + (max(most * 0.5, 2.0) - most) * cos_t)
    return max(math.floor(n + (min(n, lod_layers) - n) * lod_t + 0.5), 2)


def pom_trace(height, uv, view, scale=0.035, steps=16, refine=2, aspect=1.0,
              shadow_strength=0.35, shadow_steps=4, shadow_soft=0.25, light=(-0.42, -0.42, 0.80), exact=None, fade=1.0):
    """March the ray. height(u, v) → 0..1 (1 = top). view: pom_view's result (vx, vy, cos), or None with
    exact: pom_view_exact's result (its spans replace the ones made from view and light). fade: pom_fade's result.
    → {'duv': uv offset, 'hit': depth 0..1 where the ray meets the surface, 'shadow': factor, 'samples': height lookups}."""
    n = [0]

    def depth(p):
        n[0] += 1
        return 1.0 - height(*p)
    if exact is not None:
        span, cos_t = exact['span'], exact['cos_c']
    else:
        vx, vy, cos_t = view
        span = (-(vx / cos_t) * scale, -(vy / cos_t) * scale / aspect)
    span = (span[0] * fade, span[1] * fade)

    def at(t): return uv[0] + span[0] * t, uv[1] + span[1] * t
    layer = 1.0 / pom_layers(cos_t, steps)
    t, d = 0.0, depth(uv)
    t0, d0 = 0.0, d
    for _ in range(32):
        if not (t < d and t < 1.0): break
        t0, d0 = t, d
        t = min(t + layer, 1.0)
        d = depth(at(t))
    for _ in range(refine):
        tm = 0.5 * (t0 + t)
        dm = depth(at(tm))
        if tm >= dm: t, d = tm, dm
        else: t0, d0 = tm, dm
    above, under = max(d0 - t0, 0.0), max(t - d, 0.0)
    hit = t0 + (t - t0) * above / (above + under) if above + under > 1e-6 else t
    duv = (span[0] * hit, span[1] * hit)
    shadow = 1.0
    if exact is not None and exact['lspan'] is not None: lspan, lz = exact['lspan'], exact['lz']
    else:
        ln = math.sqrt(sum(c * c for c in light))
        lx, ly, lz = (c / ln for c in light)
        lspan = (lx / max(lz, 0.2) * scale, ly / max(lz, 0.2) * scale / aspect)
    if shadow_strength > 0.0 and hit > 0.0 and lz > 0.0:
        lspan = (lspan[0] * fade, lspan[1] * fade)
        occ = 0.0
        for i in range(1, shadow_steps + 1):
            f = i / shadow_steps
            rd = hit * (1.0 - f)
            sd = depth((uv[0] + duv[0] + lspan[0] * (hit - rd), uv[1] + duv[1] + lspan[1] * (hit - rd)))
            occ = max(occ, (rd - sd) * (1.0 - 0.5 * f))
        shadow = 1.0 - fade * shadow_strength * min(max(occ / shadow_soft, 0.0), 1.0)
    return {'duv': duv, 'hit': hit, 'shadow': shadow, 'samples': n[0]}


def pom_pixels(duv, dx, dy):
    """The uv offset as a pixel offset (the inverse of [dx dy]): what nxr_pom_shift carries to another uv set."""
    det = dx[0] * dy[1] - dy[0] * dx[1]
    return (dy[1] * duv[0] - dy[0] * duv[1]) / det, (dx[0] * duv[1] - dx[1] * duv[0]) / det
