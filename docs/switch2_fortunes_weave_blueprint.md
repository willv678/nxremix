# Blueprint: NXRemix on a Switch 2 title (Fire Emblem: Fortune's Weave)

Status: a plan. Nothing in it was run. It was written offline from the code and docs of both
repositories on 2026-11-27, after NXRemix Phase 5. Fortune's Weave (FW, `04007EF01F8AE000`) has
never run under NXRemix's hooks, no FW build folder exists on this Mac, and no FW shader source
(`.metal`) is on disk, so nothing here was checked against FW's own shaders.

Every claim carries its basis:

- **code**: read in nxnative's source, with the file and line.
- **doc**: stated in a nxnative or NXRemix document, named.
- **inferred**: follows from the above, not stated anywhere.
- **unknown**: must be measured. These are the Phase 0 questions (section 6).

nxnative was read, never changed. Line numbers are from the local `main` checkout
(`~/dev/nxnative`, `9e889a86`), which is 129 commits behind `origin/main`; the NXRemix host
branches (`nxremix-hooks`, `nxremix-gbuf`) sit on `origin/main`, so a few numbers differ there.

Supersedes the Phase 3 version of this file. What changed: the nxnative side is now read from code
rather than from docs alone, Phases 4 and 5 are covered (deferred light patch, G-buffer hook, SSR,
quad-shared GTAO, bloom through the game's chain), and the scanner (`core/scanner/`) replaces the
"write a new reflector" step.

## 1. The short version

| | carries as it is | needs a Switch 2 variant | unknown until Phase 0 |
|---|---|---|---|
| Recipe format, CLI, sandboxed runs | yes | | |
| Critic and the 0-pixel UI gate | yes | new masks, new rubric | frame-counted captures at 60 / 120 fps |
| KTX2 cache builder (upscale, PBR maps, ASTC) | yes | | FW's texture formats |
| Texture hash (XXH64 of level 0) | yes, through the recorded swizzle order | | which upload path FW uses; sparse pools are skipped |
| Texture override binding (slots 2, 3) | | yes: reaches single bindings only, FW reads many textures through handle tables | how many material textures are single bindings |
| Role classification | `core/scanner` (structure, no engine names) | | whether its rules hold on Ampere-translated MSL |
| Patchers (`agx_hdr`, `gtao`, `env_pbr`, `env_light`, `char_npr`, `post_light`) | the modules (`core/shaders/*.metal`) | the hook finders: FE3H's use KTGL sampler names | FW's tone curve, G-buffer layout, ramp use |
| Scene depth and G-buffer hooks (slots 1, 4) | the mechanism | which pass they pick on a DLSS frame | depth convention, sample count |
| Resolution | patcher engine | the knob is DLSS input size, not a fixed render size | whether a binary site exists at all |
| Half-resolution post | bloom through the game's chain, quad-shared GTAO, the half-size kernel hook (slot 5) | | where the tonemap sits relative to DLSS |

The two real risks are the override binding (handle tables) and the order of tonemap, DLSS and UI
in FW's frame. Everything else is work of a known shape.

## 2. How nxnative differs between Switch 1 and Switch 2

### 2.1 One host, branched at run time

nxnative has no separate NVN2 back end. One API front end (`dm/gfx/nvn/hle_nvn.c`) registers
functions against one name table (`dm/gfx/nvn/names.txt`, 743 names, `NVN_NFUNC 743` in
`nvn_count.h:3`), and one replay file (`dm/gfx/nvn/nvn_mtl.m`) with feature includes
(`nvn_raytrace_program.inc`, `nvn_geometry.inc`, `nvn_accel.inc`, `nvn_raytrace_dispatch.inc`)
draws both. The branch is `dm_sdk_ounce()`: the sdk module carries the string `spec: Ounce` on
Switch 2 (`dm/host/loader.c:168-180`). It is tested 7 times in `hle_nvn.c` and 5 times in
`nvn_mtl.m` (code). No code tests the title id prefix (`0100` / `0400`): not found.

For NXRemix this is the most useful fact in the file: **every hook in `nvn_remix.inc` is already on
the path a Switch 2 frame takes.** Nothing needs to be ported to another renderer.

| | Switch 1 (FE3H) | Switch 2 (FW) | basis |
|---|---|---|---|
| SDK / API | SDK 6.5.0, NVN 55.15 (53.x for SDK 10 and older) | SDK 22.2.0 "Ounce", NVN2 231.40 (minor read from the game's sdk) | code `hle_nvn.c:158-216`; FW README:3 |
| Shader machine code | Maxwell | Ampere (control section version `0xc9`) | code `hle_nvn.c:868`, `dmsh_ampere.py:11-16` |
| Package | NSP / XCI through `nx_extract` (needs keys) | `.nup` through `scripts/pack_nup.py`, or a dump folder through `scripts/pack_dump.py` (no keys, no NCA hashes) | code, `docs/reference/packing.md:34-61` |
| NSO compression | LZ4 | ZBIC (zstd variant, flag bit 7; `dm/tools/nso.py`, needs the `zbic` pip package) | doc `packing.md:657-663` |
| Host alias region | 64 GB | 128 GB | code `build_ipa_from_nsp.py:2291,2304` |
| App pool | `0xCD500000` (3285 MB) | `0x240000000` (9216 MB), `sys_resource` set (virtual address memory on) | both `game.tsv` |
| Shaders | 1,372 (364 vs, 859 ps, 147 cs, 2 gs); GLSLC in LINKDATA, 52 BNSH | 16,888 (8,700 vs, 7,988 ps, 190 cs, 10 gs; no mesh, task or ray-tracing shaders); BNSH in `Shaders/*.bfsha.zst`, `.ptcl.zst`, layout files, 40 in `main` | both `shader_map.tsv` |
| Engine | KTGL (Koei Tecmo) | Intelligent Systems on NintendoWare (G3d, Ui2d, Vfx, Atk), PhysX 5.6 | FW README:3 |
| Render size | fixed per render mode: 1920x1080 docked | 1024x576 into DLSS, out at 2048x1152, scaled to the window (960x540 into 1920x1080 for a 1080p output) | FW README:32, `services.md:1917-1922` |
| Frame rate | 30 | `fps_target 60`, `fps_max 120` | FW `game.tsv:25-26` |
| G-buffer | 3 to 4 targets at 1920x1080 | 4 targets at 1024x576; decals split the pass about 31 times a frame | `rendering.md:828`, FW README:74 |
| Depth | reversed-Z, cleared to 0 | `depth_mode zero`; inverted depth by the DLSS flag (inferred) | FE3H README:41; FW `game.tsv:29-31`; `nvn_mtl.m:20266-20270` |
| Rewritten binary | `patched_v<N>/main.patched.bin`, `patched/main.patched.bin` in a Mac app | the same | `development.md:110`, `test_nsp_mac_app.py:135` |

Of the 743 names, the first 537 predate the Switch 2 work; 206 were added by three Switch 2
bring-ups (Donkey Kong Bananza 197, Splatoon Raiders 5, FW 4). 76 of those 206 are implemented
(inferred from git history: the table has no NVN1 / NVN2 marker). The implemented ones that matter
here: the DLSS network and `nvnCommandBufferEvaluateDlss`, `DrawMeshTasks(Indirect)`, the
ray-tracing dispatch and acceleration-structure calls, `nvnDeviceGetUniformBufferHandle` (bindless),
`PushGraphicsConstants`, and `nvnTextureInitializeFromNativeImage` (FW's movies). Unimplemented and
possibly relevant: `nvnTexturePoolWriteDescriptorTableData`, `nvnSamplerPoolWriteDescriptorTableData`,
the window HDR and colour-space calls (added for FW), the multi-draw mesh calls.

### 2.2 The shader chain is the same chain

Both consoles go through one offline chain (`dm/gfx/tools/dmsh_build.py:2-11`): split the game's
containers into shaders (`shader_split.py`), translate with `dmsh_xlate` (a native build of
Ryujinx's translator) to SPIR-V, SPIRV-Cross to MSL, nxnative's own MSL rewrites, then a metallib
and a reflection JSON per shader. Nothing is translated at run time. Maxwell or Ampere is chosen
per shader (`dmsh_build.job_for`, lines 517-545: `is_nvn2(ctl)` sets `arch = sm86`), and the
translator decodes Ampere into the same IR (`Decoders/DecoderAmpere.cs`; `shaders.md:1656-1685`).

What this means for NXRemix:

- **The MSL has the same shape.** A Switch 2 library on this Mac (Xenoblade DE Switch 2 Edition,
  chain `8d5d076c5c9c`) declares `struct spvDescriptorSetBuffer0` with `texture2d<float> fp_t_tcb_8
  [[id(3)]]` members and the same `fragment main0_out main0(main0_in in [[stage_in]], constant
  spvDescriptorSetBuffer0& spvDescriptorSet0 [[buffer(0)]], constant dm_blend_state& dm_blend
  [[buffer(28)]])` entry as FE3H (read from the library; that it is Ampere code is inferred from its
  SDK). `core/shader_patcher/msl.py`, `tools/psrebuild.py` and `core/scanner/msl_features.py` parse
  exactly that shape.
- **Texture naming is by hardware handle, on both.** `fp_t_tcb_<word>` is a combined slot
  (slot = (word x 4 - 0x20) / 8). FW adds forms FE3H never uses: `fp_t_cb<bank>_<word>` (a handle
  read from a uniform buffer) and the pool, handle-table and array forms (`dmsh_abi.h:120-131`:
  `tex_ubo`, `tex_pool`, `tex_htab`, `tex_c2a`). FW reads many textures through uniform-buffer
  handle tables (`shaders.md:2679-2717`) and has bindless decals (`rendering.md:826-834`). There
  is no bindless table on the Metal side: the host resolves handles in `encode_args`.
- **No names survive, on either console.** A shader's label is `path#BNSH@offset#varN`. No code
  reads FSHA sampler or uniform-block names (not found). FE3H's sampler names came from KTGL's own
  container (`core/shader_classify/ktgl_reflect.py`), which is why its patches select by `sRamp`
  or `smplScene`. FW has no such source today. bfsha files normally do carry sampler and uniform
  names, so a small FSHA reader is possible (inferred; a format NXRemix would have to parse).
- **The key changes.** A shader key is the first 8 bytes of SHA-256 over the control section and
  code. NVN1 hashes `control[0:nctl] + code`; NVN2 hashes `control[0:0x48]` with bytes
  `+0x30..+0x34` zeroed, plus code (`hle_nvn.c:862-896`). Recipes hold keys, so they stay stable
  across runs but are per game version, as on FE3H.
- **The chain pin moves.** `DMSH_CHAIN` (`dm/gfx/nvn/dmsh_chain.h:3`) is `ac039319bdb1` on the
  NXRemix branches (pinned by hand to match the installed FE3H app), `808ea1c2ac95` committed on
  local `main`, `3ed4ea8baaaa` on `origin/main`. A FW recipe pins whatever chain builds FW's
  library, and that will not be FE3H's: one host cannot serve both games' patched libraries unless
  both apps are rebuilt on one chain (inferred).

### 2.3 DLSS is in the frame, on MetalFX

FW builds a DLSS network (`gfxa::TaskDLSS`, `main+0x1913b48`) and evaluates it every frame
(`main+0xb70f00`). nxnative answers `nvnCommandBufferEvaluateDlss` by recording `OP_DLSS`
(`hle_nvn.c:4319-4400`); replay runs `dlss_eval` (`nvn_mtl.m:20390`) on an `MTLFXTemporalScaler`.

- Inputs: colour, depth, motion vectors, output, exposure texture, and the bias mask as MetalFX's
  reactive mask; plus input content size, motion-vector scale, jitter offset, pre-exposure, reset
  (`nvn_mtl.m:20459-20472`).
- Scale: method 0 is 2x, 1 is 3x, 2 is 1x. `GetOptimalSettings` returns input = output / factor,
  min = output / 3, max = output (`hle_nvn.c:4328-4347`).
- The scaler is keyed on formats and the common texture size, not the input size, so dynamic
  resolution keeps its scaler (`rendering.md:1759-1768`).
- Fallback: a bilinear draw (`DM_NVN_DLSS_BILINEAR=1`).
- Open in nxnative itself: the jitter sign is unchecked and FW's bias mask has not been inspected
  (FW README:59).
- Separate from DLSS: `DM_PRESENT_UPSCALE=metalfx` scales the presented frame (spatial), and
  `DM_GFX_SCALE` answers `oe::GetCurrentGraphicsScale` (it only goes down).

Where the tonemap and the UI sit relative to the DLSS pass in FW's frame: **not found.** It decides
most of section 4.

### 2.4 Texture uploads

One code path serves both APIs: `nvnCommandBufferCopyBufferToTexture` (`hle_nvn.c:1824`),
`CopyTextureToTexture`, `nvnTextureWriteTexels(Strided)`, `SetPackagedTextureData`, and textures
filled from CPU-written pool storage (`tex_init_fill`). The one NVN2 difference that touches
NXRemix: the block-linear swizzle order. NVN2 without device flag `0x10000` uses an alternate order;
FW sets flags `0x400`, so FW uses it. The order is recorded per texture (`nvn_texdesc.gob_order`,
`nvn_tex.h:9`) and every deswizzle uses it (`nvn-objects.md:693-702`).

FW's material texture formats are not stated anywhere (unknown). Other Switch 2 titles use BC7 and
BC4, and ASTC 6x6 appears in nxnative's tests.

## 3. What Phase 5 NXRemix is, in terms that matter for a port

The FE3H pipeline, as five mechanisms (details in `docs/architecture.md`):

1. **A patched binary** on a work-folder clone: render size, pools, 2D scale, shadow map
   (`core/res_scaler`, all-or-nothing word tables).
2. **Rewritten shader libraries**: a patcher finds a hook in a shader's MSL by structure, inserts
   a call to a module, and `tools/psrebuild.py` rebuilds that one library through nxnative's own
   chain. Patches only add lines; with a module's strength at 0 the shader computes what it did.
3. **Host hooks** (proposed nxnative PRs on `nxremix-hooks` and `nxremix-gbuf`): scene depth in
   fragment texture slot 1, replacement normal and roughness in slots 2 and 3, a G-buffer target in
   slot 4, texture dump and override by content hash, a larger app pool.
4. **A texture cache** of KTX2 files named by hash: upscaled albedo, a normal map with height in
   alpha (for parallax), roughness; built offline from dumped PNGs.
5. **A critic** that compares a stock and a candidate frame of the same moment and refuses any
   change inside the HUD boxes.

## 4. Subsystem by subsystem

### 4.1 KTX2 PBR maps and parallax occlusion mapping

- **Builder: carries 1:1.** `core/assets/build_pbr_cache.py` reads PNG dumps and a rules file and
  writes KTX2; it never sees the console format. Real-ESRGAN, the height estimate, ASTC 4x4
  encoding and the KTX2 reader in the host (`nvn_remix_ktx2.h`) are game-independent.
- **`env_pbr` module: carries.** `core/shaders/env_pbr_sample.metal` takes a UV, its derivatives, a
  view ray and two textures. Its distance LOD and mip gate (section 4 of `docs/architecture.md`)
  need the view depth from `gl_FragCoord.w`, which every perspective G-buffer shader has.
- **`env_pbr` patcher: variant.** It finds the albedo, normal and specular samples by the sampler
  names `sStage0`, `sNMap`, `sSpMap` and needs the G-buffer channel that holds gloss. On FW the
  samples must be found by structure: in a `GBUF_WORLD` shader, the varying-coordinate samples that
  feed the albedo target, the normal target and the gloss channel
  (`core/shader_patcher/msl.py` `output_sources` already traces which texture feeds which output
  channel; FE3H's `gbuffer_layout` was made that way). That is a new finder, not a new patcher.
- **Binding: the hard part.** `nxr_bind` gives a draw its replacement maps when the game binds a
  hashed texture through a single `NVN_RB_TEX` / `NVN_RB_TEXU` binding (`nvn_mtl.m:16144-16162` on
  `nxremix-gbuf`). It does **not** reach handle arrays, `tex_pool`, `tex_htab` or `tex_c2a`
  (code). If FW's map materials read albedo through a handle table, the host does not know which
  texture a draw's slot 2 should hold. Two ways out, both host work: resolve the handle at
  `encode_args` and feed `nxr_bind` (the host already resolves it to bind the game's own texture),
  or give the shader the override as an array parallel to the game's table. Unknown until one FW
  G-buffer shader's MSL is read.
- **Budget.** FW's whole frame is about 12 ms of GPU at 1024x576 plus DLSS (FW README:36), 5.5 ms
  at 120 fps on a light scene. FE3H's whole G-buffer pass, parallax included, is 4.6 ms at 4K in
  the Cathedral (`docs/phase5.md`). 1024x576 is a fourteenth of that pixel count, so POM fits
  (inferred). DLSS then sees parallax-shifted texels: fine detail that moves with view angle is
  what temporal upscalers ghost on. Watch the cobble edges first.

### 4.2 Texture hashing (`CopyBufferToTexture`)

- **The hash: carries.** XXH64, seed 0, over level 0, layer 0, in the texture's own format, rows of
  whole blocks (`nvn_remix.inc:26-28, 317-326`). It goes through `nvn_deswizzle`, which uses the
  recorded `gob_order`, so NVN2's alternate swizzle is handled (inferred from the code; untested).
- **Three places hash.** `nxr_uploaded` (CPU-filled storage), `nxr_copied` (a whole level-0
  buffer-to-texture copy, hashed from the copy's source rows as the copy is encoded: no GPU wait),
  `nxr_rb_flush` (a texture bound with no hash is read back once, at the start of the next frame).
  On FE3H 1,405 of 1,435 scene textures came through the second, 0 through readback
  (`docs/phase2.md`). Which path FW uses is unknown.
- **Three gaps for FW.** (1) Uploads in sparse pools are skipped (`nvn_remix.inc:298-315`), and FW
  has virtual address memory on. If its streaming textures live in sparse pools, they never get a
  hash. (2) The hash covers level 0 only: a streamed texture whose top mip arrives later changes
  its hash between loads, or is hashed before level 0 exists. (3) Only 2D, single-sample,
  float-class formats are hashed; texture arrays (FW's AO is one) are not, which is right for AO
  but would miss array-packed materials.
- **First measurement**: `texdump_scene` on the first battle map. The counters it prints say how
  many bound textures were hashed and by which path. That one number decides whether the texture
  half of NXRemix works on FW as it stands.

### 4.3 GTAO, half resolution

- **Module: carries.** `core/shaders/gtao.metal` needs a depth texture and a projection. The
  quad-shared mode (four slice directions shared across a 2x2 quad) is the "half-resolution" AO of
  Phase 5; it needs no host pass.
- **Depth source: variant.** `DM_EXPOSE_SCENE_DEPTH` copies the depth of the pass with the most
  colour targets, then the largest, then the latest. On FW that should be the four-target
  1024x576 G-buffer (inferred). But FW's decals split that pass about 31 times a frame: the hook's
  "pass" must be the whole run of them, or the copy is taken 31 times or from a pass that is not
  the last. Check `nxr_pass_open` against a FW pass dump before trusting slot 1.
- **A better source may exist.** The game hands DLSS its depth and motion vectors every frame.
  That depth is exactly the scene depth at render resolution, already identified by the game. A
  host switch that puts the DLSS depth input in slot 1 would be more robust than the heuristic
  (inferred; host work).
- **FW already has AO.** Interleaved, depth into a 4-layer 512x288 array, recombined at 1024x576
  (FW README:34). Adding GTAO on top double-darkens. The remaster move is to replace the game's AO
  term, not add one: find where the lighting pass reads the AO target and substitute.
- **Where it runs decides its cost.** Before DLSS: 1024x576, about 7% of the 4K pixel count FE3H
  pays for, and DLSS smooths the quad pattern for free. After DLSS: 2048x1152 or more, with no
  jitter to hide the pattern. Before is right, if a pre-DLSS composite exists to hook (unknown).
- **A true half-size pass: the hook exists, and carries.** `DM_NXR_HALF_KERNEL=<file>` (nxnative
  `nxremix-gbuf`, commit `350ef43a`, proposed PR) runs one compute kernel from the recipe on the
  scene depth each frame and puts its half-size RGBA16F output in fragment texture slot 5
  (`docs/nxremix_hooks_proposal.md` there). It depends only on the scene-depth pick, so it carries
  to FW with that. No shader set on this branch uses it yet. At FW's 1024x576 the quad-shared mode
  is probably enough; the kernel is the option if AO must run after DLSS.

### 4.4 Screen-space reflections and contact shadows

- **Module: carries.** `core/shaders/post_light.metal` marches the scene depth in view space.
- **Inputs: variant.** SSR needs a normal and a gloss per pixel. On FE3H that is G-buffer target 1
  (RGB10A2: octahedral normal in xy, gloss in z, material id in w), exposed by
  `DM_EXPOSE_SCENE_GBUF=1` in slot 4. FW's four targets have an unknown layout. Decode it from the
  reading side, as on FE3H: the deferred lighting shader's unpack of each target says what it
  holds. The scanner finds that shader (`DEFERRED_LIGHT`); `msl.py` traces the channels.
- **The floor gate is art direction.** Gloss 0.55 to 0.8 times a world-up normal picked FE3H's
  marble. FW needs its own thresholds, from a debug inset of the decoded target.
- **Motion.** SSR after a temporal upscaler shimmers less; SSR before it is cheaper. Same question
  as GTAO.
- Contact shadows need the sun's screen position. FE3H relays it from the game's own light-shaft
  pass (`sun_relay`, one shader by key). FW's equivalent is unknown; the fallback is a fixed
  direction per scene.

### 4.5 AgX tonemap

- **Module: carries.** `core/shaders/agx_hdr.metal` takes scene-linear RGB.
- **Finder: variant.** `filmic_to_agx` finds Hable's curve by its constants after folding
  (`fma(x, A, 0.30)`, `fma(x, A, 0.03)`, a reciprocal, three channels). FW's curve is unknown.
  What is known (FW README:33): the tonemap reads its exposure as `2^-(image[0] + 3) x 1.44` from
  a 3x1 R16F image that a compute chain moves toward the 10th to 90th percentile of a 256-bin
  luminance histogram (shaders `5372c7e7cb7bbda2`, `6d0f6db3f0d396a3`, `a0c632d8b5fa925b`). So the
  composite is the pixel shader that reads a 3x1 texture at a fixed coordinate and holds an
  `exp2`: the scanner's "samples a texture at a fixed coordinate" mark plus its tone-curve literal
  sets (Hable, ACES fit, Reinhard, AgX) are the way in. If FW's curve is none of those, read the
  shader once and add its literals to `TONE_SETS`.
- **Calibration again.** AgX's exposure was fitted per game on FE3H (0.78, slope 1.12, power 1.25
  against the module default) because the game's white point was not the module's. Do the same on
  FW with stock captures.
- **HDR output.** FW added window HDR and colour-space calls that nxnative does not implement
  (section 2.1). If the game asks for an HDR swap chain and gets SDR, its tonemap may already be
  on a fallback path. Check which branch the composite takes before fitting anything.
- **DLSS wants pre-tonemap or post-tonemap input, and the game chose.** If FW tonemaps after DLSS,
  the AgX hook sits at output resolution and is trivial. If it tonemaps before, DLSS's history is
  in display-referred colour and changing the curve changes what the history clamps against: a
  reset on the first frame, then fine (inferred).

### 4.6 Characters (`char_npr`)

- FE3H's hook is a ramp lookup (`sRamp`) in shaders generated with KTGL's `IndexedRamp` feature.
  The scanner marks such shaders by a per-pixel index into a uniform table plus a 2D lookup at a
  computed coordinate. Whether FW's characters are ramp-lit at all is unknown: its shader groups
  are `Chara_Dress` (620 shaders) and `Chara_Skin` (294), separate from `map` (473), so the split
  between character and world materials is free from the source path, without any structure test.
- If there is no ramp, `char_npr`'s rim and bounce terms still apply (they need depth and a
  normal), but the "warm shadow end of the ramp" does not. Expect a new, smaller patcher.

### 4.7 Bloom through the game's own chain

- FE3H: the bright pass's threshold is replaced (`bloom_bright`, one shader by key) and the game's
  own quarter-size blurs spread it. This is the cheapest post effect in the project (no new pass,
  no new taps).
- FW: its bloom chain is not documented. The scanner's `BLOOM_CHAIN` role is its weakest
  (precision 0.42 on FE3H: luminance and light-shaft filters look the same structurally), so use a
  pass dump: the reduced-size colour passes between the lit scene and the composite, in order,
  are the chain, and the first is the bright pass.

### 4.8 The critic and the 0-pixel UI gate

- **`core/critic/compare.py`: carries 1:1.** It reads two PNGs.
- **`ui_masks.json`: a new file.** Boxes are in normalized units, so one set serves any output
  size. FW needs scenes for the battle map HUD, dialogue and menus.
  `tools/nxremix_init.py new-game` writes the template.
- **The method carries, and one thing gets harder.** The gate needs a stock and a candidate frame
  of the same moment. `DM_DETCLOCK` gives a fixed clock per present, and FE3H's HUD animates
  (minimap pulse), so captures are frame-counted bursts and the best pair is taken. FW runs at 60
  or 120 fps with the host writing the game's frame-rate field (`[main+0x21e60d8] + 0x1dc`), and
  its battle map has a cursor and idle animations. Capture at one fixed target rate.
- **DLSS breaks the gate's assumption unless the UI is drawn after it.** A temporal upscaler makes
  every output pixel depend on history, so a shader change in the 3D scene can move HUD-adjacent
  pixels by a level or two if the UI is composited before DLSS. If FW draws UI after DLSS (the
  usual arrangement, and what a 2048x1152 UI on a 1024x576 scene implies; inferred), the gate holds
  exactly as on FE3H. If not, the zero tolerance must become a measured stock-vs-stock noise floor.
  Run stock against stock first, twice: the result is the floor.
- The rubric (`critic_rubric.txt`) is art direction for FE3H. Rewrite it.

### 4.9 Resolution, pools, shadows

- FE3H renders at a size fixed in its binary; `core/scanner/binary_probe.py` finds all 14 of its
  constant render-size sites, its two pools, heap and region, and the shadow map (section 5).
- FW does not have that shape. Its render size is the DLSS input the game asks for. The levers, in
  order of cost:
  1. Output size alone. For a 1440p or 4K window the network is 2048x1152 (doc). Whether the
     output follows a larger display is one run with a 4K window.
  2. `GetOptimalSettings` on the host side: it already computes input = output / factor. Answering
     with a smaller factor (method 2 is 1x) renders the scene at output size with DLSS as
     anti-aliasing. That is a host switch, not a binary patch, and it is the Switch 2 form of
     "render at 4K" (inferred; untested, and the game may clamp).
  3. Binary sites, if the game hard-codes 1024x576 or 2048x1152. The probe looks for both sizes;
     run it on FW's `main.patched.bin` before anything else. It costs seconds.
- Pools: FW's app pool is already 9 GB against FE3H's 3.3 GB that needed 6.1 GB at 4K.
  `DM_APP_POOL_MB` only grows a pool, to 16 GB. The FE3H memory model in `tiers.py` is one measured
  point of one game and does not transfer.
- Shadow map: unknown. The probe's size-table and scissor-rectangle heuristics apply to any
  AArch64 binary; whether FW's shadow setup is a constant at all is unknown.

### 4.10 CLI and recipe

- `game.json` carries field for field. `tools/nxremix_init.py new-game` writes one from a title
  id, an app and a shader dump.
- `tools/nxr.py` and `tools/nxremix.py run` need a built Mac app and a host built from the hooks
  branch for FW. Neither exists. Building the app is a long all-core job: ask Will first.
- Environment additions for FW: `DM_FPS_TARGET` (pin it), and for diagnosis
  `DM_NVN_DLSS_BILINEAR=1` (takes the temporal scaler out, which makes captures comparable frame
  to frame at the cost of the look).
- Save rule: unchanged. Never save in the game, never write to
  `~/Library/Application Support/nxnative/`.

## 5. The scanner on a Switch 2 title

`core/scanner/` was written so the next game does not start with binary reverse engineering.
Measured on FE3H (in-sample: its rules were written while looking at FE3H's shaders, so these are
upper bounds for a new game):

| role (pixel shaders) | precision | recall | of |
|---|---|---|---|
| `GBUF_WORLD` | 1.00 | 0.985 | 133 |
| `DEFERRED_LIGHT` | 1.00 | 1.00 | 8 |
| `COMPOSITE_TONEMAP` | 1.00 | 1.00 | 3 |
| `CHAR_NPR` | 1.00 | 1.00 | 127 |
| `UI_2D` | 0.91 | 0.91 | 44 |
| `SKYBOX` | 1.00 | 0.73 | 11 |
| `BLOOM_CHAIN` | 0.42 | 0.71 | 7 |
| `SHADOW_CAST` | 0.29 | 0.67 | 3 |

What should hold on FW, and what should not:

- **Holds (structural, API-independent):** colour target count (G-buffer), a light loop over cube
  maps with pixel-position fetches (deferred lighting), tone-curve literals and a fixed-coordinate
  exposure read (composite), full-screen filter shapes.
- **Gets better on FW:** the source layer. FW's labels are file paths (`/Effect/Particle/...`,
  `Chara_Dress`, `Chara_Skin`, `map`, `Lighting`, layout files), and the scanner already scores
  `effect|particle|ptcl`, `layout|lyt|ui`, `chara|skin|dress`. FE3H's labels were LINKDATA
  indices, so this layer did almost nothing there (accuracy 0.955 without it, 0.956 with it). On
  FW the path alone separates character, map, effect and UI shaders.
- **May not hold:** the character test (FE3H's per-pixel uniform-table index is KTGL's indexed
  ramp); the G-buffer world / character split (it reads which channels of the third target are
  literals: a KTGL layout fact); texture counts, because `msl_features` counts scalar texture
  declarations and FW's handle tables may appear as arrays (one line in `_TEX_DECL`, once a FW
  library exists to check against).
- **Checked on one Switch 2 library** (Xenoblade DE Switch 2 Edition, 16,971 shaders, read
  offline): the feature extractor parses it (22 of 11,417 pixel shaders came out empty), G-buffer
  writers are found (8,875 with 3 or more targets, in the map and character packages), and the
  world / character split fails as predicted (most map shaders came out `GBUF_CHAR`, all at low
  confidence). Details in `docs/v1_platform_handoff.md`.
- **Scale:** that library took 165 s with four processes. FW's 16,888 should take the same.
- **Draft patches:** the scanner's key lists matched FE3H's hand-made patch selections exactly for
  `agx_hdr` (3 of 3), `env_light` (8 of 8) and `char_npr` (127 of 127), and 116 of 119 for
  `env_pbr` with 12 extra G-buffer shaders that have no normal or specular map (the patcher
  refuses those by itself).

`core/scanner/binary_probe.py` on FE3H's stock `main.patched.bin` (35.8 MB, 7 s): 42 render-size
candidates holding all 14 confirmed constant sites; 4 shadow candidates at the default score,
all real and together every word of FE3H's shadow patch (the size word, ranked first, the scissor
rectangle, and the second fixed 1024x1024 object's width and height); 10 pool candidates holding
all 4 confirmed sites, the two pools ranked first and second. It does not find logic patches: the
7 instructions of FE3H's 2D-scale fix and the 2 of its text-scale fix are code changes, not
constants. FW's equivalents, if needed, are still reverse engineering.

## 6. Phase 0 for Fortune's Weave

Do not touch the Switch, WarpPoint or `~/dev/nxnative-pr`. Ask Will before any all-core build or
GPU-heavy run. Each step names what it settles.

1. **Host and chain.** Build a host from `nxremix-gbuf` that boots FW to the first battle map (the
   profile is on that branch). Record the chain. Settles: whether the hooks branch has every
   Switch 2 change FW needs; whether FW and FE3H can share a host (section 2.2).
2. **Build folder with MSL sources.** Pack FW from Will's dump with nxnative's own script into a
   folder outside this repository. Settles: nothing by itself; unblocks 3 to 6.
3. **Scaffold.** `python3 tools/nxremix_init.py new-game --title 04007EF01F8AE000 --app <FW.app>
   --shaders <build>/shader/cache/b-<chain>.img --name "Fire Emblem Fortune's Weave"`. Read the
   role counts. Settles: whether the structural rules produce a sane split on Ampere MSL (expect
   roughly 8,000 pixel shaders; a `GBUF_WORLD` count near zero means the texture declaration forms
   differ and `msl_features` needs the array form).
4. **Read three shaders.** One `GBUF_WORLD`, the `COMPOSITE_TONEMAP` candidate, one `Chara_Skin`
   pixel shader. Settles: how textures are declared and bound (single binding or handle table),
   what the tone curve is, whether characters use a ramp.
5. **One scene, stock.** First battle map (pressing A from boot reaches it in about 80 s; press
   only on a confirmed still screen). `DM_DETCLOCK`, `DM_FPS_TARGET` fixed, a frame-counted burst.
   Stock against stock through the strict gate, twice, once with `DM_NVN_DLSS_BILINEAR=1`.
   Settles: the UI gate's noise floor with and without the temporal scaler.
6. **Pass dump of that frame**, then rerun the scanner with `--passdump`. Settles: the order of
   G-buffer, lighting, AO, bloom, tonemap, DLSS and UI; the depth attachment's format and sample
   count; which pass `DM_EXPOSE_SCENE_DEPTH` would pick.
7. **`texdump_scene`** with `DM_TEX_DUMP_DIR`. Settles: how many of the frame's textures hash, and
   by which of the three paths (section 4.2).
8. **Binary probe** on FW's `main.patched.bin`. Settles: whether 1024x576 or 2048x1152 exist as
   constants at all.
9. **One module: `agx_hdr`.** One shader, judged by the critic. Then GTAO replacing the game's AO.
10. **Then textures**, only if step 7 and step 4 say the binding works.

## 7. Other Switch 2 titles

nxnative has profiles for about 20 other Switch 2 titles. Two groups change the plan above:

- **Hyrule Warriors: Age of Imprisonment (`04003F40232DE000`) and Pokemon Pokopia
  (`0400A3A01EE4C000`) are KTGL on NVN2.** FE3H's engine. `ktgl_reflect.py` (technique and sampler
  names), every FE3H patcher's finder and the FE3H classification rules are written for KTGL
  containers. If the goal is to prove NXRemix on Switch 2 hardware features (Ampere, DLSS) with the
  least new code, a KTGL title is a shorter road than FW: only the Switch 2 half of the problem is
  new (inferred; KTGL's container format may have changed since 2019).
- **Unreal titles (Yoshi and the Mysterious Book, Orbitals) and RE Engine titles (Resident Evil 4,
  PRAGMATA)** would test the scanner on engines whose renderers are documented in public, which
  makes ground truth cheap to establish.

For any of them the first three steps are the same: build with MSL sources, `new-game`, read the
role counts.

## 8. Risks, ranked

1. **Override binding through handle tables** (4.1). Without it there is no texture remaster on
   FW, only lighting. Host work of unknown size.
2. **Tonemap, DLSS and UI order** (2.3, 4.5, 4.8). Decides where every post module hooks and
   whether the 0-pixel gate holds as it is.
3. **Hashes that do not survive streaming** (4.2). 28 GB of RomFS says FW streams.
4. **Finding hooks without names** (4.1, 4.4). FE3H's finders lean on sampler names. Structure
   finds the shader; finding the right sample inside it needs output tracing, or an FSHA name
   reader.
5. **Frame budget at 60 fps.** 16.7 ms with about 12 ms spent. FE3H's Phase 5 composite alone is
   about 10 ms at 4K. At 1024x576 it is roughly a fourteenth of that pixel count, which is why
   every module should run before DLSS.
6. **A moving host.** nxnative's Switch 2 support changes weekly; the hooks branches are pinned to
   one chain for FE3H. A second game means a second pin or a rebuild of FE3H's app.
7. **Size.** 16,888 shaders, a 28 GB RomFS, a 661 MB shader archive. Builds and dumps take longer
   and the work folder needs the space.
8. **Legal split.** As on FE3H: recipes hold keys, offsets, words and rules. FW is a current
   commercial release; nothing dumped or captured from it goes into git or to any outside service.
