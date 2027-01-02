# For developers

What is in this repository, the commands, and how to add a game. The player's page is the [README](../README.md).

## Working on the project

Players do not need this: the app they download brings its own tools. To change the code or a recipe you need a Mac with Apple silicon and macOS 26 or later,
[Xcode](https://apps.apple.com/app/xcode/id497799835) (open it once after installing it) and [Homebrew](https://brew.sh).

```zsh
git clone https://github.com/willv678/nxremix.git && cd nxremix
python3 tools/nxremix.py setup      # says what is missing, and asks before it installs anything
bash app/mac/build.sh               # builds NXRemaster, puts it in Applications
```

Setup puts nxnative, the engine that runs the games, in a folder beside `nxremix`. Every game uses the same one: the branch `nxremaster-one` of
[willv678/nxnative](https://github.com/willv678/nxnative). An app built this way uses these two folders, so do not move or rename them.
To get a newer version, run `git pull` and then `bash app/mac/build.sh`.

To make the app that players download, with Python, the engine and the shader compiler in it (this also needs `cmake`):

```zsh
python3 tools/bundle_mac.py ~/nxremaster-bundle --nxnative ../nxnative
bash app/mac/build.sh --no-install --payload ~/nxremaster-bundle      # app/mac/build/NXRemaster.app
```

Only committed files are packed. The app is not notarized, so macOS blocks it until the player allows it: the [README](../README.md#install) says how.

## What's Inside

| Layer | Path | What it does |
|---|---|---|
| **Native Launcher App** | `app/mac/` | SwiftUI macOS app (`/Applications/NXRemaster.app`) with game library, drag-and-drop `.nsp`/`.xci`/`.nup`/dump import, profiles, strictly per-game enhancement toggles, resolution/shadow pickers, live shader compile progress, Studio launcher, and `Advanced` (single settings, frame rate display, sound). |
| **CLI & Studio** | `tools/` | `nxremix.py` (`setup`, `seed`, `check`, `dump`, `draft-light`, `compare`, `lookup`, `import-nsp`, `auto`, `build-host`, `apply`, `run`, `status`, `revert`, `stop`, `new-game`, `upscale-char`, `export-prompts`, `import-pack`, `ui`), `validate_recipes.py`, and NXRemaster Studio (`tools/studio/`). |
| **Core Modules** | `core/` | Engine-agnostic MSL modules (`agx_hdr`, `gtao`, `ssgi_bounce`, `god_rays`, `ssr`, `env_pcss`, `env_pbr_sample`, `env_hextile`, `shell_grass`, `sun_post`, `post_light`, `char_npr_upgrade`, `char_backlit_rim`, `adaptive_grade`, `env_water_p6`, `env_sky_clouds`), structural patchers, `core/scanner/` (NVN shader classifier + res/shadow/pool/ultrawide-aspect binary probe), `core/res_scaler/` (16:9 + ultrawide `f32_aspect`/`f64_aspect` site support), `core/assets/`, and `core/critic/`. |
| **Community Recipes** | `recipes/` | Zero-game-asset recipes keyed by Title ID (offsets, shader roles/patches, texture rules). |
| **Agent Skill** | `skills/nxremaster/` | End-to-end `SKILL.md` workflow: point an agent at any `.nsp`/`.xci`/`.nup` or existing `nxnative` `.app`. |

## Commands
```zsh
# What is already known about a game (title ID, build ID, name or engine)
python3 tools/nxremix.py lookup 0100000000010000

# Check status of an installed recipe
python3 tools/nxremix.py status --game fire-emblem-three-houses

# Apply resolution, shadow map, and shader preset
python3 tools/nxremix.py apply --game fire-emblem-three-houses --res 1152p --shadows 2048 --shaders phase6_fast_1440p

# Launch in an isolated sandboxed run folder (never touches real saves)
python3 tools/nxremix.py run --game fire-emblem-three-houses

# Import an NSP/XCI/NUP directly (builds via nxnative, then uses the game's recipe or scaffolds a draft)
python3 tools/nxremix.py import-nsp ~/Downloads/Game.nsp --name "My Game"

# A test save, then one frame of a scene and where the game keeps its camera, sun and light (NVN games)
python3 tools/nxremix.py seed --game super-mario-odyssey
python3 tools/nxremix.py dump --game super-mario-odyssey --keys '20:A*6/4' --at 60 --name noon

# Rebuild a higher-memory dmhost (e.g. 6 GiB app_pool for 4K / 4096 shadows)
python3 tools/nxremix.py build-host --game super-mario-odyssey --app-pool-mb 6144
python3 tools/nxremix.py build-host --game bayonetta --recipe-profile      # only the recipe's own numbers (game.json `profile`)

# Scaffold a new game recipe from an existing nxnative build (NVN b-<chain> or Vulkan shader/vk/)
python3 tools/nxremix.py new-game --title <TITLE_ID> --app "/Applications/<Game>.app" --shaders <BUILD>/shader/cache/b-<chain>

# Optional: automated character diffuse upscaling (Real-ESRGAN -> ASTC KTX2)
python3 tools/nxremix.py upscale-char --game fire-emblem-three-houses --max-size 2048

# Optional: export filtered diffuse textures + prompts.md for custom/art-directed packs, then re-import with QA
python3 tools/nxremix.py export-prompts --game fire-emblem-three-houses --out ~/games/fe3h-pack
python3 tools/nxremix.py import-pack --game fire-emblem-three-houses --pack ~/games/fe3h-pack

# Validate all community recipes
python3 tools/validate_recipes.py --strict
```

## Settings while playing, and more than 60 fps

These need support in nxnative. In `launcher`:

- `"panel"`: on for every game unless `false` (a host of its own): the settings panel in the game (Command-comma, or both sticks pressed). Needs nxnative's `DM_PANEL`.
- `"live_res": true`: the game starts with room for 4K and draws its 3D views at a share of it, so the resolution changes while it runs.
  Needs the render-scale stub (nxnative's log says `render scale`). Check 1080p and 4K in one run with `DM_CTL` `scale 0.5` and `scale 1`.
- `"fps120": "free"`: up to 120 fps where nxnative steps the game by real time.
- `profile`, at the top level: numbers this recipe needs in the game's nxnative profile, such as `"fps_max": "120"`. The engine reads them at
  every start. Hosts from before `nxremaster-one` have them built in: when such a host lacks them, `status` says so, and choosing 120 fps
  builds it again (`tools/host_profile.py`).
- `needs_cut` and `profile_set`, at the top level of `game.json`: a rewriter rule the recipe relies on, and profile keys it sets. A game built
  before that rule is rewritten once, at the next Play.

## Is a change worth it?

`nxremix.py compare` plays one route with two looks and gives pictures, a page with a slider, and the cost beside the noise. The workflow around
it is in [skills/nxremaster/SKILL.md](../skills/nxremaster/SKILL.md). Claude Code finds that skill by itself in this folder.

## Remastering Any Game: What's Automatic vs Recipe-Driven
1. **Shared across games** (what to try, in order: [playbooks/remaster_ladder.md](../playbooks/remaster_ladder.md)): resolution & ultrawide-aspect scaling framework (`core/res_scaler/`), MetalFX upscaling, anisotropic filtering, AgX tonemapping, GTAO/SSGI, screen-space volumetric god rays (`god_rays.metal`), SSR (`ssr.metal`), PCSS shadows, automated Real-ESRGAN diffuse upscaling, Sobel/Depth-Anything PBR synthesis, and QA gating.
2. **Per-game recipe (community PRs):** confirmed ExeFS binary offsets (internal/dynamic res, ultrawide aspect ratios, shadow maps, draw/cull distance, memory pools), camera uniform tables, and low-confidence shader role overrides.
3. **Optional art packs:** curated/generative retexturing via `export-prompts` / `import-pack` (checked by `pbr_qa.py` for data maps, seams, palette drift, and cutout alpha integrity).
4. **Framerate note (fixed-step games):** `nxnative` handles display presentation rates, while fixed-step Switch engines (like Super Mario Odyssey `1.0.0`, where `sead::GameFrameworkNx::procCalc_` takes no delta-time float) run at 2× speed under raw 120 Hz. True 120 fps for those titles requires a per-game timing patch. Frame generation is not planned: it adds input delay. The app offers more than 60 only where a recipe says so: `launcher.fps120` is `"free"` in both Zeldas and `"testing"` in Bayonetta.

## Repo Hygiene & Tests
Zero copyrighted payloads, keys, or game dumps live in this repo. Note that the repository directory and internal Python CLI module names (`tools/nxremix.py`, `NXREMIX_*` env vars) retain `nxremix` identifiers for backwards compatibility while the user-facing app and documentation are branded **NXRemaster**.

```zsh
python3 tools/validate_recipes.py --strict
python3 -m unittest discover -s core/res_scaler/tests -t .
python3 -m unittest discover -s core/scanner/tests -t .
python3 -m unittest discover -s tools/tests -p "test_nxremix.py"
python3 -m unittest discover -s tools/tests -p "test_launcher.py"
python3 -m unittest discover -s tools/tests -p "test_validate_recipes.py"
python3 -m unittest discover -s tools/tests -p "test_report.py"
python3 -m unittest discover -s tools/tests -p "test_texture_pack.py"
python3 -m unittest discover -s tools/tests -p "test_upscale_anime_char.py"
```

See [docs/vision.md](vision.md), [docs/architecture.md](architecture.md), and [CONTRIBUTING.md](../CONTRIBUTING.md) for deeper technical details.
