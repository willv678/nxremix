# Bayonetta (010076F0049A2000): starter recipe

Written by `tools/nxremix_init.py new-game`. Everything here is a draft. Nothing in this folder was
run against the game, and nothing is game data: shader keys (hashes), offsets, 4- or 8-byte words and
labels only.

## What was read

- backend: `nvn`
- shader dump: 458 shaders, chain `ac039319bdb1`
- binary: `main.patched.bin`

## Draft roles (`shader_roles.json`)

| role | shaders |
|---|---|
| `BLOOM_CHAIN` | 6 |
| `POST_FX` | 63 |
| `SHADOW_CAST` | 41 |
| `UI_2D` | 54 |
| `OTHER` | 294 |

Roles come from shader structure (`core/scanner/shader_classifier.py`), each with a confidence and a
runner-up. G-buffer writers, deferred lighting, the tone-curve composite and ramp-lit characters are
the reliable ones; `BLOOM_CHAIN`, `SHADOW_CAST` and `SKYBOX` are candidates that a pass dump should
confirm (`--passdump` on a rerun of the scanner).

## Candidate binary sites (`res_candidates.tsv`)

| group | candidates | at score >= 0.6 |
|---|---|---|
| res | 229 | 229 |
| shadow | 128 | 2 |
| pools | 5932 | 321 |
| aspect | 1 | 1 |

Candidates are places to look. A size in a table can be a UI design size that must not change.

## Order of work

1. Check every path in `game.json` (`app`, `build`, `work`, `nxnative`, `host`, `chain`, `binary`).
   `python3 tools/nxremix.py status --game bayonetta` must print no PROBLEM line.
2. One repeatable scene: a seed save in the work folder, a scene script, a stock capture with
   `DM_DETCLOCK`. Take a pass dump of the arrival frame and rerun the scanner with `--passdump`.
3. Draw the HUD boxes of that scene into `ui_masks.json`; a stock-vs-stock strict run must report 0.
4. Complete one patch in `shader_patches.json` (start with `agx_hdr`: one composite, easiest to judge):
   fill in what its `todo` names, add a set to `game.json` `shaders.sets`, then
   `python3 tools/nxremix.py apply --game bayonetta --shaders <set>`.
5. Confirm render-size sites one at a time on the work-folder clone and move them into `res_profile.py`.
6. Dump the scene's textures, classify them into `texture_rules.yaml`, build the PBR cache.

Rules that hold for every game: never save in the game, never write to the real save folder, never
commit anything dumped or captured from the game.

## Live Gameplay & 120 Hz RE Findings (build `7AE22DDABCE854F5`)

- **JKSV save load sequence (Verse 2 combat, live stopwatch HUD):** `PLUS` → `A` → `A` → `LEFT` → `A` (the checkpoint prompt defaults to `NO`, so `LEFT` selects `YES`).
- **60 fps vs raw 120 Hz stopwatch proof (`dt = 5.00 s` wall-clock inside Verse 2):**
  - Stock `60 fps`: `04'98'25 → 04'89'94` (`0.0831 min` = `5.00 s`, **`1.00×`**)
  - Raw `120 Hz` (`DM_PRESENT_INTERVAL=display DM_PRESENT_HZ=120 DM_PRESENT_LINK=2`): locked `120.0 fps` (`2.0 ms` GPU, `0.37 ms` CPU submit), `04'90'55 → 04'73'94` (`0.1661 min` = `10.00 s`, **`2.00×`**).
- **Verified `main` offsets (`7AE22DDABCE854F5`):**
  - `0x00063ac4`: developer `"GAME_SPEED"` string/flag handler storing into `*0x104e890` (`0x00063b18`).
  - `0x000DB76C`: `cObjSpeed::getSpeed()` (`723` callers; `brk #0` probe confirmed live execution at boot: `lr=main+0xdb8f0`).
  - `0x000DD48C`: `cObjSpeed::registerAndGetSpeed()` (`687` callers).
  - `0x000DDC4C`: `cSpeedManager::get()` (`237` callers; table ptr `0x104fb60`).
  - `0x000DB898` / `0x000DB8C8`: `g_GameTime` (`0x104fc98`) tick adding `1.0f` per frame (`fmov s1, #1.0`).
  - `0x00C99EBC`: single `1/60f` constant (`0x3c888889`), `10` code references (`0x1f6598`, `0x1f65f0`, `0x3e2db4`, `0x3e3380`, `0x5391dc`, `0x588344`, `0x5897b8`, `0x5b7d30`, `0x6c2e68`, `0x6c2e70`).
  - `0x005DA4E8`: `1P` speed reset (`mov w9, #0x3f800000`).
- **Status of 120 fps @ 1× speed:** Live `hle_cheats.c` patching executes and flushes icache cleanly. Patching `0x000DB76C`, `0x000DD48C`, and `0x000DDC4C` to `0.125f` plus `0x000DB8C8` to `0.5f` and `0x00C99EBC` to `1/120f` still left the Verse 2 timer and jet camera running at `2.00×` (`04'90'49 → 04'73'83`). Achieving true `1.00×` @ `120 fps` requires decoupling render from the fixed 60 Hz `cMain::update()` loop (`0x000D9A58..0x000D9EC4`), not a single scalar constant patch.
- **Note:** Keep Bayonetta at **`60 fps`** until render/logic decoupling is implemented.

## Native 1440p Resolution Findings (`7AE22DDABCE854F5`)

- `0x00F008B8/BC` (`1280, 720`) + `0x01039E78..0x01039E8C` (four consecutive `1280, 720` `u32` pairs) lift the **swapchain** cleanly to `2560×1440` (`screenshot 2560x1440 format 80 ok`).
- Scaling the `210` `1280×720` `mov32` pairs from `res_candidates.tsv` lifts internal attachment bandwidth **exact `4.00×`** (`153 MB → 623 MB/frame`, zero crashes).
- `0x00C99998/9C` is a single shared `.rodata` `(1280.0f, 720.0f)` pair read by both the 3D viewport (`0x000368BC`) and 2D HUD/refraction effects (`0x10e0f4`, `0x863a64`, etc.). Patching `0x00C99998` directly fills the full `2560×1440` frame but introduces a half-size refraction/HUD overlay; leaving it at stock `1280×720` keeps the image artifact-free in the top-left `1280×720` quadrant. Next step: redirect only the 3D viewport/present references (`0x000368C8/CC`) to `2560.0f × 1440.0f` instead of modifying `.rodata` `0x00C99998`.
