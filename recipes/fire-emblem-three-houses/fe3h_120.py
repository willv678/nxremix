"""Fire Emblem: Three Houses 1.2.0 (010055D009F78000), nxnative's `main.patched.bin`.

Offsets are the same in the decompressed `main` and in `main.patched.bin` (build 89048449...). The
profile holds offsets and 4- or 8-byte words only. How each site was found: docs/res4k.md (res,
pools; Track 1, run live at 3840x2160) and playbooks/viewport_2d_scaling.md (output, ui2d, text;
found offline, not yet run).

The resolution patcher's profile for this game: core/res_scaler/games/__init__.py loads this file by path.
"""
import importlib.util
from pathlib import Path

from core.res_scaler.patcher import Profile, Site
from core.res_scaler.tiers import MB, MemoryModel

_spec = importlib.util.spec_from_file_location('fe3h_screen_16x10', Path(__file__).with_name('screen_16x10.py'))
_code = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(_code)

BASE = (1920, 1080)

MEMORY = MemoryModel(
    base=BASE,
    ref=(3840, 2160),
    stock={'pool_a': 0x13600000, 'pool_b': 0x60800000, 'main_heap': 0x8c800000, 'region1': 0x8ce00000},
    ref_growth={'pool_a': 256 * MB, 'pool_b': 1024 * MB},              # docs/res4k.md, run fix11
    containers={'main_heap': ('pool_a', 'pool_b'), 'region1': ('pool_a', 'pool_b')},
    step=16 * MB,
    app_pool_stock_mb=3285,                                            # the profile's app_pool 0xCD500000
    app_pool_headroom_mb=256,
    app_pool_step_mb=256,
    app_pool_verified_mb={(3840, 2160): 6144, (2560, 1440): 4096,
                          (3200, 1800): 6144,                  # 1800p: the computed 4352 crashed at init (main+0xa9ccf0), 6144 runs (docs/phase3.md)
                          **{(w, w * 10 // 16): 6144 for w in (1920, 2048, 2560, 3200)}, (3840, 2400): 7168,   # 16:10, each in a battle; 4K with 6144 crashed on loading a save (main+0x5b0320)
                          (2048, 1152): 3840},                 # 1152p: run live in Courtyard walk benchmark with DM_APP_POOL_MB=3840
)

GROUPS = {
    'shape': '16:10: menus laid out on 1920x1200, the camera as wide as before with more above and below, movies between black bars',
    'res': 'the game\'s own render size: resolution ladder entry 0, docked display size, render target row 4, swap chain',
    'pools': 'GPU pools A and B, the main heap that holds them and its memory region, grown with the pixel count',
    'output': 'per-render-mode output size (modes 0 and 4) and its start value: the movie rectangle and the window crop',
    'ui2d': 'the 2D layer\'s scale: divide by the fixed 1920x1080 design size instead of ladder entry 0',
    'text': 'optional: pixel-space text scale taken from display width / 1920 instead of the fixed 1.0 (docked) or 2/3 (handheld)',
}

SITES = (
    # res: what Track 1 patched for 4K, here for any size
    Site('res', 0x1a2f750, 'u32', 0x780, 'w', 'resolution ladder entry 0, width'),
    Site('res', 0x1a2f754, 'u32', 0x438, 'h', 'resolution ladder entry 0, height'),
    Site('res', 0xcb9f50, 'u32', 0x780, 'w', 'docked display width'),
    Site('res', 0xcb9f54, 'u32', 0x438, 'h', 'docked display height'),
    Site('res', 0x4c94e4, 'mov32', 0x32190ff0, (16, 'w'), 'render target table row 4 width: mov w16,#W'),
    Site('res', 0x4c94e8, 'mov32', 0x52808700, (0, 'h'), 'render target table row 4 height: mov w0,#H'),
    Site('res', 0x4c8978, 'pair_lo', 0xb2190fe8, (8, 'w'), 'swap chain size: mov x8,#W (low half of W | H<<32)'),
    Site('res', 0x4c897c, 'pair_hi', 0xf2c08708, (8, 'h'), 'swap chain size: movk x8,#H,lsl #32'),
    # pools: four linked sizes. The pools are carved from the main heap, the heap from region 1.
    Site('pools', 0x4c880c, 'size32', 0x52a26c08, (8, 'pool_a'), 'GPU pool A (render targets, buffers): mov w8,#size'),
    Site('pools', 0x4c882c, 'size32', 0x52ac1008, (8, 'pool_b'), 'GPU pool B (textures, targets): mov w8,#size'),
    Site('pools', 0x50d844, 'size32', 0x52b19015, (21, 'main_heap'), 'main heap that holds both pools: mov w21,#size'),
    Site('pools', 0x1a38fb8, 'u64', 0x8ce00000, 'region1', 'memory region 1 that holds the main heap'),
    # output: the size the render thread crops the window to and draws the movie frame at
    Site('output', 0xd13e00, 'u32', 0x780, 'w', 'render mode 0 (1080p docked) output width'),
    Site('output', 0xd13e20, 'u32', 0x438, 'h', 'render mode 0 (1080p docked) output height'),
    Site('output', 0xd13e10, 'u32', 0x780, 'w', 'render mode 4 (1080p, interval 1) output width'),
    Site('output', 0xd13e30, 'u32', 0x438, 'h', 'render mode 4 (1080p, interval 1) output height'),
    Site('output', 0x4c86c4, 'pair_lo', 0xb2190fe8, (8, 'w'), 'output size start value (device +0x2240): mov x8,#W'),
    Site('output', 0x4c86c8, 'pair_hi', 0xf2c08708, (8, 'h'), 'output size start value (device +0x2244): movk x8,#H,lsl #32'),
    # ui2d: 2D scale = ladder[stage] / design size. Stock divides by ladder entry 0, which `res` rewrites.
    # Ladder entry 7 is {1920, 540} (two-view) and is not touched, so it supplies 1920 and half of 1080.
    Site('ui2d', 0x4b4aa4, 'fixed', 0x2d400d42, 0x2d470d42, '2D stage divisor: ldp s2,s3,[x10] -> ldp s2,s3,[x10,#0x38] (ladder entry 7 = 1920, 540)'),
    Site('ui2d', 0x4b4ab8, 'fixed', 0x7e21d821, 0x7f3fe421, '2D stage height: ucvtf s1,s1 -> ucvtf s1,s1,#1 (half the height over 540 = height over 1080)'),
    Site('ui2d', 0x4bfa74, 'fixed', 0x321d0bea, 0xb9403d2a, '3D pass divisor: mov w10,#0x38 -> ldr w10,[x9,#0x3c] (540)'),
    Site('ui2d', 0x4bfa7c, 'fixed', 0x9a8a83e8, 0x1a9f97e8, '3D pass divisor: csel x8,xzr,x10,hi -> cset w8,hi (1 = one view)'),
    Site('ui2d', 0x4bfa80, 'fixed', 0x8b080128, 0x1ac8214a, '3D pass divisor: add x8,x9,x8 -> lsl w10,w10,w8 (1080 for one view, 540 for two)'),
    Site('ui2d', 0x4bfa88, 'fixed', 0x2d400d02, 0xbd403922, '3D pass divisor: ldp s2,s3,[x8] -> ldr s2,[x9,#0x38] (1920)'),
    Site('ui2d', 0x4bfaa8, 'fixed', 0x7e21d863, 0x1e230143, '3D pass divisor: ucvtf s3,s3 -> ucvtf s3,w10'),
    # text: opt-in
    Site('text', 0x389a50, 'fixed', 0x9406c748, 0x9406c74c, 'text scale: bl 0x53b770 (handheld flag) -> bl 0x53b780 (display width / 1920)'),
    Site('text', 0x389a54, 'fixed', 0xd0004968, 0x14000007, 'text scale: adrp x8 -> b 0x389a70 (skip the 1.0 / 0.667 choice)'),
)

SITES += (
    # shape: only for a 16:10 target
    Site('shape', 0xcb801c, 'f32_aspect', 0x3fe38e39, 'wh', 'the shape the 3D cameras are made for'),
    Site('shape', 0x1a2f78c, 'fixed', 0x21c, 0x258, 'design height of the menus over 2 (ladder entry 7): 540 -> 600'),
    Site('shape', 0x4b48c4, 'mov64_hi', 0xf9000bff, (8, 'bar'), 'movie rectangle, top'),
    Site('shape', 0x4b48c8, 'mov64', 0xb9624288, (9, 'w'), 'movie rectangle, width'),
    Site('shape', 0x4b48cc, 'pair_hi', 0xb9001be8, (9, 'bar_end'), 'movie rectangle, bottom'),
    Site('shape', 0x4b48d0, 'fixed', 0xb9624688, 0xa90127e8, 'movie rectangle: store it'),
    Site('shape', 0x4b48e8, 'fixed', 0xb9001fe8, 0xd503201f, 'movie rectangle: keep it'),
    *(Site('shape', a, 'code', was, words, 'screen_16x10.s') for a, was, words in _code.CODE),
)

PROFILE = Profile(
    name='FE3H 1.2.0 main.patched.bin',
    file_size=35778496,
    memory=MEMORY,
    sites=SITES,
    groups=GROUPS,
    default_groups=('res', 'pools', 'output', 'ui2d'),
    fixed_groups=frozenset({'ui2d', 'text'}),
    shape_group='shape',
)
