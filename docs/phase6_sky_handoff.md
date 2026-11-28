# Phase 6 handoff: sky clouds, backlit character rim, video comparison slider (2026-11-27)

Branch `worktree-sky-and-char`, written offline: the game was never started, nothing under the work folder's `cli/` or
caches was touched, and no existing file of the repository was edited. Everything here is new files. None of the three
shader patches has been seen in a live frame; what was checked is stated per item, and the open questions are in
section 7.

## 1. What is new

| file | what |
|---|---|
| `core/shaders/env_sky_clouds.metal` | Clouds, silver lining, cirrus and a golden horizon for a procedural sky pass. |
| `core/shaders/char_backlit_rim.metal` | Sun-aligned backlit rim for ramp-shaded characters. |
| `core/shaders/char_backlit_post.metal` | Optional light wrap at near silhouettes, in the composite. |
| `core/shader_patcher/phase6.py` | Patchers `sky_clouds`, `char_npr_p6`, `backlit_wrap`; also the command that applies and compile-checks them. |
| `recipes/fire-emblem-three-houses/shader_patches_p6.json` | The six patches (`env_sky_clouds`, `env_sky_clouds_lite`, `env_sky_clouds_quad`, `env_sky_clouds_march`, `char_npr_p6`, `backlit_wrap_p6`), ready to merge. |
| `core/shaders/preview/sky_preview.m` | Offline picture and GPU timing of the sky module on a stand-in sky. |
| `core/shaders/preview/msl_eval.m` | Runs a module's MSL on the GPU for a list of inputs; the tests use it. |
| `core/tests/test_phase6.py` | 58 tests (section 5). |
| `tools/video_showcase.py`, `tools/tests/test_video_showcase.py` | Synced before/after video wipe slider, 30 tests. |

## 2. FE3H's sky, as read from the shader dump

There is no sky dome, cube map or sky texture. The sky is one full-screen quad with an analytic scattering model, and
clouds are separate draws over it. All SKYBOX_FOG shaders of `shader_roles.json` except the 54 height-fog ones:

| key | technique | stage | what it is | seen in a pass dump |
|---|---|---|---|---|
| `94d6e921526c08e7` | SKYPLN | vs | The quad. Puts `mC2W * (x, y, fProjFarZ, 1)` in locn1 (a world vector to the far plane) and `fog.xy` in locn0; depth is the far plane. | yes |
| `aaf44c8c56ed0efb` | SKYPLN | ps | Sky with glow (`cGlow`, `vGlowDir`, `hGlowParam`). | yes (Stable and the other 3D scenes) |
| `5b048a3e009475fe`, `b8168c026dd08566` | SKYPLN | ps | Same uniforms, other statement order / glow variant. | no |
| `621abac7ea32c844` | SKYPLN | ps | Without glow. | no |
| `fb3ccfeea8ee87dc` / `c85b4ffcde674aba` | CLHEIGHT | vs / ps | Renders a 768 x 768 cloud height texture from `sNoise` (threshold, sharpness, thinness). | yes |
| `ad6d4f5ba2ffe37d` / `7e67ac5a72f644b6` | CLPLN | vs / ps | The game's own cloud plane: a mesh (574 indices in the Stable) drawn after the sky, marching `sCloud` (`vTraceParams`), lit by `litDir` / `litCol` / `Scat`. | yes |
| `af655ef6f7889d36` / `350bc08aaac72a41` | CLDPT | vs / ps | Cloud mesh with a normal map (`sNMap`). | no |
| `ba5fc57b5be41c26` / `030e11846fa641fa`, `22e132930124be6b`, `8c8323f6fd7528dc`, `c4acb8d6c39f07c1` | CLCR | vs / ps | Cloud meshes with `sNormal`, bottom shading, threshold fades; two of them march (`vTraceParams`). | no |
| `51682de11f3ab903` / `6d34256c0e58e0de`, `a01b367ae970c524`, `d5a484b21207c41c` | NOISE | vs / ps | Noise generator (`sPermutationTable`, octaves). | no |
| `e19d4ee49d46e48a` / `dd039bb620ec64cd` | H2N | vs / ps | Height to normal. | no |

The SKYPLN pixel shader (all four are the same model):

- Inputs: `in.m_24.xyz` (locn1) is the world view vector, normalised in the shader; `in.m_26.xy` is `fog.xy`.
  World y is up. No texture, no depth write (`out.w = 1`), no discard.
- Uniform block `fp_c3` (rows of 16 bytes): `Scat[0..3]` rows 0-3 (extinction, base in-scatter, Rayleigh colour with
  the Mie `-2g` in w, Mie colour with `1 + g^2` in w), `litDir` row 4, `litCol` row 5, `skyPos` row 6, `vGlowDir`
  row 7, `cGlow` row 8, `hGlowParam` row 9.
- `cos = dot(V, -litDir)`; Rayleigh `(1 + cos^2)`, Mie `(1 + g^2 - 2 g cos)^-1.5`; optical depth from `skyPos` and
  `fog`; `sky = inscatter * (1 - exp2(depth * extinction))`; then the glow lerp. The Mie lobe peaks at `cos = 1`, so
  **the sun is at `-litDir`**. The same vector in the character pass's block is (-0.433, -0.5, -0.75): 30 degrees up,
  the direction `env_pbr` and `env_light` already use.
- The sky draw is the last of the scene pass, with the scene depth attached (`depth=260`): it is depth-tested, so only
  visible sky pixels are shaded. Interiors that draw no sky are not affected by anything here.
- `litCol` (row 5) is in the block's reflection but the stock shader does not read it. The patch reads it on the
  reflection's word. See section 7.
- Because the sun's direction is in the sky shader's own block, `sun_relay` is not needed (and could not be used: it is
  written by a post pass that runs after the sky).

## 3. The patches

### `env_sky_clouds` (patcher `sky_clouds`, module `env_sky_clouds.metal`)

Hook, found by structure: the one stage input whose x, y and z are read (the view vector), the `litDir` row (the
shader must read it), the `litCol` row, colour output 0. One line is added at the end of the body:

```
out.m_29.xyz = nxr_sky_clouds(out.m_29.xyz, in.m_24.xyz, <fp_c3 row 4>.xyz, <fp_c3 row 5>.xyz, float2(0.0), float2(0.0));
```

What the module does (all tunables are `NXR_SKY_*`, listed at the top of the file):

- **Golden horizon**: chroma pulled towards `NXR_SKY_GOLD_TINT` near the horizon (gone by 30 degrees up), more towards
  the sun's azimuth and more with a low sun; the result is rescaled to the stock luminance, so brightness does not move.
- **Cumulus**: one layer on a plane above the camera (world-anchored, perspective to the horizon). Thickness from
  value-noise FBM with billow octaves carving the edges. The noise is evaluated with its analytic gradient and the
  light comes from that gradient, with no extra sample: how the cloud thickens or thins towards the sun gives the
  self-shadow (Beer's law, powder), and the slope of the billow lobes towards the sun gives them relief.
- **Silver lining**: two Henyey-Greenstein lobes (g 0.80 and 0.45) on thin cloud and on the sunward fringe.
- **Cirrus**: one stretched noise layer, never opaque; skipped under a cloud's core.
- **Horizon fade**: clouds end between view y 0.015 and 0.16 and fade with distance along the layer, so the stock
  horizon and its fog are what meets the skyline.
- **Mood**: every light term is a multiple of the stock sky's luminance at that pixel (a cloud pixel stays between
  0.35 and 5 times it). The sun colour's luminance (0.2 to 0.9) is the day gate: below it there is no sunlit term, no
  lining, no gold, and the clouds keep 45% of their opacity as darker shapes. Tested: the same sky a hundred times
  darker gives the same picture a hundred times darker; at night no pixel gets brighter than stock.
- `NXR_SKY_STRENGTH 0` returns the input.

Three alternatives, each used instead of `env_sky_clouds`:

- `env_sky_clouds_quad`: **the one for 4K.** The noise is shared over each 2x2 pixel quad, one evaluation a pixel
  (`NXR_SKY_QUAD 2`: the three shape octaves and one billow octave). Carved edges, lobe relief, self-shadow, silver
  lining and golden horizon are kept; the second billow octave, the finest carve noise and the cirrus are left out.
- `env_sky_clouds_lite`: the same without the billow carve and the relief (`NXR_SKY_NO_CARVE 1`): smooth-edged,
  flat-bodied clouds. The cheapest.
- `env_sky_clouds_march`: per pixel with `NXR_SKY_STEPS 4`, a real 4-step march towards the sun in place of the
  gradient estimate (truer shadows across gaps between clouds). The most expensive; for 1440p or stills.

Quad sharing (`NXR_SKY_QUAD`, patcher parameter `"quad": 1` or `2`): a cloud pixel's noise evaluations are split over
the four pixels of a 2x2 quad, all taken at the quad's centre and read across with `quad_shuffle` (as Phase 5's
`post_light` and quad GTAO do); each pixel then steps the shape value to its own place along the analytic gradient, so
cloud outlines stay per-pixel, while the carve's detail is one value a quad. Mode 1 shares all seven evaluations, two a
pixel, and draws the per-pixel module's picture (at 1080p: identical on clear sky and cloud bodies, 1 to 3% of the
sky's luminance apart on average, more on edges and lobes; a test holds it to that). Mode 2 shares four, one a pixel,
and is what the two recipe patches use; in the preview its lobes show 2x2 steps at 800 pixels wide, a quarter of that
at 4K. The patcher adds `gl_FragCoord` and passes `gl_FragCoord.xy`; it refuses quad mode on a body that is not
straight-line code (the whole quad must reach the call) and falls back to the per-pixel module, with `quad_off` in its
report. All four SKYPLN shaders take it. Two things learned on the way: a branch that lets one pixel of the quad do
the work saves nothing on this GPU (the four pixels run together and all pay), and about half of the module's cost is
not noise but the per-pixel arithmetic of the lighting.

Cost, measured with `sky_preview` at 3840 x 2160 on this Mac (M2 Pro) with no game running: GPU time of the draw,
median of 100 frames (the minimum is within 0.01 ms of it), with the stand-in sky's own 0.28 ms subtracted.

| view | sky share of the frame | `env_sky_clouds` | `_quad` | `_lite` |
|---|---|---|---|---|
| horizon in the upper half (pitch -8) | about 45% | 0.80 ms | 0.63 ms | 0.60 ms |
| horizon low in the frame (pitch 12) | about 80% | 1.70 ms | 0.88 ms | 0.81 ms |
| looking 40 degrees up, narrow lens | 100% | 2.15 ms | 0.98 ms | 0.89 ms |
| looking 60 degrees up | 100%, mostly cloud | 2.15 ms | 0.97 ms | 0.89 ms |
| looking straight up | 100% | 2.14 ms | 0.96 ms | 0.88 ms |

(`_march`, measured earlier with a game running: 1.2, 2.7 and 3.5 ms at 45%, 80% and 100%.)

**Against the 1.0 ms target at 4K:** `env_sky_clouds_quad` is under it on every frame measured, by a thin margin where
the frame is nothing but sky (0.96 to 0.98 ms) and by more as soon as there is ground in it (0.88 ms at 80% sky).
`env_sky_clouds_lite` has more room (0.89 ms at most). The per-pixel `env_sky_clouds`, which also has the cirrus and
the finest carve, meets it only with sky on about half the frame or less. What it took: lighting from the noise's
analytic gradient in place of the march (the first version cost 0.3 ms per megapixel of sky), quad sharing, no gold
above 30 degrees of elevation (it has faded out by there), the sun colour only where a cloud is, one root for two of
the exponentials. Tried and dropped: fewer shape octaves (the clouds turned blocky), an integer hash (no faster),
sharing by a branch (no faster). At 1440p everything is 2.25 times cheaper. These are offline numbers on a stand-in
sky: the cost in the game needs one `DM_NVN_GPUPROF=every:300` run. To repeat the offline
measurement:

```
clang -O1 -fobjc-arc -o <scratch>/sky_preview core/shaders/preview/sky_preview.m -framework Metal -framework Foundation -framework ImageIO -framework CoreGraphics
<scratch>/sky_preview core/shaders/env_sky_clouds.metal <scratch>/x.f32 w=3840 h=2160 bench=60 pitch=60 fov=70
<scratch>/sky_preview core/shaders/env_sky_clouds.metal <scratch>/x.f32 w=3840 h=2160 bench=60 pitch=60 fov=70 stock=1
<scratch>/sky_preview core/shaders/env_sky_clouds.metal <scratch>/x.f32 w=3840 h=2160 bench=60 pitch=60 fov=70 D:NXR_SKY_QUAD=2 D:NXR_SKY_CIRRUS=0.0
<scratch>/sky_preview core/shaders/env_sky_clouds.metal <scratch>/x.f32 w=3840 h=2160 bench=60 pitch=60 fov=70 D:NXR_SKY_QUAD=2 D:NXR_SKY_CIRRUS=0.0 D:NXR_SKY_NO_CARVE=1
<scratch>/sky_preview core/shaders/env_sky_clouds.metal <scratch>/sky.png w=1280 h=720 yaw=25 pitch=12 sun_el=30 D:NXR_SKY_QUAD=2 D:NXR_SKY_CIRRUS=0.0
```

### `char_npr_p6` (patcher `char_npr_p6`, module `char_backlit_rim.metal`)

`char_npr` as in Phase 5 (warm ramp, bounce 0.06) with its two fixed-direction rims turned down (depth rim 0.15, key
rim 0), then one line at the end of the body:

```
out.m_74.xyz = nxr_blr_rim(out.m_74.xyz, float3(N), float3(camera - position), litDir[0].xyz, litCol[0].xyz, <edge>);
```

Hooks, found by structure in all 127 shaders:

- **N**: the three variables the shader dots with `-litDir[0]` (its own sun N.L). This is the shading normal in world
  space: the vertex normal, or the normal-mapped one, or in the deferred passes the G-buffer normal through `mV2W`.
  Phase 5's key rim rebuilt normals from depth and speckled cloth; this one does not rebuild anything.
- **camera - position**: `vEye` minus the world position (`float v = -p + vEye.c`).
- **edge**: `nxr_blr_edge(sDepth, gl_FragCoord.xy)` in the 9 deferred passes; `NXR_BLR_NO_DEPTH` in the 118 forward
  materials, which bind no depth.

The rim is a crisp band of `1 - N.V` (0.58 to 0.74), kept where N leans towards the sun (N.L -0.3 to 0.3), full when
the sun is behind the character as seen from the camera and 22% with the sun at the camera's back. With depth, the band
is whole at a real outline (1 against sky, 0.65 against far geometry) and 40% inside the figure; an outline seen flat
on gets a smaller rim from the depth edge alone. Energy is at most `0.9 * (0.22 + luminance of the lit colour)`,
scaled by the sun colour's level (none below luminance 0.12) and kept at 35% where the lit colour is deep shade. Tested
on the GPU over 4000 random inputs: the added luminance never exceeds that bound.

### `backlit_wrap_p6` (patcher `backlit_wrap`, module `char_backlit_post.metal`), optional

In the composite, at the line `sun_post` hooks: a near pixel (fading out from 15 m to 40 m) whose neighbour towards
the relayed sun is far behind it and brighter than 0.9 takes 35% of the excess, warm, capped. From above when no sun is
relayed. It applies to every near silhouette, not only characters (the composite has no character mask), which is why
it is not in the suggested set. Needs the scene depth in slot 1, as `gtao`.

## 4. Wiring (three edits, all checked on a scratch copy of the repository)

**a. `core/shader_patcher/patchers.py`**, after the line `PATCHERS.update(sun_post=sun_post, sun_relay=sun_relay, bloom_bright=bloom_bright)`:

```python
from . import phase6  # noqa: E402,F401  (registers sky_clouds, char_npr_p6, backlit_wrap)
```

**b. `recipes/fire-emblem-three-houses/shader_patches.json`**: append the six objects of `shader_patches_p6.json`'s
`patches` array to its `patches` array, unchanged. The ids do not collide (a test checks it). In short:

```json
{"id": "env_sky_clouds", "patcher": "sky_clouds",
 "select": {"role": "SKYBOX_FOG", "sub": "sky", "stage": "ps"},
 "params": {"lit_dir": "litDir", "lit_col": "litCol"},
 "defines": {"NXR_SKY_STRENGTH": "1.0", "NXR_SKY_COVER": "0.40", "NXR_SKY_STEPS": "0", "NXR_SKY_CIRRUS": "0.22", "NXR_SKY_GOLD": "0.70", "NXR_SKY_WARMTH": "0.25"}}

{"id": "env_sky_clouds_quad", "patcher": "sky_clouds",
 "select": {"role": "SKYBOX_FOG", "sub": "sky", "stage": "ps"},
 "params": {"lit_dir": "litDir", "lit_col": "litCol", "quad": 2},
 "defines": {"NXR_SKY_STRENGTH": "1.0", "NXR_SKY_COVER": "0.40", "NXR_SKY_STEPS": "0", "NXR_SKY_CIRRUS": "0.0", "NXR_SKY_GOLD": "0.70", "NXR_SKY_WARMTH": "0.25"}}

{"id": "char_npr_p6", "patcher": "char_npr_p6",
 "select": {"role": "CHAR_CEL", "sub": ["deferred_light", "forward"], "stage": "ps", "has_samplers": ["sRamp"]},
 "members": {"ramp": "sRamp", "depth": "sDepth"},
 "params": {"lit_dir": "litDir", "lit_col": "litCol", "eye": "vEye"},
 "defines": {"NXR_NPR_SPEC_STRENGTH": "0.0", "NXR_NPR_RIM_STRENGTH": "0.15", "NXR_NPR_RIM_WIDTH": "3.0", "NXR_NPR_KEY_STRENGTH": "0.0",
             "NXR_NPR_BOUNCE_STRENGTH": "0.06", "NXR_TAN_HALF_FOV_Y": "0.36397", "NXR_BLR_STRENGTH": "0.9", "NXR_BLR_BAND": "float2(0.58, 0.74)",
             "NXR_BLR_SIDE": "0.22", "NXR_BLR_SHADE": "0.35", "NXR_BLR_INNER": "0.40", "NXR_BLR_EDGE_ONLY": "0.35", "NXR_BLR_WIDTH": "2.5"}}
```

**c. `recipes/fire-emblem-three-houses/game.json`**, in `shaders.sets` (Phase 5's sets with `char_npr_p5` replaced and
the sky added: the quad-shared patch at 4K, the per-pixel one with cirrus at 1440p, where it costs under 1 ms on any
frame; no new host switch, no new texture slot):

```json
"phase6": ["agx_hdr", "gtao_p5", "char_npr_p6", "env_pbr_p5", "bloom_warm", "env_light_p5", "sun_post_p5", "sun_relay", "bloom_bright", "env_sky_clouds_quad"],
"phase6_1440p": ["agx_hdr", "gtao_p5", "char_npr_p6", "env_pbr_p5", "bloom_warm", "env_light_p5", "sun_post_p5", "sun_relay", "bloom_bright", "env_sky_clouds"]
```

Then `python3 tools/nxremix.py apply --game fire-emblem-three-houses --res 4k --shaders phase6`. With the three edits on
a scratch copy, `apply --shaders phase6 --dry-run` resolves the ten patches. For another sky swap in `env_sky_clouds`,
`env_sky_clouds_lite` or `env_sky_clouds_march`; to try the wrap add `backlit_wrap_p6` after `sun_post_p5`. Never put two sky patches or
`char_npr_p5` and `char_npr_p6` in one set.

Until (a) is in, the patches can be applied and checked without touching any existing file:

```
python3 -m core.shader_patcher.phase6 --chain --compile --strict            # all six patches, about 3 minutes on one core
python3 -m core.shader_patcher.phase6 --only env_sky_clouds --out <work>/p6/msl   # patched MSL, one folder a patch; outside the repository
```

## 5. Offline checks

`python3 -m core.shader_patcher.phase6 --chain --compile --strict`, against the real FE3H shaders
(`b-ac039319bdb1.img`), each compiled with the chain's flags plus `-Wall -Wextra`:

| patch | selected | patched | compile errors | warnings the stock shader lacks |
|---|---|---|---|---|
| `env_sky_clouds` | 4 | 4 | 0 | 0 |
| `env_sky_clouds_lite` | 4 | 4 (quad 4) | 0 | 0 |
| `env_sky_clouds_quad` | 4 | 4 (quad 4) | 0 | 0 |
| `env_sky_clouds_march` | 4 | 4 | 0 | 0 |
| `char_npr_p6` | 127 | 127 (backlit rim 127, with depth 9) | 0 | 0 |
| `backlit_wrap_p6` (after `agx_hdr`, `gtao_p5`, `sun_post_p5`) | 3 | 3 | 0 | 0 |

146 of 146 patched texts compile with no new warning. The sixteen patched sky shaders give no warning at all. The three
modules alone compile with no warning. (`-Wno-unused-function` is on, as in `apply.py`: a module is a set of helpers.)

`python3 -m unittest core.tests.test_phase6`: 58 tests.

- Patchers on hand-written fixtures: the exact inserted lines, insert-only edits, refusals (no view vector, `litDir`
  not read, a second application, a normal that is out of scope, position plus camera instead of camera minus position).
- Compiler: modules alone, patched fixtures, every define of the recipe.
- **The modules' own MSL run on the GPU** (`msl_eval.m`, one pixel a case, no game): strength 0 is identity; luminance
  at and below the horizon equals stock for three suns; the horizon turns warm towards a low sun; luminance stays within
  0.35 to 5 times stock over 9000 directions; a darker sky scales the output; night never brightens; the lining lifts
  cloud near the sun and not 90 degrees away; coverage follows its define; unknown sun colour; view length; drift;
  degenerate inputs; the march and the no-carve switch. Quad mode, on whole frames through `sky_preview.m`: the same
  sky as the per-pixel module within stated bounds on four views, identity at strength 0 and under the horizon. For the rim: nothing facing the camera, a band 10 degrees
  wide, backlit over side over front lit, only the sunward side, no sun no rim, the energy bound, shade, depth edge values. For the wrap: who receives light,
  reach, cap, range.
- On FE3H's build: counts as in the table, and a compile of the shaders the pass dumps show.

All suites at the commit: `python3 -m unittest discover -s core/tests -t .` runs 157 tests, all pass (5 skipped: the
numpy reference tests of `test_sun_post.py` under the system Python, as before); `<work>/venv/bin/python -I -m unittest
discover -s tools/tests` runs 60, all pass.

## 6. `tools/video_showcase.py`

```
python -I tools/video_showcase.py spec.json [--out DIR]
python -I tools/video_showcase.py --before A --after B --out DIR [--name N] [--fps 30] [--title T]
    [--before-label Stock] [--after-label Remastered] [--webm] [--height 1080] [--crf 18]
    [--note TEXT] [--start N] [--frames N] [--gop N] [--fragment] [--autoplay] [--subtitle TEXT]
```

`A` / `B`: a video file (mp4, mov, mkv, webm, m4v), a folder of frames (png or jpg, natural order), a glob, or several
image paths. Writes `<out>/index.html`, `<out>/manifest.json`, `<out>/video/`; `--fragment` also writes
`<out>/fragment.html` (the scenes with their style and script, no page shell) for embedding, and
`render_fragment(scenes, prefix)` does the same in code. The output is game-derived: the tool refuses to write inside
the repository. Needs `ffmpeg` and `ffprobe`.

Spec: top level `title, subtitle, out, fps, height, crf, gop, webm, fragment, autoplay, before_label, after_label`;
`scenes: [{name, note, before, after, before_label, after_label, fps, start, frames, height, crf, gop}]`. Relative paths
resolve against the spec's folder.

For Wave 3, from two bursts of one scene:

```
python -I tools/video_showcase.py --before <work>/runs/<stock run>/shots --after <work>/runs/<p6 run>/shots \
    --out <work>/report/p6_video/stable --name Stable --fps 30
```

Encoding: both sides get the same frame count (the shorter one; a cut is reported), the same constant frame rate and the
same even size (the after side's; the before side is scaled to it). H.264 yuv420p, no audio, no B-frames, every frame a
keyframe up to 60 frames. Both outputs are verified with ffprobe before the page is written. A video input is resampled
to `fps` by time, so a 60 fps capture at the default 30 drops every other frame (reported): pass `--fps 60` for those.

Page: draggable wipe bar, play / pause, 0.5x, frame step, scrub bar, frame counter, a drift readout in ms and a resync
count. Keys: Space, Left / Right (Shift: 10 frames), S, 1 / 2 / 3, [ ], Home. The after video is the clock; the before
video is re-seeked when it is more than half a frame off, and at loop wrap, seek, rate change and stall.

Tests: `<work>/venv/bin/python -I tools/tests/test_video_showcase.py`, 30 tests on synthetic clips: every frame of every
output decodes to its own index on both sides; frame counts, sizes, pixel format, no audio, no B-frames; the page's sync
functions and its logic run under node against a stub DOM.

Browser check, in headless Chrome (a throwaway profile, driven over the DevTools protocol; not part of the test suite):

- A 90-frame, 30 fps synthetic pair built with `--autoplay` played through more than two loop wraps without stopping;
  over 80 samples in 8 seconds the two videos were at most 1.2 ms apart (half a frame is 16.7 ms) with 0 resyncs; S set
  both to 0.5x; Space paused both on the same frame centre (1.850 s, frame 55); Right stepped both one frame,
  Shift+Left ten back; 1 moved the wipe to 100. `requestVideoFrameCallback` was in use.
- A real pair at 3840 x 2160: two existing 12-frame Stable bursts from the work folder (`w3_base4k_stable` against
  `p5F_stable`, `--fps 6`), written to a scratch folder. Four loops without stopping, at most 23 ms apart (half a frame
  is 83 ms), 0 resyncs, pause and step on the same frame centres, and a drag of the bar with real pointer events from
  the middle to 30% moved the wipe to 30. A screenshot of the page was looked at: labels, bar, controls and the two
  halves are where they should be.

The same two pages in WebKit 27.2 (Safari's engine; Playwright's test build, headless, installed in a scratch folder):

- The synthetic 30 fps pair: three loop wraps in 8 seconds without a pause, at most 1.4 ms apart, 0 resyncs; S, Space
  and Right as in Chrome (paused on frame 65 at 2.1833 s on both, stepped to 2.2167 s on both); a pointer drag to 25%
  moved the wipe to 25.
- The real 4K pair at 6 fps: three wraps without a pause, 0 resyncs, pause and step on the same frame centres, but the
  two videos ran 30 ms apart on the median and 58 ms at worst. That is inside half a frame at 6 fps (83 ms), so no
  resync was due. The offset is a fraction of a frame at any rate, as the next case shows.
- A synthetic 3840 x 2160 pair at 30 fps, 90 frames (12 to 15 MB a side), in both engines: three wraps in 8 seconds
  without a pause, 0 resyncs, the two videos at most 7.2 ms apart in WebKit and 7.1 ms in Chrome (half a frame is
  16.7 ms), pause on the same frame centre. If a heavier real clip does push the resync counter up, `--height 1440`
  is the way down.

Not checked: Safari itself (automating it needs its Remote Automation setting turned on, which was left alone), Firefox
(not installed; Playwright's Firefox build did not launch from the scratch folder, and clearing its quarantine flag was
refused by this session's permission rules, so it was left), and a clip long enough to stall while buffering.

## 7. What to check live first

1. **`litCol` in the sky's block.** `DM_NVN_CBDUMP_KEY=aaf44c8c56ed0efb` with `DM_NVN_CBDUMP`; row 5 should be the sun's
   colour (about 1.8, 1.7, 1.65 in the monastery by day). If it is 0, the module already treats the sun as white and the
   scene as day, so day maps look right, but night maps would get day clouds: then gate on something else (the Mie colour
   in row 3 is read by the stock shader and scales with the sun).
2. **The game's own cloud plane.** CLPLN draws over the sky in the Stable. The new clouds are behind it and may double
   up or disagree in scale and speed. Options by eye: lower `NXR_SKY_COVER`, keep only cirrus and gold
   (`NXR_SKY_COVER -9.0`), or leave the sky alone and give CLPLN's lighting the lining instead (not written).
3. **The clouds do not move.** A sky shader has no clock. `nxr_sky_clouds` takes a `drift` argument and the patcher
   passes 0. Wind needs a frame counter from the host (the grass hook's buffer 27 carries one, but only on the grass
   host and only where the host binds it).
4. **Cost.** One GPUPROF run on a scene with much sky; `env_sky_clouds_lite` if the sky pass is over budget.
5. **Rim strength and the band.** The values are first guesses. If the band is too wide on faces, raise
   `NXR_BLR_BAND`'s first value; if interiors glow, raise `NXR_BLR_SUN_LIT`'s first value.
6. **Reversed-Z in the character pass.** `nxr_blr_edge` assumes what `char_npr_upgrade` assumes (near 1, sky 0).
7. **Strict UI gate.** Nothing here draws after the composite, but run it as always.
8. The cloud look was judged only on a made-up stand-in sky in `sky_preview`, and it could not have been judged on
   the real one offline: no dump holds the sky pass's uniform values, and the capture scenes on disk barely show sky
   (the Stable's arrival frame has none, the Marketplace's a sliver over the wall). A run that looks up is the first
   thing to do: the route's camera turn (`--walk RRight~...`) with a pitch, or a scene with open sky. The stock sky's real colours will change
   it; `NXR_SKY_LIGHT`, `NXR_SKY_AMBIENT` and `NXR_SKY_LINING` are the three to move.

## 8. State

Committed on `worktree-sky-and-char`, not pushed. No game-derived file is in the repository: previews, patched MSL and
test clips were written to a scratch folder outside it.
