# Phase 5 report: deeper interiors, window shafts, SSR, contact shadows, a faster 4K composite (2026-11-27)

Host: nxnative `nxremix-gbuf` (branch from `nxremix-grass2`, one commit adding `DM_EXPOSE_SCENE_GBUF`). Shader set
`phase5` (4K) and `phase5_1440p`. Game-derived outputs are in the work folder (`p5/`, `runs/p5*`, `report/`).

## 1. Where the 4K frame went

Phase 4 was measured with whole-frame GPU time only. This time every encoder was timed (`DM_NVN_GPUPROF`, one frame
every 300; `p5/bin/prof.py`). The Cathedral at 4K, Phase 4:

| pass | GPU ms |
|---|---|
| composite (one full-screen draw: AgX, GTAO, sun bloom, haze) | 17.6 |
| world deferred lighting (`env_light`) | 5.5 |
| G-buffer (456 draws, parallax included) | 4.6 |
| everything else | 5.2 |
| frame | 32.9 |

Parallax was not the problem: the whole G-buffer pass is 4.6 ms. The composite was. Two variants split it:
without sun_post's bloom it was 9.3 ms (the bloom: 8.2 ms), without GTAO 10.6 ms (GTAO: 7.0 ms). The stock composite
is under 0.5 ms. Both costs are full-resolution taps scattered far from the pixel (an 18-tap bloom disk 130 px wide
with a per-pixel turn, GTAO slices 300 px long), which miss the texture cache at 4K.

## 2. Bloom from the game's own quarter-size chain (`bloom_bright`)

FE3H runs the classic HDR bloom chain every frame: a 4x4 downscale of the scene that already multiplies by the adapted
exposure (`2e7a0d00b92877b6`, so the composite's HDR units), a bright pass (`0a3918e02f132184`:
`c * saturate((lum - fThreshold) / (fMaxLum - fThreshold))`, 1.7 to 2.0, which keeps almost nothing in daylight),
blurs at 960x540 and below, and the composite adds `smplBloom * fBloomWeight`. The `bloom_bright` patch replaces the
bright pass's output with a soft-knee threshold of our own (threshold 1.3, knee 0.4, cap 4). The game's blurs spread
it; `post_light` adds it (a centre and a ring of six quarter-size taps, strength 0.5, warm). That is the half-resolution
bloom the plan asked for, without a new host pass: the game already had one. Raising the threshold from Phase 4's
0.7 to 1.3 is also the visual fix: walls and floors stop glowing; windows, sky and sunlit highlights still do.

## 3. Haze that knows it is indoors

Phase 4's haze started at 12 m, full at 60 m, which milked the Cathedral nave and the Marketplace's far wall.
Phase 5: from 45 m, full at 200 m, at most 12%, and scaled by the frame's sky fraction: 12 point taps of the scene
depth on a fixed grid over the upper frame (three a pixel, summed over the 2x2 quad with `quad_shuffle`). With no sky
on the grid the haze keeps 10% (`NXR_SUN_HAZE_INDOOR`). The Cathedral's pews, columns and altar get their depth back.

## 4. Window shafts

The sun shafts of Phase 4 march towards the sun and emit only from sky pixels; in every arrival camera the sun is off
screen, so they never showed, and interiors have no sky. `post_light` adds a second kind: an 8-tap march over the
bloom texture (quarter size, cheap) from the pixel towards the light. The direction is towards the relayed sun's screen
position (away from it when the game's own test puts the sun behind the camera), or from above (`NXR_PL_SHAFT_DIR`)
when no sun is relayed. Whatever the bloom chain kept (stained glass, a glass roof, a sunlit gate) streaks away from
the light. Scaled by the air in front of the pixel (none under 1.5 m) and by the sky fraction (full indoors, 35%
under open sky, where the sun shafts and haze already carry the light). Strength 0.22. In the Cathedral the altar
window now drops a warm beam across the nave floor.

## 5. Screen-space reflections on polished floors

The composite has no normals or gloss. A new host hook, `DM_EXPOSE_SCENE_GBUF=1` (nxnative branch `nxremix-gbuf`,
`docs/nxremix_hooks_proposal.md` there), binds colour attachment 1 of the scene-depth pass (the G-buffer) in fragment
texture slot 4 of every later pass that does not attach it; a 1x1 stand-in otherwise. FE3H's target 1 is RGB10A2:
the world normal octahedral in xy, gloss in z, a 2-bit material id in w (read from the deferred lighting shader's
decode, and checked with a debug inset: floors decode to +y, the Cathedral's aisle marble has the highest gloss, rugs
and characters 0).

Gloss alone does not single out marble (wood panels and pews are glossy too), so the gate is gloss (0.55 to 0.8) times
a world-up normal (y 0.75 to 0.92): floors only. The ray is marched in view space rebuilt from the depth (exact on a
flat floor), 16 steps quad-shared (each pixel tests every fourth step, the quad takes the earliest crossing, each pixel
refines its own ray with four bisections and rejects a crossing deeper than 4% of the distance), Schlick Fresnel
(F0 0.04), faded at the frame edge, at the end of the ray and for rays towards the camera, at most a 0.6 blend.
Seen with a hit-debug tint: hits on the far altar floor (characters, pillars), the floor beside the pews (the pews),
and under the player. The near aisle reflects mostly what is above the frame, which no screen-space method can show.

## 6. Contact shadows

A short march towards the sun over the scene depth (reach 3% of the pixel's distance, 12 steps quad-shared, occluder
thickness 1.2%, only within 30 m). The sun's view direction comes from its relayed screen position: a direction at
infinity projects to ndc (x / (z tan aspect), -y / (z tan)), negated when the sun is behind the camera. Strength 0.5.
Judged at full size on the Stable (sawhorse, kerb), Marketplace (bench and table legs, post base) and Greenhouse
(pot base, kerb foot): grounded, no halo or acne; a fine dither shows on vertical faces where the occlusion is partial
(the quad-shared march).

## 7. GTAO, quad-shared

`NXR_GTAO_QUAD 1`: each pixel of a 2x2 quad marches one of four slice directions (the quad shares one noise value),
and the quad averages the four results weighted by depth. Four directions for the taps of one; with 3 steps instead
of 4. The patcher refuses quad mode unless every hook is at the body's top level (quad operations need the whole quad).

## 7b. Parallax, steeper (`env_pbr_p5`)

Phase 4's distance LOD and grazing fade were already in the module. `env_pbr_p5` steepens them for 4K: full layers to
2.5 m, 4 layers by 6 m, none past 10 m (the module returns before its first sample), 14 layers at most, grazing fade
from cos 0.2. Measured: Academy 35.8 to 35.1 ms, Greenhouse 33.3 to 32.8 ms. Small: the G-buffer pass of those scenes
(9 to 12 ms) is mostly not parallax.

## 8. Shadows and characters

- `env_light_p5`: Phase 4's `NXR_SHADOW_POW` only reached the added GGX term. It now applies to the shadow buffer
  sample itself, so the game's own sun diffuse gets the tighter penumbra (1.35). Two of the daylight permutations
  read the shadow buffer; interiors keep their ambient and fills, so they do not go to mud.
- `char_npr_p5`: a Fresnel rim from depth-rebuilt normals towards a warm key light behind and above (strength 0.2,
  power 4), and a warm ground bounce on down-facing surfaces (0.06), both following exposure. A first strength of
  0.35 put grey speckle on cloth folds (depth normals are noisy there) and was lowered.

## 9. Proposed nxnative PR: `DM_EXPOSE_SCENE_GBUF`

Branch `nxremix-gbuf` (worktree `~/dev/nxnative/.claude/worktrees/nxremix-gbuf`), one commit `5ec33c0e`
`gfx/nvn: a colour target of the scene depth's pass in fragment texture slot 4 (DM_EXPOSE_SCENE_GBUF)`, on top of
`nxremix-grass2` (a69686e2). Not pushed. 3 files, +55/-6: `dm/gfx/nvn/nvn_remix.inc`, `docs/env_switches.tsv`,
`docs/nxremix_hooks_proposal.md`.

- With `DM_EXPOSE_SCENE_DEPTH=1` and `DM_EXPOSE_SCENE_GBUF=<n>` (1..7), colour attachment `n` of the pass the scene
  depth is taken from goes in fragment texture slot 4 of every later pass of the frame that does not attach it; a
  1x1 RGBA8 zero stand-in otherwise. No copy. The table grows to 5 slots only with the switch on; off, everything is
  as before.
- Tests run: `t_remix_ktx2` (3831 checks), `t_remix_ktx2_mtl` and `t_remix_grass` with the Metal debug layer,
  `test_docs.py`, `test_env_switches.py`. `scripts/regress.py check --games` was not run (it launches games; this
  session owned the only game slot). Live: about 30 FE3H runs at 4K with it on, no `[RED]` line from it.

## 10. Results

### Frame time at 4K (GPU median over 240 frames after arrival, `p4/bin/gpums.py`)

| scene | Phase 4 | Phase 5 | fps |
|---|---|---|---|
| Stable | 36.8 ms | 26.1 ms | 38 |
| Marketplace | 39.0 ms | 30.7 ms | 33 |
| Greenhouse | 41.1 ms | 32.7 ms | 31 |
| Officers Academy | 44.4 ms | 35.1 ms | 28 |
| Cathedral | 35.4 ms | 28.8 ms | 35 |

About 9 ms faster everywhere, with more on screen. The composite went from 17.6 ms to about 10 ms (Cathedral, 4K), the
parallax taper saved about 0.5 ms more. 40 to 60 fps at native 4K was not reached: what is left is the G-buffer pass
(5 to 12 ms by scene), the world lighting pass (4 to 7 ms) and about 10 ms of composite, of which GTAO is about 5.
The next cuts would be GTAO at a true lower resolution (a host pass) and the env_light pass.

At 1800p (`phase5_1800p`, MetalFX to a 4K screen): Officers Academy 24.7 ms (41 fps), Marketplace 22.0 ms (45),
Cathedral 20.7 ms (48): 4K output at 40+ fps with the full look. Why native 4K cannot get there from our side alone: in
the Academy the game's G-buffer and world lighting passes take 15-19 ms at 4K before any post.

At 1440p (`phase5_1440p`, the same look; GPU median): Marketplace 14.5 ms, Officers Academy 15.9 ms, Cathedral 13.2 ms:
60 fps in all three (Phase 4 at 1440p: 16.5 and 18.5 ms, the Academy at 54 fps).

Known nits: a faint dotted grain in the SSR on the side marble of the Cathedral (the quad-shared march at its
thickness limit); the window shafts read slightly green in the Greenhouse (they take the colour of what the bloom
kept, here sunlit leaves through glass).

### Strict UI gate

`core/critic/compare.py --strict-ui --ui-tol 0`, recipe mask, 4K stock shaders against Phase 5, best pair over
frame-counted bursts: **0 of 368,401 HUD pixels changed, max difference 0** on all five scenes: Stable, Marketplace,
Greenhouse (against `w17_base_stable`, `w24_stockshaders_fullenv_*`) and Officers Academy, Cathedral (against
`w27_base_*`); final set `phase5` and `pbr-cache-p5`, runs `p5F_*`. A 10-frame burst at 6-frame steps once missed the
minimap's pulse phase in the Greenhouse (2,851 pixels, max 2, all in the minimap boxes); a 20-frame burst at 3-frame
steps finds the matching phase.

### Textures: `pbr-cache-v5` live, and the cache the recipe uses

The 25 Nano + CC0 sets of `pbr-cache-v5` were run on all five scenes with the Phase 5 shaders (`runs/p5v5_*`): no
seams, the same frame time. By eye and by a sharpness measure (Laplacian variance of the Marketplace pebble field,
stable within a run): with the same shaders the Phase 4 hybrid sets of the Marketplace cobbles (`429e52d5b770946b`)
and paving (`2ed3eb22368d20f0`) score 3,397 against v5's 2,813, and v5 reads smoother and loses the paving's moss.
`pbr-cache-p5` is `pbr-cache-v5` (hard links) with those two sets from `pbr-cache-p4`; the recipe uses it. The other v5
sets stay: the Greenhouse flagstones, the Cathedral marble (8 sets; its gloss is what lets SSR find the aisle) and the
planks are as good or better. Full-resolution GTAO against the quad mode on v5: sharpness 2,973 against 2,813 for
1.6 ms; quad mode stays.

### Battlefield (Lake Teutates) and shell grass

**Reached.** The Remire save (File 2) could not be selected: the save list ignores injected presses after the first
one (a held direction runs to the end of the list). The route that works starts from the usual File 3 load and goes
through the calendar (`scenes/battle_lake.sh`, steps in `scenes/steps.py`): end free time (L, Yes), instruct
automatically, 25 A through the week's results, B B, the Sunday menu's Battle row, the Battlefield list's row 4
(Battle at Lake Teutates), deploy (Left, A), the pre-battle save prompt answered with B until it closes (never Yes;
the game's own "Before Battle" autosave lands in the run's sandbox save), replenish prompt (B), battle prep map.
FE3H's menus repeat a held direction after one or two frames, so menu moves are one-frame presses checked against the
purple selection frame in a screenshot (`menu:R`, `list:R`).

At 1800p: stock shaders 17.5 ms, Phase 5 22.9 ms (44 fps). HUD: the gold counter, the dialog body and its button are
pixel-identical to stock (403,730 pixels, max difference 0; the gold amount itself differs between sandbox runs).

**Red enemy previews.** Before battle the enemies are drawn as translucent red models. Phase 5 showed them grey: the
new key rim and bounce (`char_npr_p5`, lighting passes) brightened them and AgX desaturated the bright pink. Neither
patch alone does it (without the character patch, or without AgX, they stay red; Phase 4 keeps them red). Fix: the
added light fades out on strongly red pixels (`NXR_NPR_RED_GUARD` 1.4 to 1.8, red over the larger of green and blue);
forward character shaders also skip it on translucent output (`char_npr_p5f`, alpha under 0.98). Checked: the previews
are red again, and Byleth keeps the rim.

**Shell grass.** The battlefield's ground textures were dumped (`texdump_scene` at the prep map) and four tagged as grass
in `texture_rules.yaml` (`b759099b086616e6`, `889fa5b7692dec4a`, `db607b948b04c6ad`, `c3a06381d3fdcdef`; skip: no PBR
maps). The ground is drawn by FE3H's terrain technique (two land layers under a blend map), which had no grass hook; it
has one now (commit `b8906fa`, 16 of 19 terrain shaders, docs/phase3.md). Live on the battlefield the host draws the
shells (+4.9 ms at 1800p; +6.0 ms with blades 0.08 high), but no blades show: the shells are moved whole pixels up the
screen, which builds blades for the monastery's eye-level cameras and not for the battle map's steep, near top-down
one (the ground only turns a little softer and more matte). Grass on battle maps needs shells offset along the surface
normal or a steep-camera mode. On the monastery lawn it draws blades (Academy, gated at 0) at +13.6 ms at 4K. Opt-in
(`phase5g`, `run --grass`).

### Half-resolution GTAO in a host pass (`gtao_half`, nxnative `350ef43a` + `a675ffeb`)

A second proposed host hook, `DM_NXR_HALF_KERNEL=<file>` (branch `nxremix-gbuf`: `350ef43a` adds it and `dispatchThreads`
to the deferred-encoding recorder; `a675ffeb` fixes when it runs): the host compiles a compute kernel of ours at start
(`nxr_half`, written by `core/shader_patcher/half_kernel.py` into the set folder by `nxremix.py apply`; `run` sets the
switch), runs it once a frame on the scene depth into a half-size RGBA16Float texture, and binds that in fragment
texture slot 5. `gtao_half` reads it with a 3x3 depth-aware filter and falls back to quad GTAO on the stand-in. Set
`phase5h`. Strict UI gate 0 of 368,401 (Cathedral).

Three live rounds (Cathedral, 4K):
1. First trigger (the first pass opening while a scene depth is held and not attached): fired 0.8 ms into the frame,
   before the G-buffer, on the shadow map's depth; 3.4 ms for two slices at half size; 33.6 ms a frame (quad: 28.8).
2. Fixed trigger (`a675ffeb`: the scene depth was written this frame, its pass has ended, and the frame has reached the
   previous frame's depth rank): the log shows it after the G-buffer pass, on the 3840x2160 depth. One slice: 0.93 ms,
   composite 8.3 ms (was 10), 26.7 ms a frame. But one slice with a 2x2 upsample shows a cross-hatch on the floor.
3. Two slices and a 3x3 filter: the hatch is gone, faint horizontal streaks remain on the floor, and the frame is
   28.8 ms: no faster than quad GTAO.

So the host pass works and is in the right place, but at equal quality it does not beat the quad-shared GTAO in the
composite. The recipe stays on `gtao_p5`. A real win would need a cheaper kernel with temporal accumulation (the
host would have to keep last frame's result and a motion or depth reprojection), which is more than this phase.

### Shell grass on Phase 5

`phase5g` with `DM_SHELL_GRASS=1` on the Officers Academy (`runs/p5G_academy`, `runs/p5G2_academy`): the host draws shells
for six tagged lawn textures. Judged on the lawn behind the colonnade after a camera turn (`p5G2_academy/shots/walk_00`):
real blades with highlights, no floating shells, no seams against the stone, nothing on the HUD. Strict UI gate on
the arrival burst: 0 of 368,401 HUD pixels. Cost: 35.6 to 49.2 ms at 4K (+13.6 ms; Phase 3 measured about 4 ms on its
own scene). It works and is gated; at that cost it stays opt-in (`apply --shaders phase5g`, `run --grass`), not default.

### Offline suites

core (99, with `test_post_light.py`), res_scaler 32, critic 42, CLI 30, assets 143: all pass.
