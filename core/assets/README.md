# Asset factory

Local texture remastering for any nxnative game: classify dumped textures, upscale them by class,
synthesize normal and roughness maps for world surfaces, and pack everything as mipmapped KTX2
overrides keyed by texture hash. It runs on Apple Silicon with free, local tools only: no API
calls, no accounts, no keys.

```
nvn_mtl dump ({hash}.png)
   -> contact_sheet.py   25 textures per 1024x1024 labeled sheet + sheets.json
   -> classify_mlx.py    local MLX VLM -> texture_rules.yaml (hash -> class)
   -> build_pbr_cache.py upscale, PBR maps, mips, ASTC/BC7 -> {hash}_{albedo,normal,rough}.ktx2
nvn_mtl override dir (DM_TEX_OVERRIDE_DIR)
```

## Setup

```sh
core/assets/setup_venv.sh --test          # venv in core/assets/.venv (git-ignored), runs the tests
core/assets/setup_venv.sh --models        # also fetch Real-ESRGAN weights (85 MB, once)
core/assets/setup_venv.sh --minimal       # no torch/mlx: tests and the Lanczos path only
```

Python 3.12, pinned in `requirements.txt` (core) and `requirements-ml.txt` (torch, mlx,
mlx-vlm). `NXREMIX_ASSET_VENV` moves the venv; `NXREMIX_MODELS` moves the ESRGAN weights (default
`~/.cache/nxremix/models`). The VLM downloads itself into the Hugging Face cache on first use.

## Run

Game-derived output (sheets, caches) goes in the game's work folder. The tools refuse to write it
inside this repo.

```sh
W=~/games/FE3H-nxnative/010055D009F78000-work/nxremix
PY="core/assets/.venv/bin/python -I"

$PY core/assets/contact_sheet.py  $W/texdump $W/sheets
$PY core/assets/classify_mlx.py   $W/sheets          # writes recipes/fire-emblem-three-houses/texture_rules.yaml
$PY core/assets/build_pbr_cache.py $W/texdump recipes/fire-emblem-three-houses/texture_rules.yaml $W/texcache
```

Useful flags: `classify_mlx.py --backend heuristic` (no model), `--model <mlx-community repo>`;
`build_pbr_cache.py --profile astc|bc7|rgba8`, `--scale 4`, `--max-size 4096`,
`--upscaler auto|esrgan|lanczos`, `--pbr-mode sobel|learned`, `--download`, `--device cpu`,
`--only ENV_PBR`, `--force`.

The dump's `manifest.tsv` is read when present: a texture whose source is not sRGB gets a UNORM
albedo with mips filtered in stored values, and textures in one- or two-channel, signed or float
formats (BC4, BC5, RG8, R16F, BC6H, ...) are left alone, because their dump PNG is not the texture
(red-only, red-green or clamped). A rule with `force: true` processes one anyway.

`build_pbr_cache.py` is incremental: it rebuilds a texture only when its PNG, its rule or the
settings change, and records everything in `cache_manifest.json`.

Running the VLM and ESRGAN uses the GPU. Check that no timed benchmark is running first.

## Texture classes

| Class | What | Processing | Outputs |
|---|---|---|---|
| `UI_FONT` | text, glyph atlases, icons, menus | Lanczos on premultiplied color; hard alpha edges stay hard, soft alpha stays soft. No network. | albedo |
| `ANIME_CHAR` | skin, faces, hair, clothes, crests | Real-ESRGAN `x4plus_anime_6B`, then locked to the source | albedo |
| `ENV_PBR` | stone, wood, plaster, ground, props | Real-ESRGAN `x4plus` with wrap-around context, histogram-locked to the source palette, locked to the source; normal + roughness synthesized | albedo, normal, rough |
| `SKYBOX` | sky, clouds, horizon gradients | Lanczos (GAN noise looks wrong in smooth skies), locked to the source | albedo |

**The lock.** Every upscaled albedo, box-averaged back down to the source size, equals the source
to within 1/255 (measured: max 0.72/255 on the synthetic character, 0.13/255 on stone). The
upscaler can add detail between source pixels but cannot move a color, shift a line, or redraw a
face or crest. Done by iterative back-projection plus an exact per-block correction.

**Real-ESRGAN** is a GAN upscaler (BSD-3), not diffusion: it restores edges and texture but does not
invent objects. The network is defined in `esrgan.py` so the official weights load directly,
without the basicsr package. Tiled, so 4K outputs fit in memory.

**Normal and roughness** come from a height field, by one of two modes:

- `sobel` (default, `pbr.py`): height is the albedo's luminance with large-scale baked shading
  removed. Fast and deterministic, but it sees edges, not shapes: painted highlights and grain
  become bumps and stone faces stay flat.
- `learned` (`pbr_learned.py`): Depth Anything V2 Small (24.8M parameters, 95 MB, Apache-2.0)
  on MPS estimates depth, which gives each stone or brick a rounded body and the mortar real depth.
  The texture is wrap-padded before the model sees it, the camera tilt the model imagines is
  removed (best-fit plane plus low frequencies), and the result is made exactly periodic (Moisan's
  periodic plus smooth decomposition), so tiling textures still tile. Height = 0.7 learned + 0.3
  luminance detail. If the model cannot load (not cached and no `--download`), the build says so
  once and uses `sobel`; each output records which mode made it (`NXRemix.pbr`).

Normals are multi-scale gradients of the height; roughness is a rough base with crevices rougher
and raised, bright areas glossier. All filtering wraps (FFT).

**Height** for parallax occlusion mapping is the same field, smoothed by about one source texel and
stretched from its 1st..99th percentile to 0..0.97, in the normal map's alpha (`pbr.height_unorm`).
`env_pbr_sample.metal` marches a ray through it. A texture with no relief keeps alpha 1.0, which the
shader reads as "no height map" and leaves alone; `--no-height` or a rule's `height: false` does the
same on purpose. The shader's test reads the map's smallest mip level, not the texel under the
pixel: measured on the synthetic cobblestone, ASTC 4x4 moves single height texels by up to 62 levels
and BC7 by up to 93 (mean 4 to 8), and some decode to 255, while the 1x1 level holds the map's
average (123 and 148 there, against 255 for a map without height). Sharing
the block with the height also costs the normal some accuracy: mean xy error 3.3 to 4.9 levels
without height, 4.0 to 7.0 with it (ASTC 4x4, same textures).

Rules entries can carry per-texture keys: `skip: true`, `scale: N`, `normal_strength: F`,
`rough_base: F`, `height: false`. Mark an entry `source: manual` and reclassification keeps it.

## Override contract (checked against Track 3)

Source: nxnative worktree `nxremix-hooks`, `docs/nxremix_hooks_proposal.md` and the loader
`dm/gfx/nvn/nvn_remix.inc` (`nxr_ktx2_load`, `nxr_vk_format`). `tests/test_contract.py` mirrors the
loader's acceptance checks and runs them on every file the pipeline writes.

**Input.** `{hash}.png`: level 0 as 8-bit RGBA, straight alpha, holding the stored values (an sRGB
texture's sRGB-encoded bytes). `hash` = XXH64 (seed 0) of level 0, layer 0 in the texture's own
format (deswizzled, compressed blocks as stored), 16 lowercase hex digits. Not a hash of the PNG,
so the factory never recomputes it: it carries the file stem through. `manifest.tsv` beside the
PNGs: `hash width height levels nvn_format(hex) metal_format(decimal) srgb`, appended across runs.

**Output.** One flat folder:

| File | When | Content |
|---|---|---|
| `{hash}_albedo.ktx2` | every classified texture | sRGB color + straight alpha |
| `{hash}_normal.ktx2` | `ENV_PBR` | fragment texture slot 2. Tangent-space normal, RGB = n * 0.5 + 0.5, OpenGL convention (+Y up / green up). A = height for parallax occlusion mapping: 1 is the top of the surface, lower is deeper, stored in 0..0.97. A = 1 everywhere means no height (a flat texture, `--no-height`, and every map written before this channel); the host's stand-in is 1x1 with A = 0 |
| `{hash}_rough.ktx2` | `ENV_PBR` | fragment texture slot 3. Roughness in R (0 smooth, 1 rough), A = 1 |

Size: source x scale (default 4, capped so no side exceeds 4096). Every file carries a full mip
chain to 1x1 (Vulkan rule: each level is max(1, floor(previous / 2))).

**Formats** (KTX2 `vkFormat`, what the loader maps to `MTLPixelFormat`):

| Profile | albedo | normal | rough |
|---|---|---|---|
| `astc` (default) | 158 `ASTC_4x4_SRGB` | 157 `ASTC_4x4_UNORM` | 157 `ASTC_4x4_UNORM` (value in R, G, B) |
| `bc7` | 146 `BC7_SRGB` | 145 `BC7_UNORM` | 139 `BC4_UNORM` |
| `rgba8` | 43 `R8G8B8A8_SRGB` | 37 `R8G8B8A8_UNORM` | 37 `R8G8B8A8_UNORM` (value in R, G, B) |

All are in the loader's accepted list (37, 43, 131-141, 145, 146, 157-184). `R8_UNORM` is not,
which is why raw roughness is RGBA8. An albedo whose source is not sRGB (`srgb` 0 in the dump
manifest) uses the UNORM twin (37, 145, 157); the loader takes sRGB decoding from the game's own
view either way. `--astc-block 6x6` or `8x8` shrinks albedo (vkFormat 166 / 172 for sRGB); normal
and roughness stay 4x4. ASTC is native on every Apple GPU; BC7/BC4 on Apple Silicon Macs.

**Interop samples.** `ktx2_interop.py [dir]` (default `/tmp/nxremix_ktx2_interop`) writes one
albedo/normal/roughness set per profile, 304x176 with all 9 levels, plus `expected.tsv` with each
level's offset, length and decoded corner texels, so the C loader can be tested with no game.

**KTX2 layout.** 2D, one layer, one face, no supercompression. Level data stored smallest first,
each level aligned to lcm(block bytes, 4). One basic DFD block. Key/value data: `KTXorientation=rd`,
`KTXwriter`, and `NXRemix.source` (the hash), `NXRemix.class`, `NXRemix.role`, plus
`NXRemix.normal=tangent,opengl+y` on normal maps. Writes are atomic (temp file + rename), so a
running game never reads half a file.

## Hero materials (`hero.py`, `lit_preview.py`)

For the few surfaces that dominate a scene, `hero.py` builds candidate PBR sets beside the cache,
one override folder per variant (`<out>/crafted/`, `<out>/cc0/`), same file contract and sizes as
`build_pbr_cache.py`, plus `hero_manifest.json` (settings, seam ratios, CC0 source and licence).
Merge chosen files into a copy of the cache to A/B them live. To ship crafted, give the texture's
rule `hero: crafted` (plus any crafted keys) in texture_rules.yaml: `build_pbr_cache.py` then builds
it through the same pipeline in a normal incremental build.

```sh
R=recipes/fire-emblem-three-houses
$PY core/assets/hero.py fetch   $R/hero_materials.yaml $W/cc0          # CC0 maps, never into the repo
$PY core/assets/hero.py build   $W/texdump_scene $R/hero_materials.yaml $W/pbr-hero --variant crafted --rules $R/texture_rules.yaml
$PY core/assets/hero.py build   $W/texdump_scene $R/hero_materials.yaml $W/pbr-hero --variant cc0 --cc0-dir $W/cc0
$PY core/assets/hero.py preview $W/texdump_scene $W/pbr-hero $W/report/hero --cache $W/pbr-cache
```

- `crafted`: the game's own texture. ESRGAN albedo locked to the source, colour speckle smoothed
  (luminance kept), light AO bake, optional luminance-only micro grain. Height from Depth Anything at
  518 and about 1036 px, each run four times on half-tile-shifted wrap-padded copies blended with
  sin^2/cos^2 weights (now in `pbr_learned.learned_height`, shared by every learned texture: the
  model's view-centred bowl used to become a ridge along the tile border, height alpha about 0.8 at
  the border against 0.34 mean on the cobbles), plus luminance detail and a fine band, with relief
  broader than 16 source texels removed. Wood can smear fine relief along the grain (`grain_dir`).
  Roughness: tops smooth, crevices and grime rough, stretched to `[rough_lo, rough_hi]`.
- `cc0`: a CC0 material (Poly Haven) tiled `cc0_repeat` times, histogram-matched to the game
  albedo, each detail octave's strength matched to the game's upscale, the game's low frequencies
  put back. The recipe names the source, author, URL and licence; no pixels.
- `lit_preview.py`: sun at 35 degrees, GGX, height-field shadows and AO, 2x2 tiles slanted and top
  down, a 1:1 crop where four tiles meet, and the maps. Same exposure for every column.
- `hybrid2k`: the crafted set with a CC0 material's real micro-surface laid into it (`hybrid: {cc0: key}`
  in hero_materials.yaml). Only detail finer than about two source texels comes from the CC0 maps, so
  its layout never shows; it replaces the crafted height's finest band (the upscaler's speckle, which
  lights as pits) and adds the CC0 normal map's fine slopes, full on faces, less in joints. Plus chipped
  rims, joints squeezed to shallow beds, a luminance-only grain of a few percent, an AO bake with a
  floor (joints keep their colour) and dry roughness (0.52..0.92). Built from the rule's crafted keys.
- `hero.py ab A B report --hash ...`: two override folders side by side under a warm low sun (`WARM_SUN`,
  `COOL_SKY`): mid and near slants at 22 degrees, a grazing view with a 10 degree sun against the
  camera (wet or plastic roughness shows as a bright sheet there), the 1:1 tile corner, the maps.
- `hero.py merge <cache> <new> --set HASH FOLDER ...`: a new override folder for a live A/B: the cache's
  KTX2 files hard-linked (the factory writes atomically, so neither folder's rebuild can edit the
  other), `cache_manifest.json` and `grass.tsv` copied (tools rewrite those in place), the chosen
  hashes' three files copied from their set. The base cache is never written.

## Legal split

Contact sheets, dumps and caches are game-derived and stay in the work folder; the tools refuse
repo paths for them, and `.gitignore` blocks `*.png` and `*.ktx2`. `texture_rules.yaml` holds
hashes and class names only, no pixels, and is the shareable part. The recipes folder is
`recipes/fire-emblem-three-houses/`, the default here (`--out` changes it).

## Tests

```sh
cd core/assets && .venv/bin/python -m pytest -q tests
```

All synthetic: procedurally drawn glyphs, cel-shaded character art, tiling cobblestone and a sky
gradient, named by xxHash64 like real dumps. They cover KTX2 layout against the spec (header, DFD,
alignment, level order) with decoding through an independent decoder (`texture2ddecoder`), mip
filtering, contact sheet layout and determinism, VLM answer parsing and rules merging, the
heuristic classifier, the source lock, UI alpha handling, tiling, normal direction and roughness,
the height channel through every normal format and every mip level (and alpha 255 for maps without one),
ESRGAN tiling and checkpoint key layout (random weights; real weights only if cached), the
learned PBR plumbing with a stand-in depth function plus its fallback (the real model only if
cached), Track 3's loader checks on every output and the interop set, `manifest.tsv` handling, and
the full pipeline in every profile including incremental rebuilds and the `python -I` CLIs. No game files,
no network, no GPU required.

## Not done yet

- The VLM has not been run on real FE3H contact sheets (none exist yet: Track 1 owns the game,
  Track 3 owns the dump hook). The prompt and the default model
  (`mlx-community/Qwen2.5-VL-7B-Instruct-4bit`, about 5 GB) need a first real pass and a look at
  its accuracy against hand labels.
- The learned PBR mode has only been looked at on synthetic stone and brick; it needs a look on
  real FE3H world textures. It runs on CPU as well as MPS; MPS timing on 2K textures is not measured.
- BC7 comes from etcpak's encoder (fast, decent quality); ASTC is the better path on Mac.
- No supercompression (zstd) in KTX2; files are larger than they could be on disk.
