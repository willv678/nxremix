# Foliage V2: handoff

Clumped, backlit shell grass with travelling gusts, as a drop-in for `shell_grass.metal`. Built and judged offline
only: no game was started, and `game.json`, `MORNING_BRIEF.md` and `docs/phase5.md` are untouched. Nothing is wired
into a shader set yet. This note says what exists, how to wire it, what it costs and what a first live run should look
at.

## What is here

| file | what |
|---|---|
| `core/shaders/foliage_v2.metal` | The fragment module. Same host constants (the 48 bytes at fragment buffer 27) and same calls as `shell_grass.metal`, plus `nxr_foliage_albedo(hit, rgb, light)`. No host change. |
| `core/shader_patcher/foliage_v2.py` | Patcher `env_pbr_foliage`: lets `env_pbr(grass=True)` place every hook, then swaps the module and gives the albedo line the sun (`nxr_lv`). |
| `core/shaders/preview/foliage_preview.m` | Offline Metal harness: stock ground, Phase 3 shells and Foliage V2 side by side, lit, with a self-test and a GPU timing mode. |
| `core/tests/test_foliage_v2.py` | 11 tests: the module's contract, the patcher on a fixture, the harness self-test, and all 119 real FE3H `env_pbr` shaders patched and compiled. |

## What changed against Phase 3 shell grass

1. **Clumps and bare earth.** A field in the albedo's uv (texture widths) gives each place a cover, a blade height, a
   bareness and a dryness: warped sine waves for the large shapes, one octave of value noise for the tufts. Bare
   patches grow nothing and are painted as soil on the draw's own surface; towards their edge grass is short, thin and
   straw-coloured; inside the lawn there are dense tall tufts with thin low grass between. Soil is only made from
   ground that is green, so stones and paths in the texture stay.
2. **Blades.** One a cell of a jittered grid finer than Phase 3's (`NXR_FOL_DENSITY` 1.45), each with its own tilt,
   length and width from one hash. Sides run parallel and then narrow to a point; a blade is never wider than 9.5% of
   its own length on screen (no cones). `NXR_FOL_BLADES` 2 or 3 adds tilted side blades, at a cost (below).
3. **Root occlusion.** A blade's foot is dark and soil-tinted, more so in a dense tuft, and the ground under tufts is
   darkened and browned in proportion to the cover.
4. **Backlight.** `pow(saturate(dot(-L, V)), 4)` with L and V pressed towards the ground plane first, warm tint,
   weighted by how thin the blade is at that height (0 at the foot, 1 at the tip). It is written into the albedo, since
   a G-buffer shader lights nothing; the deferred pass then multiplies it by sun and ambient.
5. **Wind.** Gust bands that travel along a wind direction (two sines along the wind, fronts bent by a slow wave across
   it, squared into separate bands). Blades lean downwind in a gust, flutter and lighten a little.
6. **Distance.** Blades thin out and get shorter from 12 m and none is drawn from 25 m, by view depth
   (`1 / gl_FragCoord.w`, centimetres in FE3H). The far test is the first thing a shell fragment meets.

## Wiring

Three edits, none made here.

**1. Register the patcher.** At the end of `core/shader_patcher/patchers.py`, beside the `env_light` and `sun_post`
imports:

```python
from . import foliage_v2  # noqa: E402,F401  (registers PATCHERS['env_pbr_foliage'])
```

**2. A recipe entry.** In `recipes/fire-emblem-three-houses/shader_patches.json`, copy the `env_pbr_grass` entry and
change two fields (this is exactly what the tests build and compile):

```json
{
  "id": "env_pbr_foliage",
  "patcher": "env_pbr_foliage",
  "what": "env_pbr plus Foliage V2 (core/shaders/foliage_v2.metal) on the fragment side of DM_SHELL_GRASS. Use instead of env_pbr / env_pbr_grass, never with them.",
  "select": { "role": "ENV_WORLD", "sub": "gbuffer", "stage": "ps", "has_samplers_any": ["sNMap", "sSpMap"] },
  "members": { "normal": "sNMap", "spec": "sSpMap", "albedo": "sStage0" },
  "params": {
    "gloss_channel": "x", "normal_slot": 2, "rough_slot": 3,
    "pom_scale": 0.015, "pom_steps": 16, "viewport": [3840, 2160],
    "view_matrix": "mWV", "light_world": [0.433, 0.5, 0.75],
    "grass": true, "grass_light": [2, "y"], "grass_dark": 0.06,
    "pom_lod": [6.0, 12.0, 18.0],
    "foliage": {}
  },
  "defines": { "NXR_ENV_NORMAL_STRENGTH": "0.7", "NXR_POM_TAN_HALF_FOV_Y": "0.36397" },
  "needs_host": "As env_pbr_grass: nxnative nxremix-grass2 (or nxremix-gbuf) with a hook switch."
}
```

`"grass": true` must stay in `params`: `tools/nxremix.py` reads it to write the set's `grass.tsv`. `foliage` takes any
`NXR_FOL_*` / `NXR_GRASS_*` value, for example `{"NXR_FOL_BLADES": 2, "NXR_FOL_LOD_FAR": "16.0"}`. For a Phase 5 set,
take `pom_steps`, `pom_lod` and `NXR_POM_FADE_COS` from `env_pbr_p5` instead.

**3. A shader set.** In `game.json`, a set like `phase5g` with `env_pbr_foliage` in place of `env_pbr_grass`
(suggested name `phase5f`). Then, when Will says so:

```
python3 tools/nxremix.py apply --game fire-emblem-three-houses --res 4k --shaders phase5f
python3 tools/nxremix.py run --game fire-emblem-three-houses --experimental-grass --env DM_SHELL_GRASS_LAYERS=12
```

The patched shader differs from `env_pbr_grass`'s in the module text and one line a hooked shader:

```
    _60.xyz = nxr_foliage_albedo(nxr_gh, _60.xyz, nxr_lv);     // was: nxr_grass_albedo(nxr_gh, _60.xyz)
```

### Suggested `grass.tsv` values (game.json `grass.params`)

| key | Phase 3 | Foliage V2 | why |
|---|---|---|---|
| layers (`DM_SHELL_GRASS_LAYERS`) | 10 | 10 at 4K; 12 where there is room | see GPU cost: 10 is the in-budget setting |
| `reach` | 0.03 | 0.03 at 4K; 0.04 with 12 layers | a longer reach lets a close-up blade keep its length (65 px at 4K is the cut at 0.03) |
| `stand` | 0.0 | 0.0 on flat lawns, see below | |
| `height`, `density`, `wind`, `ao` | 0.03, 160, 0.12, 0.45 | unchanged | the module's own tuning assumes these |

## Offline proof

- **Compilation.** All 119 FE3H `env_pbr` G-buffer shaders (chain `ac039319bdb1`, read in place) patch with
  `env_pbr_foliage` and compile through `xcrun metal` with the chain's flags: 76 take Foliage V2, all 76 with the
  world sun (`foliage_light: world`); the other 43 are patched as `env_pbr` alone, for the same reasons as
  `env_pbr_grass` (23 no albedo coordinate, 20 blend other textures). 0 compile errors, about 30 s.
- **Mode 0.** The harness self-test draws the terrain with the constants of mode 0 through both modules: Foliage V2's
  picture is byte-identical to `shell_grass`'s (the game's). With `NXR_FOL_LOD_FAR` under every pixel's distance and
  shells on, it is byte-identical again: nothing is drawn past the far distance.
- **Tests.** `python3 -m unittest discover -s core/tests -t .`: 111 run, 5 skipped, all pass (12 are new).
- **Pictures.** Build line in the harness header. `foliage_preview core/shaders /tmp/foliage_v2` writes
  `foliage_close.png`, `foliage_mid.png` (stock | Phase 3 | V2, towards the sun), `foliage_away.png` (sun behind the
  camera: no backlight), `foliage_gust.png` (three frames) and the V2 panels alone. The ground texture is generated
  by the harness; nothing game-derived is involved. Tuned by eye from these until the clumps, the bare patches' ragged
  outlines, the blade shape and the glow read naturally.

## GPU cost

Measured in the harness (`bench=1`): one 3840 x 2160 frame of a lawn that fills the screen below the horizon (the
worst case), each variant drawn 25 times in turn, on this Mac. The figure is the fastest frame: other sessions use
this GPU, and the median moved by 10% from run to run while the fastest repeated to 0.1 ms. The harness scene has one
draw and trivial lighting, so read the ratios, not the milliseconds.

| variant | shells, reach | close camera | game camera |
|---|---|---|---|
| stock ground | 0 | 0.5 ms | 0.6 ms |
| Phase 3 shells | 10, 0.03 | 16.3 ms | 24.3 ms |
| **Foliage V2 (defaults)** | 10, 0.03 | 15.0 ms (**0.92x**) | 27.0 to 27.8 ms (**1.11x to 1.14x**) |
| Foliage V2 | 12, 0.04 | 17.4 ms (1.07x) | 30.5 ms (1.25x) |
| Foliage V2, `NXR_FOL_BLADES 3` | 10, 0.03 | 24.5 ms (1.51x) | 42.8 ms (1.76x) |
| first version (commit a9ad6e8) | 10, 0.03 | 1.4x | 1.9x |

**Estimate for the game**, scaling what Phase 3 shells cost live at 4K (+4.4 ms on the courtyard lawn,
`docs/phase3.md`; +13.6 ms on the Officers Academy, `docs/phase5.md`): at the same 10 shells Foliage V2 should add
about **+5 ms on the lawn and +15 to 16 ms on the Academy**, that is 0.5 to 2 ms over Phase 3's shells. An estimate
from offline ratios, not a measurement.

### The optimization pass (1.9x to 1.11x on the game camera)

Found with early-exit builds of the module in the harness. On the game camera the first version spent 0.4x of Phase
3's frame on rasterising shells and measuring blade length (shared with Phase 3), and the rest on work repeated for
every candidate blade.

| change | what it removed |
|---|---|
| Field and wind read once a fragment, where the fragment is | a field and a wind lookup for every candidate blade (a blade's fragments share its root's uv to within its lean) |
| Order of exits: far distance, too short on screen, field (bare earth; shells above the tallest blade here), then the loop | everything after the exit, for the fragments that take it |
| One blade a cell on a finer jittered grid (`NXR_FOL_BLADES 1`, `NXR_FOL_DENSITY 1.45`) | two of three hashes and tests a root step; the fan of three is still there as an option |
| Field: warped parabolic waves for the large shapes, one octave of value noise for tufts | eight hashes became four; no `sin` |
| Wind: three parabolic waves in place of eight `sin` / `cos` | about 2 ms of the 4K frame |
| One-round integer hash everywhere | two multiplies and two shifts a hash |
| 3 root steps between shells instead of 4 to 6 | a hash and a blade test a fragment; no banding seen in the harness |
| Blades get shorter as they fade with distance; tighter upper-shell cut | the upper shells past 12 m |
| Eye vector, ground normal and the texture read only on a hit | work for the fragments that are discarded (most of them) |

Tried and dropped: one hashed round blob a cell in place of the tuft noise. It read as polka dots and was not faster.

What is left on the game camera: 0.4x rasterising and blade length (Phase 3's own floor), about 0.2x the field, 0.1x
the wind, 0.4x the blade search. Levers if a scene needs more: `NXR_FOL_LOD_NEAR` / `_FAR` 8 / 18,
`NXR_FOL_DENSITY` 1.2, `NXR_GRASS_SUBSTEPS` 2.

## Limits and what to look at live

- **Zero shells past 25 m is a fragment-side cut.** The host still rasterises every shell of a grass draw; a far
  fragment costs one divide and a discard. Skipping the draws needs the host. Proposed PR for nxnative (not made): in
  `nxr_grass_draw`, a `far` row in `grass.tsv` and a per-draw shell count scaled by the draw's nearest depth, 0 past
  `far`. The shader needs no change for it.
- **`stand 0` on curved ground.** The harness terrain rolls gently, and with `stand 0` every fold between two
  triangles showed as a dark line with no blades: a shell carries its own triangle's depth slope across the edge and
  fails the depth test against the neighbour. `stand 0.08` removes it (the harness default). The recipe has `stand 0`
  because the Academy's buried lawn pushed spikes through the paving at 0.1; the unlit-root test has since fixed that
  another way, so a small `stand` (0.04 to 0.08) is worth one live try on a rolling lawn. Phase 3's module has the
  same seams; this is the host's depth rule, not the new module.
- **The backlight lives in the albedo.** If the albedo target is 8-bit it clamps at 1, and the glow is scaled by sun
  and ambient alike (so a blade in shadow also warms slightly). A cleaner version needs a flag in the G-buffer and a
  term in `env_light`; not attempted.
- **`light_world` is one captured sun.** The direction is the recipe's daylight Monastery capture. Another time of
  day gives a glow on the wrong side. Reading the light pass's `litDir` live would fix parallax self-shadow too.
- **The wind direction and the field are in uv space.** Two meshes with different uv orientation have different wind
  directions and unrelated clumps; a mesh whose uv wraps at 1 repeats its clumps with the texture.
- **Bare patches are invented.** They appear wherever the field says, on any tagged lawn, including manicured
  Monastery courtyards. `NXR_FOL_BALD 0` turns them off; a battlefield set and a courtyard set probably want
  different values. The Battlefield route still stops at the save list, so the intended scene has not been reachable.
- **Not seen live.** Nothing here has run in the game. First run: the courtyard walk of `runs/w18_grass2_1`, then the
  UI gate, then `DM_NVN_GPUPROF=every:300` for the real cost.
