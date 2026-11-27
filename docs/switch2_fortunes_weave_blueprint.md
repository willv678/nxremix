# Blueprint: NXRemix on a Switch 2 `.nup` title (Fire Emblem: Fortune's Weave)

Status: plan, nothing run. Written offline from the code and docs of both repos. Every claim is
tagged by where it comes from. "Doc" means a file named in the text; "Guess" means nobody has
checked it. Nothing here was tested on Fortune's Weave (FW), and FW has never been run under
NXRemix's hooks.

Sources read: NXRemix `CLAUDE.md`, `docs/vision.md`, `docs/phase1.md` to `phase3.md`, `core/README.md`
and the `res_scaler`, `assets` and `critic` READMEs, `tools/nxremix.py`, the FE3H recipe;
nxnative `docs/reference/shaders.md`, `rendering.md`, `packing.md`, `docs/env_switches.tsv`,
`dm/games/04007EF01F8AE000/README.md` and `game.tsv`, and the `nxremix-hooks` worktree's
`docs/nxremix_hooks_proposal.md`.

## 1. What nxnative already does for Switch 2 titles (doc)

- A `.nup` (or a dump folder) packs through `scripts/build_ipa_from_nsp.py` (`docs/development.md`;
  `docs/reference/packing.md`). With no profile it writes a survey and a provisional profile.
- FW (`04007EF01F8AE000`, v131072) has a profile in `dm/games/04007EF01F8AE000/` and is present
  in the `nxremix-hooks` worktree's `dm/games/` too. Its README says: SDK 22.2.0 built for the
  Switch 2 (`Ounce`), NVN2 API 231.40, deferred renderer, **plays on the Mac** (opening movie,
  dialogue, first battle map). No IPA has been built. Nothing past the first map has been played.
- Shaders: 16,888 in `shader_map.tsv` (BNSH / BAHS from `Shaders/*.bfsha.zst`, effect and layout
  packages), all translate. NVN2 shaders are Ampere machine code, not Maxwell; the host
  translates them to Metal through the same offline chain (`dm/gfx/tools/dmsh_build.py`).
- Render path: the battle map renders at 1024x576 and DLSS runs on MetalFX to 2048x1152, then is
  scaled to the window. `nvnCommandBufferEvaluateDlss` is answered by `dlss_eval` over colour,
  depth and motion vectors (`rendering.md`, "NVN2's DLSS on MetalFX").
- Depth mode: the game sets near-zero NVN depth, `game.tsv` has `depth_mode zero`, and offline
  pipeline bases use the `main0_z` vertex entry.
- Memory: `app_pool 0x240000000` (9 GB), alias region 16 GB. Frame rate: `fps_target 60`,
  `fps_max 120` (the host writes the game's target frame rate field).
- Stages with known Switch 2 variants: mesh and task shaders (BNSH +0x40 / +0x48), compute reading
  workgroup counts at c0+4, bindless texture handles in SDK 22's Ampere code, `F32FtzRn` reduction
  warning (all `shaders.md`). `packing.md` says FW was not checked for mesh shaders.

## 2. Stage by stage

Legend: CARRIES = works as is. VARIANT = needs a Switch 2 version. UNKNOWN = must be measured.

### 2.1 Resolution and pool patching (`core/res_scaler`, `patch_binary.py`)

| Piece | Verdict | Basis |
|---|---|---|
| Patcher engine (`arm64.py`, all-or-nothing site rule, revert, table form `core/patch_table.py`) | CARRIES | Game-agnostic by its README. FW's `main` is AArch64 like FE3H's. |
| FE3H sites and `fe3h_120.py` | Not reusable | They are offsets in FE3H's `main`. FW needs its own profile. |
| What the sites are | VARIANT | FE3H sets a fixed render size in the binary. FW renders at an input size chosen to feed DLSS (1024x576 into a 2048x1152 network, doc). The knob is more likely the DLSS settings the game asks for (`GetOptimalSettings`, input range min/optimal/max) than a literal 1080p constant. Guess. |
| Output size | Partly free | "The network's size follows the display" (`services.md`, "The display's largest buffer"). Whether a 3840x2160 window already gives a 4K DLSS output is not stated. UNKNOWN. |
| Host-side alternative | VARIANT | `DM_GFX_SCALE` answers `oe::GetCurrentGraphicsScale` (tiers 0, 1, 2 reduce render size, doc). It only goes down. No known switch goes up. |
| Pools | CARRIES, with a note | `DM_APP_POOL_MB` can only grow a pool, to 16384 (hooks doc). FW's profile pool is already 9 GB, versus FE3H's 3285 MB that needed 6144 at 4K. The tier memory model in `tiers.py` is one measured FE3H point and must be re-measured. |
| 2D layer and movies | UNKNOWN | FE3H needed `output` and `ui2d` word groups so the HUD and movies filled 4K. FW movies are 2560x1440 AV1 (doc). The HUD scale behaviour at a higher internal size is unseen. Expect the same class of problem, not the same fix. |
| Shadow map size | UNKNOWN | FE3H's size lived in three constants plus a viewport and scissor (phase1). FW's shadow setup is not documented anywhere read. |

Nonbinary alternative worth trying first: because FW's game code already runs inside nxnative's
DLSS path, the cheapest "higher res" experiment is host-side (DLSS output size, `DM_PRESENT_UPSCALE`)
before any binary site is hunted. Guess.

### 2.2 Shader classification and MSL patching (`core/shader_classify`, `core/shader_patcher`)

| Piece | Verdict | Basis |
|---|---|---|
| `nxn.py`, `shader_map.tsv` reader, `Library`, `psrebuild.py` | CARRIES (check chain) | `psrebuild.py` goes through nxnative's own `dmsh_*` modules and pins a `DMSH_CHAIN`. FW's library must be built by the same chain on the hooks host. FE3H pins `ac039319bdb1`. FW's chain is unrecorded here. UNKNOWN. |
| `ktgl_reflect.py` (KTGL technique, features, sampler slots) | VARIANT | FE3H roles come from KTGL names. FW is Intelligent Systems on NintendoWare (G3d, Ui2d, Vfx). Not KTGL. A new reflector is needed. |
| Name source in FW | UNKNOWN | `shader_map.tsv` column 5 gives the file path and BNSH variation (for example `/Effect/Particle/...#BNSH@...#var0`), which separates effect, layout and model packages for free. Whether BNSH carries material, sampler and uniform names is not stated. Guess: bfsha usually does, which would make names recoverable. |
| Pass-dump classifier (`passdump.py`) | CARRIES | Reads `DM_NVN_PASSDUMP`. The host's NVN2 passes are logged the same way (FW doc cites `DM_NVN_PASSDUMP_ALL=1` and a 4-layer AO array pass). |
| Patchers (`agx_hdr`, `gtao`, `char_npr`, `env_pbr`) | VARIANT, the hardest part | They find hooks "by structure" in translated MSL (sample statements by sampler name). Ampere-translated MSL reads textures through bindless handle tables (`shaders.md`: "Texture handles of SDK 22's Ampere code", "A table of handles past the array's length"). Sampler names may not survive. If they do not, hooks must come from handle-table slot plus the pass dump. UNKNOWN. Biggest technical risk. |
| Scale | VARIANT | 16,888 shaders against FE3H's 1,372. Classification must be pass- and path-first, not per-shader by hand. |
| Mesh and task shaders | UNKNOWN | Patchers only know pixel shaders. FW's mesh use is unchecked (`packing.md`). |
| Deferred G-buffer | UNKNOWN | FE3H's traced layout (albedo, normal, gloss, ramp) is KTGL's. FW is deferred (doc), but its layout must be traced again from writers. |

### 2.3 Texture hooks (`DM_TEX_DUMP_*`, `DM_TEX_OVERRIDE_DIR`, `texdump_scene`, hashing of `copy_b2t`)

| Piece | Verdict | Basis |
|---|---|---|
| Three-place hash (`nxr_uploaded`, `nxr_copied`, `nxr_rb_flush`) | CARRIES in principle | They sit in `nvn_mtl.m`, the shared Metal layer. FE3H needed the buffer-to-texture hook (1,405 of 1,435 hashes came from whole buffer copies, phase2). FW's upload path is unknown. |
| Override binding in fragment slots 2 and 3 | VARIANT | The hooks use Metal's direct fragment texture table, because FE3H's translated shaders read through an argument block (hooks doc). The Ampere translation also uses handle tables; whether slots 1 to 3 are free is UNKNOWN. A patched shader that declares them must run only on a hook-enabled host. |
| Texture formats | UNKNOWN | FE3H is BC1 / BC3 up to 2048. Switch 2 titles may use ASTC or other BCn forms. The dump writes PNG and skips 1 and 2 channel, signed and float formats, so unusual formats are skipped, not mangled (assets README). |
| Streaming | UNKNOWN | FW has a 28 GB RomFS. Streamed mips could change a hash between loads. The hashing is on level 0 only, so a partial-mip upload would miss or double-hash. |
| `texdump_scene` (textures bound in the next frame) | CARRIES | Frame-based, not engine-based. |
| Classifier (`classify_mlx.py`) and `texture_rules.yaml` | CARRIES, retrain labels | The four classes and the local VLM are engine-neutral. Add the missing `DATA` class first (phase2 open item); FW will have more data maps than FE3H. Rules are hash to class, so a fresh file for FW. |
| `DM_ROMFS_OVERLAY` | CARRIES | File-level, host-wide. How FW packs its textures in the RomFS (its shaders are `.bfsha.zst`, so zstd is in use) was not read. UNKNOWN. |

### 2.4 KTX2 PBR and parallax (`core/assets/build_pbr_cache.py`, `env_pbr`)

- Cache builder, Real-ESRGAN, Depth Anything height in normal alpha, ASTC 4x4, KTX2 reader:
  CARRIES. It works from PNG dumps and manifests.
- `env_pbr` and POM: VARIANT. It needs the UV of the albedo sample, the G-buffer normal write and
  the derivative transform (`nxr_env_normal_at`, phase3) to be located in FW's MSL. Same obstacle
  as 2.2.
- Cost: phase2 did not measure POM cost. FW's GPU time on the battle map is about 12 ms a frame at
  1024x576 plus DLSS, against a 16.7 ms budget at 60 fps (doc). POM at a higher internal size may not fit. UNKNOWN.
- DLSS interaction: replacement albedo changes the colour the temporal history sees. The bias
  (reactive) mask of the game drives MetalFX's reactive mask (`rendering.md`). Whether it hides
  texture swaps is UNKNOWN; MetalFX's jitter sign is itself unchecked (FW README, open).

### 2.5 Lighting modules (AgX, GTAO, NPR, bloom)

| Module | Verdict | Notes |
|---|---|---|
| `agx_hdr` | VARIANT | Attaches after the game's tonemap curve inside the composite shader. FW's composite and its tonemap (`2^-(image[0]+3) * 1.44`, auto exposure from a luminance histogram, FW README) are known in outline. The exposure was recalibrated per game in phase1; do it again. FW's output may already be HDR-aware, unknown. |
| `gtao` | VARIANT | Needs scene depth. Candidate better source on Switch 2: the depth the game gives DLSS (`dlss_eval` already has depth and motion vectors). That is the host's `DM_EXPOSE_SCENE_DEPTH` choice (most colour targets, then largest) run on a different frame structure. Guess. FW's depth is near-zero NVN mode, so the reversed-Z default must be checked by a pass dump. |
| GTAO resolution | UNKNOWN | FW runs its own AO at interleaved 512x288 layers (doc) and its input is 1024x576. A module that runs before DLSS sees the low-res image and its jitter. A module that runs after DLSS sees 2048x1152 or more and can use no jitter. Tonemap placement relative to DLSS decides this. |
| `char_npr` | VARIANT | FE3H hook is `sRamp`, a KTGL ramp sampler. FW character shading is not examined. May not apply at all (the game may not use ramps). |
| `bloom_warm` | VARIANT | Needs FW's bloom pass located. Likely easy from a pass dump. |
| Scene-depth stand-in rule (slot 1 always holds a texture) | CARRIES | Host rule, game-independent. Multisample depth is unhandled (hooks doc, open); FW's sample count is unchecked. |

### 2.6 Critic and UI gate (`core/critic`)

- `compare.py` (deterministic metrics, strict UI gate, sheet), `rubric_mlx.py`: CARRIES. They read
  two PNGs. Run them with `-I` from the work folder's venv.
- `ui_masks.json`: new file. FW has a different HUD; scenes needed per screen (battle map HUD,
  dialogue, menu). Boxes in normalized units, so 4K or 1080p both fit.
- `DM_DETCLOCK`: host-level, so it carries, but FW's frame stepping at 60 and 120 fps interacts
  (the host writes the game's target frame rate, FW README). Capture at one fixed target.
- Open item that bites harder here: the frame-counted `DM_CTL` hold (phase1 to phase3). FW's battle
  map has cursor and unit animation. Without frame-counted holds the strict UI gate will fail on
  animated HUD, as it did on FE3H's minimap markers.
- Rubric text (`critic_rubric.txt`) is a FE3H art direction. Rewrite for FW.

### 2.7 CLI and recipe format (`tools/nxr.py`, `tools/nxremix.py`, `recipes/<game>/game.json`)

- `game.json` fields carry as they are: `title_id`, `app`, `work`, `build`, `extract`, `chain`,
  `nxnative`, `host`, `binary`, `res_profile`, `shadows`, `shaders.sets`, `env`, `pbr_cache`.
- VARIANT: `title_id` begins `04`, and `extract` is not `v327680`-style for a dump folder holding
  only `exefs/` and `romfs/` with ZBIC-compressed NSOs (FW README). Any tool that reads the NSO
  needs the `zbic` package in the work folder's venv. `binary` may not be `main.patched.bin`; the
  actual name of the rewritten code in a FW Mac app is unchecked.
- `nxr.py` runs the installed app's host in a sandbox and presses buttons. It needs a built Mac
  app for FW (none exists; `build_ipa_from_nsp.py --platform mac-app`). That is a long build:
  ask Will first (CLAUDE.md).
- `env` additions for FW (from nxnative docs, not from NXRemix): `DM_FPS_TARGET`, `DM_UPSCALER`,
  `DM_GFX_SCALE`. `DM_NVN_ANISO=16` and `DM_EXPOSE_SCENE_DEPTH=1` carry.
- Seed save: FE3H uses a copied seed save for a fixed scene. FW's equivalent, and its save path
  under `~/Library/Application Support/nxnative/`, must be established. The rule "never write to
  it and never save in game" applies unchanged.

## 3. Phase 0 for Fortune's Weave (first concrete steps)

Do not touch the Switch, WarpPoint, or `~/dev/nxnative-pr`. Ask Will before any all-core build or
GPU-heavy run (CLAUDE.md).

1. **Host and chain.** Confirm the `nxremix-hooks` worktree builds a host that boots FW to the
   first battle map (the profile exists there). Record the chain version, write it into
   `game.json`. Check the hooks branch has the Switch 2 changes FW needs (DLSS, mesh shaders).
2. **Mac app.** Get a Mac app packed from Will's FW `.nup` or dump through nxnative's own script,
   into a work folder outside this repo. Ask Will for the path and for the go-ahead on the build.
3. **Scene.** Pick one repeatable frame. FW's README: pressing A from boot reaches the first battle
   map in about 80 s. Write `recipes/fortunes-weave/scenes/first_map.py`. Press only on a confirmed
   still screen, as in `nxr.py`. Use `DM_DETCLOCK` and take the shot a counted number of frames after
   the scene shows.
4. **Stock baseline.** Stock captures at the game's own 1024x576 + DLSS, at 1080p and 4K windows.
   Take `DM_NVN_PASSDUMP` and `DM_NVN_CBDUMP` of the arrival frame.
5. **Pass map.** Use `passdump.py` to list targets and passes. Find: G-buffer, lighting, DLSS
   pass, the tonemap and composite, bloom, UI. Write what is where in `docs/phase0_fw.md`.
   Check the depth convention and sample counts of the depth attachment.
6. **Shader roles.** Build the path-first role map from `shader_map.tsv` column 5, then check which
   keys the pass dump uses on the key passes. Decide if BNSH gives sampler names. Read the MSL of
   one composite and one G-buffer material for the bindless pattern before writing any patcher.
7. **Hook smoke test.** Run with `DM_EXPOSE_SCENE_DEPTH=1` and `DM_TEX_DUMP_DIR` with `texdump_scene`:
   does slot 1 hold a real depth (`get_width() > 1`), and how many of the frame's textures hash?
8. **One module.** Port `agx_hdr` alone first. It touches one composite and is easiest to judge
   by the critic. Then `gtao`.
9. **Resolution.** Try host-side first (2.1). Only then look for binary sites, with the res_scaler
   all-or-nothing rule.

## 4. Risks

- **Patchers cannot find hooks in Ampere MSL** (2.2). Fallback: patch from a pass dump and the
  handle-table slot, or rewrite pass logic in the host. A larger job than FE3H's.
- **DLSS ordering.** A temporal upscaler after the shader edits means a new colour space, new
  jitter and ghosting risks; replacing the DLSS pass with a higher-quality one is an alternative
  that also needs host work. The MetalFX jitter sign is unverified.
- **Frame budget.** FW's battle map takes about 12 ms of GPU at 1024x576 (doc), and an M1 Pro hit
  4.24 fps at one scene before a fix (doc). Adding GTAO, POM and 4K may not fit.
- **Hook slot conflicts** with the translator's own handle tables (2.3).
- **Moving target.** nxnative's Switch 2 support changes weekly (FW README lists open items; the
  `nxremix-hooks` worktree is pinned). A recipe pinned to a chain needs the same pin discipline as
  FE3H.
- **Size.** 28 GB RomFS, 16.9k shaders, a 661 MB shader archive. Builds and dumps are slower and
  larger than FE3H's. Work folder disk space.
- **Legal split.** Same as FE3H. Recipes hold hashes, keys, offsets and rules only; dumped MSL,
  textures and captures stay in the work folder. This applies more strongly to FW (new, current
  commercial release). Never put keys or game files in the repo.
- **Switch 2 specifics unknown to NXRemix:** ray tracing paths, mesh shaders (check FW), DLSS bias
  mask semantics, and whether the game enables HDR output.

## 5. Summary of what carries

Carries unchanged: the CLI shell, recipe format, all-or-nothing binary patch discipline,
critic and UI gate, texture classifier and asset factory, host hooks for dump and override (if the
upload path is the same). Needs a Switch 2 variant: the binary site profile, the reflector, the four
shader patchers, `ui_masks.json`, the rubric. Unknown until Phase 0: the bindless hook slots,
texture formats and streaming, the shadow and 2D scale knobs, and where the tonemap sits
relative to DLSS.
