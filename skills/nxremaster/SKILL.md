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
```zsh
python3 tools/nxremix.py lookup <title ID | build ID | name | engine>
```
It prints the recipe for this game if there is one, or the recipes that share its engine. Read the `REPORT.md` it names before any other work: it lists the dead ends too.
- If a recipe already exists: confirm the installed `.app` path and version, check shader cache status (`python3 tools/nxremix.py status --game <slug>`), apply, verify with a capture, and offer optional texture upgrades.
- If the build ID differs from the recipe's, its offsets do not apply. Use the report as a guide and find the sites again.
- If no recipe exists yet: continue to Step 2.

`python3 tools/nxremix.py import-nsp <file>` does Steps 1 to 3 in one go.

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

This also writes an empty `findings.json`. Fill it in as you work, not at the end.

### 4. Work Down the Ladder
`playbooks/remaster_ladder.md` lists every improvement we know, in the order to try them, with what each needs from the game and how to check it. One row at a time; judge it in the game before the next.

For a first look change, take a pass dump in a 3D scene (`passdump 1` in the run's ctl file), then:
```zsh
python3 tools/nxremix.py auto --game <slug> --passdump <work>/runs/<run>/log.txt
python3 tools/nxremix.py apply --game <slug> --shaders auto
```
Do not pick the composite from shader text alone: thousands of material shaders look like it.

#### Inspect & Confirm Engine Boundaries (Offline First, Then Live)
Follow the playbooks under `playbooks/`:
1. **Shader classification** (`playbooks/shader_classification.md`): confirm the tonemap/composite pass (last pass before UI), world G-buffer, character shaders, shadow casters, and bloom/post passes. Capture a live `passdump` (`DM_CTL`) to verify low-confidence roles.
2. **Resolution, pools & ultrawide** (`playbooks/viewport_2d_scaling.md`): verify candidate sites from `res_candidates.tsv` one at a time on the cloned binary (`<work>/cli/dm`), measure pool growth, and fill `res_profile.py` (`MEMORY` + `SITES`).
3. **Shadows & draw/cull distance** (`playbooks/shadow_unlock.md`): locate shadow-map target, viewport/scissor, and the draw distances (the `cull` rows of `res_candidates.tsv`); add confirmed tables to `shadow_patches.py` and `game.json`.
   - **Textures** (`playbooks/remake_textures.md`): remake the surfaces that cover most of the screen with an image model, through `agy` or a drop folder the user fills.
4. **Hooked lighting passes**: wire applicable `core/shaders/*.metal` modules (`agx_hdr`, `gtao`, `ssgi_bounce`, `env_pcss`, `env_pbr_sample`, `char_npr_upgrade`, `sun_post`, `post_light`, `shell_grass`) into `shader_patches.json` and `game.json` `shaders.sets`.
5. Note: if Xcode updated and `metallib` is missing (`exit status 72`), run `xcodebuild -downloadComponent MetalToolchain`.

### 4b. Set the Modes
Players pick Quality, Normal or Performance, not shadow sizes. Normal is `launcher.recommended` in `game.json`; the others say only what differs:
```json
"launcher": {"modes": {"quality": {"res": "4k", "frame_rate": "30"}, "performance": {"res": "1080p", "frame_rate": "120"}}}
```
- **Quality**: the best picture the Mac holds steadily; 30 fps is fine (`"fps30": true`, only when the host steps this game's time).
- **Normal**: 60 fps with the full look.
- **Performance**: smoother than Normal (120, or 80 on a 120 Hz MacBook) at the right game speed.
- `"panel": true` gives the player the settings panel while the game runs (Command-comma or both sticks pressed), when the recipe's host has nxnative's `DM_PANEL`.
- `"live_res": true` starts the game with room for 4K and draws its 3D views at a share of it, so the resolution changes while it runs. Needs the render-scale stub (nxnative's log says `render scale`) and `DM_PANEL`; check 1080p and 4K in one run with `DM_CTL` `scale 0.5` and `scale 1`.
- `"fps120": "free"` offers up to 120 fps where nxnative steps the game by real time. Check the speed, not only the rate: walk the same way for the same seconds at 60 and at 120 and compare the map position and the game's clock.
- `needs_cut` and `profile_set` (top level of game.json): a rewriter rule the recipe relies on, and profile keys it sets. A game built before that rule is rewritten once at the next Play.
- Measure each mode in a busy place before adding it. Leave out one that does not hold, or does not differ: the app hides it.

### 5. Deterministic Verification
- One command says whether a game is fine (stays up, frame rate, red lines, screenshot, real save untouched): `python3 tools/nxremix.py check --game <slug> --env DM_KEYS=<buttons to the scene>`. Look at the screenshot yourself.
- The first good check also gives the launcher its picture (`<work>/hero.jpg`, this Mac only, never in git). Press buttons to a wide outdoor scene, not a title screen or a menu; delete the file and check again for a better one.
- Run headless captures (`python3 tools/nxremix.py run --game <slug> --headless --mute --name verify_<tag>`).
- Read "Taste" in `playbooks/remaster_ladder.md`. Compare every look change with a settled stock frame and say what got better; revert what did not.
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

### 7. Write the Report, Validate & Prepare for Community PR
Finish `findings.json` (ladder states, findings, dead ends with evidence), then:
```zsh
python3 tools/report.py --game <slug>
python3 tools/validate_recipes.py --strict --recipe <slug>
python3 -m unittest discover -s tools/tests -p "test_nxremix.py"
python3 -m unittest discover -s tools/tests -p "test_validate_recipes.py"
```
Update `status` in `recipes/<slug>/game.json` to `experimental`, `playable`, or `verified`, document what was tested in `recipes/<slug>/README.md`, and submit a PR containing only `recipes/<slug>/` (plus any engine-agnostic `core/` improvements).
