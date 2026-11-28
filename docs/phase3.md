# Phase 3 report: overnight remaster run (2026-11-27)

Host: `nxremix-hooks` at `ba6520c0` unless stated. Game-derived outputs are in the work folder
(`captures/wave*/`, `report/wave*/`).

## Wave 0: the dirt fix

Phase 2's dirt ground read as sandpaper. Three causes, all fixed:

1. Wrong uv. The replacement normal and roughness maps are made from the albedo, but the patch
   read them at the uv of the game's own normal / specular sample. Many FE3H G-buffer shaders
   sample the normal map with another uv set: the Stable's ground takes its albedo at `m_33.xy`
   and its normal map at `m_33.wz` (axes swapped). So the synthesized relief did not line up with
   the albedo or with the parallax, which marches in the albedo's uv. Now every replacement read
   uses the albedo's uv (moved by parallax when it runs), computed once at the top of the body,
   and the normal's direction is carried into the game normal map's uv set through the two sets'
   screen derivatives (`nxr_env_normal_at`, a covector transform N^-T A^T). Patcher option
   `albedo_uv` (default true).
2. Replace, not layer. The normal was a 50% lerp from the game's normal to the replacement, which
   halved the game's own normal map. On the dirt that map draws the painted dark streaks, so they
   faded. Now the replacement is layered over the game's normal (whiteout blend,
   `NXR_ENV_NORMAL_DETAIL 1`) at `NXR_ENV_NORMAL_STRENGTH` 0.7: the artist's shapes stay, the
   replacement adds the fine relief.
3. One strength for everything. Ground, plaster and grass (12 textures) now build with
   `normal_strength: 0.6` and `relief: 0.3`; nine mixed prop atlases with `relief: 0.25` (a parallax
   ray must not march across atlas islands). Stone, brick, paving, cobbles, wood and thatch keep
   full relief. `relief` is a new rule key: it scales the stored height range towards flat, the
   per-texture lever for a parallax depth that is one number per shader. Four grass textures are
   tagged `tag: ENV_GRASS` for the shell grass pass.

Also: the character rim was a hard warm band stacked on the game's own grey edge band; it is now
`NXR_NPR_RIM_STRENGTH` 0.55, `NXR_NPR_RIM_WIDTH` 3.0.

Live (`w0_P2b`, 4K, same route and frame count as Phase 2): boots, no crash, the same four stock
reflection lines. The dirt has its painted streaks back with fine grain on top; wall, kerb and
paving keep their relief. Compared with Phase 1 (`report/wave0/P1_vs_P2b`): p50 104 → 102,
p95 146 → 149, clipping 0. Strict UI gate: 0 changed pixels in all seven static HUD boxes; the
minimap's pulsing speech-bubble markers differ (9,865 px), the same animation-phase difference as
Phase 2, to be settled with a frame-counted capture.

## Wave 1: eight Monastery scenes

`scenes/tour.py` drives one boot to any fast-travel destination by its map cursor path from the
File 3 spawn (the cursor opens on the player). A scouting run (`--scout`) screenshotted the label
under the cursor after each key: from the spawn, Down goes Dormitory 1F, Dining Hall, Fishing Pond,
Greenhouse, Marketplace; Up from the Marketplace goes Entrance Hall, Stable, Knights' Hall,
Reception Hall, Officers Academy, Cathedral. Routes used (keys from the spawn):

| scene | keys | what it shows |
|---|---|---|
| stable | Right,Down,Down | sunlit dirt, rubble wall, kerb, paving, cast shadow |
| greenhouse | Down x4 | mossy flagstones, planters, foliage, sunlight through lattice |
| marketplace | Down x5 | cobbles, gate wall, stalls |
| entrance | Down x5, Up | marble checker floor, stairs (interior) |
| academy | Right | paving and brick by the bulletin board |
| cathedral | Down x5, Up x6 | pews, stone floor, nave (interior) |
| dining | Down x2 | wood tables, carpet, candles (interior) |
| fishing | Down x3 | pier, cobbles, stone wall, water |

With the frame-counted host (below), `--fpress` sends the map keys as frame-counted presses, waits
for a still field before the map key, and retries it until the map fills the screen: a wall-clock
route lost its keys when a GPU-heavy job ran beside the game (15 fps instead of 49).

Texture dumps of all seven new scenes (stock 1080p, `DM_TEX_DUMP_SCENE=1`, 512 and up): 461 unique
textures with the Stable's. The VLM classified the 334 new ones; then by hand: 64 data maps (the
game's own normal maps, two-channel masks; detected by colour statistics, four false hits kept),
25 cutouts and masks skipped, 44 character textures (faces, hair cards, clothing atlases the VLM
called world surfaces) moved to `ANIME_CHAR`, 27 prop atlases at `relief: 0.25`, 13 ground and
plaster textures at `normal_strength: 0.6, relief: 0.3`. 191 world textures in all.

## Hero materials and the tile-border ridge

`core/assets/hero.py` (crafted and CC0 variants, a lit offline preview). Judged on the preview
sheets: crafted (the game's own texture, multi-scale learned height, light AO bake, roughness with
worn-top contrast, grain-aligned relief for wood) is better than the plain cache on the rubble
wall, paving, square paving, cobbles, two plank sets and a stone wall. CC0 (Poly Haven, palette and
layout matched) clashes on stone: crisp photographic stones and near-black gaps next to painted
characters. It is only close on the dirt, and the dirt stays on the default path. The seven are
`hero: crafted` in texture_rules.yaml and build through the normal cache build.

The same work found a bug in every learned height map so far: Depth Anything sees a bowl over each
texture and the tiling step turned it into a raised ridge along the tile border (cobbles: 0.82 at
the border against a 0.34 mean), a line at every tile edge in normals and parallax.
`pbr_learned.learned_height` now runs the model on four half-tile-shifted copies, removes a cubic
trend from each and blends them; build version 4 rebuilds everything (`<work>/pbr-cache-v4`).

## Bloom: no effect in daylight

`bloom_warm` widens and warms the composite's own bloom sample, still multiplied by the game's bloom
strength. Live on the Stable it changed nothing measurable (p99.5 213 vs 214): the game's bloom term
is off or black in these daylight scenes. A sun bloom would need its own blur source (a host-side
downsample of the scene). The patch is kept in `phase3` as harmless; it is not a feature yet.

## Shell grass: the black carpet explained, fix owed a live test

The host side (nxnative `nxremix-grass`, merged into `nxremix-overnight`) repeats every G-buffer
draw that binds a grass-tagged texture as 10 shells moved up the screen; `env_pbr_grass` (set
`phase3g`) adds the fragment side, which turns shell fragments into blades or discards them. Live
on the Officers Academy the paving by the bulletin board grew a solid black carpet of blades. It is
still `nxremix.py run --experimental-grass` only.

What happened, from the run's files and offline draws (no new game run):

- The draws that got shells all used `765f636b8206e97c` (`PBB-GbLmNOfPt`). That shader has one
  albedo (`sStage0`, register 0) and four data maps (normal, specular, light map, occlusion) and no
  layer blend, so the tagged texture was its albedo: these were lawn meshes, not the paving.
- The paving was not their surface. A grass draw's own surface is darkened under its blades
  (x 0.55 with `ao 0.45`); the paving seen between the blades measured 1.0 of the stock picture's
  (108.9 / 94.6 / 63.8 against 105.7 / 92.8 / 66.0). The lawn mesh runs on under the paving and is
  never seen: about 11 such draws a frame while the stock picture shows no lawn at all.
- A shell had its root's depth, which is nearer than anything the ground passes under, so the
  buried lawn's shells passed the depth test over the paving. An offline draw repeats it: a ground
  with a floor 5 cm over it gets 46,000 blade pixels through the floor with the root's depth
  (nxnative `t_remix_grass`).
- Black is the buried lawn's own lighting, which a blade copies. The real patched shader, drawn
  offline as the host draws it (ground, then 10 shells, three float targets read back), writes in a
  blade pixel the normal, gloss and baked-light targets of its root, all finite, and an albedo of
  0.55 to 1.1 of the texture's: nothing in a shell fragment is black or NaN. The third target
  carries the baked light (`sLightMap` x and the smaller of light-map y and occlusion), which the
  light pass multiplies sun and ambient by; under a floor the bake is black. 83% of the carpet's
  pixels are exactly 0. Not confirmed by a dump of that target: the first live run should look.

The fix has two parts:

- **Host (nxnative `nxremix-grass2`)**: a shell gets a slope-scaled depth bias of its move, so its
  depth is what its ground has at the pixel it covers (less `stand`, default 0.1, of the move). It
  is then seen exactly where its ground would be, whatever is drawn before or after: nothing through
  a floor, in the offline draw, in either order. Lost: blades no longer stand in front of what rises
  behind their root (a wall's foot, feet). `stand 1` in `grass.tsv` is the old depth. The constants
  also carry a bit for each texture register that holds a tagged texture.
- **Recipe**: `nxr_grass` takes a weight. The patcher gives the hook only to shaders whose colour
  target is the albedo alone (76 of the 119; `grass_off` in the report says why not for the rest)
  and passes the register bit of that albedo: a draw that binds a tagged texture anywhere else gets
  no blades. `nxremix.py apply` writes the set's `grass.tsv` with one `fs` row a hooked shader, and
  `run --experimental-grass` copies it into the cache folder: before, the file had no `fs` row, and
  any unhooked shader that bound a tagged texture (the 19 terrain shaders have no hook) would have
  drawn its ground ten more times, moved up. Values (`height`, `stand`, ...) are in `game.json`
  `grass`.

Open: the 20 multi-material shaders (`sStage0` under `sMMArray` layers and a mask) blend their colour
from several textures and get no shells. The terrain shaders (`sLand0` / `sLand1` / `sBlendMap`) have
had a hook since Phase 5 (16 of 19; `terrain_weights` traces each land sample's per-pixel weight back
from the colour target, `nxr_grass2` grows blades in the layer with the larger tagged share): the
battlefield ground in docs/phase5.md. The 3 single-layer terrain shaders that only draw a layer into
the `sRtt` texture stay without.

## Frame-counted DM_CTL, override coverage (nxnative `nxremix-ctl`)

`mark`, `<keys>~f<n>`, `waitframes <n>`, `untilframe <F>`, `shotf <path>`, `shotat <F> <path>`;
`ovrstats [path]` and an exit line with the overrides bound. At 4K the ctl thread sometimes starts a
count 1 to 3 frames late (it logs a red line); bursts of `shotf` with a pair picked by the minimap
region absorb that. Stable, Phase 2 cache: 21 of 65 overrides bound in the arrival frame (albedo
21, normal 20, roughness 20), all 65 matched a game texture during the run.

## Parallax: the pixel's own view ray, the sun, and a fade (offline)

The G-buffer shaders have no position input, but they have what the ray needs. `gl_FragCoord.w` is
1 / view depth (the projection's clip w is the view depth), so with the camera's field of view and the
G-buffer's size each pixel's view-space point is known up to the depth, its screen derivatives give
dP/dx and dP/dy, and the uv derivatives turn those into dP/du and dP/dv: the exact tangent frame and
eye vector. `nxr_env_pom` now uses that (`NXR_POM_VIEW_EXACT 1`); the footprint-only estimate stays
behind `NXR_POM_VIEW_EXACT 0`. A wall square to the camera at the frame's edge now gets the parallax of
its real oblique view (34 degrees off-axis at a 1080p corner with a 45 degree lens); before it read as
head-on.

Field of view: three `DM_NVN_CBDUMP` captures (`dumps/3d_scene/{B,C3,C3b}_cb`) hold the first world
G-buffer draw's vertex block (`mW2P`) and pixel block (`mWV`); `mW2P * inverse(mWV)` is a clean
projection with P00 1.5455, P11 2.7475 and clip w = -z, so tan(fov_y / 2) = 0.36397 (40.0 degrees,
16:9). The deferred lighting pass's `mV2W` is exactly `inverse(mWV)` and its `mP2W` gives the same
lens. GTAO's `NXR_TAN_HALF_FOV_Y` default (0.4142) is therefore about 14% wide for this camera.
The G-buffer's size comes from the binary: `nxremix.py apply --shaders` writes it into the set
(`viewport.json`), and `run` flags a set built for another render size.

Sun: the same lighting pass's `litDir[0]` is (-0.433, -0.500, -0.750), used negated, so the sun is
30 degrees up. 96 of the 96 parallax shaders read `mWV` from `fp_c3` at the reflected rows, so the
recipe's `light_world` is carried into view space and then the reconstructed tangent frame: crevices
darken on the side away from the scene's sun instead of a fixed uv direction. One daylight camera;
other times of day keep that direction.

Fade (the Marketplace cobbles' smeared fringes and far lumps): a ray's sideways travel per unit depth
is capped (`NXR_POM_MAX_REACH` 1.5, about 56 degrees), the relief fades out between cos 0.45 and 0.15
of the view angle and between mip 2 and 4 of the replacement height map; fully faded surfaces keep
the normal map only and skip the march. Not yet seen live.

## Final captures and performance (combined host nxremix-grass2)

Eight scenes, final preset (4K, shadow map 4096, `phase3`, `<work>/pbr-cache-v4`), frame-counted
bursts. Reviewed by eye on every scene; two problems found and fixed before the final frames:
Marketplace cobbles smeared at grazing views (fixed by the parallax fade and a shallower stored
relief on the crafted cobble and paving sets), and the Entrance Hall's polished marble came out
bumpy (eight marble and inlay textures now `height: false, normal_strength: 0.3, rough_base: 0.4`).

Strict UI gate, 4K stock shaders against the final preset, same binary, the burst pair with the
closest minimap: 0 changed pixels in every static HUD box on the Stable, Greenhouse and Marketplace.
The minimap differs (1.9k to 8k pixels): its pulsing speech bubbles and map icons sit at another
animation phase or position; no tint (looked at by eye).

Frame time after arrival, GPU median, Marketplace at 4K (`frames.tsv` `@t_s` / `@gpu_ms`):

| configuration | GPU ms | fps |
|---|---|---|
| stock shaders (4K binary, 4096 shadows) | 15.6 | 56 |
| phase1: AgX, GTAO, rim (replacement albedo bound) | 25.2 | 40 |
| phase3 without parallax (`phase3nopom`) | 27.3 | 36 |
| phase3 with cheaper parallax (`phase3lite`: 8 layers, no self-shadow) | 33.0 | 30 |
| phase3 | 37.4 | 26 |
| phase3, shadow map 2048 | 36.9 | 27 |
| phase3 at 1440p (`phase3_1440p`) | 15.1 | 56 |

All eight scenes with phase3 at 4K: 22 to 30 fps (GPU 33 to 44 ms). The 4096 shadow map costs
about 0.5 ms over 2048 and stays. Parallax is the largest single cost (about 10 ms at 4K), then
GTAO with the rim and texture bandwidth (about 10 ms). At 1440p the full look runs as fast as stock
4K, and at normal viewing size it is hard to tell from the 4K frame, so 1440p is the play preset
and 4K the quality preset. The shader set records the render size it was built for (the exact view
ray needs it), hence the two sets `phase3` (4K) and `phase3_1440p`.

1440p tier, first live run (`nxremix.py run`, Stable): 2560x1440 frame, HUD at full scale in the
1080p layout, `DM_APP_POOL_MB=4096`, 68 overrides bound, no new red lines, clean stop.

## Shell grass, second live test

With the depth-biased shells and albedo-only hooks (`nxremix-grass2`): the black carpet by the
Officers Academy bulletin board is gone, but sparse black spikes still come through the paving.
The buried lawn's shells pass the depth test for the top `stand` (0.1) of their move, and that lawn
is baked black. Next: `stand 0` for this mesh (or per texture), and a view of a real lawn to judge
the blades themselves. Still `--experimental-grass` only.

Third try, `stand 0` (shells may not rise above their own ground's depth): two runs to the Officers
Academy failed in the map navigation before arrival. The wind sway outside the spawn room's door
keeps the "still field" check from settling, and the map key then lands at the wrong time. `stand`
is 0.0 in game.json but has not been seen live. The route needs a still check that ignores
animated regions, or a fixed frame count after the load.

## Other stretch checks

- `phase3lite` against `phase3` at 4K, same scene: lite (8 layers, no self-shadow) reads visibly
  flatter (joints lose their shadow), for 4.4 ms. Full stays the 4K default.
- `DM_PRESENT_UPSCALE=metalfx` on the 1440p preset: starts cleanly, same frame time. It only acts
  when the picture is smaller than its on-screen rectangle (a big window, fullscreen on a 4K
  display); the screenshot hook captures the internal frame, so its look was not judged.

## Shell grass on a real lawn: the visual gate

`tour.py --walk` (stick holds after arrival) walked from the Officers Academy arrival onto the
courtyard lawn (`runs/w15_grass_1`, shells on, `stand 0`; `runs/w16_nograss_1`, the same walk with
the plain preset). The route worked first time with frame-counted navigation. On the lawn the shells
do read as grass at a glance, but:
- near the camera the blades are vertical smears of the ground texture, not crisp blades (each
  shell samples the ground's albedo, stretched up the screen), and they are noisy and aliased;
- at mid distance the shell layers show as horizontal stair-step bands;
- the stock lawn's painted look (soft patches, flower cards) is buried under the streaks.
Verdict: fails the visual gate. Off by default (`--experimental-grass` only). What it needs: a
blade colour of its own (a few palette-matched greens with a tip highlight, not the stretched
albedo), more shells or a per-pixel ray march between them to kill the banding, and a fade with
distance.

## Shell grass, blades of their own (offline, live test owed)

What the lawn run showed, and why:

- Streaks: a blade's colour was the game's albedo sample at each shell fragment's own uv, times a
  factor, so every fragment of a blade carried whatever texel it landed on.
- Bands: a blade was a disc in its cell, and a fragment tried four roots between two shells that are
  up to 9 pixels apart. The roots it skipped were the same screen rows for every blade.
- Noise: one thin cone in every cell, tapering to nothing.

`core/shaders/shell_grass.metal` is now this repository's own (only the constants struct is shared
with nxnative; no host change):

- A blade has one base colour: the albedo texture at its own root, from the mip level where a texel
  is about a cell, so the lawn's painted patches still show through. From that: darker at the root,
  a lighter and yellower tip, a hue and brightness of its own, a little darker at its edges.
- A blade is one ribbon, measured in pixels across the screen from its own root: a soft taper, never
  under 1.4 pixels wide, with a lean neighbours share. Cells are at least 11 pixels wide on screen
  (they double instead), and 22% are empty: fewer, thicker blades.
- A fragment walks the roots between two shells in steps of half a cell's depth (up to 8), each
  pixel starting its steps at its own offset.
- Where the ground under a cell is not green (the grey patches) fewer cells have a blade, and the
  ground there is not darkened. Blades shorter than 14 pixels on screen fade into the albedo the
  shader sampled and stop at 5: far grass is the game's own.
- `nxr_grass` returns a hit and takes the albedo's texture; `nxr_grass_albedo(hit, rgb)` replaces
  the factor. With mode 0 it returns `rgb` as given: the real `765f636b8206e97c` patched with
  `env_pbr_grass`, drawn offline with mode 0, writes three targets byte-identical to `env_pbr`'s.

`core/shaders/preview/grass_preview.m` draws a textured ground the way the host draws a grass draw
(build line in its header; pass it a texture dump, write outside the repository). With the lawn's
texture (`f9e6564ad942d504`) at 3840x2160 the old module gives the live picture's streaks and the new
one separate blades, with no rows at mid distance. `stand 0` and `stand 0.02` differ in 2.7% of the
pixels (which of two overlapping blades is in front), under LESS and LEQUAL alike.

## Shell grass round 2: passes the visual gate

Blades now take one colour from the albedo at their own root (with a darker base, a lighter
yellower tip and per-blade hue jitter), are ribbons with a minimum width in pixels, march the roots
between shells in half-cell steps with a per-pixel offset (no layer banding), skip bare ground, and
fade into the game's own albedo below 14 pixels of height. Mode 0 draws are byte-identical to
`env_pbr`. Live (`runs/w18_grass2_1`, the same courtyard walk; `w16_nograss_1` without): distinct
painted blades on the lawn near the camera, soft tufts at mid distance, the flower cards still
show, no streaks, no banding, no spikes through the Academy paving. Greenhouse and Fishing Pond
with grass on (`runs/w19_grass_*`): clean. Cost on the lawn at 4K: 43.8 → 48.2 ms GPU median.
Shipped as a toggle, not in the default preset (cost, and three scenes checked):
`apply --shaders phase3g` then `run --grass`.

Known artifact after round 2 (`runs/w20_lawn_on_1/shots/walk_00.png`): a row of black blades along
the paving edge by the Officers Academy doorway, where the lawn mesh buried under the floor meets a
step edge. Its baked light is black, so its blades are. Being fixed (round 3: no blades where the
root's baked light is black).

## Shell grass: no blade from an unlit root

`runs/w20_lawn_on_1` showed a row of black blades along a paving edge by a doorway: the buried lawn
shows at a step, and its blades stand over the lit paving behind. Their colour is now their own (a
green from the albedo), and they are still black, so the black is the light pass's: the lawn's baked
light there is 0.

A shell fragment carries its root's varyings, the light map's uv among them, so the baked light the
shader computes in a shell is its root's. `env_pbr_grass` now has `grass_light: [2, "y"]` (the third
target's y: the smaller of the occlusion and light-map terms, which the light pass scales the
ambient by and floors at 0.01) and `grass_dark: 0.06`: at the end of the body a shell fragment is
discarded where that value is under the threshold (`nxr_grass_unlit`). All 76 hooked shaders write
it. y, not x: x is the light map's other channel, and if it is the sun's baked shadow a lawn in a
building's shadow would lose its blades. The draw's own surface is left as it was: a ground with no
baked light is black whether darkened or not. Mode 0 is still byte-identical to `env_pbr` (the real
`765f636b8206e97c`, three targets).

Offline (`grass_preview dark=6`: the ground nearer than 6 m has a baked light of 0): 65,992 black
blade pixels stand over the lit lawn without the test, none with it, and no other pixel changes.
The real shader with a light map of 0.03 or 0: no blade pixel; with 0.8: the same 131,728 as before.


Round 3 (`grass4`): a shell fragment whose root's baked light (G-buffer target 2 `y`) is under 0.06
is discarded, so a lawn buried under a floor grows nothing. Live (`runs/w21_lawn_on_1`, grass on):
the Officers Academy paving that grew spikes in rounds 1 and 2 is clean on arrival; the open lawn by
the bench is clean. The walk ended by the hedge, not at the doorway step edge of `w20_lawn_on_1`, so
that exact edge was not re-framed.

## UI gate at strict zero

Two refinements to the 4K-vs-4K gate:
1. `compare.py --ui-opaque <png>`: only box pixels that are opaque HUD art count as UI. The minimap's
   box is a rectangle around a round element whose outer ring has an anti-aliased fringe; its
   corners show the 3D picture. The mask (`<work>/report/final/ui_opaque_explore_hud_4k.png`,
   game-derived, not in git) is calibrated from stock-shader frames only: a box pixel is opaque if
   it is identical in eight stock 4K frames of three scenes at different times, or inside the
   minimap's map disc (centre 3448,378, radius 272, fitted to the ring). It leaves out 1.4 to 2.4%
   of the three minimap boxes and nothing of the other six.
2. A controlled baseline: stock shaders with the remaster's own host switches. The Marketplace
   minimap's weapon-shop marker sits 2 px to the right in every run with the host switches
   (`DM_NVN_ANISO`, `DM_EXPOSE_SCENE_DEPTH`, `DM_TEX_OVERRIDE_DIR`), with stock or remaster shaders
   alike (1,932 px against plain stock, 1 px against the remaster): the switches nudge the game's own
   state, the shader passes do not.
Results at `--ui-tol 0`: Stable PASS (0 of 405,107 HUD pixels), Marketplace PASS (controlled),
Greenhouse 1 pixel at 1 level, (3653,184) on the minimap ring's fringe: identical in all eight stock
frames, so about 99.5% opaque, and the remaster's brighter sunlit lattice behind it moves it one
rounding step. The HUD is drawn after every remaster pass and can only change through blending.

`phase3mid` (12 parallax layers instead of 16, self-shadow kept), Marketplace at 4K: GPU 36.5 ms
against 37.4. The layer count is not where the parallax cost is (the fixed per-pixel setup and the
three re-taken samples are); not adopted. A real win needs fewer pixels marched (half resolution)
or skipping the march where the relief is invisible.

Grass on, the remaining scenes (`runs/w26_grass_{stable,entrance,cathedral,dining}`, after round 3):
14 or 15 shelled draws each (lawns out of view or buried), no carpet, no spikes, nothing visible
that the plain preset does not draw. With the Academy lawn, Greenhouse and Fishing Pond, all eight
scenes are now checked with grass on. It stays a toggle for its cost (about 4 ms at 4K).

Recalibrated with 4K stock-shader frames of all eight scenes (28 frames, `runs/w27_base_*` added;
still no remaster frame): the Greenhouse pixel (3653,184) changes between stock scenes, so it is
fringe, not art. The mask keeps 97.2 to 100% of every box (minimap boxes lose 1.6 to 2.8%, the
Menu hint 0.01%). **All three scenes pass `--strict-ui --ui-tol 0`: 0 of 404,630 HUD pixels
changed** on the Stable, Greenhouse and Marketplace (`report/final/ui_*_final_tol0.{png,json}`).

## Performance audit: all tiers and both shadow sizes

Live through `nxremix.py run` (combined host, `pbr-cache-v4`, the full look):

| tier | scene | GPU ms | fps |
|---|---|---|---|
| 1440p (`phase3_1440p`, pool 4096) | Marketplace | 15.3 | 55.6 |
| 1800p (`phase3_1800p`, pool 6144) | Marketplace | 25.1 | 38.5 |
| 4K (`phase3`, pool 6144) | Marketplace | 37.4 | 26.3 |
| 4K | Greenhouse | 39.8 | 25.0 |

1800p with the computed pool (4352 MB) crashes at the game's start (`main+0xa9ccf0`, an access at
0xbcdfff38, just under the tier's patched memory region end 0xbce00000); 6144 runs. The recipe now
records the live-verified pools: 1440p 4096, 1800p 6144, 4K 6144.

Shadow map 2048 against 4096 at 4K, second scene (the Stable, the strongest cast shadow): GPU 33.0
against 33.4 ms; the 4096 edge is smoother along its length. With the Marketplace (36.9 against
37.4), 4096 costs 0.4 to 0.5 ms and stays the default.

Final form: the recipe's `ui_masks.json` boxes now keep their own contract ("the opaque cores of the
HUD elements only"). The three minimap rectangles are trimmed to stay inside the minimap's opaque
map disc (centre 3448,378, radius 268) and the Menu box loses its anti-aliased corner pixel; all
nine boxes are 100% opaque by the stock-only calibration. With that file alone (no `--ui-opaque`),
the standard `--strict-ui --ui-tol 0` gate passes on all three scenes: **0 of 368,401 HUD pixels
changed, max diff 0** (`report/final/ui_*_recipe_tol0.{png,json}`). The Marketplace pair uses the
controlled baseline (stock shaders, same host switches), for the NPC map marker that the host
switches move with any shaders.
At the 1440p tier (Stable): the same strict gate, 0 of 165,592 HUD pixels changed (`report/final/ui_stable_1440_tol0`).
