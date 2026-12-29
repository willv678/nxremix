"""Super Mario Odyssey 1.0.0 (0100000000010000): verified shadow-map size table.

Two independent world shadow maps in v0 main.patched.bin:
  1. `al::ShadowDirector::update` (0xa1df64..0xa1df6c) clamps `ShadowMapSize` at 2048 before calling
     `agl::sdw::ShadowMap::setSize` (0xbc0274). Replacing the clamp with `mov w8, #<size>; nop; nop`
     scales the main `D32F` directional shadow map (`shadow_map_depth`) and automatically keeps
     `agl::sdw::DepthShadowUnit::adjustTexelStable` / projection snapping in sync.
  2. `al::DepthShadowMapDirector::createDepthTexture` caller (0xa18088) runs in a loop for both
     world shadow maps (>= 512 px) and small actor/stage shadow maps (256 px). Redirecting it to a
     guarded stub in executable zero-padding at 0xbf1840 scales only maps with width >= 512.0f and
     leaves 256x256 actor shadow maps untouched, preventing DynamicTextureAllocator exhaustion.

Verified live via passdump on Darker Side of the Moon (1440p + 4096: both D32F `shadow_map_depth`
and R16 `DepthShadowMapDepthTex` rendered at 4096x4096, actor shadows stayed 256x256, 60.0 fps).
Offsets and words only: no game code or data here.
"""
SIZES = (39606640, 39606708)       # the second: rewritten by a newer nxnative, which starts the game's systems in order

# Guarded stub at 0xbf1840 (executable zero-padding after TEXT_END 0xbf1838):
#   ldr s0, [x1, #0x38]          ; width (float)
#   mov w8, #0x44000000          ; 512.0f
#   fmov s1, w8
#   fcmp s0, s1
#   b.lt +0x10                   ; keep small actor/stage maps (< 512) unchanged
#   mov w8, #<size>
#   ucvtf s0, w8
#   stp s0, s0, [x1, #0x38]
#   b 0xa18110                   ; tail-call DepthShadowMapDirector::createDepthTexture
_STOCK_STUB = '00' * 36
_STUB_2048 = '203840bd0880a8520101271e0020211e8b000054080081520001231e2000072d2c9af817'
_STUB_4096 = '203840bd0880a8520101271e0020211e8b000054080082520001231e2000072d2c9af817'

SHADOW = {
    0xa1df64: (
        'al::ShadowDirector::update ShadowMapSize clamp -> mov w8, #size; nop; nop',
        '1f012071e903153208b1891a',
        {
            '2048': '080081521f2003d51f2003d5',
            '4096': '080082521f2003d51f2003d5',
        },
    ),
    0xa18088: (
        'DepthShadowMapDirector::createDepthTexture call -> bl 0xbf1840 (guarded stub)',
        '22000094',
        {
            '2048': 'ee650794',
            '4096': 'ee650794',
        },
    ),
    0xbf1840: (
        'guarded >= 512.0f stub for DepthShadowMapDirector::createDepthTexture',
        _STOCK_STUB,
        {
            '2048': _STUB_2048,
            '4096': _STUB_4096,
        },
    ),
}

# Draw distance, found with core/scanner/cull_probe.py (names in the symbol table). `far` doubles both limits.
#   1. `al::FrustumRadar::calcFrustumArea` receives the scene's far clip distance in s1 (7000 by default, or a
#      stage area's `FarClipDistance`) and keeps it for every sphere and box test. `mov v8, v1` becomes
#      `fadd s8, s1, s1`. A negative distance still means "no limit".
#   2. `al::ModelLodCtrl::update` divides the camera distance by tan(40 deg) = 0.8391 before it picks a detail
#      level. Doubling that constant halves the distance every model sees. `GraphicsQualityInfo`'s own
#      LodDistanceScale (set to 1.0 at 0xa57fec) is no use: the stage settings overwrite it at 0xa581bc.
DRAW = {
    0x843878: ('al::FrustumRadar::calcFrustumArea far clip -> twice the distance', '281ca14e', {'far': '2828211e'}),
    0x1880908: ('al::ModelLodCtrl::update tan(40 deg) divisor -> twice the detail distance', '3bcf563f', {'far': '3bcfd63f'}),
}
GROUPS = {'shadow': SHADOW, 'draw': DRAW}

# Extra AglHeap / DynamicTextureAllocator headroom (bytes) needed for 4096x4096 world shadows
# (`DepthShadowMapDepthTex` R16 x3 ≈ 96 MiB + `shadow_map_depth` D32F ≈ 64 MiB + staging margin).
# Tools that scale binary pools (tools/nxremix.py) add these to the resolution tier's pool sizes
# (and to their containers `root_heap` / `os_heap`) so each size gets only what it needs.
POOL_HEADROOM = {
    # 2048: the same maps at a quarter of the size. Without this, 1080p + 2048 runs out of textures on the Dark Side
    # (`agl::utl::TextureDataEx::reset` on a null texture, main+0x792e90) although the smaller Cap Kingdom fits.
    '2048': {
        'agl_heap': 96 * (1 << 20),
        'dyn_tex':  80 * (1 << 20),
        'root_heap': 16 * (1 << 20),
        'os_heap':   16 * (1 << 20),
    },
    '4096': {
        # Cap Kingdom keeps one of its R16 maps (stock 512x512, so the stub enlarges it) in `SceneHeap`, not in the
        # texture pool: 0.5 MiB becomes 32. SceneHeap gets what root_heap has left; without this the level load aborts.
        'agl_heap': 320 * (1 << 20),
        'dyn_tex':  272 * (1 << 20),
        'root_heap': 64 * (1 << 20),
        'os_heap':   64 * (1 << 20),
    },
}


def word(data, off, stock):
    return data[off:off + len(stock) // 2].hex()


def state(data, table):
    """→ {offset: 'stock' | <choice> | None (unknown bytes)}."""
    if not table:
        return {'no sites yet': 'stock'}
    out = {}
    for off, (_, stock, choices) in table.items():
        w = word(data, off, stock)
        # Note: 0xa18088 uses the same `bl 0xbf1840` for both 2048 and 4096; resolve it from the stub bytes.
        if off == 0xa18088 and w == choices.get('2048') == choices.get('4096') and 0xbf1840 in table:
            stub_w = word(data, 0xbf1840, table[0xbf1840][1])
            out[off] = next((c for c, v in table[0xbf1840][2].items() if v == stub_w), None)
        else:
            out[off] = 'stock' if w == stock else next((c for c, v in choices.items() if v == w), None)
    return out


def plan(data, wanted):
    """wanted: {group: choice or 'stock'} → ([(offset, new bytes)], [problems]). Nothing is written here."""
    writes, problems = [], []
    if len(data) not in SIZES:
        problems.append(f'file is {len(data)} bytes, expected one of {SIZES}')
    for group, choice in wanted.items():
        table = GROUPS[group]
        if not table and choice != 'stock':
            problems.append('no shadow-map site is confirmed for this game yet (shadow_patches.py)')
            continue
        for off, st in state(data, table).items() if table else ():
            what, stock, choices = table[off]
            if st is None:
                problems.append(f'{off:#x} ({what}): unknown bytes {word(data, off, stock)}, expected {stock}')
                continue
            new = stock if choice == 'stock' else choices.get(choice)
            if new is None:
                problems.append(f'{off:#x}: no `{choice}` word in group {group}')
                continue
            if word(data, off, stock) != new:
                writes.append((off, bytes.fromhex(new)))
    return writes, problems
