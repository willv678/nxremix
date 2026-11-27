# Phase 4 report: lighting, sun bloom, shafts and haze (2026-11-27)

Host: nxnative `nxremix-grass2` (the recipe host). Game-derived outputs are in the work folder
(`p4/`, `runs/p4_*`, `report/p4/`). Shader set `phase4` (4K) and `phase4_1440p`; texture cache
`pbr-cache-p4`.

## 1. The world deferred lighting pass (`env_light`)

FE3H lights every world pixel in one full-screen pass (ENV_WORLD `deferred_light`, technique
`PBDS-Cll...`, 8 permutations; the Stable, Marketplace and the other daylight scenes draw
`f54830a75e07e14a`). It reads the G-buffer (target 0 albedo + metalness, target 1 normal + gloss,
target 2 baked light and sun visibility), the screen-space shadow buffer, an ambient irradiance
cube, a reflection cube and a light propagation volume, and three directional lights from its
uniforms: `litDir[0]` / `litCol[0]` is the sun (world direction towards it 30 degrees up, the same
one env_pbr's parallax self-shadow uses), `litDir[1..2]` / `litCol[1..2]` are two flat fills.
Characters are lit by a separate pass (CHAR_CEL `deferred_light`) and are not touched.

How the shader was read: the translator writes the sun term as `N * -litDir[0].x`, then
`fma(N.y, -litDir[0].y, ..)`, `fma(N.z, ..)`, clamped (N.L), and its Blinn-Phong half vector as
`V + -litDir[0]` per component; the sun's visibility is `min(shadow buffer, target 2 y)` times
`mix(1, target 2 x, vOccRate.x)`. The constant-buffer dumps in `dumps/3d_scene/*_cb` are of the
character pass that shares the draw's pass, not of this shader: their layout does not match its
reflection, so the patch never relies on uniform values, only on the code's structure.

The patcher (`core/shader_patcher/env_light.py`, module `core/shaders/env_light.metal`):

- every read of the sun colour uniform is multiplied by `NXR_SUN_K` (gain and a golden tint), so
  the game's own sun diffuse and specular both rise; the two fills by `NXR_FILL_K`;
- the irradiance cube sample by `NXR_AMB_K` (lower, slightly blue), the LPV and the reflection
  cube scaled down: shade gets deeper and cooler while lit surfaces keep their colour;
- a GGX sun specular (Smith height-correlated, Schlick, F0 0.04 or albedo for metal, roughness
  1 - gloss floored at 0.35, capped) added to the output with the same visibility the game uses.
  3 of the 8 permutations get it (the daylight ones with the shadow buffer); 2 sample a shadow
  map directly and get no GGX (an unshadowed highlight is worse than none), 3 lack a G-buffer
  target.

Final values: sun x1.7 tinted (1.05, 1.0, 0.86), fills x0.65, ambient x0.62 tinted (0.93, 0.99,
1.10), LPV x0.75, reflection x0.9, GGX 0.9. All 8 permutations compile; tests in
`core/tests/test_env_light.py`.

Round 1 (sun 1.45, ambient 0.8) was too polite: the Stable went p50 103 to 116, warmer, but the
Academy barely moved. Round 2 is what ships.

## 2. Sun bloom, shafts and haze in the composite (`sun_post`, `sun_relay`)

Why the game shows no daylight bloom: its bright pass keeps only HDR luminance between 1.7 and
2.0 and the composite adds it at weight 0.1. Its light-shaft passes do run in daylight, but the
radial step is tiny, so their buffer is a soft quarter-size copy of the far scene.

- `sun_relay` (on the last light-shaft pass, `774575fd75877dca`) writes the game's own sun screen
  position (`vLightShaftLightPos`, NDC and its depth gate) and a marker into the alpha of four
  texels of that pass's target. The composite only reads rgb of that buffer, so nothing visible
  changes.
- `sun_post` (in the composite, before the tonemap, so before every UI pass): bloom from the
  thresholded scene in the same HDR units AgX sees (soft knee, cap, two golden-angle disks with a
  per-pixel rotation, warm tint); sun shafts marched over the game's shaft buffer towards the
  relayed sun, only from sky pixels by scene depth (slot 1), fading as the sun leaves the frame;
  and a warm aerial haze by linear view depth (FE3H units are centimetres: start 12 m, full at
  60 m, at most 16%).

Final values: bloom 0.35 over threshold 0.7, radius 6% of the frame height; shafts 0.4; haze 0.16.
In the eight tour scenes the sun is never on screen at the arrival camera (the Stable's relayed
sun sits far off frame), so the shafts are wired and gated but not seen in these frames; bloom and
haze are what shows (Cathedral windows, the far nave, the Marketplace gate).

## 3. Parallax distance LOD and hero surfaces

- POM LOD (`env_pbr_sample.metal`, `pom_lod` [near, mid, far] in metres): full layers to near,
  tapering to 4 by mid, relief faded to zero by far, and past far the module returns before its
  first texture sample. Shipped at [3, 7, 12] for env_pbr (the lite / mid / grass variants keep
  [6, 12, 18]).
- `hybrid2k` hero sets (`core/assets/hero.py`): the crafted set's layout and painted colour, with
  CC0 (Poly Haven) height and normal detail finer than two source texels, chipped rims, shallow
  joints, dry roughness. Built for 8 surfaces; 3 accepted on lit previews (cobbles
  `429e52d5b770946b`, paving `2ed3eb22368d20f0`, planks `6d8fb9634be0fee4`), 5 rejected as not
  clearly better (rubble wall, stone wall, square paving, greenhouse flagstones, Academy brick).
  Live, the new paving reads warmer and less crumpled than v4 but a little flatter: acceptable,
  not a clear win. Cache `pbr-cache-p4` (v4 hard links plus the three new sets).

## 4. Checks

- **Strict UI gate, zero tolerance, recipe mask** (`core/critic/compare.py --strict-ui --ui-tol 0`, 4K stock
  shaders against the final `phase4`, best minimap phase over a frame-counted burst): **0 of 368,401 HUD
  pixels changed, max difference 0** on the Stable (`p4_F_stable` vs `w17_base_stable`), Marketplace
  (`p4_F_marketplace` vs `w24_stockshaders_fullenv_marketplace`) and Greenhouse (`p4_F_greenhouse` vs
  `w24_stockshaders_fullenv_greenhouse`); the same with the Nano cache. A three-frame burst can miss the minimap's
  pulse phase (7,172 pixels, max 6, all inside the minimap): that is animation, not the patch; ten frames find the
  matching phase every time.
- Tone (4K, Phase 3 to Phase 4): Stable p50 103 to 124, Marketplace 114 to 127, Greenhouse 79 to 88, Cathedral
  36 to 47, Academy 92 to 87 (mostly shade, which went deeper). Clipping unchanged (0.18 to 1.45%, the same as
  Phase 3 per scene); black crush went down in every scene (Greenhouse 9.0% to 6.6%, Marketplace 4.3% to 2.2%).
- Characters: their lighting pass is not patched; checked by eye in all five scenes (no change to faces, hair, cloth).
- No crash in about 25 live runs; same stock red lines only. Offline suites green: core + CLI + env_light + sun_post
  + showcase (unittest), res_scaler 31, critic 42, assets 143.
- Tour fix: a slow load (new shader libraries) left the loading card on screen, which passed the still-field check,
  and the map key went into the load. `tour.py` now waits for the spawn room's reference before the map key.

### Phase 4 + Nano textures

`pbr-cache-nano` (25 custom 2K sets, made outside this session) against `pbr-cache-p4`, same shaders, five scenes
(`runs/p4_N_*`): no tile-border seams, same frame time, UI gate 0. By eye: better on the Stable rubble wall (crisper
stones) and the Greenhouse flagstones (cleaner, sharper cracks); worse on the Marketplace cobble field (paler, flatter,
more photographic, a visible repeat at mid distance) and its paving (pale tops); the Stable dirt loses its fine grain;
Academy and Cathedral about the same. The recipe keeps `pbr-cache-p4`; a merged cache taking only the wall and
flagstone sets is the suggested next step.

## Performance

GPU median after arrival (`frames.tsv` `@gpu_ms`), 240 frames:

| scene | Phase 3, 4K | Phase 4, 4K | Phase 4 + Nano, 4K | Phase 4, 1440p |
|---|---|---|---|---|
| Stable | 33.3 ms (30 fps) | 36.8 ms (27) | 38.2 ms (26) | |
| Marketplace | 37.3 ms (27) | 39.0 ms (26) | 39.0 ms (26) | 16.5 ms (60) |
| Greenhouse | 39.7 ms (25) | 41.1 ms (24) | 41.2 ms (24) | |
| Officers Academy | 44.1 ms (23) | 44.4 ms (23) | 43.4 ms (23) | 18.5 ms (54) |
| Cathedral | 33.0 ms (30) | 35.4 ms (28) | 35.0 ms (29) | |

The 45-60 fps target at native 4K was not met. The parallax LOD (round 1 at [6, 12, 18] m won nothing measurable,
[3, 7, 12] about 2 ms) pays for the new lighting, bloom and haze, so native 4K stays at 23-30 fps, as in Phase 3.
Stock shaders at 4K are 15.6 ms and the Phase 3 cost breakdown still holds (AgX + GTAO + rim + new albedo about
10 ms, parallax about 8 ms after the LOD): 22 ms at native 4K would mean dropping GTAO or parallax. The 45-60 fps
tier is `phase4_1440p` (54-60 fps with the full Phase 4 look), shown on a 4K screen through
`DM_PRESENT_UPSCALE=metalfx`. The screenshot hook captures the internal frame, so the MetalFX output itself was not
judged here.

Switch: `python3 tools/nxremix.py apply --game fire-emblem-three-houses --res 1440p --shaders phase4_1440p`, and
back with `--res 4k --shaders phase4`.
