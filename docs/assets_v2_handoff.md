# Asset factory v2: PBR quality gates and the hero importer (handoff, 2026-11-27)

Offline track, branch `worktree-assets-qa`. Nothing here started the game, used the GPU or a model, or wrote to
`texture_rules.yaml`, `MORNING_BRIEF.md` or any cache. All measurements below are from files already on disk, read only.

## What was added

| file | what it is |
|---|---|
| `core/assets/pbr_qa.py` | Deterministic gates (NumPy + Pillow): data-map guard, wrap seam and repetition scores, CIELAB palette drift, a cache audit. Library and CLI. |
| `tools/import_hero.py` | One command from a raw generated image to a hero set: border and watermark guard, exact sizing, seamless wrap, palette lock, maps through `hero.py` (tiling) or a non-wrapping route (prop), KTX2, QA report. |
| `core/assets/tests/test_pbr_qa_and_import.py` | 48 tests, all on images drawn in the test. |
| `docs/assets_v2_handoff.md` | This file. |

Tests: `cd core/assets && .venv/bin/python -I -m pytest -q tests` gives 191 passed in 17 s (143 before, 48 new). This
worktree has no `.venv`; the runs here used the main checkout's (`~/dev/nx-remix/core/assets/.venv/bin/python -I`).

Every threshold is in `pbr_qa.GATES`. Scratch output from the runs below is in `<work>/assets_v2/` (contact sheets,
JSON, test imports); it can be deleted.

## 1. Data-map guard

`pbr_qa.data_map_guard(rgba)` names what a texture is from its pixels, before any VLM:

| kind | test | verdict |
|---|---|---|
| `data_format` | dump manifest says one/two-channel, signed or float | block |
| `flat` / `font_atlas` | RGB is one colour (with alpha carrying a picture: font atlas) | block |
| `normal_map` | 85%+ of texels decode (RGB x 2 - 1) to unit length, blue dominant, red/green centred on 0.5 | block |
| `grey_mask` | R = G = B in 85%+ of texels | block |
| `packed_mask` | one or two channels constant while the rest vary, or 20%+ pure saturated primaries | block |
| `alpha_atlas` | transparent regions with soft alpha (UI sheets, effects) | block |
| `alpha_cutout` | transparent regions with hard alpha (foliage, thatch, face cutouts) | review |
| `color` | none of the above | pass |

### Validation against FE3H's dumps

Truth is `texture_rules.yaml`: a texture is "not an albedo" when its rule says `skip: true` or its class is `UI_FONT`.
Two populations: every labelled texture, and the ones the rules class as `ENV_PBR` (the failure this guard is for).

`texdump_scene` (127 textures, hand-reviewed in Phase 2), 4 s on one core:

| population | detections counted | precision | recall | tp / fp / fn / tn |
|---|---|---|---|---|
| all 127 (54 not albedo) | block | 1.000 | 0.907 | 49 / 0 / 5 / 73 |
| all 127 | block or review | 0.912 | 0.963 | 52 / 5 / 2 / 68 |
| ENV_PBR 88 (24 skipped) | block | 1.000 | 0.917 | 22 / 0 / 2 / 64 |
| ENV_PBR 88 | block or review | 0.920 | 0.958 | 23 / 2 / 1 / 62 |

By kind in the scene dump: 5 normal maps, 17 packed masks, 14 grey masks, 2 flat, 1 font atlas, 10 alpha atlases
blocked, every one labelled data. The two misses, which read as ordinary colour: `5617006dc8f8fcf5` (a soft grey-brown
light map) and `9a3a3e1c60486527` (a two-tone red character mask). The five "review on colour" are three face cutouts,
the thatch (`56b0a4aed2bc8e26`) and `6071f9...`: colour textures with hard alpha, which is what `review` means.

All ten scene dumps (461 unique textures, 13 s):

| population | detections counted | precision | recall | tp / fp / fn / tn |
|---|---|---|---|---|
| all 461 (162 not albedo) | block | 0.747 | 0.840 | 136 / 46 / 26 / 253 |
| all 461 | block or review | 0.684 | 0.975 | 158 / 73 / 4 / 226 |
| ENV_PBR 304 (113 skipped) | block | 0.970 | 0.858 | 97 / 3 / 16 / 188 |
| ENV_PBR 304 | block or review | 0.903 | 0.991 | 112 / 12 / 1 / 179 |

The 0.747 is the labels, not the guard. I looked at all 46 "false blocks" on a contact sheet:

- 42 are black/white character masks (face and clothing masks) that the rules class `ANIME_CHAR` without `skip` (36 by
  the VLM, 6 manual). They are data maps; the guard is right. Today they get the anime upscale as if they were colour.
- 1 is a pure green texture classed `SKYBOX` (`173a2f15618bab86`): data.
- 3 are classed `ENV_PBR`, not skipped, and currently built into `pbr-cache-p5` with normal and roughness maps:
  `2809214b87e1a2b4` (grey pattern), `89f89d1a0ec8334f` (flame sprite sheet), `d19aacc8911c12b8` (a 2048 map that
  is 96% transparent). The first two are clearly not surfaces; the third is worth a look.

Counting those 43 as data, block precision over all 461 is about 0.98. Of the 26 positives not blocked, 22 are hard
cutouts sent to `review` (13 labelled "cutout or mask"), 2 are the scene misses above, and 2 are clothing atlases the
VLM labelled `UI_FONT` (colour textures; the label is wrong).

Suggested rule edits (not made; the rules file was off limits): `skip: true` for the three `ENV_PBR` hashes above, and
a decision on the 42 character masks.

## 2. Wrap seam and repetition

`seam_score`: mean CIELAB dE between the last and first line of each axis (left/right, top/bottom), divided by the
median of the same step between neighbouring interior lines. About 1 for a texture that tiles. An axis fails above 2.0x
and 2.5 dE.

Measured on FE3H stock, this could not be an absolute gate: of the 64 unskipped `ENV_PBR` textures in the scene dump,
41 fail it on at least one axis, because they are wall strips (tile sideways only), panels and atlases, or
have a mortar joint on the tile border. So with the stock texture given, each axis is judged against the stock's own
ratio: limit `max(2.0, 1.5 x stock)`, and an axis where the stock is above 4.0x is not judged at all. Both are compared
at the stock's size, because the ratio changes with resolution (an upscale has smaller neighbour steps).

`repetition_score` (image averaged to 256 px first, so it is resolution independent):

- `macro_dE`: RMS CIELAB distance from the mean colour after a low-pass at 4 cycles per tile. This is what is left at mid
  distance once the mips remove stones and grain, and it repeats with the tile. Gate: `1.35 x stock + 1.0`, or 7.0
  with no stock.
- `ac_peak`, `ac_period`: highest side peak of the L* autocorrelation (by FFT) and its lag. Near 1 when a tile contains
  shifted copies of itself. Gate: stock + 0.20, or 0.80 with no stock.

What the real data says:

- `pbr-cache-p4` (191 `ENV_PBR` albedos, faithful ESRGAN upscales of the stock): the seam, repetition and drift gates
  raise **0 false alarms on 188**; the only 3 failures are the three mis-ruled data textures listed above.
- The Marketplace cobbles (`429e52d5b770946b`) **repeat inside the stock tile**: autocorrelation 0.90 at lag (0.5, 0.5).
  The game's 512 texture is a 256 pattern four times, so its visible period is half of what the tile size suggests.
  `tiling_gate` reports this as a note. A sharper replacement that keeps this layout makes the grid easier to see; fixing
  it needs a new layout, not a better copy. Three of the 25 Nano targets have this property.
- The Nano images keep the stock's layout (they were generated from it): raw, `macro_dE` is within 10% of the stock's
  on 20 of 25 (range 0.86x to 1.30x) and the autocorrelation peak within 0.03 on all. None fails the repetition gate
  after import. So **the mid-distance gate has not been tested against a real bad case**; it is covered by synthetic
  tests (a stained tile, a tile made of copies) only.

## 3. Palette and contrast drift

`palette_drift(candidate, stock)`, both at the stock's size, in CIELAB:

| measure | gate | catches |
|---|---|---|
| mean L* shift | 6.0 | bleached / darkened |
| 5th / 95th percentile L* shift towards the middle | 2.5 | lifted shadows, dulled highlights (pale with the mean unchanged) |
| mean (a*, b*) shift | 5.0 | colour cast |
| L* spread ratio | 0.85 to 1.50 | flat / harsh |
| chroma ratio | 0.65 to 1.60 | desaturated / oversaturated |
| Laplacian variance ratio | at least 0.30 | over-smoothed |

Calibration used the five sets Phase 4 and 5 judged by eye in the game, in `pbr-cache-nano` and `pbr-cache-v5`:

| texture | by eye (docs/phase4.md, phase5.md) | nano cache | v5 cache |
|---|---|---|---|
| `429e52...` Marketplace cobbles | worse: paler, flatter; v5 reverted to p4 | FAIL: shadows +5.1 L*, spread 0.83 | FAIL: shadows +3.9 |
| `2ed3eb...` Marketplace paving | worse: pale tops; v5 smoother, reverted | FAIL: spread 0.82, sharpness 0.26 | FAIL: highlights -3.2, sharpness 0.29 |
| `010d82...` Stable dirt | nano loses fine grain; v5 kept | PASS (sharpness 0.42) **miss** | PASS |
| `0b1fa6...` rubble wall | better | PASS | PASS |
| `7abe3f...` Greenhouse flagstones | better | PASS | PASS |

Nine of ten agree. The miss is real: the dirt's lost grain measures 0.42 on sharpness and the flagstones, judged
better, measure 0.38. Against a BC1 stock the Laplacian is partly block noise, so a clean replacement always scores 0.4
to 0.6 and the gate can only sit low (0.30), where it catches heavy smoothing only. The useful finding is the other
direction: the "bleached" Nano sets did not move in mean L* at all (+0.2). What moved is the dark end, the joints
lifting by 3 to 5 L*. That is why there is a shadow gate and not only a mean gate.

Whole-cache audit (`pbr_qa.py audit`, 191 `ENV_PBR` albedos each, about 40 s):

| cache | fail | of which |
|---|---|---|
| `pbr-cache-p4` | 3 | the 3 mis-ruled data textures |
| `pbr-cache-nano` | 16 | 3 data + 13 Nano sets |
| `pbr-cache-v5` | 10 | 3 data + 7 Nano sets |
| `pbr-cache-p5` (shipping) | 8 | 3 data + 5 Nano sets |

The five flagged sets in the shipping cache, none judged by eye here: `d71b22b0d0a56a32` mossy brick (highlights -4.2,
spread 0.85), `424d55dea3be0022`, `63df566c654c3c5e`, `c596ac0d667eead2` polished marble (sharpness 0.24, 0.17, 0.27),
`3d98a6aa85297422` marble (shadows +2.6, just over). Marble is smooth by nature, so those may be fine; the brick is the
one to look at first.

Limits to keep in mind: the thresholds come from five judged textures; the sharpness gate is weak; none of this sees
lighting, so "pale tops" that come from roughness or normals are out of reach.

## 4. `tools/import_hero.py`

```
python3 tools/import_hero.py --input <dir or image> --hash <16 hex> --mode tiling|prop [--match-palette [0..1]]
```

Steps, in order (the file's header has the detail):

1. **Border guard**: flat white or black frame lines trimmed.
2. **Watermark guard**: looks for the Gemini web sparkle where it sits (bottom right, equally far from both edges) by
   template correlation on min(R, G, B), with the other three corners as control. Default: inpaint from a matching patch
   nearby, then search again to confirm. `--watermark crop|flag|off` for the alternatives. The report always shows the
   input's bottom-right corner.
3. **Size**: stock aspect and power-of-two sizes, exactly: stock x a power-of-two scale, at most `--scale` (4),
   `--max-size` (2048) and the input's own resolution. Wrong aspect: centre crop (tiling) or stretch (prop), reported.
4. **Seamless wrap** (tiling): the periodic component (Moisan) on the edge pairs that fail the seam gate; an edge pair
   the stock never tiled on is left alone.
5. **Palette lock** (`--match-palette`): one monotone L* tone curve plus an a*/b* mean and spread shift towards the stock,
   measured at the stock's size. Without a number it is as soft as passes (0.75, then 0.9, then 1.0).
6. **Maps**: `tiling` goes through `hero.make_crafted` on the imported albedo (micro grain, cavity AO bake, height in the
   normal's alpha, contrast roughness; luminance height, no depth model) with the texture's own crafted keys from
   `texture_rules.yaml`. `prop` uses `pbr.py` on a mirror-padded copy so nothing wraps across the edges, adds no grain
   or AO, keeps the stock alpha, and writes normal alpha 1.0 ("no height"), so the shader does no parallax.
7. **QA**: `pbr_qa.check` on the result, a side-by-side PNG and `qa/index.html`.

Output in `--out` (default `<work>/import_hero/<hash>/`, refused inside the repo): `{hash}_albedo|normal|rough.ktx2`
(same contract as `hero.py`), `png/` copies, `qa/{hash}.png`, `qa/index.html`, `import_manifest.json`. Exit 0 when every
import passes, 1 when a gate fails (files are still written; `--no-gate` returns 0). A stock texture the guard blocks is
refused before anything is written (`--force` overrides).

### Examples

```
PY="core/assets/.venv/bin/python -I"
W=~/games/FE3H-nxnative/010055D009F78000-work/nxremix

# One tiling surface, palette locked to the stock
$PY tools/import_hero.py --input ~/Downloads/stone_wall.png --hash dfb61fb5d826aa63 --mode tiling --match-palette

# A folder of <hash>_<name>.png|jpg files, report only (no KTX2), all into one folder
$PY tools/import_hero.py --input $W/nano_candidates/after --mode tiling --match-palette --no-ktx2 --out $W/import_hero/batch

# A unique prop (bulletin board, chalkboard, banner, stained glass): no wrap, no parallax
$PY tools/import_hero.py --input ~/Downloads/chalkboard.png --hash <hash> --mode prop --match-palette 0.9

# Try it live later: a new override folder with this set over the shipping cache (hard links; the cache is not written)
$PY core/assets/hero.py merge $W/pbr-cache-p5 $W/pbr-cache-import --set dfb61fb5d826aa63 $W/import_hero/dfb61fb5d826aa63

# The gates on their own
$PY core/assets/pbr_qa.py guard $W/texdump_scene --rules recipes/fire-emblem-three-houses/texture_rules.yaml --list
$PY core/assets/pbr_qa.py check candidate.png --stock $W/texdump_scene/429e52d5b770946b.png --mode tiling
$PY core/assets/pbr_qa.py audit $W/pbr-cache-p5 $W/texdump_monastery --rules recipes/fire-emblem-three-houses/texture_rules.yaml
```

### Validation on real files

The 25 raw Nano outputs in `<work>/nano_candidates/after` (2048 px JPEG), each imported as `tiling` against its stock
texture, PNG only, one core:

| run | pass | fail | time each |
|---|---|---|---|
| no palette lock | 16 | 9 (7 dulled highlights, 4 lifted shadows, 2 flat, 2 over-smoothed, 1 bleached, 1 colour cast) | 3.8 s |
| `--match-palette` | 23 | 2 (both over-smoothed marble: `424d55...` 0.28, `63df56...` 0.24) | 4.6 s |

The lock settled at 0.75 for 23 and went to 1.0 for 2. Four inputs needed the seamless step; all 25 pass the seam gate
afterwards. The lock cannot add detail, so the two smooth marbles still fail, as they should. With ASTC packing a 2048
set takes about 10 s.

Prop mode has no real generated input on disk yet. As a stand-in, the shipped upscales of two atlas textures
(`25c751e09c72f29f` with the stained glass, `2292842a14ebd23a`) were imported as props: both pass, normal alpha 255
everywhere, about 7 s each with ASTC.

Watermark guard. **No file with a real Gemini web mark was available**: the 25 Nano outputs carry none. Measured
instead with a sparkle drawn by separate code (an astroid, 4.7% of the width, 3.1% from the edges) composited onto the 25
real images:

| | result |
|---|---|
| clean Nano outputs flagged | 0 of 25 |
| stock dump textures (256 px and up) flagged | 5 of 461 |
| mark at 70% opacity found | 24 of 25 |
| mark at 50% | 23 of 25 |
| mark at 35% | 21 of 25 |
| mark at 25% | 15 of 25 |
| found marks whose box covers the sparkle | all |
| still detected after inpainting (50%) | 0 of 23 |
| brightness lift inside the mark, before / after inpainting | 19.8 / 5.2 (8-bit) |

So a faint mark on a busy texture can be missed, which is why the report shows the corner every time. The mark's
position and size are from memory of how the web app places it (48 px, 32 px in, doubled above 1024); check the first
real one against the report.

## Not done, and next steps

- Nothing was run in the game and nothing was merged into a cache. Every import above is a candidate folder.
- The guard is not wired into `classify_mlx.py` or `build_pbr_cache.py` (only new modules were allowed). The natural
  hook: run `data_map_guard` before the VLM and write `skip: true, note: <kind>` for block verdicts.
- The rule edits in section 1 (three `ENV_PBR` hashes, 42 character masks).
- Look at `d71b22b0d0a56a32` in the shipping cache.
- When real Gemini web images arrive (bulletin board, chalkboard, banners, stained glass, stone walls): import one with a
  mark and confirm the detector on it; retune `WATERMARK` in `import_hero.py` if its geometry is off.
- A better sharpness measure than the Laplacian against a BC1 stock, if lost grain keeps getting through.
