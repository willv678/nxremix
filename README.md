<h1 align="center">
  <img src="docs/img/wordmark-light.png#gh-light-mode-only" height="72" alt="NXRemaster">
  <img src="docs/img/wordmark-dark.png#gh-dark-mode-only" height="72" alt="NXRemaster">
</h1>

<p align="center">
  <b>Switch games, remastered by agents. Native on Apple Silicon.</b><br>
  NXRemaster reads a game's translated Metal shaders, rewrites its lighting and shadows,<br>
  rebuilds its textures offline, verifies changes against deterministic frames,<br>
  and shares the result as a tiny recipe with zero game files in it.
</p>

<p align="center">
  <img alt="Apple Silicon: native" src="https://img.shields.io/badge/Apple%20Silicon-native-8b5cff?style=flat-square&labelColor=1b1730">
  <img alt="Metal: MSL rewrites" src="https://img.shields.io/badge/Metal-MSL%20rewrites-ff5e7e?style=flat-square&labelColor=1b1730">
  <img alt="Runs on nxnative" src="https://img.shields.io/badge/runs%20on-nxnative-ffba49?style=flat-square&labelColor=1b1730">
  <img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-9ea6bc?style=flat-square&labelColor=1b1730">
</p>

<p align="center">
  <img src="docs/showcase/hero.webp" width="100%" alt="Fire Emblem: Three Houses: a stock Switch frame beside an AI concept image of the look we are aiming for">
</p>
<p align="center"><sub>Left: a stock Switch frame. Right: an <b>AI concept image</b> of the target look, not a render from this project. <a href="docs/targets.md">What works today, and what is still missing</a>.</sub></p>

---

## Why not just upscale?

Run a 2019 Switch game on an M-series Mac and you have far more GPU than it ever asked for.
Yet upscalers alone (DLSS/MetalFX) cannot add light that was never rendered: milky tonemapping,
soft 1024px shadow maps, missing ambient occlusion, short draw distances, and low-resolution textures stay flat.

[nxnative](https://github.com/seedds/nxnative) turns Switch and Switch 2 games into native Apple Silicon apps
and translates every shader into **readable Metal Shading Language (MSL)**. NXRemaster builds on top of it:
instead of maintaining bespoke engine forks per game, **shared core tooling** (`core/`) handles shader scanning,
hook injection, resolution/pool patching, offline texture/PBR generation, and deterministic verification —
while **community recipes** (`recipes/<slug>/`) store only Title-ID metadata, shader keys, binary offsets, and rules.

## What's Inside

| Layer | Path | What it does |
|---|---|---|
| **Native Launcher App** | `app/mac/` | SwiftUI macOS app (`/Applications/NXRemaster.app`) with game library, drag-and-drop `.nsp`/`.xci`/`.nup`/dump import, a before/after slider, profiles, strictly per-game enhancement toggles, resolution/shadow pickers, live shader compile progress, Studio launcher, and `Advanced` (`Metal FPS & GPU HUD`, `Mute audio`, `Rebuild 6 GiB Host`). |
| **CLI & Studio** | `tools/` | `nxremix.py` (`lookup`, `import-nsp`, `auto`, `build-host`, `apply`, `run`, `status`, `revert`, `stop`, `new-game`, `upscale-char`, `export-prompts`, `import-pack`, `ui`), `validate_recipes.py`, and NXRemaster Studio (`tools/studio/`). |
| **Core Modules** | `core/` | Engine-agnostic MSL modules (`agx_hdr`, `gtao`, `ssgi_bounce`, `god_rays`, `ssr`, `env_pcss`, `env_pbr_sample`, `env_hextile`, `shell_grass`, `sun_post`, `post_light`, `char_npr_upgrade`, `char_backlit_rim`, `adaptive_grade`, `env_water_p6`, `env_sky_clouds`), structural patchers, `core/scanner/` (NVN shader classifier + res/shadow/pool/ultrawide-aspect binary probe), `core/res_scaler/` (16:9 + ultrawide `f32_aspect`/`f64_aspect` site support), `core/assets/`, and `core/critic/`. |
| **Community Recipes** | `recipes/` | Zero-game-asset recipes keyed by Title ID (offsets, shader roles/patches, texture rules). |
| **Agent Skill** | `skills/nxremaster/` | End-to-end `SKILL.md` workflow: point an agent at any `.nsp`/`.xci`/`.nup` or existing `nxnative` `.app`. |

## Supported Recipes

| Game | Title ID | Version | Engine | Status | Highlights |
|---|---|---|---|---|---|
| Fire Emblem: Three Houses | `010055D009F78000` | 1.2.0 | KTGL | `verified` | 1152p–4K internal res, MetalFX, 4096 shadows, extended NPC/grass draw distance, AgX HDR, half-res GTAO + SSGI, PCSS, PBR environment maps, alpha-preserving Real-ESRGAN `ANIME_CHAR` upscale, shell grass |
| Super Mario Odyssey | `0100000000010000` | 1.0.0 | Nintendo EPD (`sead/agl`) | `verified` | `remastered` preset (**AgX HDR + filmic grade + bloom**, locked 60.0 fps), native `1080p` / `1440p` / `4K`, `2048` & `4096` world shadows (`D32F` + `R16`, actor shadows `256×256`; **4K + 4096** `GPU p50 11.80 ms`), 16× AF, `v0` boot fix, pool scaling |
| Xenoblade Chronicles DE (Switch 2 Edition) | `0400FF500E34A001` | 2.0.0 | Monolith Soft | `verified` | 1440p at 60 fps in 16:9 and 16:10 on an M2 Pro: 3D at up to 1920x1080 (stock 1280x720), sun shadow maps doubled, meadow grass to 75 m, plants twice as far, deeper corner shading. One app, built once from your own by `make_app.py`; shape, resolution, shadows and grass are settings in NXRemaster |
| Pikmin 1 | `0100AA80194B0000` | 1.0.0 | Hagi (Vulkan) | `verified` | Real `1440p` / `4K`, and world textures can be replaced with PNGs. No shader work yet: the patchers read NVN shaders only |
| Breath of the Wild | `01007EF00011E000` | 1.9.0 + DLC | Nintendo EPD | `playable` | 1440p or 2560x1600 at 60 fps on an M2 Pro (Switch: 900p at 30), with a dip of a few seconds when a new area loads. Sun shadow maps 896 to 4096, people and creatures from 1.5 times as far. No look of its own yet |
| Bayonetta | `010076F0049A2000` | | PlatinumGames' engine | `draft` | Very early: stock 720p at 60 fps. 1440p and 120 fps are mapped, not solved |

Each recipe has a one-page `REPORT.md`: what works, what is blocked, and the dead ends nobody needs to try again.

*(Want to add a game? See [CONTRIBUTING.md](CONTRIBUTING.md) and [skills/nxremaster/SKILL.md](skills/nxremaster/SKILL.md).)*

## Quickstart

### Prerequisites
- Apple Silicon Mac (macOS 14+)
- Xcode + Metal Toolchain (`xcodebuild -downloadComponent MetalToolchain`)
- [nxnative](https://github.com/seedds/nxnative) installed (default `~/dev/nxnative`)
- Your own legally dumped game files (`.nsp`, `.xci`, `.nup`, or dump folder)

### Build & Install the Main App
```zsh
bash app/mac/build.sh
# Installs /Applications/NXRemaster.app
```

### CLI Examples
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

# Rebuild a higher-memory dmhost (e.g. 6 GiB app_pool for 4K / 4096 shadows)
python3 tools/nxremix.py build-host --game super-mario-odyssey --app-pool-mb 6144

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

## Remastering Any Game: What's Automatic vs Recipe-Driven
1. **Shared across games** (what to try, in order: [playbooks/remaster_ladder.md](playbooks/remaster_ladder.md)): resolution & ultrawide-aspect scaling framework (`core/res_scaler/`), MetalFX upscaling, anisotropic filtering, AgX tonemapping, GTAO/SSGI, screen-space volumetric god rays (`god_rays.metal`), SSR (`ssr.metal`), PCSS shadows, automated Real-ESRGAN diffuse upscaling, Sobel/Depth-Anything PBR synthesis, and QA gating.
2. **Per-game recipe (community PRs):** confirmed ExeFS binary offsets (internal/dynamic res, ultrawide aspect ratios, shadow maps, draw/cull distance, memory pools), camera uniform tables, and low-confidence shader role overrides.
3. **Optional art packs:** curated/generative retexturing via `export-prompts` / `import-pack` (checked by `pbr_qa.py` for data maps, seams, palette drift, and cutout alpha integrity).
4. **Framerate note (fixed-step games):** `nxnative` handles display presentation rates, while fixed-step Switch engines (like Super Mario Odyssey `1.0.0`, where `sead::GameFrameworkNx::procCalc_` takes no delta-time float) run at 2× speed under raw 120 Hz. True 120 fps for those titles requires a per-game timing patch. Frame generation is not planned: it adds input delay. The app offers 120 fps only for recipes that list `fps_unlock` (none yet).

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

See [docs/vision.md](docs/vision.md), [docs/architecture.md](docs/architecture.md), and [CONTRIBUTING.md](CONTRIBUTING.md) for deeper technical details.
