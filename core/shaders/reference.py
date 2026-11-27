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


def pom_layers(cos_t, steps=16):
    most = min(max(float(steps), 2.0), 32.0)
    return math.ceil(most + (max(most * 0.5, 2.0) - most) * cos_t)


def pom_trace(height, uv, view, scale=0.035, steps=16, refine=2, aspect=1.0,
              shadow_strength=0.35, shadow_steps=4, shadow_soft=0.25, light=(-0.42, -0.42, 0.80)):
    """March the ray. height(u, v) → 0..1 (1 = top). view: pom_view's result.
    → {'duv': uv offset, 'hit': depth 0..1 where the ray meets the surface, 'shadow': factor, 'samples': height lookups}."""
    n = [0]

    def depth(p):
        n[0] += 1
        return 1.0 - height(*p)
    vx, vy, cos_t = view
    span = (-(vx / cos_t) * scale, -(vy / cos_t) * scale / aspect)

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
    if shadow_strength > 0.0 and hit > 0.0:
        ln = math.sqrt(sum(c * c for c in light))
        lx, ly, lz = (c / ln for c in light)
        lspan = (lx / max(lz, 0.2) * scale, ly / max(lz, 0.2) * scale / aspect)
        occ = 0.0
        for i in range(1, shadow_steps + 1):
            f = i / shadow_steps
            rd = hit * (1.0 - f)
            sd = depth((uv[0] + duv[0] + lspan[0] * (hit - rd), uv[1] + duv[1] + lspan[1] * (hit - rd)))
            occ = max(occ, (rd - sd) * (1.0 - 0.5 * f))
        shadow = 1.0 - shadow_strength * min(max(occ / shadow_soft, 0.0), 1.0)
    return {'duv': duv, 'hit': hit, 'shadow': shadow, 'samples': n[0]}


def pom_pixels(duv, dx, dy):
    """The uv offset as a pixel offset (the inverse of [dx dy]): what nxr_pom_shift carries to another uv set."""
    det = dx[0] * dy[1] - dy[0] * dx[1]
    return (dy[1] * duv[0] - dy[0] * duv[1]) / det, (dx[0] * duv[1] - dx[1] * duv[0]) / det
