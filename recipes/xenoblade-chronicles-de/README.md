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
| Soft shade | none | in grass, under roofs, behind crates |

## Play

Open NXRemaster, click the game, choose, Play. It opens one finished app with your own save, not a sandbox copy.

| Choice | Values |
|---|---|
| Screen Shape | Automatic (16:10 on a MacBook's screen, 16:9 on a monitor), 16:9, 16:10 |
| Resolution | 1440p; 1080p for a cooler and quieter Mac |
| Shadows, Grass & Plants | as in the table above, or original |
| Creature Distance | creatures appear from twice as far (300 m in most areas), or original |
| Lighting | soft shade in grass, under roofs and in corners, and light that bounces between surfaces. Still 60 fps: the 3D picture is drawn a little smaller to make room for it. Or original |
| Sharpness | crisper edges and surfaces everywhere; menus and text unchanged |
| Colour | Vibrant makes dull colours richer (greener grass, bluer sky); skin, menus and dark places hardly change. Or original, or extra |
| Character Textures | everyone's textures at two to four times the size, from a pack made of your own game (`make_app.py --textures`), or original |
| HDR | the host's inverse tone map, for a screen with HDR; off unless chosen |
| Display | fullscreen or window. Fullscreen matters on a 144 or 165 Hz monitor: nxnative switches it to 120 Hz only there |

## How it is made

Add the game in NXRemaster (or `python3 tools/nxremix.py import-nsp <file>`). It packs the game with the nxnative in
`game.json`'s `host_ref`, then runs `make_app.py` on it with the host from that same pack. A finished app that is already
there is never replaced: you get a message and nothing changes. If only the last step fails, add the game again: the packed
game is used as it is.

To make it again after the recipe changed, or with `--textures`, run the script yourself. The host must come from the same
nxnative as the packed app; the one inside it always does. An app made before a setting came plays on without it. A host too old
for the new light is refused before anything is written:

```
python3 recipes/xenoblade-chronicles-de/make_app.py --app <packed app> --host <packed app>/Contents/MacOS/dmhost --replace
```

It writes the app to `game.json`'s `player.bundle` (`--replace` allows it to replace the app that is there). The packed app is not changed, and on an
APFS disk the new one takes almost no extra space. Both open the same save, so run only one at a time. macOS checks a
new app this large before its first start; that takes minutes, once.

- `patches.tsv`: the words, their stock values, what each does and the choice it belongs to. The app keeps the stock game
  code; nxnative writes the chosen words as the game starts, so one app holds every shape.
- `settings.json`: the engine settings, host switches and choices.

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
