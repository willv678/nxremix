# Hex-tiling handoff (offline track, branch `worktree-hextile`)

Stochastic hex-tiling for FE3H's tiling ground textures: it removes the mid-distance grid that the
Marketplace cobbles and the Stable dirt draw when one texture repeats across a floor. Everything
here was built and checked offline. The game was never started, and nothing has been seen live.

## Boundary report

1. Boundary touched: the pixel shaders the `env_pbr` patch already selects (FE3H: 119 world G-buffer
   shaders), fragment texture slots 2 and 3 as before, no new slot, no host change, no binary patch.
2. What changed and why: on a draw whose replacement normal map carries a one-texel tag, and only
   from the distance where parallax fades out, the albedo, normal and roughness are read through
   three randomly shifted (and turned) hexagons instead of the plain repeat, so the tile grid
   disappears.
3. Deterministic checks: 24 new tests pass (123 in the whole offline suite, 5 skipped for a missing
   numpy, as before); all 119 patched FE3H shaders compile with `xcrun metal`; an untagged draw
   renders as stock in the preview (6 of 2,073,600 pixels differ by one level, from the compiler
   reordering arithmetic between two builds of the shader).

## Files (all new; no existing file was edited)

| File | What it is |
| --- | --- |
| `core/shaders/env_hextile.metal` | The module. Header comment is the contract. |
| `core/shader_patcher/hextile.py` | Patcher `env_pbr_hex`: runs `env_pbr`, then adds the hex lines. |
| `core/shaders/preview/hextile_preview.m` | Standalone Metal preview and GPU timer. |
| `core/tests/test_hextile.py` | Geometry mirror, patcher, compile and FE3H tests. |
| `docs/hextile_handoff.md` | This file. |

## How it works

- The uv plane is cut into an equilateral triangle lattice (`NXR_HEX_SCALE` 3.4641 vertices per
  repeat, so a hexagon is 0.29 of the tile across). Each vertex owns a hexagon of texture with a
  random offset and, by mode, a turn. A pixel blends the three hexagons around it.
- Derivatives: the patcher takes `dfdx` / `dfdy` of the albedo's continuous uv once, at the top of
  the body, before any hexagon transform. Every fetch in the module passes
  `gradient2d(M gx, M gy)` (M is the hexagon's own 2x2 transform) or names its mip level. The module
  never calls `dfdx` / `dfdy` itself; a test enforces that.
- Normals: a tangent-space normal's xy is a slope. A hexagon read through transform M returns the
  slope in its own frame; the transpose of M carries it back. The map is y-up while v runs down, so
  the sign flips sit around that product. A test checks it against the finite-difference slope of a
  height field read through the same transform, and checks that the opposite turn fails.
- Blend weights: barycentric to the 6th power, times height (the normal map's alpha) to the 3rd, so
  the higher stone wins a border instead of two stones ghosting through each other. The albedo gets
  a variance-preserving rescale so borders are not greyer than the texture, clamped to the range of
  its own samples (without the clamp a border between dark joints drew as a black line; seen and
  fixed on the synthetic texture).
- A hexagon with under 3 percent of the blend is not fetched. The cut is subtracted, not
  thresholded, so there is no step. 57 percent of pixels fetch one hexagon only.

## Opt-in contract

The tag is the blue channel of the replacement normal map's 1x1 mip level:

| Blue (0..255) | Mode | For |
| --- | --- | --- |
| 128 and up | off | every map in every cache today (blue is z or 255 there) |
| 102 | offset only | masonry, bricks, planks |
| 56 | quarter turns | square paving with no single direction |
| 0 | free rotation | dirt, gravel, cobbles, grass |

- Only the 1x1 level is read, so other levels can keep z in blue. Written tags sit at least 20/255
  from a threshold.
- Nothing is tagged today, so loading `env_pbr_hex` in place of `env_pbr` changes no pixel until the
  asset builder tags a texture. Trim sheets, door frames, arches and props stay untagged; a shader
  shared between a floor and a door frame treats each draw by its own texture's tag.
- An untagged draw costs the fade arithmetic and one fetch of a 1x1 level (0.1 ms on the 4K test
  frame below).
- `hex_mode` on the patch (or `NXR_HEX_FORCE_MODE`) forces a mode for every draw of a shader that has
  replacement maps. It is for previews and tests. Do not use it in the recipe: FE3H's G-buffer
  shaders are shared across materials.
- The texture must repeat and the mesh's uv must be continuous. See the first live risk below.

## With parallax

- Hex weight rises from 0 at `NXR_HEX_NEAR` to 1 at `NXR_HEX_FULL` (metres of view depth). The
  patcher sets them to the parallax's `pom_lod` mid and far (6 and 10 m for `env_pbr_p5`): the span
  over which the relief already fades out.
- Nearer than mid: exactly `env_pbr` (full parallax, stock layout, no hex fetches).
- Past far: hex-tiled, no parallax march, and `env_pbr`'s own normal and roughness fetches are
  skipped (`if (nxr_hx.w < 1.0)` guards).
- Between: parallax is at its fewest layers; the two layouts cross-fade by height (the higher
  surface of the two shows), which reads as whole stones of one or the other rather than a double
  exposure.
- The march never runs through the hexagons. It would cost three height fetches per step.
- Hex also fades out where one repeat's long side falls from 14 to 6 pixels on screen (from about
  640 m for a 3 m tile at 4K), where the tile is its own average colour.

## Proof

Build and run (outputs are game-derived: write them outside the repository):

```
clang -O1 -fobjc-arc -o <scratch>/hextile_preview core/shaders/preview/hextile_preview.m \
  -framework Metal -framework Foundation -framework ImageIO -framework CoreGraphics
C=~/games/FE3H-nxnative/010055D009F78000-work/nxremix/pbr-cache-p5
<scratch>/hextile_preview core/shaders $C 429e52d5b770946b <scratch>/cob_std.png hex=0
<scratch>/hextile_preview core/shaders $C 429e52d5b770946b <scratch>/cob_hex.png hex=1
<scratch>/hextile_preview core/shaders $C 429e52d5b770946b <scratch>/cob_dbg.png hex=1 view=1 NXR_HEX_DEBUG=1
<scratch>/hextile_preview core/shaders $C 010d82eaf8758958 <scratch>/dirt_hex.png hex=1 tile=4
<scratch>/hextile_preview core/shaders synth x <scratch>/syn.png split=1 mode=2 view=2 near=0 full=0.01 pom=0
<scratch>/hextile_preview core/shaders $C 429e52d5b770946b <scratch>/b.png bench=120 hex=1
```

The preview draws a floor to the horizon from a walker's camera (2.2 m up, 40 degree field of view),
at 3840x2160, with the calls the patcher writes, the recipe's Phase 5 parallax settings, the cache's
ASTC maps uploaded as they are, and one sun. `tag=<n>` rewrites the 1x1 level's blue in memory; the
cache is opened read-only and never written.

What I looked at (4K renders, half-size sheets and 1:1 crops):

- Cobbles `429e52d5b770946b`, stock: a clear grid of lighter columns from about 8 m out, turning
  into radial streaks at the horizon. Hex-tiled: no grid at mid distance and no streaks at the
  horizon, same sharpness and colour as stock at 1:1.
- Dirt `010d82eaf8758958`, stock: the dark blotches repeat as a lattice. Hex-tiled: no lattice.
- Hexagon borders: none visible at 1:1 at near, mid or far distance on either texture. The debug
  view shows regular hexagons with soft edges and one colour each.
- Mip filtering: no bright or blurred lines along borders at any distance.
- Normals: on the synthetic bump texture every dome has the same normal gradient as the untiled
  half whichever way its hexagon is turned (the notch on each dome shows the turn).
- Tag gate, by pixel comparison at 1920x1080: untagged and tag 200 match stock (6 pixels off by
  one level); tag 0 and tag 56 match forced modes 2 and 1 exactly; tag 102 matches forced mode 0
  (1,727 pixels off by one level).

GPU time for one frame, M2 Pro, floor covering 83 percent of the frame. Least of 120 frames; medians
were 15 to 35 percent higher and jumpy because other work was using the GPU. Both textures were
timed at 3 m per repeat.

| Case | Cobbles 4K | Dirt 4K | Cobbles 1440p |
| --- | --- | --- | --- |
| `env_pbr` alone | 2.45 ms | 2.32 ms | 1.10 ms |
| `env_pbr_hex`, texture untagged | 2.54 ms | 2.42 ms | |
| `env_pbr_hex`, free rotation | 3.83 ms | 3.70 ms | 1.73 ms |
| `env_pbr_hex`, offset only | 3.74 ms | 3.61 ms | |
| without the small-weight cut (`NXR_HEX_CUT=0.0`) | 5.03 ms | 4.85 ms | |
| without the stock-fetch guards (`skip=0`) | 4.03 ms | 3.91 ms | |

So hex-tiling adds about 1.4 ms at 4K and 0.6 ms at 1440p when nearly the whole frame is tagged
floor past 6 m. A real scene has a fraction of that; I have no live number.

FE3H shaders, in memory, nothing written: the Phase 5 `env_pbr_p5` patch with the patcher swapped
for `env_pbr_hex` selects and patches 119 shaders. 96 get the hexagons (the same 96 that get
parallax: 96 albedo hooks, 80 normal, 80 gloss). 23 have no albedo coordinate at the top of the body
and come out identical to `env_pbr_p5`'s text. All 119 compile with `xcrun metal` (29 s, one core).
With the hex lines and the two guards removed, each of the 96 bodies equals `env_pbr_p5`'s.

## Not verified, and what to check live first

1. uv seams. The hexagons do not repeat, so a mesh seam where uv jumps by a whole number of tiles
   (invisible with the stock layout) will show as a line. I could not check FE3H's ground meshes
   offline. Check the Marketplace and the Stable with `NXR_HEX_DEBUG=1` first: a seam shows as
   hexagons cut by a straight edge. If seams are common, the fallback is a lattice keyed on world
   position with offset-only or quarter-turn modes (those survive whole-tile jumps); that is not
   built.
2. The cross-fade band (6 to 10 m) in motion. It is clean in stills. No temporal check was possible.
3. The game's own normal map is dropped where hex is fully on (it belongs to the stock layout). If a
   floor's stock normal map carries large shapes the replacement lacks, it will look flatter past
   10 m.
4. Other textures on the albedo's uv (a specular map's metalness channel, occlusion) keep the stock
   layout. The report's `hex_stock_layout_textures` counts the ones it can see; it was 0 across
   FE3H's 96.
5. Shell grass: the hex albedo line is placed ahead of `nxr_grass_albedo`, and the fixture compiles,
   but `env_pbr_grass` with hex has not been run on the real shaders.
6. Square paving (`2ed3eb22368d20f0`): offset-only and quarter-turn modes remove the grid but break
   the straight rows of blocks at hexagon borders. It reads as rougher paving. I would tag only
   cobbles and dirt first. Snapping offsets to the paver pitch would fix it and needs a per-texture
   pitch.

## To switch it on (for the lead; none of this is done)

1. Register the patcher: one line at the bottom of `core/shader_patcher/patchers.py`,
   `from . import hextile  # noqa: E402,F401`. Until then only code that imports
   `core.shader_patcher.hextile` sees it (the tests do).
2. Recipe: copy the `env_pbr_p5` entry in `shader_patches.json` with `"id": "env_pbr_hex"`,
   `"patcher": "env_pbr_hex"`. Optional params: `hex_range` [near, full] in metres, `hex_scale`;
   any `NXR_HEX_*` define. Use it instead of `env_pbr_p5`, never with it (the patcher refuses).
3. Asset builder: write the tag into the 1x1 level's blue of `{hash}_normal.ktx2` for the hashes a
   rule names, for example `hex: free` on `429e52d5b770946b` and `010d82eaf8758958` in
   `texture_rules.yaml`. The preview's `tag=` option does the same in memory, so a tagged cache can
   be judged offline before the game is started.
4. Tunables worth trying live: `NXR_HEX_SCALE` (fewer, larger hexagons for textures with large
   features), `NXR_HEX_EXP` (border sharpness), `NXR_HEX_HEIGHT` (0 for a plain blend),
   `hex_range`.

## Tests

`python3 -m unittest core.tests.test_hextile` (24 tests, about 5 s with the Metal compiler and the
FE3H build present):

- Geometry, through a Python mirror whose constants are read from the `.metal` file: barycentrics,
  equilateral lattice, no step across a triangle edge, continuous cut weights, integer hash, the
  three modes, gradients, normal orientation. The equilateral test caught a wrong skew in my first
  version (lozenges, not hexagons); the pictures above are from the fixed one.
- Contract: tag values, every fetch has explicit derivatives, the gate comes before any sample.
- Patcher on fixtures: hook placement, stock statements untouched, equal to `env_pbr` once the hex
  lines are removed, range from `pom_lod`, all-or-nothing, no parallax, shell grass order.
- Compile: 15 patched fixture variants and the module alone.
- FE3H: coverage counts above, additions only, four shaders compiled.
