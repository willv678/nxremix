"""Python reference of the colour math in core/shaders, for offline tests and calibration.

Mirrors agx_hdr.metal (same constants, same order of operations) and the Hable curve FE3H's
composite uses, so a tunable can be checked or solved for without running a game.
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
