"""The Legend of Zelda: Tears of the Kingdom 1.4.3 (0100F2C0115B6000): resolution profile.

Docked, the game draws the world at 1600x900 (less under load) and its picture at 1920x1080. The world's size is in a settings
file, which game.json `romfs_edits` changes (`ResolutionParam/Console_Main`; Nintendo's own Switch 2 values, 2560x1440, sit beside
it as `Console_Main_Ounce`). The memory for it is in another, `System/HeapSize/Product`. Only the picture's size is in the code:

  - 0xbdb578: the display textures
  - 0xd404d0, 0xd40d4c: the framework's window size, set when it is made and again when it starts. It is the crop at present
  - 0xd081f4: the docked size the graphics module keeps

The game takes all the memory there is less 1.05 GB (main+0xca5ae4), so DM_APP_POOL_MB is all it needs for more.

Seen live at 1440p in Will's own saves, a tower and the open field: 60 fps without a window, GPU 11 ms a frame on an M2 Pro.
Offsets and words only: no game code or data here.
"""
from core.res_scaler.patcher import Profile, Site
from core.res_scaler.tiers import MB, MemoryModel

MEMORY = MemoryModel(
    base=(1600, 900),
    ref=(2560, 1440),
    stock={'dyn_tex': 113664 * 1024, 'gfx_heap': 201728 * 1024},     # KiB in the game's own file
    ref_growth={'dyn_tex': 176 * MB},
    containers={'gfx_heap': ('dyn_tex',)},
    step=16 * MB,
    app_pool_stock_mb=3285,          # nxnative's profile: app_pool 0xCD500000
    app_pool_headroom_mb=256,
    app_pool_step_mb=256,
    app_pool_verified_mb={},
)

GROUPS = {'res': 'the size of the picture'}


def pair(offset, second, reg, what):
    return (Site('res', offset, 'mov64', 0xd2800000 | 1920 << 5 | reg, (reg, 'w'), what + ': width'),
            Site('res', second, 'pair_hi', 0xf2c00000 | 1080 << 5 | reg, (reg, 'h'), what + ': height'))


SITES = (
    *pair(0xbdb578, 0xbdb584, 8, 'display textures'),
    *pair(0xd404d0, 0xd404f0, 9, 'framework window size at start'),
    *pair(0xd40d4c, 0xd40d50, 8, 'framework window size as made'),
    *pair(0xd081f4, 0xd081fc, 8, 'docked size of the graphics module'),
)

PROFILE = Profile(
    name='The Legend of Zelda: Tears of the Kingdom main.patched.bin',
    file_size=(66861084, 66860288, 66860376, 66860448),   # with the host's screen shape stubs (today's), then without, with and with the first version of its `frame handed over` stub
    memory=MEMORY,
    sites=SITES,
    groups=GROUPS,
    default_groups=('res',),
)
