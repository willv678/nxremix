# FE3H at 3840x2160 (in progress, 2026-11-26)

Goal: the game itself renders its 3D at 4K (its own render targets, viewports and swap chain),
not a 1080p picture scaled up at present. Ryujinx-style resolution scaling does this from the
outside; here the game is told its real size.

## What sets the size (FE3H 1.2.0 main, offsets in the decompressed image and in the app's
`main.patched.bin`, which keeps data and these instructions at the same offsets)
- `0x1a2f750`: dynamic-resolution ladder, ten {w, h} int pairs: 1920x1080, 1600x900, 1440x810,
  1280x720, 1120x630 (docked levels), 1280x720, 1120x630 (handheld), 1920x540, 1280x360, 1280x360
  (two views). Read by the render target setup (`0x4c92f0`) and ~15 render functions.
- `0x4c92f0`: render target setup. Builds a 9x10 size table (full, half and quarter of each
  ladder entry) and creates 24 target kinds; row 4 uses a hard-coded 1920x1080
  (`0x4c94e4 mov w16,#0x780`, `0x4c94e8 mov w0,#0x438`).
- `0xcb9f50`: display size per mode {1920,1080} docked, {1280,720} handheld, read by getters at
  `0x53b720`... (width, height, and width/1920, height/1080 scale factors).
- `0x4c8978`/`0x4c897c`: display (swap chain) init size, `mov x8,#0x78000000780; movk x8,#0x438,lsl #32`.

## Patch (work folder `dm-4k/`, a clone of the app's `Resources/dm` with `main.patched.bin` edited)
| offset | was | now |
|---|---|---|
| 0x1a2f750 | 1920, 1080 | 3840, 2160 |
| 0xcb9f50 | 1920, 1080 | 3840, 2160 |
| 0x4c94e4 | 32190ff0 (mov w16,#0x780) | 5281e010 (mov w16,#0xf00) |
| 0x4c94e8 | 52808700 (mov w0,#0x438) | 52810e00 (mov w0,#0x870) |
| 0x4c8978 | b2190fe8 | b2180fe8 (mov x8,#0xf0000000f00) |
| 0x4c897c | f2c08708 | f2c10e08 (movk x8,#0x870,lsl #32) |

Run: `nxr.py start <run> --dm <work>/dm-4k [--host <worktree dmhost>]`.

## Result so far
- Swap chain 3840x2160; 3D scenes (title attract class showcases) render full frame at 4K:
  `report/res4k_showcase_full.png`, `report/res4k_crop_compare.png`.
- Movies and the title layout draw into the top-left 1920x1080 quarter (their own viewport).
- Crash at the title → menu transition with only the size patch: fixed, see below.

## The post-title crash (root cause and fix)
Symptom: SIGSEGV at `main+0x4e018c`, a null model from the G1M loader `0xa33bd0`.

Cause, traced with `DM_PROBE` (no host change):
- The loader's own allocation succeeds. Its geometry chunk parser (`0xa343c0`, called at
  `0xa33ecc`) fails when a vertex buffer cannot be created (`0xa361c0` → `0x9c17c0`).
- Buffers and textures come from two fixed GPU memory pools made at device init (`0x4c8750`):
  pool A at device `+0x2a28`, 0x13600000 (310 MB), and pool B at device `+0x2d78`, 0x60800000
  (1544 MB). Buffers go through `0x9c6b40`, textures through `0x9c7bc0`; both return null when
  the pool's first-fit free list (`0x9c5530`) has no block big enough.
- At 4K the render targets are four times the size and both pools run out: A already refuses
  three 16 MB targets at boot, and at the title → menu load A refuses 0x3e0800 and B refuses
  0xab000. The game does not check the result.
- The pools cannot simply grow. They are allocated from the game's main heap, a fixed
  0x8c800000 (`0x50d844`), which sits in memory region 1 of a fixed table (`0x1a38f18`, 0x98
  bytes a row, size at `+8`: 0x8ce00000). The regions are carved from the OS heap, which
  `nninitStartup` sizes from the memory the host offers. Tried and failed: A alone +512 MB or
  +256 MB (main heap full), A +256 MB with B -256 MB (B full at boot), region 1 and main heap
  +256 MB on the installed host (the 3.22 GB OS heap has no room).

Fix: four linked rows in `recipes/fire-emblem-three-houses/res4k_patches.tsv`, and a host that offers more memory.
| offset | was | now |
|---|---|---|
| 0x4c880c | mov w8,#0x13600000 | mov w8,#0x23600000 (pool A +256 MB) |
| 0x4c882c | mov w8,#0x60800000 | mov w8,#0xa0800000 (pool B +1024 MB) |
| 0x50d844 | mov w21,#0x8c800000 | mov w21,#0xdc800000 (main heap +1280 MB) |
| 0x1a38fb8 | 0x8ce00000 | 0xdce00000 (region 1 +1280 MB) |

Apply to a copy of the app's `Resources/dm` (never the app itself):
`python3 core/patch_table.py recipes/fire-emblem-three-houses/res4k_patches.tsv <work>/dm-4k-pool/main.patched.bin`
(`--check` lists each row's state, `--revert` restores stock; the result was compared byte for
byte with the binary that was tested). The recipe's own patcher does the same and adds the shadow
group: `python3 recipes/fire-emblem-three-houses/patch_binary.py <file> --res4k --pools`.

Host memory: the game needs about 1.3 GB more than the profile's 3.28 GB `app_pool`. Tested
with the `nxnative-reload` worktree host (profile `app_pool 0x180000000`). Track 3's host has
`DM_APP_POOL_MB=6144` for the same purpose.

Measured with the fix, boot → title → title menu → save list (run `fix11`): no pool refusals,
no crash. Peak use: pool A 361 MB of 566, pool B 1637 MB of 2568. Both are above the stock
sizes, so both rows are needed. The B size is generous on purpose; trim it after measuring a
heavy 3D scene.

Not done yet:
- Loading a save into a 3D scene at 4K, 16x AF (`DM_NVN_ANISO=16`), the 1080p vs 4K captures
  and the passdump / `DM_NVN_CBDUMP` dumps.
- Track 3's host (`nxremix-hooks`) with `DM_APP_POOL_MB=6144`: boots the patched game, makes
  both pools and runs 45000 frames with no pool refusal, but draws black. It expects shader
  libraries of translation chain `3ed4ea8baaaa`; the installed app has `b-ac039319bdb1` and the
  host refuses each shader by its chain stamp. It needs either a host built with the chain
  pinned to `ac039319bdb1` (what `nxnative-reload` does) or a full `dmsh_build.py` run for the
  new chain (long, all cores: ask Will).

Driving the title at 4K: the "Press any button" screen is the throne with the logo
(`<work>/refs4k/press_any.png`). One A is often ignored; press A every 3 s while the screen
still matches, and stop when it changes. Two A presses land on the save list.

## Tools used
Decompress: `nso.py <ExeFS/main> <work>/re/main.bin` (venv with lz4); disassemble:
`dm/tools/sdis.py` (venv with capstone); texture creation callers: temporary
`DM_NXR_TEXSIZE_BT=<w>x<h>` log in the worktree's `hle_nvn.c` (not for upstream).
