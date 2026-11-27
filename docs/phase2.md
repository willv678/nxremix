# Phase 2 report: sunlit scene, shadow check, live PBR textures (2026-11-27)

Phase 2 ran live: the scene's textures are dumped by hash, classified, rebuilt as KTX2 albedo /
normal + height / roughness, and drawn in the game through `env_pbr` with parallax, on top of the
Phase 1 stack at 4K. Host: `nxremix-hooks` at `ba6520c0`.

## Scene: the Stable
`recipes/fire-emblem-three-houses/scenes/stable.py`. From the File 3 spawn: R (map), Right
(Officers Academy), Down (Reception Hall), Down (Stable), A, Left, A. The arrival frame faces the
stable's stone wall in direct sun; the character casts a clear shadow on the dirt, with a stone
kerb and paving between. Looked at and not chosen: Marketplace (flat light, no visible cast
shadow), Entrance Hall (indoors).

The light changes during the first seconds in the scene (the sun dims and the cast shadow
softens: 12.8 levels mean difference over 5 s), and a heavier run draws fewer frames per second, so
a fixed wall-time wait put the first Phase 2 shot on a different shadow than Phase 1. The route now
polls screenshots until the scene shows and takes the shot 240 frames later, counted in the run's
`frames.tsv`. The three captures below were asked 265 (stock), 263 (Phase 1) and 250 (Phase 2)
frames after the scene was first seen: the poll and `DM_CTL` are still wall time, so about a
quarter of a second of slack remains. A frame-counted `DM_CTL` hold would remove it.

## Texture dump
Stock 1080p run, `DM_TEX_DUMP_DIR=<work>/texdump_scene`, `DM_TEX_DUMP_SCENE=1`,
`DM_TEX_DUMP_MIN_DIM=512`, `texdump_scene` on the arrival frame. The host's line:

```
DM_CTL texdump_scene: frame 9260 bound 127 hashed 2D textures in fragment shaders (0 of them
hashed by readback after the frame), 127 not saved before; 286 textures had no hash (render
targets, DM_TEX_DUMP_MIN_DIM or not hashable); hashed in this run: 30 from storage, 1405 from
whole buffer copies, 0 by readback
```

So FE3H's scene textures arrive by buffer-to-texture copy, as suspected; the earlier hosts hashed
only the 30 "from storage" kind. 127 PNGs, 67 MB, contact sheets in `<work>/sheets_scene/`.

What is in it (hand-checked on the sheets): the dirt ground, stone and rubble walls, brick,
cobbles, paving, kerb and moulding strips, planks, doors, thatch, grass; character faces, hair and
clothes; HUD and menu atlases; and 44 data maps (the game's own normal maps, light maps, masks).
Sizes: the world textures here are 512x512 (56) and 1024 (8). Nothing in this scene's world set
is 2048x2048: the six 2048 textures are five interface atlases and one mask. Every row has
`srgb` 0: the game stores these as UNORM formats and samples them through sRGB views.

## Classification
`classify_mlx.py` with `mlx-community/Qwen2.5-VL-7B-Instruct-4bit`, about 10 s a sheet, every cell
answered. Against hand labels on the 83 colour textures it agrees on 73 (88%). The ten it missed:
four interface atlases called `ENV_PBR`, four world or character textures called `UI_FONT`, a
character texture swapped each way with the other two classes. Those ten are fixed by hand
(`source: manual`).

The four classes have no place for data maps, and the model put most of them in `ENV_PBR`.
Upscaling a normal map or a light map as colour, or giving it a normal map of its own, would be
wrong, so all 44 are `skip: true`, by hand. Also skipped: two alpha-cutout sheets (trees, flames)
and a smoke sheet, where a synthesized height would be meaningless. A `DATA` class the classifier
can pick (the purple and red-green maps are easy to tell) is the obvious next step for the factory.

Result in `texture_rules.yaml`: 64 `ENV_PBR`, 8 `ANIME_CHAR`, 10 `UI_FONT`, 1 `SKYBOX` in use, 44
skipped. Stone, dirt, brick and paving are `ENV_PBR`; faces, hair and uniforms `ANIME_CHAR`; HUD,
menu and button atlases `UI_FONT`.

## PBR cache
`build_pbr_cache.py <work>/texdump_scene texture_rules.yaml <work>/pbr-cache --pbr-mode learned
--only ENV_PBR`: 64 textures, 192 files, 1.3 GB, 17 minutes. Real-ESRGAN x4 on MPS with the source
lock, Depth Anything V2 Small for the height, height packed in the normal map's alpha, ASTC 4x4.
About 11.5 s for a 512 source (to 2048) and 48 s for a 1024 one (to 4096).

Only `ENV_PBR` was built on purpose: an upscaled HUD atlas would change interface pixels, which
the UI gate forbids, and character albedo is a separate look decision.

## Live run
`<work>/cli/dm` (4K + pools + 2D scale + 2048 shadow map, byte-identical to the Phase 1 binary),
`DM_MSL_DIR=<work>/cli/shaders/phase2/msl`, `DM_TEX_OVERRIDE_DIR=<work>/pbr-cache`,
`DM_EXPOSE_SCENE_DEPTH=1`, `DM_APP_POOL_MB=6144`, `DM_NVN_ANISO=16`.

- Boots, loads, fast-travels, no crash, no new red line (the same four reflection lines as stock).
- The host reads the patched shaders from the CLI's folder and the rest through its symlink to the
  app's library: `metallib directory <work>/cli/shaders/phase2/msl/b-ac039319bdb1`.
- Overrides: `192 override files for 64 textures`, then `texture override <hash>: albedo 2048x2048
  levels 12, normal, roughness` lines, all three maps each time. The host prints only the first 16
  of those, so the log does not give the number bound; no load was refused. All 64 hashes came
  from this frame's own dump, and the dirt, wall, kerb and paving visibly change.
- First capture, recipe defaults (`pom_scale` 0.035, normal strength 1.0): the relief is the right
  way up and does not swim or seam, but it is far too strong. The dirt turns into coarse woolly
  lumps and loses its painted patches.
- Tuned once: `pom_scale` 0.015, `NXR_ENV_NORMAL_STRENGTH` 0.5 (in `shader_patches.json`), 119
  shaders rebuilt, recaptured. The paving and kerb read as stone with depth, the wall is sharper,
  the dirt is still grainier than the painted original. That one is a taste call, and a per-texture
  `normal_strength` on the dirt is the lever if it should come down further.

## Comparisons (`core/critic/compare.py`, mask `explore_hud`)
| pair | verdict | 3D mean diff | mean luma | p05 / p50 / p95 | crushed | clipped | detail ratio |
|---|---|---|---|---|---|---|---|
| Stock 1080p → Phase 1 | PASS | 10.4 | -3.6 | 30 / 106 / 146 → 15 / 105 / 146 | 0.16% → 0.10% | 0 → 0 | 1.06 |
| Phase 1 → Phase 2 (strict UI) | FAIL | 19.5 | +0.6 | 13 / 104 / 146 → 12 / 106 / 146 | 0.34% → 0.36% | 0 → 0 | 1.30 |
| Stock 1080p → Phase 2 | PASS | 21.3 | -3.0 | 30 / 106 / 146 → 14 / 107 / 145 | 0.16% → 0.11% | 0 → 0 | 1.73 |

The strict UI gate fails on the minimap only: 9,931 changed pixels in `minimap_core` and
`minimap_lower`, 0 in the other seven boxes. The changed pixels are the speech-bubble markers,
which pulse: Phase 2's shot caught them half faded, 13 frames from Phase 1's. That is the UI's own
animation at a different frame, not a tint from the overrides (no interface texture has one). It
is still a FAIL as run: a clean 0 needs the two shots on the same frame, which needs the
frame-counted hold, or a mask that leaves the markers out.

Tone is unchanged by the textures (the lock holds the palette); detail rises 30% over Phase 1.

Phase 1's shadow result stands: the caster pass draws `tgt=2048x2048 vp=0,0,2048,2048`, and the
cast shadow has a clean edge where stock has a wide dithered fringe.

## Open
- Frame-counted `DM_CTL` hold (the UI gate above, and the camera turn from Phase 1).
- A `DATA` class in the classifier; character and interface albedo not built yet.
- The host's override log stops at 16 lines: a total at exit would give the number bound.
- POM cost was not measured. Phase 2 drew fewer frames in the same wall time than Phase 1.
- Dirt relief strength; GTAO field of view (from Phase 1).

## Outputs (work folder)
`captures/phase2/`: `A_stock1080_stable.png`, `P1_4k_agx_gtao_npr_sm2048_stable.png`,
`P2_4k_phase1_pbr_pom_stable.png`, `P2a_untuned_pom035_n10_wallclock.png`, `wallclock/` (the first
stock and Phase 1 shots, before the frame count). `report/phase2/`: `A_vs_P1`, `P1_vs_P2`,
`A_vs_P2` (`.png` and `.json`). `texdump_scene/`, `sheets_scene/`, `pbr-cache/`,
`cli/shaders/phase2/`.
