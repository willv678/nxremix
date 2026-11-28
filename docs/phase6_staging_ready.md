# Phase 6 staging: ready to merge (2026-11-28, offline integration track)

Branch `worktree-p6-staging` in `~/dev/nx-remix-p6-staging`, branched from `main` at `b2077e3`. `main` is an
ancestor, so the merge is a fast-forward. Nothing was pushed.

Everything here was done offline. The game was never started, `~/dev/nx-remix` was not touched, and nothing under
the work folder's `cli/` or any texture cache was written (the stock binary, the shader library and the dumps were
read). **No Phase 6 shader has been seen in a live frame.** "Verified" below means: patched onto the real FE3H
shaders, checked for slot and symbol collisions, compiled by `xcrun metal`, and covered by tests. How it looks and
what it costs in the game is tomorrow's work.

## 1. What was merged

Ten branches, each a `--no-ff` merge with no conflict (no file is touched by two of them):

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
| `worktree-water` | `5e2d45e` | `env_water_p6`, `water_surface`, `water_light` (committed at 23:44) |

`worktree-water`'s worktree still had uncommitted edits to four of its files when its commit was merged (the
module, the patcher, the preview, the tests). What is here is the committed state, which passes its 22 tests. A
later commit on that branch will merge on top: this branch did not edit any of its files.

## 2. What was wired

Each handoff held back a few edits. They are all made.

**Patchers** (`core/shader_patcher/patchers.py`): `ssgi_bounce`, `sky_clouds`, `char_npr_p6`, `backlit_wrap`,
`adaptive_grade`, `grade_key`, `env_pbr_hex`, `env_pbr_foliage`, `char_tag`, `char_nextgen`, `water_surface`,
`water_light` are registered by the module itself. 21 patchers in all.

**Recipe patches** (`shader_patches.json`): the entries of `shader_patches_p6.json`, `adaptive_grade_patches.json`,
`char_nextgen_patches.json` and `water_p6_patches.json` are in, unchanged (a test compares them), plus
`ssgi_bounce`, `env_pbr_hex`, `env_pbr_foliage` as their handoffs spell them, and two written here:

- `env_pbr_foliage_p6`: `env_pbr_p5`'s parallax, hex-tiling and Foliage V2 in one shader. Both patchers replace
  `env_pbr`, so they could not be listed side by side; `env_pbr_foliage` took a `hex` parameter that runs
  `env_pbr_hex` underneath. Without it the patcher is what the handoff describes.
- `gtao_p6h`: `gtao_p5` reading the host's half-size occlusion (section 5).

`apply` runs a set's patches in the file's order, not the set's. `sun_post_ag` sits directly after `sun_post_p5`
so the composite keeps Phase 5's order; the character and water entries sit behind the patches they chain after.

**Shader sets** (`game.json`). Every Phase 3, 4 and 5 set is unchanged.

| set | what | for |
|---|---|---|
| `phase6` | `agx_hdr`, `gtao_p5`, `char_npr_p6`, `env_pbr_hex`, `bloom_warm`, `env_light_p5`, `sun_post_ag`, `sun_relay`, `bloom_bright`, `adaptive_grade`, `grade_key`, `env_sky_clouds_quad` | 4K |
| `phase6_1800p` | the same list | 1800p (its own built folder, as the Phase 5 tiers) |
| `phase6_1440p` | the same with `env_sky_clouds` (per pixel, with cirrus) for `env_sky_clouds_quad` | 1440p |
| `phase6g` | `phase6` with `env_pbr_foliage_p6` for `env_pbr_hex` | grass; run with `--experimental-grass` |
| `phase6h` | `phase6` with `gtao_p6h` for `gtao_p5` | half-size AO; starts on the `nxremix-p6-host` host |
| `phase6_gi` | `phase6` + `ssgi_bounce` | optional; estimated 4 to 6 ms at 4K |
| `phase6_ng` | `phase6` + the three `char_ng_tag_*` + `char_nextgen` | optional; see section 7 |
| `phase6_water` | `phase6` + `water_surface_p6` + `water_light_p6` | optional; see section 7 |

Three new keys in `game.json` carry what a set needs beyond its patches, so no flag has to be remembered:

- `shaders.set_env`: `phase6h` adds `DM_HALF_RES_AO=1`, `DM_HALF_RES_AO_FS` (the three composite keys) and
  `DM_HALF_RES_AO_TUNE=radius=0.12,power=1.6` (the recipe's GTAO radius and power; the host's own slices, steps
  and field of view). `phase6g` adds `DM_SHELL_GRASS_LAYERS=10`.
- `shaders.set_host`: `phase6h` starts on
  `~/dev/nxnative/.claude/worktrees/nxremix-p6-host/dm/host/gen/010055D009F78000/dmhost-ac039319bdb1` unless
  `--host` is given. Every other set uses the recipe's `host` (`nxremix-gbuf`) as before.
- `grass.set_params`: `phase6g` writes `reach 0.03` and `stand 0.08` into its `grass.tsv`. `phase3g` and
  `phase5g` keep `stand 0.0`.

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

**Slot contract**: `core/shaders/slots.json` now lists slots 4 and 5. `core/shaders/half_ao_read.metal` is
nxnative's `dm/gfx/nvn/nvn_remix_ao.metal` (commit `57544e57`) copied as its handoff asks; a test compares the two
while that worktree is on this Mac.

## 3. Compile and collision check

`python3 -m core.shader_patcher.verify_sets` (new) patches every shader of a set from the build's library as
`apply` would, at the 4K viewport, and checks each result. Run on all eight sets, three compiler processes, 78 s:

| set | patches | shaders patched | distinct texts compiled | problems |
|---|---|---|---|---|
| `phase6` | 12 | 264 | 242 | 0 |
| `phase6_1800p` | 12 | 264 | 242 | 0 |
| `phase6_1440p` | 12 | 264 | 242 | 0 |
| `phase6g` | 12 | 264 | 242 | 0 |
| `phase6h` | 12 | 264 | 242 | 0 |
| `phase6_gi` | 13 | 264 | 242 | 0 |
| `phase6_ng` | 16 | 330 | 288 | 0 |
| `phase6_water` | 14 | 265 | 243 | 0 |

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
| texture 5 | `texture2d<float> nxr_half_ao` | the 3 composites | `phase6h` only |
| buffer 27 | `constant nxr_grass_params& nxr_grass_c` | the 76 grass shaders | `phase6g` only |

- No index holds two parameters in any shader, and every parameter a patch added is the contract's type and name
  on the contract's index.
- Slot 1 is one depth texture for every module that reads it. The character pass does not use a hook slot at all:
  `char_npr_p6` and `char_nextgen` read the game's own `sDepth` and `sGBuf1` members.
- Slot 5: `nxr_half_ao` (`DM_HALF_RES_AO`, p6 host) and Phase 5's `nxr_half` (`DM_NXR_HALF_KERNEL`, gbuf host) are
  different textures on the same index. No set declares both, and the checker fails a set whose switches do not
  match the slot it declares. `DM_HALF_RES_AO_FS` is compared with the shaders that actually read slot 5.
- The camera block (buffer 26, `nxr_cam`) is declared by nothing: `ssgi_bounce` runs without `camera_buffer`,
  since no host fills it yet. The checker fails a set that declares it.
- Symbols: no function, struct, sampler or constant is defined by two modules of one shader. The only tunables
  two modules both default are four that `env_hextile` shares with `env_pbr_sample` on purpose, with the same
  values.

**Cross-check without the checker.** `verify_sets` was written in this session, so its "0 problems" was checked two
other ways on the patched files of `phase6` and `phase6g` (written to a scratch folder with `--out`):

- The compiler is the first authority: a function, struct or sampler defined twice with one signature is a Metal
  error, and macro redefinition was made one. All 264 shaders of each set compile.
- A plain `grep` over the same files, with no use of the checker's code: on the `fragment` lines every hook index
  carries one name (texture 1 `nxr_scene_depth`, 2 `nxr_normal`, 3 `nxr_rough`, 4 `nxr_scene_gbuf`, buffer 27
  `nxr_grass_c` in `phase6g` only) and no entry point uses an index twice. It finds four names defined twice in
  one shader: `nxr_env_normal`, `nxr_env_gloss`, `nxr_env_pom` (119 shaders) and `nxr_fol_sin` (76, `phase6g`).
  Each pair sits inside one module and is a deliberate overload (with and without explicit gradients or a light;
  `float` and `float2`). The first three are `env_pbr_sample.metal` as it is on `main`. No name is defined by two
  different modules, and no `NXR_` macro has two values outside an `#ifndef` guard.
- The checker was fed three faults on a real `phase6` composite and reported each: a second module defining
  `nxr_gtao_shade` (the compiler rejects it too), a second default for `NXR_GTAO_RADIUS`, and `nxr_scene_gbuf`
  moved onto texture 1 (declared twice, and off its contract index).

**Phase 5 is byte-identical.** The patched MSL of `phase3g`, `phase4`, `phase5`, `phase5g` and `phase5h`, hashed
over every shader, is the same from this branch as from `main`'s code at `b2077e3`.

## 4. Tests

Every suite passes with no test skipped, run at the committed head with a clean tree. The work folder's venv has
numpy and capstone, so one interpreter covers the three `core` suites; the two tests that need a real file get its
path from the environment (both are only read).

```
W=~/games/FE3H-nxnative/010055D009F78000-work/nxremix
export NXR_MAIN_PATCHED=$W/cli/stock/main.patched.bin
export NXREMIX_FE3H_LIBRARY=~/games/FE3H-nxnative/010055D009F78000_build/shader/cache/b-ac039319bdb1.img
$W/venv/bin/python -m unittest                                        # core/tests 339, res_scaler 32, scanner 48
$W/venv/bin/python -I -m unittest discover -s tools/tests
$W/venv/bin/python -m unittest discover -s core/critic/tests
cd core/assets && ~/dev/nx-remix/core/assets/.venv/bin/python -I -m pytest -q tests
```

| suite | tests | result |
|---|---|---|
| `core/tests` + `core/res_scaler/tests` + `core/scanner/tests` | 419 (339 + 32 + 48) | OK, 0 skipped |
| `tools/tests` | 144 | OK, 0 skipped |
| `core/critic/tests` | 42 | OK, 0 skipped |
| `core/assets/tests` | 195 | 195 passed |
| | **800** | 0 failed, 0 skipped |

`tools/tests` includes the Studio browser tests (headless Chrome, 2), `test_metal_replay` and
`test_video_showcase` (30). Plain `python3 -m unittest` (system Python, no numpy or capstone, no paths set) runs
the same 419 and skips 8 of them for those three reasons; nothing fails there either.

Tests changed because they pinned the state before the wiring, each to the equivalent statement after it:
`test_phase6` (the proposal's ids were absent from the recipe; now they are in it unchanged),
`test_adaptive_grade` (no longer adds the proposal twice), `test_core` (its all-patches fixture leaves out the
Phase 6 alternatives, as it already left out Phase 5's), `test_nxremix_init` (the three lines are in the file,
not applied in memory), `test_char_nextgen` (in `phase6_ng` only, not in no set), `test_height` (its flat-colour
texture is built with the guard off; the guard has its own tests). New: `core/tests/test_phase6_sets.py` (22),
a `Phase6` class in `tools/tests/test_nxremix.py` (7), four guard tests in the asset suite.

## 5. The half-size AO set (`phase6h`)

From nxnative's `docs/phase6_host_handoff.md`. The composite reads the visibility from slot 5 (two gathers and
one depth read, no march) and keeps `nxr_gtao_shade`. Where the handoff's edit falls back to "no occlusion" when
the slot holds the 1x1 stand-in, this one falls back to the shader's own quad GTAO, so a frame the host did not
compute for looks like `phase6` instead of losing its AO.

It is its own set because a shader that declares slot 5 must only run on a host started with `DM_HALF_RES_AO=1`.
The host side has never drawn a game pass. Its worktree also had uncommitted changes when this was written
(`nvn_mtl.m`, `nvn_remix.inc`, `nxr_ao.metal`, tests); the built `dmhost-ac039319bdb1` there is from 23:13.
Use `phase6` first.

## 6. Bring-up checklist for Tab 1

The live state is 3200x1800, shadow map 4096, shaders `phase5_1800p` (259 built), cache `pbr-cache-p5`.

**Step 1. Merge and recheck (about 2 minutes, nothing started).**

```
cd ~/dev/nx-remix && git merge --ff-only worktree-p6-staging
python3 -m core.shader_patcher.verify_sets --sets phase6 phase6_1800p --jobs 3      # expect: 2 set(s), 0 problem(s)
python3 tools/nxremix.py status --game fire-emblem-three-houses                     # unchanged: 1800p, phase5_1800p
```

**Step 2. Build the set and start it (the build is 264 shader libraries, one at a time: ask Will first).**

```
python3 tools/nxremix.py apply --game fire-emblem-three-houses --shaders phase6_1800p
python3 tools/nxremix.py run --game fire-emblem-three-houses --dry-run              # same host and switches as phase5_1800p
python3 tools/nxremix.py run --game fire-emblem-three-houses
```

Phase 5's built folder is not touched: `apply --shaders phase5_1800p` switches back with nothing to build, which
is the A/B. For 4K use `--res 4k --shaders phase6`.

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
- **`phase6_ng` and `phase6_water` are compile-clean and unjudged.** Both handoffs list things to confirm live
  before a set uses them, so neither is in `phase6`:
  - `char_tag` writes a material id into G-buffer target 1 z, which `post_light`'s SSR and the world lighting pass
    read as gloss. The ids stay at 0.375 or under, below SSR's gate; `NXR_PL_DEBUG=1` should show tagged
    characters as flat greys that reflect nothing. `char_nextgen` was written against `char_npr_p5`; it chains
    and compiles behind `char_npr_p6` on all 71 shaders, but the two have never been looked at together.
  - `water_light_p6` and `env_light_p5` both patch `cc18889aa0fe28b5`, and both add a sun highlight there. The
    water handoff asks for `env_light_p5`'s GGX to be off for that key; that is not done.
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
