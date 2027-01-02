# ASTRAL CHAIN (01007300020FA000): starter recipe

Written by `tools/nxremix_init.py new-game`. Everything here is a draft. Nothing in this folder was
run against the game, and nothing is game data: shader keys (hashes), offsets, 4- or 8-byte words and
labels only.

## What was read

- backend: `nvn`
- shader dump: 1348 shaders, chain `1c28f9cc4899`
- binary: `main.patched.bin`

## Draft roles (`shader_roles.json`)

| role | shaders |
|---|---|
| `GBUF_WORLD` | 1 |
| `GBUF_CHAR` | 1 |
| `CHAR_NPR` | 206 |
| `FORWARD_LIT` | 24 |
| `COMPOSITE_TONEMAP` | 7 |
| `BLOOM_CHAIN` | 12 |
| `POST_FX` | 122 |
| `SHADOW_CAST` | 136 |
| `UI_2D` | 53 |
| `OTHER` | 786 |

Roles come from shader structure (`core/scanner/shader_classifier.py`), each with a confidence and a
runner-up. G-buffer writers, deferred lighting, the tone-curve composite and ramp-lit characters are
the reliable ones; `BLOOM_CHAIN`, `SHADOW_CAST` and `SKYBOX` are candidates that a pass dump should
confirm (`--passdump` on a rerun of the scanner).

## Candidate binary sites (`res_candidates.tsv`)

| group | candidates | at score >= 0.6 |
|---|---|---|
| res | 34 | 32 |
| shadow | 295 | 5 |
| pools | 1628 | 36 |
| aspect | 1 | 1 |
| cull | 8 | 4 |

Candidates are places to look. A size in a table can be a UI design size that must not change.

## Order of work

`skills/nxremaster/SKILL.md`, from step 2. In this folder: confirm render-size sites one at a time on the work copy, then move them from
`res_candidates.tsv` into `res_profile.py`; fill in a patch of `shader_patches.json` (its `todo` says what is missing) and name it in a set in `game.json`.

Rules that hold for every game: never write to the real save folder, never
commit anything dumped or captured from the game.
