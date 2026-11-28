# NXRemix

Remaster a Switch game by rewriting what it renders with, not by filtering what it rendered.

NXRemix drives [nxnative](https://github.com/seedds/nxnative), which runs Switch games as native
Apple Silicon apps and translates every shader of a game to Metal Shading Language ahead of time.
That turns a console renderer into source code. NXRemix reads that source, patches the lighting and
materials in place, replaces textures by content hash, raises the render size in the game's own
binary, and then proves on the same frame that nothing it was not supposed to touch has changed.

The output is a **recipe**: shader keys, binary offsets, rules and parameters. No game code, no
game textures, no captures. Someone with their own copy of the game rebuilds the remaster from it.

First game: Fire Emblem: Three Houses 1.2.0, at 4K with physically based materials, parallax
cobbles, AgX tonemapping, ground-truth ambient occlusion, screen-space reflections and contact
shadows, on an M2 Pro.

## What it does to a frame

```
 patched binary   4K render size, larger pools, 2D layer at full scale, 2048 shadow map
       |
 G-buffer         env_pbr: replacement normal + roughness maps, parallax occlusion mapping
       |          (textures swapped by XXH64 content hash, hashed as the game uploads them)
 lighting         env_light: warm sun, cooler shade, GGX sun specular
       |          char_npr: ramp shadow tint, key rim, ground bounce for cel characters
 bloom chain      bloom_bright: the game's own bright pass, rethresholded
       |
 composite        gtao (quad-shared), SSR on glossy floors, contact shadows, window shafts,
       |          sky-gated haze, then AgX in place of the game's Hable curve
 UI               untouched: 0 changed pixels, checked per frame
```

Every effect is added inside a pass the game already runs. A patch only inserts lines into a
translated shader; with its strength at 0 the shader computes what the stock one did. The full
design, slot contracts and measurements are in [docs/architecture.md](docs/architecture.md).

## Results

Fire Emblem: Three Houses, Apple M2 Pro, GPU time (median over 240 frames):

| scene | Phase 4 at 4K | Phase 5 at 4K | Phase 5 at 1440p + MetalFX |
|---|---|---|---|
| Stable | 36.8 ms (27 fps) | 26.1 ms (38 fps) | |
| Marketplace | 39.0 ms (26 fps) | 30.7 ms (33 fps) | 14.5 ms (60 fps) |
| Greenhouse | 41.1 ms (24 fps) | 32.7 ms (31 fps) | |
| Officers Academy | 44.4 ms (23 fps) | 35.1 ms (28 fps) | 15.9 ms (60 fps) |
| Cathedral | 35.4 ms (28 fps) | 28.8 ms (35 fps) | 13.2 ms (60 fps) |

Phase 5 added reflections, contact shadows and window shafts and still came out about 9 ms faster
than Phase 4, by moving bloom onto the game's own quarter-size chain and sharing AO work across
2x2 pixel quads.

- **UI gate: 0 of 368,401 HUD pixels changed, maximum difference 0**, on three scenes, stock
  shaders against the full preset at 4K.
- Where the time goes at 4K (Cathedral): composite about 10 ms, world lighting 4 to 7 ms,
  G-buffer with parallax 5 to 12 ms. The stock composite is under 0.5 ms.
- Not reached: 40 to 60 fps at native 4K. 1440p holds 60.
- 413 offline tests, none of which starts a game.

## Quickstart

Requirements: an Apple Silicon Mac, a game you own built into an app by nxnative (with its build
folder, which holds the shader sources), Python 3.12+, and for patched shaders a host built from
nxnative's NXRemix hooks branch.

```sh
# what the binary holds, which shader set is active, what `run` would start
python3 tools/nxremix.py status --game fire-emblem-three-houses

# 4K render size, 2048 shadow map, the Phase 5 shader set
python3 tools/nxremix.py apply --game fire-emblem-three-houses --res 4k --shadows 2048 --shaders phase5

# print the command and environment without starting anything
python3 tools/nxremix.py run --game fire-emblem-three-houses --dry-run

# play (sandboxed copy of a seed save; the real save is never opened for writing)
python3 tools/nxremix.py run  --game fire-emblem-three-houses
python3 tools/nxremix.py stop --game fire-emblem-three-houses

# 60 fps: the same look at 1440p, scaled at present
python3 tools/nxremix.py apply --game fire-emblem-three-houses --res 1440p --shaders phase5_1440p
python3 tools/nxremix.py run   --game fire-emblem-three-houses --env DM_PRESENT_UPSCALE=metalfx

# back to the game as shipped, byte for byte
python3 tools/nxremix.py revert --game fire-emblem-three-houses
```

`apply` works on a copy of the app's game code in a work folder. The installed app and nxnative's
build folder are only read. Binary patches are all-or-nothing: every site must hold its stock word
or a word this tool writes, or nothing changes.

Judge a change:

```sh
V=<work>/venv/bin/python
$V -I core/critic/compare.py stock.png candidate.png \
    --mask recipes/fire-emblem-three-houses/ui_masks.json --scene explore_hud_4k \
    --strict-ui --json metrics.json --sheet compare.png
```

## Adding a game

The first recipe took a reader for the engine's own shader container and hand-written rules.
`core/scanner/` drafts the same things for any game nxnative has built, from shader structure and
the game's AArch64 code.

```sh
# 1. a starter recipe: roles, draft patches, candidate binary sites, mask and rule templates
python3 tools/nxremix_init.py new-game \
    --title <16-hex title id> --app "/Applications/<Game>.app" \
    --shaders <build>/shader/cache/b-<chain>.img --name "<Game>"

# 2. it loads at once
python3 tools/nxremix.py status --game <slug>

# 3. sharpen the roles with one frame's pass dump
python3 -m core.scanner.shader_classifier --library <build>/shader/cache/b-<chain>.img \
    --passdump <work>/dumps/frame.txt --out-roles recipes/<slug>/shader_roles.json
```

Then, in order: one repeatable scene and its HUD mask (stock against stock must pass at zero), one
patch (`agx_hdr` first: a single shader, easy to judge), render-size sites confirmed one at a time
from `res_candidates.tsv`, textures. The generated `README.md` in the recipe folder lists the steps.

### What the scanner gets right, measured

Against Fire Emblem: Three Houses, where every shader's role is known (1,372 shaders; 859 pixel
shaders scored below). The scanner's rules were written while looking at this game, so treat these
as an upper bound for the next one.

| role | what it is | precision | recall | shaders |
|---|---|---|---|---|
| `GBUF_WORLD` | world material G-buffer writers | 1.00 | 0.985 | 133 |
| `GBUF_CHAR` | character G-buffer writers | 1.00 | 1.00 | 134 |
| `DEFERRED_LIGHT` | full-screen lighting | 1.00 | 1.00 | 8 |
| `CHAR_NPR` | ramp-lit character lighting | 1.00 | 1.00 | 127 |
| `COMPOSITE_TONEMAP` | the composite holding the tone curve | 1.00 | 1.00 | 3 |
| `UI_2D` | layout, text, movie | 0.91 | 0.91 | 44 |
| `SKYBOX` | sky and clouds | 1.00 | 0.73 | 11 |
| `BLOOM_CHAIN` | bloom filters | 0.42 | 0.71 | 7 |
| `SHADOW_CAST` | shadow casters | 0.29 | 0.67 | 3 |

Overall 95.6% of pixel shaders. The draft patch lists it writes match the hand-made recipe exactly
for the tonemap (3 of 3), deferred lighting (8 of 8) and character lighting (127 of 127), and 116
of 119 for the PBR material patch. Bloom filters and shadow casters cannot be told from their
look-alikes by structure alone; a pass dump settles them.

The binary probe, on the same game's 35.8 MB `main`, in 7 seconds: all 14 known render-size
constants among 42 candidates; every word of the shadow-map patch in 4 candidates; both GPU
pools, the heap and the memory region that hold them in 10 candidates, the pools ranked first.
It finds constants, not logic: the nine instruction rewrites of FE3H's 2D-scale and text-scale
fixes are still reverse engineering.

### Switch 2

nxnative runs Switch 2 titles through the same host and the same shader chain (Ampere machine code
is translated to the same MSL shape), with DLSS answered by a MetalFX temporal scaler. What carries
to a Switch 2 game, what needs a variant and what is still unknown, for Fire Emblem: Fortune's
Weave in particular: [docs/switch2_fortunes_weave_blueprint.md](docs/switch2_fortunes_weave_blueprint.md).
Nothing there has been run yet.

## How it stays honest

- **Same frame, twice.** Stock and candidate are captured under a deterministic clock from the
  same save, and compared by a deterministic tool.
- **UI identity, not similarity.** Any changed HUD pixel fails the pair.
- **Reversible.** The stock binary is kept once and restored byte for byte; shader sets are
  folders.
- **Nothing game-derived in git.** Recipes hold hashes, offsets and words. Dumped shaders, built
  libraries, textures and captures live in the game's work folder.
- **Never saves.** Runs use a sandboxed copy of a seed save.

## Layout

| path | what |
|---|---|
| `tools/nxremix.py` | `apply`, `run`, `status`, `revert`, `stop` for a recipe |
| `tools/nxremix_init.py` | `new-game` |
| `tools/nxr.py` | sandboxed host runs: buttons, screenshots, pass dumps |
| `core/scanner/` | roles from shader structure; candidate sites from the binary |
| `core/shader_patcher/`, `core/shaders/` | the patchers and the Metal modules they insert |
| `core/res_scaler/` | render-size and pool site tables for any 16:9 size |
| `core/assets/` | texture classify, upscale, PBR maps, KTX2 |
| `core/critic/` | the frame-pair gate |
| `recipes/<game>/` | the shareable part |
| `docs/` | [architecture](docs/architecture.md), phase reports, the Switch 2 blueprint |

## Tests

```sh
python3 -m unittest                                   # core 99, res_scaler 32, scanner 48
python3 -m unittest discover -s tools/tests           # CLI and new-game, 49 (the showcase tests need numpy)
<work>/venv/bin/python -m unittest discover -s core/critic/tests    # 42 (numpy, Pillow)
cd core/assets && .venv/bin/python -m pytest -q tests                # 143 (core/assets/setup_venv.sh makes the venv)
```

## License

MIT. NXRemix contains no game files and needs your own legally obtained copy of each game.
