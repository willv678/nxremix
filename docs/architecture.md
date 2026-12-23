# NXRemix architecture

How a stock Switch frame becomes a remastered one, and why each piece is built the way it is.
Numbers are from Fire Emblem: Three Houses 1.2.0 on an Apple M2 Pro (32 GB), measured in the phase
reports (`docs/phase0.md` to `docs/phase5.md`); each table says where it came from. Nothing in
this file was re-measured for it.

## 1. What NXRemix is and is not

nxnative runs a Switch game as a native Apple Silicon app: the game's AArch64 code runs directly,
its graphics calls (NVN) are replayed on Metal, and every shader is translated offline from
console machine code to Metal Shading Language. NXRemix does not run games. It changes four inputs
of that host and judges the output:

| input | what NXRemix supplies | how the host takes it |
|---|---|---|
| game code | a patched copy of the rewritten `main` (render size, pools, 2D scale, shadow map) | started on a work-folder clone of the app's `dm` folder |
| shader libraries | rebuilt `.metallib` files for chosen shader keys | `DM_MSL_DIR`: a folder is read first, the stock image for the rest |
| textures | KTX2 normal / roughness / albedo files named by content hash | `DM_TEX_OVERRIDE_DIR` |
| frame resources | nothing; it asks for the scene depth and a G-buffer target in fixed slots | `DM_EXPOSE_SCENE_DEPTH`, `DM_EXPOSE_SCENE_GBUF` |

The installed app, nxnative's build folder and the real save are only read. Everything derived
from the game (dumped MSL, built libraries, textures, captures) lives in the game's work folder,
never in this repository. A recipe (`recipes/<game>/`) holds shader keys, offsets, 4- or 8-byte
words, rules and parameters: enough to rebuild the remaster from one's own copy of the game, and
nothing of the game itself.

## 2. The frame

FE3H's frame, with what NXRemix changes. Left column: the game's passes in order (pass dump,
`docs/phase0.md`). Right: the patch that touches that pass and the fragment texture slots it reads.

```
 game code (patched)        4K render size, pools +1.28 GB, 2D layer scale, shadow map 2048
        |
        v
 +-----------------------+
 | shadow map            |  depth-only, 1024 -> 2048 square (binary patch: size, viewport, scissor)
 +-----------------------+
        |
        v
 +-----------------------+  env_pbr          slot 2  replacement normal (+ height in alpha)
 | G-buffer              |                   slot 3  replacement roughness
 | 3 to 4 targets + depth|  parallax occlusion mapping at the albedo / normal / gloss samples;
 | world + characters    |  distance LOD and mip gate (section 4). Host swaps albedo by hash.
 +-----------------------+
        |   target 0  albedo                 target 1  RGB10A2: normal (octahedral xy), gloss z, id w
        |   depth     Depth32Float_Stencil8, reversed-Z
        v
 +-----------------------+  env_light        world: warm sun, cooler shade, GGX sun specular
 | deferred lighting     |  char_npr         characters: ramp shadow tint, key rim, ground bounce
 | full-screen, clustered|                   slot 1  scene depth (rim from depth-rebuilt normals)
 | lights -> HDR RGBA16F |
 +-----------------------+
        |
        +--> luminance chain to 1x1 (auto exposure)            untouched
        |
        +--> bloom chain: 4x4 downscale -> bright pass -> blurs at 960x540 and below
        |        bloom_bright   the bright pass's threshold replaced (1.3, soft knee)
        |        sun_relay      the light-shaft pass also writes the sun's screen position
        v
 +-----------------------+  one full-screen draw, the first into the frame's output target:
 | composite + tonemap   |  gtao         slot 1  scene depth; quad-shared slices
 | HDR, exposure, bloom  |  post_light   slot 1 + slot 4 (G-buffer target 1): SSR on glossy floors,
 | -> RGBA8              |               contact shadows, window shafts, sky-gated haze
 |                       |  agx_hdr      the Hable curve's result replaced by AgX of the same input
 +-----------------------+
        |
        v
 +-----------------------+
 | UI passes             |  untouched. The critic requires 0 changed pixels here (section 6).
 +-----------------------+
        |
        v
   present                  optional DM_PRESENT_UPSCALE=metalfx (spatial), for the 1440p preset
```

Two design rules fall out of this picture:

- **Everything is added inside passes the game already runs.** There is no new render pass. The
  post chain rides the composite's one full-screen draw; bloom rides the game's own quarter-size
  chain; shafts reuse its bloom texture. The host stays a replay engine with a few read-only taps.
- **Everything after the composite is out of bounds.** The UI is drawn into the same target after
  the tonemap. No patch selects a shader that runs there, and the critic proves it per frame.

## 3. Contracts

### 3.1 Fragment texture slots

The translated shaders read all of the game's textures through an argument buffer
(`spvDescriptorSetBuffer0`, `[[buffer(0)]]`), so the fragment stage's direct texture table is
empty. The hooks use it. The authority is nxnative's `docs/nxremix_hooks_proposal.md` (worktree
`nxremix-gbuf`); `core/shaders/slots.json` mirrors slots 1 to 5.

| slot | declaration in a patched shader | holds | stand-in when not available | switch |
|---|---|---|---|---|
| 1 | `depth2d<float> nxr_scene_depth [[texture(1)]]` | the scene depth, or a copy when the pass still attaches it | 1x1 `Depth32Float`, 1.0 | `DM_EXPOSE_SCENE_DEPTH=1` |
| 2 | `texture2d<float> nxr_normal [[texture(2)]]` | the draw's replacement normal map, height in alpha | 1x1 RGBA8 (128, 128, 255, 0) | `DM_TEX_OVERRIDE_DIR` |
| 3 | `texture2d<float> nxr_rough [[texture(3)]]` | the draw's replacement roughness (R) | 1x1 RGBA8 (255, 255, 255, 0) | `DM_TEX_OVERRIDE_DIR` |
| 4 | `texture2d<float> nxr_scene_gbuf [[texture(4)]]` | colour attachment `n` of the scene depth's pass | 1x1 RGBA8 zero | `DM_EXPOSE_SCENE_GBUF=<n>` |
| 5 | `texture2d<float> nxr_half [[texture(5)]]` | half-size output of a recipe compute kernel run on the scene depth | 1x1 RGBA16F ones | `DM_NXR_HALF_KERNEL=<file>` (in the host; no shader set here uses it yet) |

Fragment buffer 27 carries the shell-grass constants (`DM_SHELL_GRASS`, experimental).

Rules every module follows:

- **A slot always holds a texture.** `get_width() > 1` tells a real one from the stand-in. With the
  stand-in, a module returns the game's own value: GTAO returns 1, `env_pbr` keeps the stock normal
  sample, SSR adds nothing.
- **No sampler slot is reserved.** Modules declare `constexpr sampler`.
- **A shader that declares a slot must run on a host that has it.** With no hook switch the table
  has one slot. The recipe marks such patches `needs_host`, and `tools/nxremix.py run` reports a
  problem instead of starting when the active set needs hooks and the recipe's hook host is missing.

### 3.2 Scene depth

The host takes the depth of the pass with the most colour targets, then the largest, then the
latest: for FE3H the G-buffer pass's `Depth32Float_Stencil8` at render size. The depth is as the
game wrote it: reversed-Z, near 1, far and sky 0, which the modules map to a large distance. View
position is rebuilt from depth, one define (`NXR_TAN_HALF_FOV_Y`) and the aspect ratio. When the composite still has the depth attached, the host hands over a
copy.

### 3.3 G-buffer

Traced from the writing side (`core/shader_classify/classify.py --library`, which follows each
output channel back to the texture that feeds it) and confirmed from the reading side (the deferred
lighting shader's unpack):

| target | world materials | characters |
|---|---|---|
| 0 | albedo | albedo; w literal 0 in all 134 shaders |
| 1 (RGB10A2) | normal, octahedral in xy; gloss in z; a 2-bit material id in w | z literal 0 in all 134, w in 122 |
| 2 | z and w literal 0 in 128 of 133 shaders | computed in 130 of 134 |
| depth | `Depth32Float_Stencil8`, reversed-Z | the same |

Target 1's layout is from `docs/phase5.md`; the literal-channel counts were measured by
`core/scanner/msl_features.py` over every G-buffer pixel shader.

That third row is what lets the scanner tell world from character G-buffer shaders with no engine
names: a target whose channels are all computed carries a per-pixel shading id.

### 3.4 A patch only adds lines

`core/shader_patcher/msl.py` builds a structural view of one translated pixel shader
(declarations, sample statements, a dataflow graph over its single-assignment locals) and supports
insert-only edits: a module's source ahead of the body, a parameter on the entry point, lines after
a statement. A patcher finds its hook by structure (the three reciprocal chains of the Hable curve,
the sample whose result feeds G-buffer target 1) so one patcher covers every permutation of a
material. With a module's strength at 0, or its texture left as the stand-in, the patched shader
computes what the stock one did. `tools/psrebuild.py --stock` proves the build path itself is
neutral: an unpatched shader rebuilt through it is byte-identical to nxnative's library.

## 4. Parallax occlusion mapping and its gates

`env_pbr` re-takes the game's albedo, normal and specular samples at the UV where a view ray hits
a height field stored in the replacement normal map's alpha (`core/shaders/env_pbr_sample.metal`).
Unbounded, that is 16 layers plus a self-shadow march on every G-buffer pixel at 4K. Four gates,
each cheaper than the one after it, keep it to the pixels that can show relief:

| gate | test | result when it fires |
|---|---|---|
| no height | the map's smallest mip has alpha >= 0.99 (one sample) | no march; stock samples kept |
| distance LOD | view depth `1 / gl_FragCoord.w` against `[near, mid, far]` metres | full layers to `near`, tapering to 4 by `mid`, relief faded to zero by `far`; past `far` the module returns before its first texture sample |
| mip gate | the height map's own mip level at this pixel, between 2 and 4 | relief fades out where the map is minified past its detail: distant cobbles would otherwise step through texels a pixel cannot resolve, and shimmer |
| grazing fade | cosine of the view angle (0.45 to 0.15 in Phase 3, from 0.2 in Phase 5); sideways travel capped at 1.5 per unit depth | no smeared fringes at shallow angles; fully faded surfaces keep the normal map and skip the march |

The mip gate uses the UV derivatives of the *unmoved* coordinate (`gradient2d`), so the mip chosen
for the shifted sample is the one the unshifted surface would have had; taking derivatives of the
shifted UV puts a seam at every height discontinuity. Phase 5's preset is `[2.5, 6, 10]` m with 14
layers at most. Measured: the whole G-buffer pass, parallax included, is 4.6 ms of a 32.9 ms frame
at 4K (Cathedral), so the gates did their job; what is left of that pass is the game's own draws.

## 5. Texture identity: hashing without stalling

A replacement texture has to be matched to the game's texture at bind time, across runs and
machines, with no game data in the recipe. The key is a content hash: XXH64 (seed 0) over level 0
of the texture in its own format, as de-swizzled rows of whole blocks. Format, size and mips are
not part of it.

Where the hash is computed is the whole design, because a wrong choice stalls the game:

| path | when it applies | cost |
|---|---|---|
| `nxr_uploaded` | the game filled the texture's storage from the CPU | hashed on the CPU as it is uploaded |
| `nxr_copied` | `nvnCommandBufferCopyBufferToTexture` of the whole of level 0 | **the copy's source rows are hashed while the copy is being encoded**, from the staging buffer the host already holds. No GPU wait, no readback. |
| `nxr_rb_flush` | a shader binds a 2D texture that still has no hash | queued; read back once at the first pass of the next frame (one GPU wait per 64 MB) |

The first host hashed only the first kind and found 30 textures. FE3H streams its model and
environment textures with buffer-to-texture copies: one arrival frame bound 127
hashed textures, and of the run's hashes **30 came from storage, 1,405 from whole buffer copies and
0 from readback** (`docs/phase2.md`). Hashing at the copy is what makes texture replacement free at
run time: the bytes are already in CPU memory on their way to the GPU, and the only added work is
one XXH64 pass over them.

Dumping is a different mode with a different cost (`DM_TEX_DUMP_DIR`: a PNG per new hash, one GPU
wait per frame that has new textures). `texdump_scene` limits it to the textures bound in one
frame, which is how a scene's working set is captured without stalling a load of 16,000 textures.

The offline side (`core/assets/`): classify each dumped PNG (`texture_rules.yaml`: hash to class),
upscale, derive normal, height and roughness, write `<hash>_normal.ktx2` / `<hash>_rough.ktx2`
(ASTC 4x4). The host loads them by name when a hashed texture is bound.

## 6. The critic: zero changed UI pixels

A remaster that shifts the HUD by one level is wrong, and no aggregate metric notices. The gate is
therefore not a metric with a threshold. It is an identity test on a region.

1. **Same moment.** Stock and candidate are captured from the same seed save under
   `DM_DETCLOCK` (a fixed clock step per present and a fixed random seed), with frame-counted input.
2. **Same binary.** The pair differs only in what is being judged: 4K stock shaders against 4K
   candidate shaders on the same patched binary, so a render-size change cannot hide in it.
3. **A mask of boxes** per scene state (`ui_masks.json`), in normalized units so one file serves
   every render size, rounded outward so a box never shrinks. Pixels inside are UI; everything else
   is the 3D region. Tone and detail metrics use only the 3D region, so white dialogue panels do
   not count as clipped highlights.
4. **`--strict-ui --ui-tol 0`.** Any channel of any UI pixel that differs fails the pair.
5. **A stock-vs-stock run first.** A mask is trusted only after two stock captures pass it at zero.
   A box must cover only pixels the UI fully owns: the minimap boxes were trimmed to the opaque
   disc for that reason.
6. **Animated HUD.** FE3H's minimap markers pulse 13 frames apart. A single frame pair can land on
   different phases, so captures are bursts of frame-counted shots and the pair with the matching
   phase is taken. A 10-frame burst at 6-frame steps once missed the phase (2,851 pixels, all
   inside the minimap boxes, max difference 2); a 20-frame burst at 3-frame steps finds it.

Result for the Phase 5 preset: **0 of 368,401 HUD pixels changed, maximum difference 0**, on the
Stable, Marketplace and Greenhouse (`docs/phase5.md`). `compare.py` is deterministic: the same two
PNGs always give the same JSON bytes and the same comparison sheet. A local vision model
(`rubric_mlx.py`) scores art direction as advice and never overrides the gate.

## 7. Performance on an M2 Pro

GPU time, median over 240 frames after arrival (`docs/phase5.md`).

| scene | Phase 4, 4K | Phase 5, 4K | Phase 5, 1440p |
|---|---|---|---|
| Stable | 36.8 ms (27 fps) | 26.1 ms (38) | |
| Marketplace | 39.0 (26) | 30.7 (33) | 14.5 (60) |
| Greenhouse | 41.1 (24) | 32.7 (31) | |
| Officers Academy | 44.4 (23) | 35.1 (28) | 15.9 (60) |
| Cathedral | 35.4 (28) | 28.8 (35) | 13.2 (60) |

Per-pass timing (`DM_NVN_GPUPROF=every:300`) is what moved Phase 5. The Cathedral at 4K:

| pass | Phase 4 | Phase 5 | what changed |
|---|---|---|---|
| composite (one full-screen draw) | 17.6 ms | about 10 ms | bloom moved to the game's quarter-size chain (the full-size bloom alone was 8.2 ms); GTAO quad-shared (was 7.0 ms, now about 5) |
| world deferred lighting | 5.5 ms | 4 to 7 ms by scene | |
| G-buffer, parallax included | 4.6 ms | 5 to 12 ms by scene | steeper parallax LOD saved about 0.5 ms |
| everything else | 5.2 ms | | |
| frame | 32.9 ms | 28.8 ms | |

The lesson in that table: the expensive thing was never the geometry. It was full-resolution taps
scattered far from the pixel (an 18-tap bloom disk 130 px wide, AO slices 300 px long), which miss
the texture cache at 4K. The stock composite costs under 0.5 ms. The fixes were all the same idea,
do the wide work at low resolution or share it across a quad:

- bloom and shafts read the game's own quarter-size chain;
- GTAO, SSR, contact shadows and the sky test share work across each 2x2 quad (each pixel does a
  quarter of the directions or steps, `quad_shuffle` combines them).

Not reached: 40 to 60 fps at native 4K. What is left is the G-buffer pass, the world lighting pass
and about 10 ms of composite, of which GTAO is about half. 1440p with MetalFX spatial scaling at
present holds 60.

## 8. Adding a game: the scanner

The first recipe took binary reverse engineering (a KTGL container reader for technique and
sampler names) and hand-written rules. `core/scanner/` drafts the same things from structure, for
any game nxnative has built:

- `msl_features.py`: per-shader features (targets, texture taps and where their coordinates come
  from, literal output channels, light loops, tone-curve literals).
- `shader_classifier.py`: roles with a confidence and the reasons, from three evidence layers
  (the MSL, the shader's source path, an optional pass dump), and draft `shader_roles.json` /
  `shader_patches.json`.
- `binary_probe.py`: candidate render-size, shadow-map, pool and draw-distance sites (`cull_probe.py`) in the game's AArch64 code.
- `tools/nxremix_init.py new-game`: a starter recipe folder that loads in `tools/nxremix.py`.

Validation against FE3H, the only game with ground truth, is in `docs/v1_platform_handoff.md`.
The Switch 2 path is `docs/switch2_fortunes_weave_blueprint.md`.

## 9. Layout

```
core/
  nxn.py                 nxnative locations; shader map and library readers (read only)
  res_scaler/            binary site tables for any 16:9 size; all-or-nothing, byte-exact revert
  shader_classify/       FE3H's roles from KTGL names; pass-dump reader
  shader_patcher/        MSL structural view and the patchers
  shaders/               the Metal modules: agx_hdr, gtao, env_pbr_sample, env_light, char_npr,
                         post_light, sun_post, bloom_bright
  assets/                texture classify, upscale, PBR maps, KTX2
  critic/                compare.py (the gate), rubric_mlx.py (advice)
  scanner/               structure-based roles and binary candidates for a new game
tools/
  nxremix.py             apply / run / status / revert / stop for a recipe
  nxremix_init.py        new-game
  nxr.py                 sandboxed host runs: buttons, shots, pass dumps
  psrebuild.py           one shader's libraries from MSL, through nxnative's own build modules
recipes/<game>/          the shareable part: game.json, roles, patches, masks, rules, site tables
docs/                    this file, the phase reports, the Switch 2 blueprint
```
