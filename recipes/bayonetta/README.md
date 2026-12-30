# Bayonetta (010076F0049A2000)

Version 1.0 of the game, at 1440p and 60 fps on an M2 Pro. 4K at 60 also works, and 120 fps is there to test.
[REPORT.md](REPORT.md) has what was found, what was measured and what did not help.

- **Picture:** the host draws the game's 720p picture larger (`DM_TARGET_SCALE`), with the HUD at its right size. Edges are
  smoothed, and floors and walls are sharp at a low angle. Colours, shadows and textures are the original ones.
- **Seen:** Chapter II's fight for 6 minutes at 1440p and 120 fps, and the opening of every chapter. These runs had no window.
- **Not seen:** a chapter played from start to finish at 120 fps, and its speed in a real window. About 650 corrections for
  120 fps were found by reading the code (`read-in-code` and `states-at-full-speed` in the report) and not seen in play yet.
- **To check them:** `python3 tools/bayonetta_speed_test.py` plays the opening of all 18 places in the chapter list at 60 and at
  120, reads clocks, moves, health and enemies from the game, and says passed or not. About 110 minutes, no window, no sound.
  Passed on 2026-12-30 in all 18 places, at 119 to 120 fps: every clock at 1.00 to 1.01, her moves at 0.99 to 1.09 (the jump is a little higher).
  It plays the first minute or so of each place. A whole chapter, a boss and a real window are still to be played by hand.
- **The host must allow 120:** it is built with this recipe's profile (`fps_max 120`, `DM_GAMES_DIR` and `DM_GAMES_FIRST=1`). Built
  with nxnative's own profile it stays at 60. `nxremix.py status` says so, and `build-host --recipe-profile` builds it right.
- **What 120 needs:** every frame done in 8.3 ms. On an M2 Pro at 1440p with smooth edges the GPU takes about 6 ms. One view in
  Chapter XI takes 13 to 14 ms and runs at 60. Performance mode is 1440p with smooth edges. 4K takes 9 to 11 ms: 60 only.

## What was read

- backend: `nvn`
- shader dump: 458 shaders, chain `ac039319bdb1`
- binary: `main.patched.bin`

## Shader roles (`shader_roles.json`, a first sort, not checked one by one)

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
- **120 fps at the right speed works** (`fps_patches.py`; `nxremix.py apply --game bayonetta --fps 120`, or Frame rate in the app).
  The host shows 120 where the scene fits and 60 where it does not. It is called "testing" until a whole chapter was played
  at 120. How it works and what was measured: `speed-per-frame` in `REPORT.md`.

## Native 1440p Resolution Findings (`7AE22DDABCE854F5`)

**Solved another way:** `DM_TARGET_SCALE` in the host (findings.json `target-scale`). The notes below are the search in the game's code, kept for the record.

- `0x00F008B8/BC` (`1280, 720`) + `0x01039E78..0x01039E8C` (four consecutive `1280, 720` `u32` pairs) lift the **swapchain** cleanly to `2560×1440` (`screenshot 2560x1440 format 80 ok`).
- Scaling the `210` `1280×720` `mov32` pairs from `res_candidates.tsv` lifts internal attachment bandwidth **exact `4.00×`** (`153 MB → 623 MB/frame`, zero crashes).
- `0x00C99998/9C` is a single shared `.rodata` `(1280.0f, 720.0f)` pair read by both the 3D viewport (`0x000368BC`) and 2D HUD/refraction effects (`0x10e0f4`, `0x863a64`, etc.). Patching `0x00C99998` directly fills the full `2560×1440` frame but introduces a half-size refraction/HUD overlay; leaving it at stock `1280×720` keeps the image artifact-free in the top-left `1280×720` quadrant. Not tried, and no longer needed: redirect only the 3D viewport/present references (`0x000368C8/CC`) to `2560.0f × 1440.0f` instead of modifying `.rodata` `0x00C99998`.
