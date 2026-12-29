"""Super Mario Odyssey 1.0.0 (0100000000010000): verified resolution profile for v0 main.patched.bin.

Confirmed live via passdump on Cap Kingdom and Darker Side of the Moon (1080p, 1440p, and 4K):
  - `boot`: nop `nn::oe::EnableGamePlayRecording` in `nninitStartup` (required for v0 / nnSdk-3_5_1)
  - `unclamp`: nop both `csel` clamps in `al::GraphicsQualityInfo::calcRenderResolution`
  - `res`: docked render size in `initAgl` caller and `sead::GraphicsNvn::setWindowCrop`
  - `pools`: pixel-proportional growth of `AglHeap`, `DynamicTextureAllocator`, `RootHeap`, and `SetMemoryHeapSize`

Note: 1440p and 4K exceed nxnative's stock SMO `app_pool` (0xCD500000, 3285 MiB). Build a 6 GiB
`dmhost` using nxnative's `DM_GAMES_DIR` + `DM_GAMES_FIRST=1` override (see README.md).
Offsets and words only: no game code or data here.
"""
from core.res_scaler.patcher import Profile, Site
from core.res_scaler.tiers import MB, MemoryModel

BASE = (1600, 900)

MEMORY = MemoryModel(
    base=BASE,
    ref=(3840, 2160),
    stock={
        'agl_heap': 0x0aa00000,   # 170 MiB (main+0x8a6400)
        'dyn_tex':  0x06400000,   # 100 MiB (main+0x8a6434, agl::utl::DynamicTextureAllocator pool)
        'root_heap': 0xbfc00000,  # 3068 MiB (main+0x5157b8, sead::RootHeap size)
        'os_heap':  0xc8000000,   # 3200 MiB (main+0x536f44, nn::os::SetMemoryHeapSize)
    },
    ref_growth={
        'agl_heap': 400 * MB,     # 4K verified at 544 MiB (+374 MiB); rounded up for headroom
        'dyn_tex':  304 * MB,     # 4K verified at 384 MiB (+284 MiB); rounded up for headroom
        # What SceneHeap needs beside agl_heap's growth. New Donk City aborted while loading at 4K without it (main+0x743428, 48 MiB was enough).
        # With 4096 shadows os_heap comes to 4080 MiB at 4K, and the instruction that sets it ends at 4096: no more room there.
        'root_heap': 96 * MB,
        'os_heap':   96 * MB,
    },
    containers={
        # dyn_tex is allocated inside agl_heap; only agl_heap draws directly from root_heap/os_heap.
        'root_heap': ('agl_heap',),
        'os_heap':   ('agl_heap',),
    },
    step=16 * MB,
    app_pool_stock_mb=3285,       # nxnative's profile: app_pool 0xCD500000
    app_pool_headroom_mb=256,
    app_pool_step_mb=256,
    app_pool_verified_mb={
        (1920, 1080): 3840,       # the stock 3285 is too small: the 3248 MiB heap plus 64 MiB already in use is refused at boot
        (2560, 1440): 6144,       # verified live on dmhost-6gb (mem_reserve 8 GiB, app_pool 6 GiB)
        (3840, 2160): 6144,       # verified live on dmhost-6gb (mem_reserve 8 GiB, app_pool 6 GiB)
    },
)

GROUPS = {
    'boot':    'v0 (nnSdk-3_5_1) boot fix: nop nn::oe::EnableGamePlayRecording in nninitStartup',
    'unclamp': 'remove 1600x900 clamp in al::GraphicsQualityInfo::calcRenderResolution',
    'res':     'docked render target and WindowCrop dimensions',
    'pools':   'scale AglHeap, DynamicTextureAllocator, RootHeap, and SetMemoryHeapSize with pixels',
}

NOP = 0xd503201f

SITES = (
    # Fixed boot fix for v0 (1.0.0, nnSdk-3_5_1): EnableGamePlayRecording dereferences null proxy
    Site('boot', 0x536f7c, 'fixed', 0x941ae173, NOP, 'nninitStartup: bl nn::oe::EnableGamePlayRecording -> nop'),

    # Fixed unclamp: al::GraphicsQualityInfo::calcRenderResolution (out = min(requested, max))
    Site('unclamp', 0xa583b4, 'fixed', 0x1a89b108, NOP, 'calcRenderResolution W: csel w8, w8, w9, lt -> nop'),
    Site('unclamp', 0xa583c8, 'fixed', 0x1a89b108, NOP, 'calcRenderResolution H: csel w8, w8, w9, lt -> nop'),

    # Docked render target (initAgl caller) & WindowCrop (sead::GraphicsNvn::setWindowCrop)
    Site('res', 0x51537c, 'mov32', 0x5280c816, (22, 'w'), 'initAgl docked width (mov w22, #w)'),
    Site('res', 0x515380, 'mov32', 0x52807097, (23, 'h'), 'initAgl docked height (mov w23, #h)'),
    Site('res', 0x53667c, 'mov32', 0x5280c803, (3, 'w'), 'WindowCrop docked width (mov w3, #w)'),
    Site('res', 0x536680, 'mov32', 0x52807084, (4, 'h'), 'WindowCrop docked height (mov w4, #h)'),

    # Heap and dynamic render-target pool scaling
    Site('pools', 0x8a6400, 'size32', 0x52a15400, (0, 'agl_heap'), 'AglHeap size (mov w0, #agl_heap)'),
    Site('pools', 0x8a6434, 'size32', 0x52a0c808, (8, 'dyn_tex'), 'agl::utl::DynamicTextureAllocator pool (mov w8, #dyn_tex)'),
    Site('pools', 0x5157b8, 'size32', 0x52b7f808, (8, 'root_heap'), 'sead::RootHeap size (mov w8, #root_heap)'),
    Site('pools', 0x536f44, 'size32', 0x52b90000, (0, 'os_heap'), 'nn::os::SetMemoryHeapSize (mov w0, #os_heap)'),
)

PROFILE = Profile(
    name='Super Mario Odyssey 1.0.0 main.patched.bin',
    file_size=(39606640, 39606708),   # the second: rewritten by a newer nxnative
    memory=MEMORY,
    sites=SITES,
    groups=GROUPS,
    default_groups=('boot', 'unclamp', 'res', 'pools'),
    fixed_groups=frozenset({'boot', 'unclamp'}),
)
