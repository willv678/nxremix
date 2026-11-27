# Phase 2 report: sunlit scene, shadow check, PBR textures (2026-11-26)

Status: the sunlit scene, its route, the stock and Phase 1 captures and the `env_pbr` shader build
are done. The texture dump, the PBR cache and the Phase 2 capture are not: the host's texture hook
still does not see the scene's material textures (below). Nothing downstream of the dump was run.

## Scene: the Stable
`recipes/fire-emblem-three-houses/scenes/stable.py`. From the File 3 spawn: R (map), Right
(Officers Academy), Down (Reception Hall), Down (Stable), A, Left, A. The arrival frame faces the
stable's stone wall in direct sun; the character casts a clear shadow on the dirt, with a stone
kerb and paving between.

- Repeatable: the arrival frame of three stock 1080p runs differs by a mean of 0.5 to 0.6 levels
  (the idle animation).
- Take the arrival shot only. Five seconds later the light has changed (the sun dims and the cast
  shadow softens, mean difference 12.8 levels in the same run), so a later shot is not comparable.
- Looked at and not chosen: Marketplace (cobblestones and the gate wall, but flat light and no
  visible cast shadow), Entrance Hall (indoors).

## Stock vs Phase 1 at the Stable
Phase 1 stack as in `docs/phase1.md` round 2: 4K + pools + 2D scale + 2048 shadow map
(`dm-4k-2d-sm2048`), `DM_APP_POOL_MB=6144`, `DM_NVN_ANISO=16`, `DM_EXPOSE_SCENE_DEPTH=1`,
`agx_hdr` 0.78 + `gtao` + `char_npr`.

- Boots, loads, fast-travels, no crash. The caster pass reads
  `sc=1,1,2046,2046 tgt=2048x2048 vp=0,0,2048,2048`.
- The shadow edge is the first one seen at 2048: stock has a wide dithered fringe on both sides of
  the character's shadow, Phase 1 a clean edge (crop 1 of the sheet).
- `compare.py` (3D region, compared at 1080p): mean difference 10.4, mean luma -3.6, p05 30 → 15,
  p50 106 → 105, p95 146 → 146, crushed 0.16% → 0.10%, clipped 0.00% → 0.00%, high-frequency
  ratio 1.058. Verdict PASS.
- The strict UI gate is not meaningful between 1080p and 4K (the 4K HUD is sharper, so its edges
  differ after the downscale: mean 2.3 levels in the boxes). It applies to 4K against 4K, which
  here means Phase 1 against Phase 2.

## The texture hook still misses the scene's textures
Host `nxremix-hooks` at `a0338fd0` (`DM_TEX_DUMP_SCENE`, `DM_TEX_DUMP_MIN_DIM`, `texdump_scene`).

- `texdump_scene` on the Stable frame, floor 512: `bound 1 hashed 2D textures in fragment shaders,
  1 not saved before; 1485 bindings had no hash`. One 512x512 file.
- The pass dump of the same frame binds block-compressed textures of 2048x2048 (BC1 sRGB and BC3),
  2048x1024, 4096x512 and several 512x512. None of them carries a hash.
- The upload path alone (`DM_TEX_DUMP_DIR` + floor 512, no `DM_TEX_DUMP_SCENE`) over the whole
  route saved 47 textures: light maps and masks, a crest, three empty 1024 / 2048 ones. No stone,
  wall, ground or character albedo.

So neither `tex_mtl_`'s uploads nor `tex_init_fill` is how these textures get their content. The
likely path is the buffer-to-texture copy, which the hook leaves out on purpose (the host's own
comment at `rh_fits` calls a block-compressed texture "an asset the game copied in"); the other
creation paths beside `tex_init_fill` (`pair_texture`, `image_texture`, `bcp_up_fill`) do not call
`nxr_uploaded` either. This was not separated: it needs a log line in the host.

It blocks overrides as well as the dump: `DM_TEX_OVERRIDE_DIR` finds a texture's override through
the same hash, so a texture that is never hashed can never be replaced.

Proposed host change (not built here): hash a texture that reaches a fragment binding with no
hash, once, from a readback of its level 0 (for a block-compressed or normalized format those are
the same bytes the upload path hashes), for both `texdump_scene` and the override lookup. That
does not depend on how the texture was filled.

## Ready for when the dump works
- `env_pbr` applied to all 119 world G-buffer shaders (103 normal hooks, 84 gloss hooks) and built
  with `tools/psrebuild.py` on top of the Phase 1 libraries: `<work>/p2/msl` (616 files). Not run.
- Asset factory venv set up with Real-ESRGAN and Depth Anything V2 Small; its 91 tests pass.
- Then: `stable.py --texdump` on a stock run, `contact_sheet.py`, `classify_mlx.py`,
  `build_pbr_cache.py --pbr-mode learned`, the Phase 2 run with `DM_TEX_OVERRIDE_DIR`, and the
  three comparisons.

## Outputs (work folder)
`captures/phase2/A_stock1080_stable.png`, `captures/phase2/P1_4k_agx_gtao_npr_sm2048_stable.png`,
`report/phase2/A_vs_P1.png` and `.json`, `dumps/3d_scene/stable_stock_passdump.txt`,
`texdump_probe/` (the 47 upload-path textures), `texdump_scene/` (one file).
