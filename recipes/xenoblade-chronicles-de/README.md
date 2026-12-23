# Xenoblade Chronicles DE (Switch 2 Edition, 0400FF500E34A001)

1440p at a steady 60 fps on an M2 Pro, with the spare GPU time spent on the picture. [REPORT.md](REPORT.md) has what was
found and what did not help.

| | Stock | Here |
|---|---|---|
| 3D size | up to 1280x720 | up to 1920x1080 (16:10: 1728x1080) |
| Output | 3840x2160, the last step a plain 2x enlargement | 2560x1440 or 2304x1440, drawn straight by MetalFX |
| Sun shadow maps | 1024 and 2048 | 2048 and 4096 |
| Meadow grass | 50 m | 75 m |
| Bushes and flowering grass | as authored | twice as far |
| Corner shading | radius 1.0, strength 0.35 | 1.6 and 0.6 |

## Make the app

Pack the game with nxnative (`build_ipa_from_nsp.py --platform mac-app`), build the host in `game.json`'s `host_ref`, then:

```
python3 recipes/xenoblade-chronicles-de/make_app.py --app <packed app> --host <dmhost> --out <new app> --shape 16x9
```

`--shape 16x10` is for a MacBook screen. The packed app is not changed, and on an APFS disk the new one takes almost no
extra space. Both open the same save, so run only one at a time. macOS checks a new app this large before its first
start; that takes minutes, once.

Both start in fullscreen (Display mode in the launcher). It matters on a 144 or 165 Hz monitor: nxnative switches it to
120 Hz only there, and 60 fps needs a multiple of 60 to look even. The 16:10 app opens on the built-in screen.

- `patches.tsv`: the words, their stock values and what each does.
- `settings.json`: the engine settings and host switches.

## Not in the app

The `remastered` colour grade (`game.json` `shaders`) was seen live on an older build and its shader chain only.
Everything below is the scaffold `tools/nxremix_init.py new-game` wrote: `nxremix.py apply` knows no size or shadow site
for this game.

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
