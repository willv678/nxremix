"""Resolution tiers and the memory each one needs.

A game profile gives the stock sizes and one measured point above stock (for FE3H: the 3840x2160
sizes Track 1 ran live). Render-target memory grows with the pixel count and everything else in the
pools (models, textures, buffers) does not, so a tier between the two gets the same share of the
measured growth as it has of the extra pixels, rounded up.
"""
from __future__ import annotations
from dataclasses import dataclass

MB = 1 << 20
NAMED = {'1080p': (1920, 1080), '1152p': (2048, 1152), '1440p': (2560, 1440), '1800p': (3200, 1800), '2160p': (3840, 2160), '4k': (3840, 2160)}
NAMED_ULTRAWIDE = {
    '1920x1200': (1920, 1200),
    '2560x1600': (2560, 1600),
    '2560x1080': (2560, 1080),
    'uw1080p':   (2560, 1080),
    '3440x1440': (3440, 1440),
    'uw1440p':   (3440, 1440),
    '5120x1440': (5120, 1440),
    'suw1440p':  (5120, 1440),
    '5120x2160': (5120, 2160),
    'uw2160p':   (5120, 2160),
}
ALL_NAMED = {**NAMED, **NAMED_ULTRAWIDE}


def tall(w: int, h: int) -> tuple[int, int]:
    """The 16:10 size as wide as a 16:9 one"""
    return w, w * 10 // 16


def is_tall(w: int, h: int) -> bool: return w * 10 == h * 16


def parse_resolution(text: str, allow_aspect: bool = False) -> tuple[int, int]:
    """'1440p', '4k' or '2560x1440' (plus ultrawide aliases when allow_aspect=True) → (width, height)."""
    t = text.strip().lower()
    table = ALL_NAMED if allow_aspect else NAMED
    if t in table: return table[t]
    try:
        w, h = (int(v) for v in t.split('x'))
    except ValueError:
        raise ValueError(f'resolution `{text}`: use a tier ({", ".join(table)}) or WIDTHxHEIGHT') from None
    return w, h


@dataclass(frozen=True)
class MemoryModel:
    """Stock sizes, and how far each pool was raised at the one resolution that was run live."""
    base: tuple[int, int]            # the game's own docked size
    ref: tuple[int, int]             # the measured resolution
    stock: dict                      # name → bytes at `base`
    ref_growth: dict                 # pool name → bytes added at `ref`
    containers: dict                 # name → the pools it holds: it grows by their sum, and by its own `ref_growth` if it has one
    step: int                        # round each pool's growth up to this
    app_pool_stock_mb: int           # the host profile's application pool
    app_pool_headroom_mb: int        # slack on top of the growth
    app_pool_step_mb: int
    app_pool_verified_mb: dict       # (w, h) → a DM_APP_POOL_MB value that was run live


@dataclass(frozen=True)
class MemoryPlan:
    sizes: dict                      # name → bytes
    growth_mb: int                   # total added to the outermost container
    app_pool_mb: int | None          # DM_APP_POOL_MB to start with; None = leave the switch unset
    app_pool_floor_mb: int | None    # stock pool + growth + headroom, rounded up
    app_pool_verified: bool          # app_pool_mb is a value that was run live


def validate(w: int, h: int, base: tuple[int, int], allow_aspect: bool = False) -> None:
    """Validate target dimensions: 16:9 strict by default, or arbitrary landscape/16:10/ultrawide when allow_aspect=True."""
    if (w, h) == tuple(base): return                                    # the game's own size is always fine (900 lines are not a multiple of 8)
    if not allow_aspect:
        if w * 9 != h * 16: raise ValueError(f'{w}x{h} is not 16:9')
        if w % 64 or h % 36: raise ValueError(f'{w}x{h}: width must be a multiple of 64 (height of 36) so half and quarter targets stay whole')
    else:
        if w <= 0 or h <= 0: raise ValueError(f'{w}x{h}: dimensions must be positive')
        aspect = w / h
        if not (1.25 <= aspect <= 3.6): raise ValueError(f'{w}x{h}: aspect ratio {aspect:.3f} outside supported range 1.25..3.60')
        if w % 8 or h % 8: raise ValueError(f'{w}x{h}: width and height must be multiples of 8 for GPU targets')
    if w * h < base[0] * base[1] if allow_aspect else w < base[0]:
        raise ValueError(f'{w}x{h} is below the stock {base[0]}x{base[1]}: the pools are not sized for less')
    if w > 0xffff or h > 0xffff: raise ValueError(f'{w}x{h} does not fit the 16-bit immediates')


def memory_plan(model: MemoryModel, w: int, h: int, allow_aspect: bool = False) -> MemoryPlan:
    validate(w, h, model.base, allow_aspect=allow_aspect)
    base_px, ref_px, px = model.base[0] * model.base[1], model.ref[0] * model.ref[1], w * h
    sizes, growth = dict(model.stock), {}
    for name, at_ref in model.ref_growth.items():
        exact = -(-at_ref * (px - base_px) // (ref_px - base_px))      # ceiling of the pixel-proportional share
        growth[name] = -(-exact // model.step) * model.step
        sizes[name] = model.stock[name] + growth[name]
    for name, held in model.containers.items():
        sizes[name] = model.stock[name] + growth.get(name, 0) + sum(growth[p] for p in held)
    # A container's own growth is for what else it holds. Containers sit in each other, so it counts once
    own = max((growth.get(n, 0) for n in model.containers), default=0)
    total_mb = -(-(sum(v for n, v in growth.items() if n not in model.containers) + own) // MB)
    for name, size in sizes.items():
        if size > 0xffff0000: raise ValueError(f'{w}x{h}: `{name}` would be {size:#x}, past the 32-bit size the game loads')
    if (w, h) == model.base: return MemoryPlan(sizes, 0, None, None, True)
    floor = model.app_pool_stock_mb + total_mb + model.app_pool_headroom_mb
    floor = -(-floor // model.app_pool_step_mb) * model.app_pool_step_mb
    verified = model.app_pool_verified_mb.get((w, h))
    return MemoryPlan(sizes, total_mb, verified or floor, floor, verified is not None)
