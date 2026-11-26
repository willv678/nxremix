# Phase 0 report (2026-11-26)

Goal: one shader changed in FE3H 1.2.0, with a before-and-after screenshot of the same scene.
Status: done, with one change of method (step 1) and one open item (frame-exact repeat runs).

## Setup
- App: `/Applications/Fire Emblem Three Houses.app` (nxnative, chain `ac039319bdb1`, built 2026-11-26 01:05).
- `tools/nxr.py` starts the app's host (`Contents/MacOS/dmhost`) directly, not its launcher. The
  launcher creates folders in `~/Library/Application Support/nxnative/<id>/` and syncs the save on
  exit. Every writable path (`DM_SAVE`, `DM_ROOT`, `DM_TEMP`, `DM_SYSTEM_DIR`, `DM_ALBUM_DIR`, the
  pipeline cache) points into a run folder under the work folder, the save is a copy, and
  `DM_SAVE_SYNC=0`. `nxr.py` refuses write targets under the real nxnative folder.
- Headless (no window), no audio, `DM_DETCLOCK=16666667` + `DM_DETCLOCK_PACE=1`.
- Work folder: `~/games/FE3H-nxnative/010055D009F78000-work/nxremix/`.

## 1. Rebuild unchanged
Changed method: instead of comparing screenshots, the rebuilt libraries were compared byte for byte.
nxnative's Metal compiles are deterministic (`dmsh_mtlcache.py`), so identical libraries mean
identical rendering, without depending on run-to-run frame timing.

`tools/psrebuild.py` rebuilds one pixel shader from its MSL through nxnative's own steps
(`dmsh_side.unit`, `dmsh_fetch.fold`, `dmsh_pch.compile`, `dmsh_side.cut`, the chain's
`MAC_METAL` flags), producing `_b`, `_bx` (alpha test / typed output) and `_bf` (readable tile).
On the unedited source of `1abcf3e67b889673`, all three are byte-identical to the stock library.

The MSL comes from the NSP build's library (`<id>_build/shader/cache/b-<chain>.img`); the app's
copy leaves `.metal` files out. Overrides go in `<dir>/b-<chain>/` beside a copy of the stock
`b-<chain>.img`: the host reads each file from the folder first (`nvn_mtl.m`, `msl_image.h`).

## 2. Repeatable scene
`recipes/fire-emblem-three-houses/scenes/remire_prep_map.md`. Driven by `DM_CTL` with screenshot
gates (`nxr.py waitfor`: mean grey difference of 32x18 thumbnails against a reference; different
screens score 35+, the same screen 1-7, the graded frame about 17).

Not achieved: frame-exact repeats. Frame-numbered `DM_KEYS` went astray in the title's attract loop.
The fire animates, so two runs never give pixel-identical frames of this scene as driven now.

## 3. The final colour pass
`passdump 1` on the map view (frame 7641). Pass order: G-buffer (241182, three targets) → HDR
scene colour (serial 76, RGBA16F) → luminance chain to 1x1 (auto exposure, serial 2738) →
bloom chains (480x270 and down) → **pass 241207, the first draw into the final 1920x1080 RGBA8
target (serial 2)** → UI passes into the same target.

Pass 241207: vertex `7a14dbc4a0902f17`, fragment **`1abcf3e67b889673`**. It samples the HDR
scene (reg 2), the 1x1 adapted luminance (reg 3), two bloom levels (reg 4, 5) and a 1920x1080
RGBA8 layer (reg 1, serial 190). It is FE3H's tonemap and composite.

Measured: the composite writes linear light, and the frame is sRGB-encoded after it. An offline
model of the v0 grade applied in linear space matches the live graded frame to a median of 0.9
levels; applied in display space, it is 11 levels off.

## 4. The change
`recipes/fire-emblem-three-houses/shaders/grade_v*.metal` + `tools/patch_msl.py`, which inserts
the snippet and routes the body's one write of colour output 0 through `nxr_grade`. The recipe
holds no game MSL.

- v0 (run live): black point, a 30% S-curve, saturation x1.12, applied by mistake to linear
  values. Visible and working, but too dark: average brightness on the map 96 → 78.
- v1 (run live, runs `grade3` and `reload1`): the same idea in sRGB space, contrast pivoted at
  0.38 so brightness holds, contrast about +5%, saturation x1.10. Live on the map: mean luma
  96.9 → 94.4, spread 50.3 → 52.9, as the offline model predicted (96 → 93).

Screenshots (work folder, `report/`; game-derived, not committed): `reload_trees_1to1.png` and
`reload_centre_1to1.png` (stock over v1, unscaled, same run), `reload_split_full.png`,
`flip_1_stock.png` / `flip_2_grade_v1.png` (full frames to flip between in Preview).
Downscaled side-by-sides were too small to judge; use unscaled crops from now on.

## Commands
```sh
python3 tools/nxr.py seed                              # copy of the real save, read only
python3 tools/nxr.py start scene1                      # stock
python3 tools/nxr.py step scene1 Plus --name a1        # press, screenshot, preview
python3 tools/nxr.py ctl scene1 "passdump 1"
python3 ~/dev/nxnative/dm/tools/shader_lib.py cat <build>/shader/cache/b-ac039319bdb1 1abcf3e67b889673_b.metal > src/...
python3 tools/psrebuild.py 1abcf3e67b889673 <msl> <out> --stock <stock lib>     # byte check
python3 tools/patch_msl.py recipes/.../grade_v1.metal <msl> <patched msl>
python3 tools/psrebuild.py 1abcf3e67b889673 <patched msl> <dir>/b-ac039319bdb1 --stock <stock lib>
python3 tools/nxr.py start grade1 --msl <dir>          # <dir> also holds a copy of b-ac039319bdb1.img
```

## What blocked, and proposed nxnative changes (not opened)
1. **Frame capture refuses FE3H.** `DM_NVN_CAPTURE` → `[RED] format 1 cannot capture logical
   event or sync waits: the capture is incomplete` (FE3H submits on two queues). With capture
   and `nvn_replay` working, a shader edit could be checked against one fixed frame in seconds,
   bit-exact, with no game run: the ideal inner loop for the visual critic. Large change
   (GitHub issue #402 territory).
2. **Shader reload from `DM_CTL`: built and working** (worktree `~/dev/nxnative-reload`, branch
   `nxremix/shader-reload`, uncommitted; see below).
3. **Frame numbers on `DM_CTL` log lines** (press, shot). Small. Would let a hand-driven route be
   written down as frame-keyed `DM_KEYS`.

Also seen: `waitfor --press A --every 5` sat on "Press any button" for 150 s, while a single A
a moment later worked. Not explained. And run `grade2` crashed in the game's own code (SIGSEGV
at `main+0xaa5a74`, right after `[movie] Stop`) when an A press landed while the title's attract
movie was playing; not caused by the shader. Press only on a confirmed still screen.

## Shader reload (`DM_CTL reload <key>`)
`reload 1abcf3e67b889673` reads that shader's libraries again from `DM_MSL_DIR` (folder first,
then the image) at the next frame. The DM_CTL thread queues the key; the submit thread, in
`mtl_set_frame`, loads a new `NvShader`, puts it in the shader cache and in every live program
(`own_each_locked` over the serial table), and marks pipeline state dirty. Pipelines follow on
their own because their key holds the `NvShader` address, and the `_bx` / `_bf` side libraries
live on the object. The old objects are kept for the run so no new object can reuse an address a
pipeline key still holds. About 60 lines: `nvn_mtl.m`, the parser in `hle_hid.c`, a stub in
`tests/t_hid.c`, the `DM_CTL` row of `env_switches.tsv`.

The worktree is nxnative HEAD (`9e889a86`) plus the main checkout's uncommitted changes as they
were (they carry chain `ac039319bdb1`, which the installed app was built with); the change alone
is `<work>/nxnative-shader-reload.patch`. Host built with
`make -C dm/host GAME=010055D009F78000 -j6 gen/010055D009F78000/dmhost` (21 s) and run with
`nxr.py start <run> --host <worktree>/dm/host/gen/010055D009F78000/dmhost`.

Test (run `reload1`, map view, `DM_MSL_DIR` = a folder with an empty `b-ac039319bdb1/` and a
clone of the stock image): stock shot, copy the v1 libraries in + `reload`, shot, delete them +
`reload`, shot, again v1. Each reload took 0.6 to 1.1 ms and swapped 3 programs. Same-shader shots
match (mean difference 2.8, 65% of pixels identical: fire and water animation); stock vs v1 7.8.
A malformed key gets a `[RED]` line; a key not loaded yet is noted and left to load normally. No
crash, no `[RED]` lines from the swap.
