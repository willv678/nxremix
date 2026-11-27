# FE3H recipe (Fire Emblem: Three Houses 1.2.0, `010055D009F78000`)

Shareable facts and rules only: shader keys, role labels, engine identifiers (technique, feature
and sampler names), offsets and 4-byte words. No shader code, no game data. `scenes/` and
`shaders/grade_v*.metal` are Phase 0's scene script and grade snippets.

| file | what |
|---|---|
| `classify_rules.json` | Ordered rules that turn KTGL technique names and feature lists into roles. |
| `shader_roles.json` | Generated: all 1,372 shaders with role, sub-role, technique; the pass-dump cross-check; the traced G-buffer layout. Regenerate with `core/shader_classify/classify.py` (command in `playbooks/shader_classification.md`). |
| `shader_patches.json` | Which `core/shader_patcher` patcher goes on which role, hooked by sampler name. Each entry carries its own `status`. |
| `patch_binary.py` | Idempotent patcher for a work-folder clone of `main.patched.bin`: `--res4k` and `--pools` (docs/res4k.md; together they give the live-tested `dm-4k-pool` binary) and `--shadow 2048|4096` (size, caster viewport object and scissor; 2048 run live). |
| `fe3h_120.py` | The profile `core/res_scaler` loads: render size for any 16:9 tier, pools, and the 2D layer and movie scale (run live at 4K). |
| `texture_rules.yaml` | Texture hash → class for `core/assets/build_pbr_cache.py`, from the Stable frame's dump: model labels, hand fixes and skipped data maps (`source: manual`). Hashes and labels only. |
| `res4k_patches.tsv` | The same `--res4k` + `--pools` rows as a table for the generic `core/patch_table.py`. A test keeps it equal to `patch_binary.py`. |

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
| `gtao` | the same 3 | the `smplScene` sample; reads the scene depth from texture slot 1 |
| `char_npr` | 127 character lighting shaders (9 deferred with depth, 118 forward) | the `sRamp` sample; the output where `sDepth` is bound |
| `env_pbr` | 119 world G-buffer materials | the `sNMap` and `sSpMap` samples; reads override maps from slots 2 / 3 |

Texture slots are nxnative's (`docs/nxremix_hooks_proposal.md` in the `nxremix-hooks` worktree;
mirrored in `core/shaders/slots.json`). `gtao` and `env_pbr` declare slots that exist only on a
host started with at least one hook switch: load them only there.

## G-buffer layout (traced from the writers, confirmed from the lighting shaders that read it)
| target | world materials | characters |
|---|---|---|
| 0 rgb | albedo (`sStage0`) | albedo |
| 0 a | metalness (`sSpMap.y`): lighting uses albedo * a as specular colour, albedo * (1 - a) as diffuse | constant 0 |
| 1 xy | encoded normal (`sNMap`) | encoded normal |
| 1 z | gloss (`sSpMap.x`): specular exponent `exp2(10 * z + c)`, sharper reflections as it rises | constant 0 |
| 1 w | | ramp row selector (the character lighting shader turns it into an index) |
| 2 xy | light map / occlusion, `sLit` | occlusion (`sOcc`), `sLit` |
| 2 zw | | ramp / rim indices from material uniforms, as n / 255 |

So for world materials roughness = 1 - `sSpMap.x`, and a replacement roughness map goes in as
gloss. Characters carry no specular or metal information in the G-buffer at all (all 134 character
G-buffer shaders write 0 there), which is why `char_npr`'s metal specular is off: a mask would have
to come from somewhere else (the ramp index per material is the candidate; a live-track question).

## Shadow map sampling
All 241 pixel shaders that sample the shadow map (`sShadow`: the `SDW` resolve, forward-lit `PBB` /
tree materials, `G1E` effects) take texel size and resolution from the uniform `scSM` (xy as
filter-tap offsets, zw as the scale to texel space). None has a literal 1/1024 and none asks the
texture for its size. A larger shadow map needs no shader patch if the engine fills `scSM` from
the target's real size; that last step is in the binary and is a live check
(`playbooks/shadow_unlock.md`).

All of them compile across every permutation. None has been seen in a live frame: that is the
live track's next step (`core/shader_patcher/apply.py --out <work>/...`, then `tools/psrebuild.py`).
