# Xenoblade Chronicles DE (Switch 2 Edition, 0400FF500E34A001)

**Live:** the `remastered` set (colour grade, sharpening, less banding) on the title screen and the Colony 9 field, at the
game's own resolution. [REPORT.md](REPORT.md) has what is known. **Still a draft:** everything below, which
`tools/nxremix_init.py new-game` wrote and nobody has run against the game. Nothing here is game data: shader keys (hashes), offsets, 4- or 8-byte words and
labels only.

## What was read

- backend: `nvn`
- shader dump: 16971 shaders, chain `8d5d076c5c9c`
- binary: `main.patched.bin`

## Draft roles (`shader_roles.json`)

| role | shaders |
|---|---|
| `GBUF_WORLD` | 535 |
| `GBUF_CHAR` | 8339 |
| `CHAR_NPR` | 105 |
| `FORWARD_LIT` | 267 |
| `COMPOSITE_TONEMAP` | 24 |
| `BLOOM_CHAIN` | 12 |
| `POST_FX` | 610 |
| `SKYBOX` | 82 |
| `SHADOW_CAST` | 313 |
| `UI_2D` | 419 |
| `OTHER` | 6265 |

Roles come from shader structure (`core/scanner/shader_classifier.py`), each with a confidence and a
runner-up. G-buffer writers, deferred lighting, the tone-curve composite and ramp-lit characters are
the reliable ones; `BLOOM_CHAIN`, `SHADOW_CAST` and `SKYBOX` are candidates that a pass dump should
confirm (`--passdump` on a rerun of the scanner).

## Candidate binary sites (`res_candidates.tsv`)

| group | candidates | at score >= 0.6 |
|---|---|---|
| res | 20 | 20 |
| shadow | 105 | 0 |
| pools | 1504 | 87 |
| aspect | 1 | 1 |

Candidates are places to look. A size in a table can be a UI design size that must not change.

## Order of work

1. Check every path in `game.json` (`app`, `build`, `work`, `nxnative`, `host`, `chain`, `binary`).
   `python3 tools/nxremix.py status --game xenoblade-chronicles-de` must print no PROBLEM line.
2. One repeatable scene: a seed save in the work folder, a scene script, a stock capture with
   `DM_DETCLOCK`. Take a pass dump of the arrival frame and rerun the scanner with `--passdump`.
3. Draw the HUD boxes of that scene into `ui_masks.json`; a stock-vs-stock strict run must report 0.
4. Complete one patch in `shader_patches.json` (start with `agx_hdr`: one composite, easiest to judge):
   fill in what its `todo` names, add a set to `game.json` `shaders.sets`, then
   `python3 tools/nxremix.py apply --game xenoblade-chronicles-de --shaders <set>`.
5. Confirm render-size sites one at a time on the work-folder clone and move them into `res_profile.py`.
6. Dump the scene's textures, classify them into `texture_rules.yaml`, build the PBR cache.

Rules that hold for every game: never save in the game, never write to the real save folder, never
commit anything dumped or captured from the game.
