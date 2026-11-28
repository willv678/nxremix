# Phase 6 staging: ready to merge (2026-11-28, offline integration track, round 2)

Branch `worktree-p6-staging` in `~/dev/nx-remix-p6-staging`, branched from `main` at `b2077e3`. `main` is an
ancestor, so the merge is a fast-forward. Nothing was pushed.

Everything here was done offline. The game was never started, `~/dev/nx-remix` was not touched, and nothing under
the work folder's `cli/` or any texture cache was written (the stock binary, the shader library and the dumps were
read). **No Phase 6 shader has been seen in a live frame.** "Verified" below means: patched onto the real FE3H
shaders, checked for slot and symbol collisions, compiled by `xcrun metal`, and covered by tests. How it looks and
what it costs in the game is tomorrow's work.

## 1. What was merged

Eleven branches, each a `--no-ff` merge with no conflict (no file is touched by two of them):

| branch | head | brings |
|---|---|---|
| `worktree-v1-platform` | `af1b24a` | scanner (`core/scanner`), `tools/nxremix_init.py` (`new-game`), `docs/architecture.md`, `README_v1.md` |
| `worktree-fx-ssgi-motion` | `27cd644` | `ssgi_bounce`, FE3H camera layout, temporal reprojection module and host hook spec |
| `worktree-studio-gui` | `1d5e361` | `tools/studio`, `tools/metal_replay` |
| `worktree-assets-qa` | `e6b5a3c` | `core/assets/pbr_qa.py`, `tools/import_hero.py` |
| `worktree-sky-and-char` | `8a43519` | `env_sky_clouds`, `char_backlit_rim`, `char_backlit_post`, `tools/video_showcase.py` |
| `worktree-hextile` | `0cd03b9` | `env_hextile`, patcher `env_pbr_hex` |
| `worktree-adaptive-grade` | `b483af2` | `adaptive_grade`, `grade_key`, calibration harness |
| `worktree-foliage-v2` | `2b5dd84` | `foliage_v2`, patcher `env_pbr_foliage` |
| `worktree-char-nextgen` | `4514bea` | `char_nextgen`, `char_tag` (committed at 23:45, after the first eight were in) |
| `worktree-water` | `e103cc4` | `env_water_p6`, `water_surface`, `water_light` (first merged at `5e2d45e`; its two later commits merged in round 2) |
| `worktree-pcss-shadows` | `c544aa6` | `env_pcss`, patcher `pcss` (round 2) |

Round 2 found `worktree-char-nextgen` still at `4514bea` (already in), `worktree-water` two commits ahead with a
clean worktree, and `worktree-pcss-shadows` with one clean commit. All three worktrees were clean when merged.

## 2. What was wired

Each handoff held back a few edits. They are all made.

**Patchers** (`core/shader_patcher/patchers.py`): `ssgi_bounce`, `sky_clouds`, `char_npr_p6`, `backlit_wrap`,
`adaptive_grade`, `grade_key`, `env_pbr_hex`, `env_pbr_foliage`, `char_tag`, `char_nextgen`, `water_surface`,
`water_light`, `pcss` are registered by the module itself. 22 patchers in all.

**Recipe patches** (`shader_patches.json`): the entries of `shader_patches_p6.json`, `adaptive_grade_patches.json`,
`char_nextgen_patches.json` and `water_p6_patches.json` are in, unchanged (a test compares them), plus
`ssgi_bounce`, `env_pbr_hex`, `env_pbr_foliage` as their handoffs spell them, and two written here:

- `env_pbr_foliage_p6`: `env_pbr_p5`'s parallax, hex-tiling and Foliage V2 in one shader. Both patchers replace
  `env_pbr`, so they could not be listed side by side; `env_pbr_foliage` took a `hex` parameter that runs
  `env_pbr_hex` underneath. Without it the patcher is what the handoff describes.
- `gtao_p6h`: `gtao_p5` reading the host's half-size occlusion (section 5).

`pcss` is the handoff's entry with one change: it is selected by key, the eight shaders the patcher takes. The
handoff's selection also matched three character permutations that the patcher refuses by design, and `apply`
stops on a refused shader, so a set with that entry could not have been built.

`apply` runs a set's patches in the file's order, not the set's. `sun_post_ag` sits directly after `sun_post_p5`
so the composite keeps Phase 5's order; the character and water entries sit behind the patches they chain after.

**Shader sets** (`game.json`). Every Phase 3, 4 and 5 set is unchanged.

| set | what | for |
|---|---|---|
| `phase6` | `agx_hdr`, `gtao_p5`, `char_npr_p6`, `env_pbr_hex`, `bloom_warm`, `env_light_p5`, `sun_post_ag`, `sun_relay`, `bloom_bright`, `adaptive_grade`, `grade_key`, `env_sky_clouds_quad` | 4K |
| `phase6_1800p` | the same list | 1800p (its own built folder, as the Phase 5 tiers) |
| `phase6_1440p` | the same with `env_sky_clouds` (per pixel, with cirrus) for `env_sky_clouds_quad` | 1440p |
| `phase6g` | `phase6` with `env_pbr_foliage_p6` for `env_pbr_hex` | grass; run with `--experimental-grass` |
| `phase6_fast` | `phase6` with `gtao_p6h` for `gtao_p5`, on the pinned host with the camera block and the half-size history | section 5 |
| `phase6g_fast` | `phase6g` with `gtao_p6h` for `gtao_p5`, the same host and switches | section 5; run with `--experimental-grass` |
| `phase6h` | the same shaders as `phase6_fast`, half-size AO only (no camera block, no history) | the step before `phase6_fast` if it misbehaves |
| `phase6_gi` | `phase6` + `ssgi_bounce` | optional; estimated 4 to 6 ms at 4K |
| `phase6_ng` | `phase6` + the three `char_ng_tag_*` + `char_nextgen` | optional; see section 7 |
| `phase6_water` | `phase6` + `water_surface_p6` + `water_light_p6` | optional; see section 7 |
| `phase6_pcss` | `phase6` + `pcss` | optional; assumes the 4096 shadow map; see section 7 |

Three new keys in `game.json` carry what a set needs beyond its patches, so no flag has to be remembered:

- `shaders.set_env`: `phase6h`, `phase6_fast` and `phase6g_fast` add `DM_HALF_RES_AO=1`, `DM_HALF_RES_AO_FS` (the
  three composite keys) and `DM_HALF_RES_AO_TUNE=radius=0.12,power=1.6` (the recipe's GTAO radius and power; the
  host's own slices, steps and field of view). The two fast sets also add `DM_CAMERA_BLOCK=1`,
  `DM_CAMERA_BLOCK_TABLE={recipe}/camera_uniforms.tsv` and `DM_HALF_RES_TEMPORAL=1`. `{recipe}` becomes this
  recipe's folder when the run is planned, and a table that is not there is a problem `run` reports. `phase6g` and
  `phase6g_fast` add `DM_SHELL_GRASS_LAYERS=10`.
- `shaders.set_host`: `phase6h`, `phase6_fast` and `phase6g_fast` start on
  `~/dev/nxnative/.claude/worktrees/nxremix-p6-host/dm/host/gen/010055D009F78000/dmhost-ac039319bdb1` unless
  `--host` is given. Every other set uses the recipe's `host` (`nxremix-gbuf`) as before.
- `grass.set_params`: `phase6g` and `phase6g_fast` write `reach 0.03` and `stand 0.08` into their `grass.tsv`.
  `phase3g` and `phase5g` keep `stand 0.0`.

**`tools/nxremix.py`**: the three `new-game` lines (`nxremix.py new-game ...` runs `tools/nxremix_init.py`), and
`apply --shaders <set> --patches <file>` for a Studio preset
(`<work>/studio/presets/<name>/shader_patches.json`). The recipe's file is not read for that apply and never
written; `status` names the preset while it is in use, and an apply without `--patches` rebuilds what differs.

**Assets**: `build_pbr_cache.py` runs `pbr_qa.data_map_guard` on every `ENV_PBR` texture before building it and
leaves a blocked one alone (`data_map` in its counts; `force: true` in the rule or `--no-data-guard` overrides).
It guards `ENV_PBR` only: the 42 character masks the guard also flags are a decision the handoff left to Will.
Three rules in `texture_rules.yaml` are now `skip: true, source: manual, note: data map`:

| hash | what the guard and the contact sheet say |
|---|---|
| `2809214b87e1a2b4` | grey pattern, not a surface |
| `89f89d1a0ec8334f` | flame sprite sheet |
| `d19aacc8911c12b8` | 2048 map, 96% transparent |

The rule stops them being built again. **Their nine files are still in `pbr-cache-p5`** (`<hash>_albedo.ktx2`,
`_normal.ktx2`, `_rough.ktx2`), and the host loads whatever is in the folder. Removing them is a live-cache
change, so it is step 3 of the checklist, not done here.

**SSR guard for tagged characters** (round 2). `char_tag` writes a material id into the z of the G-buffer target
that `post_light`'s SSR and `adaptive_grade`'s floor gate read as gloss (skin 1/8, hair 2/8, metal 3/8). Both
modules now treat a value at or under 0.4375 (`NXR_PL_TAG_MAX`, `NXR_AG_TAG_MAX`) as an id, not gloss: the
reflection weight is 0 there whatever the gloss range is set to, so a lowered `NXR_PL_GLOSS_MIN` (a Studio slider,
for one) cannot turn skin or hair into a mirror. `core/tests/test_ssr_char_guard.py` (10 tests) runs
`post_light`'s own `nxr_pl_ssr` on the GPU over a made-up frame, a dark floor under a bright wall:

- a glossy floor reflects the wall (the frame does what it is for);
- with a tag in the gloss channel, as an 8-bit and as a 10-bit target stores it, every pixel comes back equal to
  its input bit for bit, with the recipe's tunables and with every other gate forced open;
- with the guard switched off and the gates open, the same tagged pixels do reflect: the guard is the reason;
- with the recipe's gloss range (0.55 to 0.8, above the guard) the output is the same with and without the guard
  for thirteen gloss values across the range: no world pixel loses a reflection.

**Slot contract**: `core/shaders/slots.json` now lists texture slots 4, 5 and 6 and fragment buffers 26 and 27. `core/shaders/half_ao_read.metal` is
nxnative's `dm/gfx/nvn/nvn_remix_ao.metal` (commit `57544e57`) copied as its handoff asks; a test compares the two
while that worktree is on this Mac.

## 3. Compile and collision check

`python3 -m core.shader_patcher.verify_sets` (new) patches every shader of a set from the build's library as
`apply` would, at the 4K viewport, and checks each result. Run on all eleven sets, three compiler processes, 87 s:

| set | patches | shaders patched | distinct texts compiled | problems |
|---|---|---|---|---|
| `phase6` | 12 | 264 | 242 | 0 |
| `phase6g` | 12 | 264 | 242 | 0 |
| `phase6_fast` | 12 | 264 | 242 | 0 |
| `phase6g_fast` | 12 | 264 | 242 | 0 |
| `phase6_1800p` | 12 | 264 | 242 | 0 |
| `phase6_1440p` | 12 | 264 | 242 | 0 |
| `phase6h` | 12 | 264 | 242 | 0 |
| `phase6_gi` | 13 | 264 | 242 | 0 |
| `phase6_ng` | 16 | 330 | 288 | 0 |
| `phase6_water` | 14 | 265 | 243 | 0 |
| `phase6_pcss` | 13 | 265 | 243 | 0 |

(22 of the 264 shaders have the same text as another, so 242 compiles cover them.) Flags are the chain's
(`apply.METAL`) with macro redefinition made an error. No patch skipped a shader. Per patch in `phase6`:
`agx_hdr` 3, `gtao_p5` 3, `sun_post_ag` 3, `adaptive_grade` 3, `grade_key` 1, `bloom_warm` 2, `bloom_bright` 1,
`sun_relay` 1, `env_light_p5` 8, `char_npr_p6` 127, `env_pbr_hex` 119 (96 with the hexagons),
`env_sky_clouds_quad` 4. In `phase6g`, 76 shaders take Foliage V2.

**Slot map**, read from the entry points of every patched shader:

| index | declaration | declared by | sets |
|---|---|---|---|
| texture 1 | `depth2d<float> nxr_scene_depth` | the 3 composites (gtao, sun_post, post_light, adaptive_grade) | all |
| texture 2 | `texture2d<float> nxr_normal` | the 119 world G-buffer shaders | all |
| texture 3 | `texture2d<float> nxr_rough` | 84 of them (the ones with a gloss hook) | all |
| texture 4 | `texture2d<float> nxr_scene_gbuf` | the 3 composites (post_light SSR, adaptive_grade, ssgi) | all |
| texture 5 | `texture2d<float> nxr_half_ao` | the 3 composites | `phase6_fast`, `phase6g_fast`, `phase6h` |
| texture 6 | `texture2d<float> nxr_half_prev` | nothing | bound by the host in the fast sets, read by no shader |
| buffer 26 | `constant nxr_camera& nxr_cam` | nothing | bound by the host in the fast sets, read by no shader |
| buffer 27 | `constant nxr_grass_params& nxr_grass_c` | the 76 grass shaders | `phase6g`, `phase6g_fast` |

- No index holds two parameters in any shader, and every parameter a patch added is the contract's type and name
  on the contract's index.
- Slot 1 is one depth texture for every module that reads it. The character pass does not use a hook slot at all:
  `char_npr_p6` and `char_nextgen` read the game's own `sDepth` and `sGBuf1` members.
- Slot 5: `nxr_half_ao` (`DM_HALF_RES_AO`, p6 host) and Phase 5's `nxr_half` (`DM_NXR_HALF_KERNEL`, gbuf host) are
  different textures on the same index. No set declares both, and the checker fails a set whose switches do not
  match the slot it declares. `DM_HALF_RES_AO_FS` is compared with the shaders that actually read slot 5.
- Texture 6 and buffer 26 are in the contract and in the fast sets' host switches, and no shader declares them:
  the history is accumulated by the host and arrives in slot 5, so the composite's read does not change (the
  host handoff says so). The checker knows both and fails a set that declares one without its switch.
- Between switches the checker holds the host's own rules: `DM_HALF_RES_TEMPORAL` needs `DM_HALF_RES_AO` and
  `DM_CAMERA_BLOCK`; `DM_CAMERA_BLOCK` needs `DM_EXPOSE_SCENE_DEPTH` and a table with `mW2P` rows; a set with
  these switches must start on the `nxremix-p6-host` host. Tests break each rule in a copy of the recipe and
  check the refusal.
- Symbols: no function, struct, sampler or constant is defined by two modules of one shader. The only tunables
  two modules both default are four that `env_hextile` shares with `env_pbr_sample` on purpose, with the same
  values.

**Cross-check without the checker.** `verify_sets` was written in this session, so its "0 problems" was checked two
other ways on the patched files of `phase6`, `phase6g`, `phase6_fast` and `phase6g_fast` (written to a scratch
folder with `--out`; repeated in round 2 after the guard and the new merges):

- The compiler is the first authority: a function, struct or sampler defined twice with one signature is a Metal
  error, and macro redefinition was made one. All 264 shaders of each set compile.
- A plain `grep` over the same files, with no use of the checker's code: on the `fragment` lines every hook index
  carries one name (texture 1 `nxr_scene_depth`, 2 `nxr_normal`, 3 `nxr_rough`, 4 `nxr_scene_gbuf`, 5
  `nxr_half_ao` in the two fast sets only, buffer 27 `nxr_grass_c` in the two grass sets only) and no entry point
  uses an index twice. It finds four names defined twice in
  one shader: `nxr_env_normal`, `nxr_env_gloss`, `nxr_env_pom` (119 shaders) and `nxr_fol_sin` (76, the grass sets).
  Each pair sits inside one module and is a deliberate overload (with and without explicit gradients or a light;
  `float` and `float2`). The first three are `env_pbr_sample.metal` as it is on `main`. No name is defined by two
  different modules, and no `NXR_` macro has two values outside an `#ifndef` guard.
- The checker was fed three faults on a real `phase6` composite and reported each: a second module defining
  `nxr_gtao_shade` (the compiler rejects it too), a second default for `NXR_GTAO_RADIUS`, and `nxr_scene_gbuf`
  moved onto texture 1 (declared twice, and off its contract index).

**Phase 5 against `main`.** The patched MSL of `phase3g` and `phase4` is byte-identical from this branch and from
`main`'s code at `b2077e3`, all 249 and 258 shaders. In `phase5`, `phase5g` and `phase5h`, 256 of 259 shaders are
byte-identical. The other three are the composites (`1abcf3e67b889673`, `b62363f4324d97db`, `d173c968bf96d599`),
and they differ by the SSR guard alone: the 14 lines of the tag constant, the guarded weight function, and its
one call. Phase 5's gloss range starts at 0.55, above the guard, so the picture does not change: a test holds
that ordering, and the GPU test above compares the two outputs. One practical effect: the next
`apply --shaders phase5_1800p` rebuilds those three libraries.

## 4. Tests

Every suite passes with no test skipped, run at the committed head with a clean tree. The work folder's venv has
numpy and capstone, so one interpreter covers the three `core` suites; the two tests that need a real file get its
path from the environment (both are only read).

```
W=~/games/FE3H-nxnative/010055D009F78000-work/nxremix
export NXR_MAIN_PATCHED=$W/cli/stock/main.patched.bin
export NXREMIX_FE3H_LIBRARY=~/games/FE3H-nxnative/010055D009F78000_build/shader/cache/b-ac039319bdb1.img
$W/venv/bin/python -m unittest                                        # core/tests 375, res_scaler 32, scanner 48
$W/venv/bin/python -I -m unittest discover -s tools/tests
$W/venv/bin/python -m unittest discover -s core/critic/tests
cd core/assets && ~/dev/nx-remix/core/assets/.venv/bin/python -I -m pytest -q tests
```

| suite | tests | result |
|---|---|---|
| `core/tests` + `core/res_scaler/tests` + `core/scanner/tests` | 455 (375 + 32 + 48) | OK, 0 skipped |
| `tools/tests` | 145 | OK, 0 skipped |
| `core/critic/tests` | 42 | OK, 0 skipped |
| `core/assets/tests` | 195 | 195 passed |
| | **837** | 0 failed, 0 skipped |

`tools/tests` includes the Studio browser tests (headless Chrome, 2), `test_metal_replay` and
`test_video_showcase` (30). Plain `python3 -m unittest` (system Python, no numpy or capstone, no paths set) runs
the same 455 and skips some of them for those three reasons; nothing fails there either.

Tests changed because they pinned the state before the wiring, each to the equivalent statement after it:
`test_phase6` (the proposal's ids were absent from the recipe; now they are in it unchanged),
`test_adaptive_grade` (no longer adds the proposal twice), `test_core` (its all-patches fixture leaves out the
Phase 6 alternatives, as it already left out Phase 5's), `test_nxremix_init` (the three lines are in the file,
not applied in memory), `test_char_nextgen` (in `phase6_ng` only, not in no set), `test_height` (its flat-colour
texture is built with the guard off; the guard has its own tests). New: `core/tests/test_phase6_sets.py` (29),
`core/tests/test_ssr_char_guard.py` (10), a `Phase6` class in `tools/tests/test_nxremix.py` (8), four guard tests
in the asset suite. The merged branches brought `test_char_nextgen` (29), `test_water` and `test_pcss`.

## 5. The fast sets (`phase6_fast`, `phase6g_fast`) and the pinned host

From nxnative's `docs/phase6_host_handoff.md` at `e88ab50c` (branch `worktree-nxremix-p6-host`, host
`dmhost-ac039319bdb1`).

| what | switch | binding | used by the recipe's shaders |
|---|---|---|---|
| half-size occlusion | `DM_HALF_RES_AO=1` (+ `_FS`, `_TUNE`) | texture 5 `nxr_half_ao` | the 3 composites (`gtao_p6h`) |
| camera block | `DM_CAMERA_BLOCK=1` + `DM_CAMERA_BLOCK_TABLE` | buffer 26 `nxr_cam` | none; the host's history needs it |
| half-size history | `DM_HALF_RES_TEMPORAL=1` | texture 5 becomes the accumulated result; texture 6 `nxr_half_prev` is last frame's | slot 5 as before; slot 6 by none |

- The composite reads the visibility from slot 5 (nine texel fetches, no march) and keeps `nxr_gtao_shade`. Where
  the handoff's edit falls back to "no occlusion" when the slot holds the 1x1 stand-in, this one falls back to the
  shader's own quad GTAO, so a frame the host did not compute for looks like `phase6` instead of losing its AO.
- The table is this repository's `recipes/fire-emblem-three-houses/camera_uniforms.tsv` (121 `mW2P` rows, from
  the FX lab branch, in the host's row format). The handoff's example points at the FX lab worktree's copy; the
  two files are the same.
- **`ssgi_bounce` is not in the fast sets.** The brief asked for it if the latest host commit documents a slot 7.
  It does not: `e88ab50c`'s slot table ends at texture 6. The host worktree has untracked GI files
  (`nxr_gi.metal`, `nvn_remix_gi.h`), so that work is in progress and not committed. `ssgi_bounce` stays in
  `phase6_gi` on the default host, with normals rebuilt from depth. Its `camera_buffer=26` path exists and could
  be a set of its own once someone wants it; it is not wired here.
- **The host binary is newer than the commit.** `e88ab50c` is from 23:42; `dmhost-ac039319bdb1` on disk was built
  at 00:35 with uncommitted changes in that worktree (`nvn_mtl.m`, `nvn_remix.inc`, `nvn_remix_cam.h`, the GI
  files). It carries the three switches (their names are in the binary), but it is not a build of exactly
  `e88ab50c`. Ask the host session which build to trust before a run that matters.
- Nothing on the host side has drawn a game pass: not the half-size occlusion, not the camera capture, not the
  history. Start with `phase6` on the default host, then `phase6h` (AO only), then `phase6_fast`.
- What the host handoff says to look at first with the fast set: the log's `DM_CAMERA_BLOCK: block #1 ... eye x y z`
  (the eye where the camera is, in centimetres) and `block #2 ... usable`; `DM_HALF_RES_AO: run #10` nine frames
  after `run #1`; one frame of smeared occlusion after a scene change means `DM_CAMERA_BLOCK_CUT` is too loose.

## 6. Bring-up checklist for Tab 1

The live state is 3200x1800, shadow map 4096, shaders `phase5_1800p` (259 built), cache `pbr-cache-p5`.

**Step 1. Merge and recheck (about 2 minutes, nothing started).**

```
cd ~/dev/nx-remix && git merge --ff-only worktree-p6-staging
python3 -m core.shader_patcher.verify_sets --sets phase6 phase6_1800p phase6_fast --jobs 3   # expect: 3 set(s), 0 problem(s)
python3 tools/nxremix.py status --game fire-emblem-three-houses                     # unchanged: 1800p, phase5_1800p
```

**Step 2. Build the set and start it (the build is 264 shader libraries, one at a time: ask Will first).**

```
python3 tools/nxremix.py apply --game fire-emblem-three-houses --shaders phase6_1800p
python3 tools/nxremix.py run --game fire-emblem-three-houses --dry-run              # same host and switches as phase5_1800p
python3 tools/nxremix.py run --game fire-emblem-three-houses
```

Phase 5's built folder is not touched by this: `apply --shaders phase5_1800p` switches back, rebuilding only the
three composites the SSR guard changed (section 3), which is the A/B. For 4K use `--res 4k --shaders phase6`.
Once `phase6` holds, the fast set is `apply --res 4k --shaders phase6_fast` and `run`: the host and its switches
come from the recipe (`run --dry-run` prints them). `phase6_fast` is built at one size like any set; rebuild it
after a `--res` change.

**Step 3. Look, in this order, on the Stable first.**

1. Strict UI gate against the Phase 5 frame. Nothing new draws after the composite, so it should stay at zero.
2. The grade: `NXR_AG_DEBUG 1` draws the three weights along the top. If the bar never moves between the Stable
   and the Cathedral, the key relay is not arriving (the module then runs a fixed daylight grade: safe, not
   adaptive). Re-fit `NXR_AG_KEY_LIT` / `NXR_AG_KEY_SUN` from what the bar shows.
3. The sky: `DM_NVN_CBDUMP_KEY=aaf44c8c56ed0efb`, row 5 should be the sun's colour. Then a frame that looks up:
   the new clouds sit behind the game's own cloud plane and may double up (`NXR_SKY_COVER`).
4. The rim on faces and cloth (`NXR_BLR_BAND`, `NXR_BLR_STRENGTH`).
5. `DM_NVN_GPUPROF=every:300` against the Phase 5 numbers. Offline estimates: sky under 1 ms at 4K, grade about
   0.4 ms net, hex-tiling nothing until a texture is tagged.
6. Then, once Will agrees to touch the cache: remove the nine files of the three data maps from `pbr-cache-p5`
   (section 2), or build a cache without them.

## 7. What is not done, and what to know

- **Hex-tiling draws nothing new yet.** `env_pbr_hex` reads its tag from the 1x1 mip level of the replacement
  normal map, and no map in any cache carries one. The asset builder does not write it (`hex: free` in a rule is
  the handoff's suggestion; not built). Until it does, `phase6`'s ground is `env_pbr_p5`'s, at 0.1 ms more.
- **`phase6_ng`, `phase6_water` and `phase6_pcss` are compile-clean and unjudged.** Their handoffs list things to
  confirm live before a set uses them, so none is in `phase6`:
  - `char_tag` writes a material id into G-buffer target 1 z. SSR and the grade's floor gate now ignore it by
    rule (section 2). The game's own world lighting pass (`f54830a75e07e14a`) also reads that channel as gloss,
    and that is the game's shader plus `env_light_p5`'s sun specular: whether it ever shades a character pixel
    could not be settled offline. `NXR_PL_DEBUG=1` should show tagged characters as flat greys that reflect
    nothing; look at hair and skin under the sun for a stray highlight. `char_nextgen` was written against `char_npr_p5`; it chains
    and compiles behind `char_npr_p6` on all 71 shaders, but the two have never been looked at together.
  - `water_light_p6` and `env_light_p5` both patch `cc18889aa0fe28b5`, and both add a sun highlight there. The
    water handoff asks for `env_light_p5`'s GGX to be off for that key; that is not done.
  - `pcss` assumes the 4096 shadow map and an orthographic shadow projection, and softens only the real-time
    (character) shadow; the handoff's budget split for the two direct world permutations is not made.
- **`phase6g`: hex-tiling and Foliage V2 have only met in the compiler.** `stand 0.08` is the handoff's
  suggestion for rolling lawns; the Academy's buried lawn was the reason for 0 before.
- **The data-map guard is in the cache builder, not the classifier.** `classify_mlx.py` works on contact sheets
  and still labels by picture. A blocked texture is reported at build time with the rule edit to make.
- **A Studio preset is applied into the set's usual folder.** The next apply without `--patches` rebuilds the
  shaders that differ; there is no separate folder per preset.
- **Costs are offline estimates** throughout: every handoff's numbers come from a stand-in scene.
- `README_v1.md` sits beside `README.md`; which one is the README is still a decision for Will.
- The handoffs (`docs/*_handoff.md`, `docs/phase6_sky_handoff.md`) are left as written. Where they say "not
  registered" or "not in any set", this file is the current state.
