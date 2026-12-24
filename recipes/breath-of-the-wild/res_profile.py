"""The Legend of Zelda: Breath of the Wild 1.9.0 (01007EF00011E000): resolution profile.

Docked, the game draws the world at 1600x900 (0.8 to 1.0 of that) and its picture at 1920x1080. Both sizes are set in one
function, `main+0x1266074`, and here both become the target, so the world is drawn at the picture's own size.

  - `res`: the output (float and integer), the world's base width, and the framework's window size. The heights sit in
    nxnative's screen-shape stubs (0x1f1db3c on), which take over when DM_SCREEN_ASPECT is set
  - `pools`: the render-target pool (115 MB, the game crashes when it runs out), the graphics heaps, and the root heap and
    the system heap that hold them. The host gives the memory with DM_APP_POOL_MB

Seen live at 1440p on the Great Plateau tower: 60 fps in a window, GPU 11 ms a frame on an M2 Pro.
Offsets and words only: no game code or data here.
"""
from core.res_scaler.patcher import Profile, Site
from core.res_scaler.tiers import MB, MemoryModel

BASE = (1600, 900)

MEMORY = MemoryModel(
    base=BASE,
    ref=(2560, 1440),
    stock={
        'dyn_tex':   0x07300000,     # 115 MiB, agl's render-target pool
        'agl_heap':  0x00a00000,     # 10 MiB
        'gfx_heap':  0x03000000,     # 48 MiB, "GraphicsSystem": the window's two textures
        'root_heap': 0xc1000000,     # 3088 MiB
        'os_heap':   0xc3000000,     # 3120 MiB, nn::os::SetMemoryHeapSize
    },
    ref_growth={
        'dyn_tex':  176 * MB,         # 2560x1600 fits too
        'agl_heap': 16 * MB,
        'gfx_heap': 32 * MB,
    },
    containers={
        'root_heap': ('dyn_tex', 'agl_heap', 'gfx_heap'),
        'os_heap':   ('dyn_tex', 'agl_heap', 'gfx_heap'),
    },
    step=16 * MB,
    app_pool_stock_mb=3285,          # nxnative's profile: app_pool 0xCD500000
    app_pool_headroom_mb=256,
    app_pool_step_mb=256,
    app_pool_verified_mb={},
)

GROUPS = {
    'res':   'the size of the picture and of the world view',
    'pools': 'room for the larger render targets',
}

SITES = (
    Site('res', 0x12660bc, 'mov64_f32', 0xd2a89e08, (8, 'w'), 'output width as a float (1920.0)'),
    Site('res', 0x12660c8, 'movk64_f32', 0xf2e89908, (8, 'w'), 'world view base width as a float (1600.0)'),
    Site('res', 0x12660d0, 'mov64', 0xd280f008, (8, 'w'), 'output width'),
    Site('res', 0x1f1dbb4, 'pair_hi', 0xf2c08708, (8, 'h'), 'output height'),
    Site('res', 0x1266104, 'mov32', 0x5280f003, (3, 'w'), 'window crop width'),
    Site('res', 0x1f1dbcc, 'mov32', 0x52808704, (4, 'h'), 'window crop height'),
    Site('res', 0x1266208, 'mov_f32', 0x52a89908, (8, 'w'), 'world view ratio: divisor at a mode change (1600.0)'),
    Site('res', 0x1266918, 'mov_f32', 0x52a89908, (8, 'w'), 'world view ratio: divisor every frame (1600.0)'),
    Site('res', 0x12618b8, 'mov64', 0xd280f009, (9, 'w'), 'framework window size: width'),
    Site('res', 0x1f1db6c, 'pair_hi', 0xf2c08709, (9, 'h'), 'framework window size: height'),
    Site('res', 0xc61ee8, 'mov64', 0xd280f009, (9, 'w'), 'framework window size, second place: width'),
    Site('res', 0x1f1db3c, 'pair_hi', 0xf2c08709, (9, 'h'), 'framework window size, second place: height'),
    Site('res', 0xc61f1c, 'mov64', 0xd280f009, (9, 'w'), 'framework window size, third place: width'),
    Site('res', 0x1f1db54, 'pair_hi', 0xf2c08709, (9, 'h'), 'framework window size, third place: height'),
    Site('pools', 0x1261704, 'size32', 0x52a0e60a, (10, 'dyn_tex'), 'render-target pool'),
    Site('pools', 0x1261700, 'size32', 0x52a01409, (9, 'agl_heap'), 'agl heap'),
    Site('pools', 0xc61b14, 'size32', 0x52a06000, (0, 'gfx_heap'), 'GraphicsSystem heap'),
    Site('pools', 0xc617c0, 'size32', 0x52b82008, (8, 'root_heap'), 'root heap'),
    Site('pools', 0x71c, 'size32', 0x52b86000, (0, 'os_heap'), 'nn::os::SetMemoryHeapSize'),
)

PROFILE = Profile(
    name='The Legend of Zelda: Breath of the Wild main.patched.bin',
    file_size=32659460,
    memory=MEMORY,
    sites=SITES,
    groups=GROUPS,
    default_groups=('res', 'pools'),
)
