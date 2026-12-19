---
name: nxremaster
description: Remaster any Nintendo Switch or Switch 2 game (.nsp, .xci, .nup, dump folder, or existing nxnative .app) into a native Apple Silicon remaster using NXRemaster (nx-remix) and nxnative, producing a clean shareable recipe under recipes/ with zero game files.
---

# NXRemaster Agent Skill

Use this workflow whenever a user asks to remaster a Switch game from an `.nsp`, `.xci`, `.nup`, dump folder, or existing `nxnative`-built `.app`.

## Safety & Repository Rules
- Never commit game files, extracted assets, shader dumps, screenshots, keys, or compiled `.metallib`/`.ktx2` files into git.
- Never modify installed `.app` bundles or real saves (`~/Library/Application Support/nxnative/`). Always work on `<work>/cli/dm` clones and sandboxed run folders.
- Always use `~/` paths in `recipes/*/game.json` (never `/Users/<name>/`).
- Always validate recipes with `python3 tools/validate_recipes.py --strict` before finishing.

## Workflow

### 1. Check for an Existing Community Recipe
Search `recipes/*/game.json` for a matching `title_id` (16 hex digits).
- If a recipe already exists: confirm the installed `.app` path and version, check shader cache status (`python3 tools/nxremix.py status --game <slug>`), apply, verify with a capture, and offer optional texture upgrades.
- If no recipe exists yet: continue to Step 2.

### 2. Ensure the Base Mac App Exists (via `nxnative`)
If the user gave an `.nsp`, `.xci`, `.nup`, or dump folder rather than an existing `.app`:
```zsh
cd ~/dev/nxnative
.venv/bin/python scripts/build_ipa_from_nsp.py <nsp_dir> \
  -k <path/to/prod.keys> \
  --platform mac-app \
  --out "/Applications/<Game Name>.app" \
  --work-dir ~/games/<slug>/build \
  --keep-extracted --progress lines
```
Note: do **not** read or log the contents of `prod.keys`.

### 3. Scaffold the Recipe (`new-game`)
Run `nxremix.py new-game` against the built shader library (`<build>/shader/cache/b-<chain>`, `.img`, or Vulkan `<build>/shader/vk/`):
```zsh
python3 tools/nxremix.py new-game \
  --title <TITLE_ID> \
  --app "/Applications/<Game Name>.app" \
  --shaders <build>/shader/cache/b-<chain> \
  --build <build> \
  --work ~/games/<slug>/work/nxremix \
  --name "<Game Name>"
```
This runs `core/scanner/shader_classifier.py` and `core/scanner/binary_probe.py` to generate a draft `recipes/<slug>/` containing:
- `game.json` (with `status: "draft"`)
- `shader_roles.json` & draft `shader_patches.json`
- `res_candidates.tsv`, draft `res_profile.py`, draft `shadow_patches.py`
- empty `texture_rules.yaml`, `ui_masks.json`, `critic_rubric.txt`

### 4. Inspect & Confirm Engine Boundaries (Offline First, Then Live)
Follow the playbooks under `playbooks/`:
1. **Shader classification** (`playbooks/shader_classification.md`): confirm the tonemap/composite pass (last pass before UI), world G-buffer, character shaders, shadow casters, and bloom/post passes. Capture a live `passdump` (`DM_CTL`) to verify low-confidence roles.
2. **Resolution, pools & ultrawide** (`playbooks/viewport_2d_scaling.md`): verify candidate sites from `res_candidates.tsv` one at a time on the cloned binary (`<work>/cli/dm`), measure pool growth, and fill `res_profile.py` (`MEMORY` + `SITES`).
3. **Shadows & draw/cull distance** (`playbooks/shadow_unlock.md`): locate shadow-map target, viewport/scissor, and LOD/cull distance tables; add confirmed tables to `shadow_patches.py` and `game.json`.
4. **Hooked lighting passes**: wire applicable `core/shaders/*.metal` modules (`agx_hdr`, `gtao`, `ssgi_bounce`, `env_pcss`, `env_pbr_sample`, `char_npr_upgrade`, `sun_post`, `post_light`, `shell_grass`) into `shader_patches.json` and `game.json` `shaders.sets`.
5. Note: if Xcode updated and `metallib` is missing (`exit status 72`), run `xcodebuild -downloadComponent MetalToolchain`.

### 5. Deterministic Verification
- Run headless captures (`python3 tools/nxremix.py run --game <slug> --headless --mute --name verify_<tag>`).
- Verify 0% UI breakage (`core/critic/compare.py`), clean character/world colors (no white blowout or black cutouts), stable FPS/memory, and zero fatal logs.
- Test opening the game in `/Applications/NXRemaster.app`.

### 6. Optional Texture Upscaling & PBR Pipeline
- **Automated local character diffuse upscale** (Real-ESRGAN, alpha-preserving, float32 `[0, 1]` KTX2 packing):
  ```zsh
  python3 tools/nxremix.py upscale-char --game <slug> --max-size 2048
  ```
- **Automated local PBR synthesis** (Sobel or Depth-Anything V2):
  ```zsh
  core/assets/build_pbr_cache.py <dump_dir> recipes/<slug>/texture_rules.yaml <work>/pbr-cache
  ```
- **Optional human / generative art pack (`prompts.md`)**:
  ```zsh
  python3 tools/nxremix.py export-prompts --game <slug> --out ~/games/<slug>/texture_pack
  # Place replacements in ~/games/<slug>/texture_pack/replacements/<hash>.png
  python3 tools/nxremix.py import-pack --game <slug> --pack ~/games/<slug>/texture_pack
  ```

### 7. Validate & Prepare for Community PR
```zsh
python3 tools/validate_recipes.py --strict --recipe <slug>
python3 -m unittest discover -s tools/tests -p "test_nxremix.py"
python3 -m unittest discover -s tools/tests -p "test_validate_recipes.py"
```
Update `status` in `recipes/<slug>/game.json` to `experimental`, `playable`, or `verified`, document what was tested in `recipes/<slug>/README.md`, and submit a PR containing only `recipes/<slug>/` (plus any engine-agnostic `core/` improvements).
