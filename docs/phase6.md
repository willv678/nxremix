# Phase 6: live bring-up (2026-11-28)

Phase 6 runs live. The preset is `phase6_fast` at 1800p on the pinned host: PCSS sun shadows, half-size ambient
occlusion with history, a half-size bounce, the scene-adaptive grade, hex-tiling, sky clouds, the backlit rim, and the
calmer window shafts. Five monastery scenes and the Lake Teutates battlefield were captured, each with 0 changed HUD
pixels. It is 2 to 4 ms slower than Phase 5, not faster.

## Result (1800p, GPU median over 241 frames after arrival, M2 Pro)

| scene | Phase 5 1800p | Phase 6 1800p | change | HUD pixels changed |
|---|---|---|---|---|
| Stable | 19.4 ms (52 fps) | 22.0 ms (45 fps) | +2.6 | 0 of 258,201 |
| Marketplace | 23.1 ms (43 fps) | 26.8 ms (37 fps) | +3.7 | 0 of 258,201 |
| Greenhouse | 24.4 ms (41 fps) | 28.2 ms (35 fps) | +3.8 | 0 of 258,201 |
| Officers Academy | 25.8 ms (39 fps) | 30.2 ms (33 fps) | +4.4 | 0 of 258,201 |
| Cathedral | 22.3 ms (45 fps) | 24.5 ms (41 fps) | +2.2 | 0 of 258,201 |
| Battlefield (Lake Teutates) | 22.9 ms (44 fps) | 24.6 ms (41 fps) | +1.7 | 0 of 342,340 |

Phase 5 is `phase5_1800p` from this session, with the shaft fix (the battlefield figure is Phase 5's own run,
`docs/phase5.md`). Phase 6 is `phase6_fast`. The monastery HUD is gated against this session's Phase 5 frames
(`--strict-ui --ui-tol 0`, mask `explore_hud`, best pair over two 20-frame bursts); the battlefield against the
stock-shader run `bfS_lake` on the gold counter, the dialog body and its two buttons. Runs: `p6b_p5_1800p_<scene>`,
`p6fast2_<scene>`, `bf6_lake`, `bf6w_lake` under `<work>/runs`.

Looked at, full size, every scene:

- Stable: the sun shadow has a soft edge that hardens at the feet; ground relief as in Phase 5.
- Greenhouse: shafts are faint and warm, and stay behind the planters. The green columns of Phase 5 are gone.
- Marketplace: cobbles hold to the gate; no tile grid at distance.
- Officers Academy: soft shade on the brick corner; mortar relief kept.
- Cathedral: reflections on the marble only; nothing on Byleth's skin, hair or cloth; no speckle.
- Battlefield: matches Phase 5's look; the enemy previews stay red.

Not shown by these frames: the sky clouds (no frame has more than a strip of sky, and the battle camera looks down).

## The camera block bug

The first `phase6_fast` run speckled orange on the Cathedral's dark pillars. Its log had no `DM_CAMERA_BLOCK: block #`
line, and the bounce said `history not usable` on every frame.

Cause: a host lookup bug. A live shader's key is 16 digits and the library's suffix (`76ba417bdc018b70_b`). The table
(`camera_uniforms.tsv`) holds the 16 digits, the parser accepts nothing else, and `nxr_cam_find` compared the two
with `strcmp`. No vertex shader was ever found, so buffer 26 stayed zero and neither the occlusion history nor the
bounce had a camera to reproject with. `DM_HALF_RES_AO_FS` matches a key's beginning, which is why the occlusion
itself worked. The switches and the table path were passed correctly.

Fix: nxnative `worktree-nxremix-p6-host` `c1c00f42` (`dm/gfx/nvn/nvn_remix_cam.h`: compare the first 16 characters,
then the end or `_`). `dmhost-ac039319bdb1` rebuilt from it. After it: `block #1` at frame 8183, `history usable`
from the next frame, the bounce `history usable`, and the speckle is gone. The host's offline tests were not rerun.

## Other fixes

- Window shafts (`post_light`): strength 0.22 to 0.12, `NXR_PL_SHAFT_DESAT` 0.85, `NXR_PL_SHAFT_OCCLUDE` 1.0 (a
  depth gate per tap), in `sun_post_p5` and `sun_post_ag`.
- `char_npr_p6` carries main's `NXR_NPR_ALPHA_MIN` and `NXR_NPR_RED_GUARD` (red enemy previews).
- `tools/phase6_bringup.py`: `--fast-variants`; waits for the last burst shot before stopping the host.
- Foliage V2 leaves out main's land-layer hook (it has no land side; the patch failed to compile on 16 terrain
  shaders when given the land members).
- Tests updated for main's `char_npr_p5` / `char_npr_p5f` split and the new sets.

## Sets

- `phase6_fast`: the preset. Applied.
- `phase6_fast_water`: the same plus `water_surface_p6` and `water_light_p6`. Seen on the lake only: finer ripples,
  a softer shoreline, no artifact, 27.7 ms against 24.6 ms; HUD 0 of 342,340. Not captured in the monastery, so it is
  opt-in.
- `phase6_live`: `phase6_fast` without the bounce. Built as a fallback before the host fix; never captured.
- `phase6h`: never captured (see below).

## What went wrong on the way

From 11:17 to 12:15 every boot took 220 to 250 s to the save list instead of 139 s and no route finished. The
cause was a model training job on the same GPU, not a shader set; it cost four failed `phase6h` and `phase6_live`
attempts before it was found. `phase6h` and `phase6_live` have not been run since.

## Not done

- A frame-time drop below Phase 5: Phase 6 costs 2 to 4 ms more.
- 4K captures.
- Sky clouds judged live.
- `phase6h`, `phase6_live`, `phase6g_fast` live.
- nxnative's own tests after the host fix.

## Commands

```
python3 tools/nxremix.py apply --game fire-emblem-three-houses --res 1800p --shaders phase6_fast
python3 tools/nxremix.py run --game fire-emblem-three-houses          # windowed, audio on
python3 tools/nxremix.py stop --game fire-emblem-three-houses
python3 tools/nxremix.py apply --game fire-emblem-three-houses --res 1800p --shaders phase6_fast_water   # with the water
python3 tools/nxremix.py apply --game fire-emblem-three-houses --res 1800p --shaders phase5_1800p        # back to Phase 5
make -C dm/host GAME=010055D009F78000 CHAIN_PIN=ac039319bdb1:2 dmhost                                    # in nxnative nxremix-p6-host
```

## Commits

nx-remix `main`: `ba7feb6` (merge of `worktree-p6-bringup`), `d50c4c6` (merge of `worktree-showcase-site`), `508733e`
(first bring-up notes), and the commit that holds this file. nxnative `worktree-nxremix-p6-host`: `c1c00f42`.
