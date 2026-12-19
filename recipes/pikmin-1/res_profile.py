"""Pikmin 1 (0100AA80194B0000): verified Vulkan/Hagi resolution profile (1080p <-> 1440p)."""
from core.res_scaler.patcher import Profile, Site
from core.res_scaler.tiers import MB, MemoryModel

BASE = (1920, 1080)

MEMORY = MemoryModel(
    base=BASE,
    ref=(2560, 1440),
    stock={},
    ref_growth={},
    containers={},
    step=16 * MB,
    app_pool_stock_mb=3285,
    app_pool_headroom_mb=0,
    app_pool_step_mb=256,
    app_pool_verified_mb={(1920, 1080): 3285, (2560, 1440): 3285},
)

GROUPS = {
    'res': 'Vulkan/Hagi render targets, output clamp, and viewport dimensions',
}

SITES = (
    Site('res', 0x1cd160, 'pair_lo', 0xd280f008, (8, 'w'), 'docked RT width (mov x8, #w)'),
    Site('res', 0x1cd164, 'pair_hi', 0xf2c08708, (8, 'h'), 'docked RT height (movk x8, #h, lsl #32)'),
    Site('res', 0x1dec78, 'pair_lo', 0xd280f008, (8, 'w'), 'docked RT2 width (mov x8, #w)'),
    Site('res', 0x1dec7c, 'pair_hi', 0xf2c08708, (8, 'h'), 'docked RT2 height (movk x8, #h, lsl #32)'),
    Site('res', 0x2d6f14, 'pair_lo', 0xd280f009, (9, 'w'), 'output/RT width (mov x9, #w)'),
    Site('res', 0x2d6f18, 'pair_hi', 0xf2c08709, (9, 'h'), 'output/RT height (movk x9, #h, lsl #32)'),
    Site('res', 0x155d68, 'mov32', 0x5280f00a, (10, 'w'), 'output clamp max W'),
    Site('res', 0x155d80, 'mov32', 0x5280870b, (11, 'h'), 'output clamp max H'),
    Site('res', 0x1cd698, 'mov32', 0x5280f004, (4, 'w'), 'RT create W'),
    Site('res', 0x1cd690, 'mov32', 0x52808705, (5, 'h'), 'RT create H'),
    Site('res', 0x2d73b4, 'mov32', 0x5280f001, (1, 'w'), 'viewport W'),
    Site('res', 0x2d73ac, 'mov32', 0x52808702, (2, 'h'), 'viewport H'),
)

PROFILE = Profile(
    name='Pikmin 1 1.0.0 main.patched.bin',
    file_size=7793988,
    memory=MEMORY,
    sites=SITES,
    groups=GROUPS,
    default_groups=('res',),
)
