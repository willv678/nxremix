# FE3H recipe (Fire Emblem: Three Houses 1.2.0, `010055D009F78000`)

Shareable facts and rules only: shader keys, role labels, engine identifiers, offsets and 4-byte
words. No shader code, no game data. The older `recipes/fire-emblem-three-houses/` (Phase 0 grade
and scene script) is untouched; folding it in here is the lead's call.

| file | what |
|---|---|
| `classify_rules.json` | Ordered rules that turn KTGL technique names and feature lists into roles. |
| `shader_roles.json` | Generated: all 1,372 shaders with role, sub-role, technique; the pass-dump cross-check; the traced G-buffer layout. Regenerate with `core/shader_classify/classify.py` (command in `playbooks/shader_classification.md`). |
| `shader_patches.json` | Which `core/shader_patcher` patcher goes on which role, hooked by sampler name. Each entry carries its own `status`. |
| `patch_binary.py` | Idempotent patcher for a work-folder clone of `main.patched.bin`: `--res4k` (docs/res4k.md, byte-identical to the live-tested `dm-4k` binary) and `--shadow 2048|4096` (located offline, not run live). |

## How FE3H renders a frame (from the names and one pass dump)
1. Shadow map: casters (`SM-*`) into a 1024x1024 depth target; `SDW` resolves it to a 960x540
   screen-space shadow buffer.
2. G-buffer: world materials (`PBB`, `PBSTREE2`, `PBSGRASS2`, `PBKTF` terrain, `SRIVER`) and
   character materials (`PBB` with `IndexedRamp`) write albedo, normal + spec, occlusion / light map.
3. Deferred lighting, two full-screen passes into the HDR scene: `PBDS` without a ramp for the
   world, `PBDS` with `IndexedRamp` for characters (this one samples `sRamp`).
4. Sky (`SKYPLN`), height fog, forward-lit transparent materials, effects (`G1E`).
5. Post (package 549): luminance chain and auto exposure, bloom, light shafts, then the composite
   (`1abcf3e67b889673` and two variants) with a Hable filmic curve, into the final target.
6. UI: runtime-compiled 2D primitives and layout shaders into the same target.

## Patch points
| patch | shaders | hook |
|---|---|---|
| `agx_hdr` | 3 composite variants | the Hable curve's result, before the white-point scale |
| `gtao` | the same 3 | the `smplScene` sample; needs the scene depth on texture slot 30 |
| `char_npr` | 127 character lighting shaders (9 deferred with depth, 118 forward) | the `sRamp` sample; the output where `sDepth` is bound |
| `env_pbr` | 119 world G-buffer materials | the `sNMap` and `sSpMap` samples; needs override maps on slots 29 / 28 |

All of them compile across every permutation. None has been seen in a live frame: that is the
live track's next step (`core/shader_patcher/apply.py --out <work>/...`, then `tools/psrebuild.py`).
