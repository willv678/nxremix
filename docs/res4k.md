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
- Crash at the title → menu transition, every time with the patch, never without it (control
  run `ctl1080`): SIGSEGV at `main+0x4e018c`, a null result from `0xa33bd0`, a loader that reads
  a G1M (Koei Tecmo model) header from a stream. Not the main heap: still crashes with the heap
  raised to 5.94 GB (worktree profile `app_pool 0x180000000`, `mem_reserve 0x1B0000000`).
  Next: find what the loader's stream or its arena runs out of at 4K.

## Tools used
Decompress: `nso.py <ExeFS/main> <work>/re/main.bin` (venv with lz4); disassemble:
`dm/tools/sdis.py` (venv with capstone); texture creation callers: temporary
`DM_NXR_TEXSIZE_BT=<w>x<h>` log in the worktree's `hle_nvn.c` (not for upstream).
