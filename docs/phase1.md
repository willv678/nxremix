# Phase 1 integration report (2026-11-26)

Tracks 2, 3 and 4 merged into `main`; the live progression A → B → C1 → C2 → C3 captured on one
camera frame with Track 3's host (`nxremix-hooks`, chain pinned to `ac039319bdb1`).

## Scene
`recipes/fire-emblem-three-houses/scenes/officers_academy.py`. File 3 loads in the personal
quarters, not the courtyard, so the route fast-travels to the Officers Academy (R, Right, A,
Left, A). The arrival frame is the benchmark: nothing is pressed after the load, and A, B, C1 and
C2 line up to the pixel (phase correlation: shift 0). The character's idle animation still moves
between runs.

Not usable for metrics: a camera turn. `DM_CTL` holds are wall time, and the turn after
`RRight~1.2` differed by more than 90 degrees between two 4K runs. A frame-counted hold in
`DM_CTL` (as `DM_KEYS` has, `~f<n>`) would fix that; proposed for nxnative, not built.

Title: the "Press any button" screen takes a press only for part of its time and ignores 0.15 s
taps; `A~0.5` every 2.5 s works. At 4K the 2D screens draw in the top-left quarter and the rest is
black, so whole-frame thumbnail matching also matches dark frames: use `--quarter`.

## Results
| | what | result |
|---|---|---|
| A | Track 3 host, no switch, stock 1080p | renders normally: movie, title, menus, 3D. No black frames |
| B | 4K (`patch_binary.py --res4k --pools`), `DM_APP_POOL_MB=6144`, `DM_NVN_ANISO=16` | boots, loads the save, fast-travels, no crash, no pool refusal. Host residency about 5.9 GB |
| C1 | B + `agx_hdr` (3 composite shaders) | live. Opaque HUD byte-identical to B. Darker than stock: mean luma -18, median 95 → 79 |
| C2 | B + `DM_EXPOSE_SCENE_DEPTH=1` + `agx_hdr` + `gtao` + `char_npr` (130 shaders) | live, no glitch seen. Defaults were faint; tuned values are in `shader_patches.json` |
| C3 | C2 + shadow map 2048 (`0x4c931c`) | not kept, see below |

Shader libraries were built with `tools/psrebuild.py` and `NXNATIVE` set to the hooks worktree.
The unedited composite rebuilds byte-identical to the app's library there, so chain and ABI match.

### HUD at 4K
The exploration HUD keeps its 1080p pixel sizes in the 4K target: half scale, in other places.
The 3D picture is correct. This is the next thing to fix for 4K to be playable (a UI scale or
viewport site in the binary, not found yet). `ui_masks.json` has a separate scene for it,
`explore_hud_4k`.

### UI gate
`explore_hud_4k` boxes are the opaque cores of the HUD elements, calibrated as the largest
rectangles byte-identical between B and C1. So B vs C1 passing is by construction; B vs C2 and
C1 vs C2 passing (0 changed pixels) is the independent check. Translucent HUD parts (label plates,
the quest line) blend over the 3D picture and do change with a pre-UI grade; that is blending, not
tinting of the UI's own colour, and they are left out of the boxes.

### GTAO and rim
- Scene depth is reversed-Z (cleared to 0), the module's default. `NXR_TAN_HALF_FOV_Y` is still
  the 45 degree default: the game's projection has not been read from a uniform dump.
- Tuned: `NXR_GTAO_RADIUS` 0.06 → 0.12, `STRENGTH` 0.8 → 1.0, `POWER` 1.4 → 1.6;
  `NXR_NPR_RIM_STRENGTH` 0.6 → 1.0, `RIM_WIDTH` 3 → 4.
- Depth copies: the host logs the 1st, 10th, 100th and 10000th. The 10000th came at frame 8260,
  about 1.2 a frame over the whole run (boot and menus included); 513 reopened passes kept theirs.
  A per-frame count in the 3D scene needs a finer log line in the host.

### Shadow map 2048 (C3): not kept
`passdump` and `DM_NVN_CBDUMP` on the arrival frame:
- targets 126 / 127 are 2048x2048;
- `scSM` follows: (1/2048, 1/2048, 2048, 2048), `scSM2` halves too. No shader fallback needed;
- but the caster pass still draws with viewport 0,0,1024,1024 and scissor 1,1,1022,1022. The
  shadow is drawn into one quarter of the map and read as if it filled it.
So the size patch alone is wrong. The viewport and scissor come from another constant; candidates
are the three `1024.0f` writes the playbook lists (`0xa176a8`, `0xa27afc`, `0xa2e8f0`). The C3
frame also came out on a slightly different camera, so no pixel comparison was made with it.

### Texture dump: the hook misses the scene's textures
One stock 1080p pass over the same route with `DM_TEX_DUMP_DIR=<work>/texdump`: the picture is
unchanged, but only 22 textures were written (800 KB), all small block-compressed ones (52 to
660 pixels, six at 512). The pass dump of the same frame binds 2048x2048 environment textures
(for example formats 131 and 135 in the G-buffer pass), and none of them is in the dump. So the
hook's upload path does not see most of FE3H's textures (the skip rules in `nxr_uploaded`: sparse
pools, storage the host cannot read, or an upload path that does not pass through it). Track 4 has
no real Monastery set yet; this needs a host fix in the hooks worktree first.

## Open
- AgX exposure: C1 is 18 luma levels darker than stock at `NXR_AGX_EXPOSURE` 0.53. Will's call
  whether that is the look or the exposure should rise.
- Shadow viewport site; HUD scale at 4K; frame-counted `DM_CTL` holds; FOV for GTAO.
- Game-derived outputs are in the work folder: `captures/phase1/`, `report/phase1/`,
  `dumps/3d_scene/`, `texdump/`.

## Round 2 (same day): 2D scale, AgX exposure, shadow viewport

### 2D layer and movies at 4K: fixed
`python3 -m core.res_scaler <clone>/main.patched.bin --res 2160p` on the 4K + pools clone writes the
13 `output` + `ui2d` words (profile: `recipes/fire-emblem-three-houses/fe3h_120.py`). Live at
3840x2160: the opening movie fills the frame; the title, the save list and the exploration HUD are
at full scale in the 1080p layout. Text sizes match the 1080p frame, so the `text` group was not
needed and was not run. Against the 1080p frame downscaled, the opaque HUD boxes differ by a mean
of 1.9 levels (edges only: the 4K HUD is sharper). `ui_masks.json` scene `explore_hud` is this
layout; `explore_hud_4k` is only for a run without the 2D patch.

### AgX exposure
The default 0.53 assumed a Hable white point of 11.2. An offline model (invert Hable on the stock
4K frame, apply AgX, compare with the live AgX frame) fits the live frame at a white point of about
2.0: p5 / p50 / p95 predicted 27 / 79 / 123, live 29 / 79 / 123. With that model, exposure alone
cannot reach both targets (p50 95 gives p95 141), so slope and power move too:
`NXR_AGX_EXPOSURE` 0.78, `NXR_AGX_SLOPE` 1.12, `NXR_AGX_POWER` 1.25 (in `shader_patches.json`).
Live C2 with these (4K, full-scale HUD, GTAO and rim as tuned), stock 4K → C2:
p01 20 → 3, p05 37 → 22, p50 95 → 92, p95 153 → 150, pure-black pixels 0.07% → 0.20%, no clipping
increase. Opaque HUD: 0 changed pixels.

### Shadow map 2048: works
Two more sites, now in `patch_binary.py --shadow`:
- `0x4c9cd8` / `0x4c9cdc`: render target setup makes one fixed 1024x1024 object after its 26 target
  kinds (`orr w1,wzr,#0x400`, `orr w2,wzr,#0x400` → `mov w1,#size`, `mov w2,#size`);
- `0xcb9c08` / `0xcb9c0c`: the caster scissor rectangle {1, 1, 1022, 1022} → size - 2.
Live at 2048 on the arrival frame: targets 126 / 127 are 2048x2048, the caster draw reads
`sc=1,1,2046,2046 tgt=2048x2048 vp=0,0,2048,2048`, 13 caster draws, `scSM` = (1/2048, 1/2048,
2048, 2048). The two sites were applied together, so which one moves the viewport is not separated.
Not the viewport: `0x4b6724` (`ldr w8,[sp,#0x110]`). It is a float from the shadow settings record;
replacing it removed every caster draw.
Limits: the arrival frame is in shade and shows no shadow edge to compare, and the 2048 runs landed
about 12 pixels (at 4K) off the other runs' camera each time, so C3's pixel metrics against C2 are
camera movement, not shadows. 4096 is encoded and not run.

### Round 2 outputs
Sheets in the work folder's `report/phase1b/`; captures `captures/phase1/B2_*`, `C2e_*`, `C3b_*`;
dumps `dumps/3d_scene/C3b_*`.
