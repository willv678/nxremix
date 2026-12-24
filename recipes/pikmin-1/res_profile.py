"""Pikmin 1 (0100AA80194B0000): Vulkan/Hagi resolution profile, run live at 1440p and 4K.

Output: the size of the final targets, the compares next to them, and the output clamp (18 words).
World: Nintendo's GameCube emulator draws the 3D scene into its own buffer, 640x528 times `Upscale` in
RomFS `hagi.config` (3 docked, 2 handheld), and enlarges it to the output. The buffer is allocated for 3,
and the game cuts the number to 3 as it starts: the last word stops that. The 8 before it allocate it for the output's width; `nxremix.py run` serves a hagi.config with the same number.
"""
from core.res_scaler.patcher import Profile, Site
from core.res_scaler.tiers import MB, MemoryModel

BASE = (1920, 1080)

MEMORY = MemoryModel(
    base=BASE,
    ref=(3840, 2160),
    stock={},
    ref_growth={},
    containers={},
    step=16 * MB,
    app_pool_stock_mb=3285,
    app_pool_headroom_mb=0,
    app_pool_step_mb=256,
    app_pool_verified_mb={(1920, 1080): 3285, (2560, 1440): 3285, (3840, 2160): 3285},   # nothing grows: 4K ran in the stock pool
)

GROUPS = {
    'res': 'Vulkan/Hagi render targets, output clamp, and viewport dimensions',
}

SITES = (
    Site('res', 0x1cd160, 'pair_lo', 0xd280f008, (8, 'w'), 'docked RT width (mov x8, #w)'),
    Site('res', 0x1cd164, 'pair_hi', 0xf2c08708, (8, 'h'), 'docked RT height (movk x8, #h, lsl #32)'),
    Site('res', 0x1cd170, 'cmp32', 0x711e011f, (8, 'w'), 'docked RT: compare W'),
    Site('res', 0x1cd17c, 'cmp32', 0x7110e11f, (8, 'h'), 'docked RT: compare H'),
    Site('res', 0x1dec78, 'pair_lo', 0xd280f008, (8, 'w'), 'docked RT2 width (mov x8, #w)'),
    Site('res', 0x1dec7c, 'pair_hi', 0xf2c08708, (8, 'h'), 'docked RT2 height (movk x8, #h, lsl #32)'),
    Site('res', 0x1dec88, 'cmp32', 0x711e011f, (8, 'w'), 'docked RT2: compare W'),
    Site('res', 0x1dec94, 'cmp32', 0x7110e11f, (8, 'h'), 'docked RT2: compare H'),
    Site('res', 0x2d6f14, 'pair_lo', 0xd280f009, (9, 'w'), 'output/RT width (mov x9, #w)'),
    Site('res', 0x2d6f18, 'pair_hi', 0xf2c08709, (9, 'h'), 'output/RT height (movk x9, #h, lsl #32)'),
    Site('res', 0x155d60, 'cmp32', 0x711e011f, (8, 'w'), 'output clamp: compare W'),
    Site('res', 0x155d68, 'mov32', 0x5280f00a, (10, 'w'), 'output clamp max W'),
    Site('res', 0x155d7c, 'cmp32', 0x7110e13f, (9, 'h'), 'output clamp: compare H'),
    Site('res', 0x155d80, 'mov32', 0x5280870b, (11, 'h'), 'output clamp max H'),
    Site('res', 0x1cd698, 'mov32', 0x5280f004, (4, 'w'), 'RT create W'),
    Site('res', 0x1cd690, 'mov32', 0x52808705, (5, 'h'), 'RT create H'),
    Site('res', 0x2d73b4, 'mov32', 0x5280f001, (1, 'w'), 'viewport W'),
    Site('res', 0x2d73ac, 'mov32', 0x52808702, (2, 'h'), 'viewport H'),
    Site('res', 0x1bed4c, 'mov32', 0x5280f002, (2, 'gc_w'), 'world buffer W'),
    Site('res', 0x1bed44, 'mov32', 0x5280c603, (3, 'gc_h'), 'world buffer H'),
    Site('res', 0x2e4294, 'mov32', 0x5280f001, (1, 'gc_w'), 'world colour and depth W'),
    Site('res', 0x2e4290, 'mov32', 0x5280c602, (2, 'gc_h'), 'world colour and depth H'),
    Site('res', 0x1c5e38, 'mov32', 0x5280f004, (4, 'gc_w'), 'world scissor W'),
    Site('res', 0x1c5e3c, 'mov32', 0x5280c605, (5, 'gc_h'), 'world scissor H'),
    Site('res', 0x1c5e0c, 'mov_f32', 0x52a89e08, (8, 'gc_w'), 'world viewport W'),
    Site('res', 0x1c5e14, 'mov_f32', 0x52a898c8, (8, 'gc_h'), 'world viewport H'),
    Site('res', 0x2e3cf0, 'fixed', 0x1a983109, 0x2a0803e9, 'the scale from hagi.config, no longer cut to 3 (csel w9, w8, #3 -> mov w9, w8)'),
)

PROFILE = Profile(
    name='Pikmin 1 1.0.0 main.patched.bin',
    file_size=7793988,
    memory=MEMORY,
    sites=SITES,
    groups=GROUPS,
    default_groups=('res',),
)
