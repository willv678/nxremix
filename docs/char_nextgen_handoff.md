# Character next-gen handoff: skin scatter, hair band, metal glint (offline track, 2026-11-27)

Branch `worktree-char-nextgen`. Everything here was done offline: FE3H was never launched, nothing was written to the
work folder or the build folder, and `game.json`, `MORNING_BRIEF.md` and `docs/phase5.md` are untouched. No shader set
uses the new patches yet. The first live session has a short list of things to confirm (section 6) before it should.

New files only:

| file | what |
|---|---|
| `core/shaders/char_nextgen.metal` | the module: `nxr_ng_ramp`, `nxr_ng_finish`, `nxr_ng_classify` |
| `core/shader_patcher/char_nextgen.py` | patchers `char_nextgen` and `char_tag` (registered when the module is imported) |
| `core/shader_patcher/char_nextgen_verify.py` | patches every selected FE3H shader and compiles each one, warnings fatal |
| `recipes/fire-emblem-three-houses/char_nextgen_patches.json` | the four proposed patches, in `shader_patches.json`'s shape |
| `core/shaders/preview/char_preview.m` | Metal preview: synthetic spheres, three lightings, on/off, 4K timing |
| `core/tests/test_char_nextgen.py` | 29 tests |

## 1. How FE3H tells character materials apart

Read from the engine reflection of every CHAR_CEL pixel shader (293) and the translated MSL of the ones the Stable
pass dump draws. The engine's own names are quoted; nothing from a shader body is stored in the repository.

**Path.** In the monastery every character is drawn into the G-buffer (134 shaders, technique `PBB-..Gb..`) and one
full-screen shader resolves them all: `094a2d11253f126c`, `PBDS-CllHfIra6lnIriaLpvOfSgb`, one draw a frame. The 130
forward variants (`PBB-..Cll..Hf..`) carry the same lighting in the material shader; the dump shows two of them
(36 and 4 draws). 127 shaders sample the ramp (`sRamp`): 9 deferred and 118 forward. That is the set `char_npr`
patches, and "all 127" below.

**The ramp.** One 2D texture, one rgb sample a shader. u is the lighting term after `rampCoordScaler` / `rampCoordBias`
/ `rampCoordRange`; v is `(rampIndex - 0.5) / rampTexHeight`: one row for each material. The sample is multiplied by
the lit albedo, then fogged. `rampIndex` is a per-material uniform; in the G-buffer path it rides in target 2.

**Character G-buffer** (three targets; formats from the pass dump):

| target | format | x | y | z | w |
|---|---|---|---|---|---|
| 0 | RGBA8 sRGB | albedo | albedo | albedo | constant 0 (the world's metalness) |
| 1 | RGB10A2 | normal, octahedral | normal | **constant 0 in all 134 shaders** | shading mode in 2 bits (0 cel; 2/3 in the 8 shaders with emission; computed in 4) |
| 2 | RGBA8 | `sOcc` (1.0 where the material has none) | `mix(1, sLit, fPtn)` | `rampIndex / 255` | `rmIndex / 255` (rim table row) |

The six cel lighting shaders fetch target 1 as `.xyw`: they never read z. That is the one free channel, and it has ten
bits. (The three `Ira6n..Sss` lighting shaders fetch xyz; no dump shows them drawing.)

**What marks each material.** The shader generator's options, visible as technique letters, feature names and
samplers:

| material | marker | what it does in the shader | shaders (G-buffer / forward with ramp) | confidence |
|---|---|---|---|---|
| hair | feature `RampHairHighlight`, sampler `sRampHairHighlight` (`Ira6lnh..`), uniforms `rampHHIndex`, `rampHHLtDir`, `rampHHPkPrms` | a **cube-map array** looked up with a direction built from the normal and `rampHHLtDir`, turned by a 3x3 matrix, layer `rampHHIndex - 1`, times a colour, and it goes into the albedo target: an artist-drawn highlight shape, baked into target 0 | 44 / 44 | high: the engine names it |
| skin | feature `ColorController`, sampler `sCcrMap` (`Ccr`), uniforms `ccrACol`, `ccrMCol` | a two-channel map: x adds `ccrACol`, y multiplies towards `ccrMCol` | 10 / 6 | medium: it is the only material the engine ever combines with `SSSTransmit`, and the Stable draws it 24 times against 61 hair draws; no texture was looked at |
| masked highlight (metal candidate) | feature `RampLightingMask`, sampler `sRampLightingMask` (`Ira6ln..m`), uniforms `rampHLAdj`, `rampHLLtDir` | `pow(max((N.-rampHLLtDir - k) / (1 - k), 0), p)` with the mask's x and y reaching the albedo: the game's own masked highlight | 12 / 12 | medium that it is a specular mask; unknown which meshes use it |
| everything else | none | ramp only | 68 / 56 | |

Also seen: `Ira6lnf` (8 + 8 shaders: no occlusion map, outline disabled; four forward variants replace the ramp with
`sGlossiness` + `sAmbSpc0`, a glossy physically based path). Probably eyes and face parts; left alone. `AlbedoRetouch`
(`alrLtDir`, `alrPrms`: an albedo change driven by a light direction) is a second face candidate; not drawn in the
Stable dump. `sSpMap` appears in four prop-like shaders only.

**What is not there.** No character G-buffer shader writes metalness or gloss (both constant 0), which is why
`char_npr`'s metal specular has been off since Phase 1. No vertex-colour material channel turned up in the shaders
read, but that was not checked across every permutation. Armour that is only painted into the albedo of a plain
material (no lighting mask) cannot be told from cloth by any channel found here.

**Not determined offline.** Which `rampIndex` rows belong to which material (the ramp texture is not among the
texture dumps, and the uniform dumps on disk are the composite's), and what the `sCcrMap` and `sRampLightingMask`
texels look like on a known character. One texture dump of each and one `DM_NVN_CBDUMP_KEY` capture settle all three.

## 2. The shader (`core/shaders/char_nextgen.metal`)

It works on the ramp lookup instead of the finished colour. The game multiplies the lookup by the lit albedo and then
fogs it, so what is added there is tinted by the material, follows exposure, sits under the fog, and never becomes a
second lighting model on top of the cel one. Cloth (all three weights 0) returns the ramp untouched.

1. **Skin terminator.** From the pixel's ramp coordinate the ramp is searched towards its lit end: one tap at the
   reach (0.11), then a five-step bisection for the cel edge. A shadow-side pixel within reach takes a share of the lit
   ramp that falls off with distance to the edge, slowest for red (powers 1.6 / 3.4 / 4.8, kept 1.00 / 0.36 / 0.26):
   crimson at the line, peach behind it. Lit skin and deep shadow are bit-identical. A first version blurred the ramp
   with fixed taps and drew terraces on a hard cel step; the bisection gives a smooth gradient for the same six taps.
2. **Hair band.** Kajiya-Kay with the strand tangent taken as world up laid into the surface, shifted along the
   normal (`NXR_NG_HAIR_SHIFT`, -0.10). `sin(T, H)^200` thresholded between 0.42 and 0.58 is the crisp band; its
   square root, at 8%, a soft under-sheen. The band is kept to the arc facing the light (N.H), off the crown and off
   the silhouette. `NXR_NG_HAIR_JITTER` zigzags the band strand by strand, as drawn anime rings do; it is anchored to
   the world, not the head, so it is 0 until someone watches a head turn.
3. **Metal glint.** GGX over its own peak (roughness 0.48), thresholded between 0.30 and 0.46 into a hard glint, 1.6
   times the lit metal colour, over a broad lobe at 30%. Tinted by the albedo, as a metal's reflection is.
4. **Roll-off** (`nxr_ng_finish`, last statement before the return). Only pixels that received a highlight are
   touched: their brightest channel is rolled from 0.90 towards 1.25, hue kept. That bound sits under `bloom_bright`'s
   1.3, so a band on fair hair with `char_npr_p5`'s rim on top does not start to glow.

Sheen and glint keep 12% in the ramp's shadow end. Every strength is a define; all at 0 gives the picture without the
patch (tested on the GPU).

## 3. Patchers and the proposed patches

`char_nextgen` finds, by structure, in each of the 127 shaders: the single rgb ramp sample (sampler and coordinate
from the same statement); the world normal from the sun's `N * -litDir[0]` chain (the clamped one when there are two);
the eye vector from the three `-P + vEye` statements; the key light as `-litDir[0]`. The material is, in order: the
G-buffer tag read per pixel (deferred), `sRampHairHighlight` present (hair), `sCcrMap` present (skin),
`sRampLightingMask` present (its x as the metal weight). A shader with none is refused unless `passthrough` is set.

`char_tag` makes a character G-buffer shader write `id / 8` (skin 1, hair 2, metal 3) into target 1 z, and refuses
any shader where that channel is not a constant 0. Metal is tagged only where the lighting mask's x is above 0.5.

`recipes/fire-emblem-three-houses/char_nextgen_patches.json`:

| id | selects | patched |
|---|---|---|
| `char_ng_tag_hair` | G-buffer, `sRampHairHighlight` | 44 |
| `char_ng_tag_skin` | G-buffer, `sCcrMap` | 10 |
| `char_ng_tag_metal` | G-buffer, `sRampLightingMask` | 12 |
| `char_nextgen` | deferred or forward with `sRamp` and any of `sGBuf1`, the three samplers above | 71 (9 tag, 44 hair, 6 skin, 12 mask) |

`char_nextgen` goes after `char_npr_p5` in a set: the ramp then passes through `nxr_ng_ramp` as the game sampled it
and is warmed by `char_npr` afterwards, and the roll-off runs after `char_npr`'s rim.

## 4. Checks

- **Compile, all 127.** `char_nextgen_verify` (command in section 7) chains `char_npr_p5` + the proposed patches and
  compiles every result with the build's own Metal flags, one at a time, any diagnostic fatal: 193 shaders in the
  recipe pass (127 `char_npr_p5`, of which 71 also `char_nextgen`, plus 66 tagged G-buffer shaders) and all 127 ramp
  shaders with the hooks forced in (56 as cloth): **0 errors, 0 warnings**, nothing skipped. About 2.5 minutes on one core.
- **Tests.** `python3 -m unittest core.tests.test_char_nextgen`: 29 pass (patcher hooks and refusals on hand-written
  fixtures, tag values against a 10-bit target, a mirror of the roll-off and scatter arithmetic, Metal compiles, the
  preview on the GPU, FE3H's shaders in place). Whole core suite: 128 run, 5 skipped (sun_post's numpy tests, which need
  the work folder's venv, as before).
- **Preview** (synthetic, nothing from the game). Wool is pixel-identical with the hooks on; the other four
  materials change. Over 1.3 in any channel at 1080p: 1695 pixels with `char_npr_p5` alone (its rim), 1697 with the
  hooks, 12571 with the hooks and the roll-off disabled. Judged by eye: the skin edge reads warm instead of
  grey-violet with no terraces; the band is a crisp curved arc on dark and fair hair; the gold has a hard glint with a
  soft lobe; shade keeps a faint trace of each; backlit, the band and glint move to the lit crescent and leave the rim.
- **Cost at 4K** (GPU time of the shading pass, median of 200 frames, with and without the hooks; no game running):

| 3840x2160 frame | without | with | overhead |
|---|---|---|---|
| spheres, five materials (about half the frame is character) | 0.625 ms | 0.864 ms | **0.24 ms** |
| every pixel a character, five materials mixed | 1.009 | 1.437 | **0.43 ms** |
| every pixel skin | 1.009 | 1.288 | 0.28 |
| every pixel cloth (tag read, early out, roll-off test) | 1.010 | 1.166 | 0.16 |
| every pixel metal | 1.009 | 1.525 | 0.52 |
| every pixel hair | 1.010 | 1.606 | 0.60 |

  Under the 0.5 ms budget for any frame a game can draw (mixed materials, even with characters on every pixel). A
  frame that is nothing but hair, or nothing but metal, would be over it by 0.1 ms and 0.02 ms; that is a bound, not a
  scene. An earlier version of the hair code was 0.67 ms there; putting the cheap gates ahead of the lobe took it to
  0.60 with the same picture. These are the preview's numbers, not the game's: the real lighting shaders are far
  heavier, so the relative cost in a frame is smaller, but the absolute cost has to be measured live
  (`DM_NVN_GPUPROF=every:300`). Another session started a game during the last of the seven timings (a jitter
  variant, not in the table); the six above match an earlier run taken with the machine idle to within 0.03 ms.

## 5. What the preview is not

Spheres under one directional light with a two-tone ramp made in the harness. It shows that the module does what its
comments say and what it costs. It cannot show a face, a real ramp row, the game's hair-highlight cube under the band,
or whether the tag survives the frame. `char_npr_upgrade.metal` runs for real in it, on a depth target the harness
draws, with Phase 5's strengths but a long lens (tan 0.12) so the spheres stay round.

## 6. To confirm live before any set uses it

1. **The tag survives.** Target 1 z is constant 0 for characters and unread by the cel lighting shaders, but the world
   lighting pass (`f54830a75e07e14a`) and `post_light`'s SSR read that target's z as gloss. The ids stay at or under
   0.375, below SSR's 0.75 gate. Check that nothing else draws from character pixels' z: `NXR_PL_DEBUG=1` shows the
   channel; tagged characters should appear as three flat greys and reflect nothing.
2. **Skin is `sCcrMap`.** Dump the map and the albedo of a `629463cc801979de` draw. If the material covers more than
   skin, weight the skin by the map's y (a `mask`-style member is a few lines in the patcher).
3. **The lighting mask is metal.** Dump `sRampLightingMask` from `91e679cd2b6de991` / `09fe8245f369ffec`. Byleth's coat
   crest and the Sword of the Creator were not identified offline; if they are plain materials, they get nothing.
4. **Ramp shape.** The scatter assumes the cel edge is a step inside the ramp texture, within 0.11 of the pixel's
   coordinate. If the rows are smooth gradients, raise `NXR_NG_SSS_REACH` or lower `NXR_NG_SSS_MIN_STEP`.
5. **Directions.** World up is +Y (as `post_light` assumes) and `-litDir[0]` is the key light in every scene.
   Interiors may point `litDir[0]` somewhere unhelpful; the band then sits wherever that light puts it.
6. **Two highlights on hair.** The game's own cube highlight is already in the albedo. If the two bands fight, lower
   `NXR_NG_HAIR_STRENGTH` or move ours with `NXR_NG_HAIR_SHIFT`.
7. **Units.** `NXR_NG_KNEE` / `NXR_NG_MAX` are in the lighting pass's output units, taken to be the composite's HDR
   units before exposure. If characters are written much darker or brighter than 1, rescale both.
8. Strict UI gate on the usual five scenes, as for every patch.

## 7. Turning it on

1. Register the patchers: add `from . import char_nextgen  # noqa: E402,F401` at the end of
   `core/shader_patcher/patchers.py`, beside `env_light` and `sun_post`. (Not done here: this track adds files only.)
2. Move the four entries of `char_nextgen_patches.json` into `shader_patches.json`, after `char_npr_p5`.
3. Add `char_ng_tag_hair`, `char_ng_tag_skin`, `char_ng_tag_metal`, `char_nextgen` to a new set in `game.json`
   (a copy of `phase5` with them after `char_npr_p5`), then `nxremix.py apply --shaders <set>` as usual.

Offline check, any time (about 2.5 minutes on one core, nothing launched, nothing written):

```
B=~/games/FE3H-nxnative/010055D009F78000_build; R=recipes/fire-emblem-three-houses
DM_GAME=010055D009F78000 python3 -m core.shader_patcher.char_nextgen_verify --title 010055D009F78000 \
    --extract $B/extract/v327680 --library $B/shader/cache/b-ac039319bdb1.img --roles $R/shader_roles.json \
    --patches $R/char_nextgen_patches.json --base $R/shader_patches.json --with char_npr_p5
```

Preview (build and write outside the repository):

```
clang -O1 -fobjc-arc -o <scratch>/char_preview core/shaders/preview/char_preview.m \
    -framework Metal -framework Foundation -framework ImageIO -framework CoreGraphics
<scratch>/char_preview core/shaders/char_nextgen.metal core/shaders/char_npr_upgrade.metal <scratch>/on.png
<scratch>/char_preview core/shaders/char_nextgen.metal core/shaders/char_npr_upgrade.metal <scratch>/off.png on=0
<scratch>/char_preview core/shaders/char_nextgen.metal core/shaders/char_npr_upgrade.metal <scratch>/x.png w=3840 h=2160 fill=1 cols=20 rows=12 bench=200
```

## 8. Notes

- The brief names `char_npr_p6`. This tree has `char_npr` and `char_npr_p5` only; everything was built and checked
  against `char_npr_p5`.
- The brief's "127 CHAR_CEL shaders" is the ramp set (9 + 118). CHAR_CEL has 293 pixel shaders in all.
- Forward materials with no marker (56 of the 118) are not in the proposed patch: there is nothing to add to them.
- Not attempted: a strand-shift texture for the band (the hair albedo's painted strands could drive it in the forward
  shaders), real tangents from the vertex stream, the `Ira6n..Sss` screen-space scattering path.
