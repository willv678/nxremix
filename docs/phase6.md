# Phase 6: live bring-up (2026-11-28)

A 90-minute session on `main`. It took `worktree-p6-bringup` (`90d6493`, which holds `worktree-p6-staging` `c1c511c`)
live for the first time. Most of what was planned was not reached; this file says what was.

## What was done

- Merge: `ba7feb6` (bring-up and staging into `main`), `d50c4c6` (`worktree-showcase-site`). Main's Lake Teutates
  route (`scenes/battle_lake.sh`) and the red enemy preview fix are kept: `char_npr_p5` is deferred only,
  `char_npr_p5f` covers the forward shaders, and `char_npr_p6` now carries the same `NXR_NPR_ALPHA_MIN` and
  `NXR_NPR_RED_GUARD`.
- Window shafts (`post_light`): strength 0.22 to 0.12, `NXR_PL_SHAFT_DESAT` 0.85 (the shaft takes the brightness of
  what it marched over, not its colour, tinted warm), `NXR_PL_SHAFT_OCCLUDE` 1.0 (a depth gate per tap: a pixel well
  in front of the bright thing gets no shaft from it, nor does one behind it). In `sun_post_p5` and `sun_post_ag`, so
  Phase 5 and Phase 6 sets both have it. Seen live in the Greenhouse with `phase5_1800p`: the green columns over the
  planters are gone, the shafts that remain are faint and neutral-warm.
- `verify_sets`: `phase6_fast`, `phase6h` and `phase5_1800p` at 1800p and 4K, 0 problems.
- Host: the pinned `dmhost-ac039319bdb1` in nxnative `nxremix-p6-host` at `ef00ca9c`. Preflight (`phase6_bringup.py
  --step 0 --host-commit ef00ca9c`) passes.
- `tools/phase6_bringup.py`: `--fast-variants` (which sets step 3 captures), and a wait for the last burst shot
  before the host is stopped (a run was stopped with 19 of 20 shots written, twice).

## Live results (1800p, GPU median over 241 frames, M2 Pro)

| scene | Phase 5 (`phase5_1800p`, with the shaft fix) | Phase 6 |
|---|---|---|
| Stable | 19.4 ms (52 fps) | not captured |
| Marketplace | 23.1 ms (43 fps) | not captured |
| Greenhouse | 24.4 ms (41 fps) | not captured |
| Officers Academy | 25.8 ms (39 fps) | not captured |
| Cathedral | 22.3 ms (45 fps) | `phase6_fast` 23.3 ms (43 fps), +0.9 ms (+4.2%) |

`phase6_fast`, Cathedral, 1800p: strict HUD gate against the same session's Phase 5 frames (`--gate-ref phase5`):
0 of 258,457 pixels changed, maximum difference 0, 21 pairs tried. Sanity check PASS. No crash.

Host passes in that run's log:

- `DM_HALF_RES_AO`: ran (1600x900 targets, run #1 at frame 39, #10000 at frame 10038). Slot 5 is live.
- `DM_HALF_RES_TEMPORAL`: targets made (two 1600x900 RGBA16Float).
- `DM_HALF_RES_SSGI`: ran (slot 7), but every line says `history not usable` and `normals from the depth (no camera
  this frame)`.
- `DM_CAMERA_BLOCK`: **never fired.** The switch is read (121 vertex shaders from `camera_uniforms.tsv`) but no
  `block #` line appears, so buffer 26 was never filled and neither the occlusion history nor the bounce history had
  a camera to reproject with. Not debugged.
- `[RED]`: the four stock shader-reflection lines, and one late `DM_CTL waitframes` (4 frames late).

What the frame looks like: reflections on the marble are clean, Byleth has no reflection on skin, hair or cloth, the
grade is warmer and deeper than Phase 5. **The half-size bounce is not clean**: orange speckle on the dark pillars
and pews (two rays a texel with no usable history, so nothing averages it). That is the missing camera block showing.

## Sets tried

- `phase6_fast`: runs, gate passes, speckle from the bounce. Not promoted.
- `phase6h` (the fallback): three boots, none reached a scene. It reaches the save list after 222 to 235 s where
  every other set, `phase6_fast` on the same host included, takes 137 to 142 s, and the route's time limit ends in
  the attract movie. The first two boots were under a load average of 55 from other sessions; the third was not and
  took 226 s. Cause not found.
- `phase6_live`: `phase6_fast` without `ssgi_bounce_half` and without `DM_HALF_RES_SSGI` (same host). Added to drop
  the speckle. Result below.

`phase6_live` was built (265 libraries, 7 min 35 s) and booted once: 252 s to the save list, and the route's limit
ended before the scene. No frame. So the slow boot is not `phase6h`'s alone: both sets built late in the session
booted about 100 s slower than `phase6_fast` did on its first boot. Not explained.

## Applied now

`phase5_1800p` at 1800p, shadow map 4096, with the window shaft fix. No Phase 6 set is applied: the only one seen
live (`phase6_fast`) speckles, and the two meant to replace it never reached a scene.

## Not done

- Phase 6 on the Stable, Greenhouse, Marketplace and Officers Academy.
- Lake Teutates with a Phase 6 set; `water_p6` and `env_sky_clouds` were not looked at live.
- 4K.
- The windowed launch with audio.

## Commands

```
python3 tools/nxremix.py apply --game fire-emblem-three-houses --res 1800p --shaders phase5_1800p     # applied now
python3 tools/nxremix.py run --game fire-emblem-three-houses
python3 tools/nxremix.py stop --game fire-emblem-three-houses
python3 tools/nxremix.py apply --game fire-emblem-three-houses --res 1800p --shaders phase6_fast      # Phase 6 as seen live (speckle)
python3 tools/phase6_bringup.py --step 3 --tiers 1800p --gate-ref phase5 --no-battlefield --fast-variants p6fast --host-commit ef00ca9c
```

## Next

1. Why `DM_CAMERA_BLOCK` writes no block (the table has 0 `mP2W` and 0 `vEye` check rows; the first G-buffer draw of
   a listed vertex shader should trigger it).
2. Why `phase6h` boots 90 s slower than `phase6_fast` on the same host.
3. With the camera block working, look at the bounce again before it goes into a default set.
