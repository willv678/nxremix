# PCSS handoff: contact-hardening sun shadows (offline track, 2026-11-28)

Branch `worktree-pcss-shadows`. Everything here was done offline: the game was never launched, the recipe
(`game.json`, `shader_patches.json`), `MORNING_BRIEF.md` and `docs/phase5.md` are untouched. Nothing has been
seen in a live frame. The wiring at the end is what the live track applies.

New files: `core/shaders/env_pcss.metal`, `core/shader_patcher/pcss.py`, `core/shaders/preview/pcss_preview.m`,
`core/tests/test_pcss.py`, this note. One existing file changed, on Will's word (2026-11-28): two lines in
`core/shader_patcher/patchers.py` that put `pcss` in the patcher table.

## 1. What the game does (read from the translated shaders and three uniform dumps)

Sources: the stock MSL of the build's library, the reflection of each shader, and the existing captures in
`<work>/dumps/3d_scene` (`B`, `C3`, `C3b`: pass dumps and constant-buffer dumps of the Stable at 4K with a 1024
and a 2048 map).

**The real-time shadow map holds the player character and nothing else.** In all three captures the caster pass
is one draw (`SM-Psm`, 754 or 11,014 vertices) and the world-to-shadow matrix is an orthographic box of
355 x 462 x 468 world units (cm) around the character. Pillars, pews, crates and stalls do not cast into it: their
sun shadows are the baked visibility in G-buffer target 2 (y), which the lighting pass combines as
`min(shadow buffer, target 2 y)`. So this work softens and grounds the character's shadow (the boots). The
architecture's shadow edges are light-map texels and no shadow-map filter reaches them. Battle maps have a
cascaded caster technique (`SM-CPsm`) and may hold more; none has been captured.

**Where the map is sampled.** Not in the daylight lighting shader. The chain is:

| step | shader | what it does |
|---|---|---|
| casters | `SM-Psm` ps `62bb8f1080299e3a` | writes `z / w + sbias.y` to a colour target (R32Float, cleared to 1, scissor inset one texel); `sbias.y` = 0.006 = 2.8 cm of the 468 cm range |
| resolve | `SDW` ps `7b35ad356a867f43` | full-screen, half the render size (1920x1080 at 4K), one R8 channel: the screen-space shadow buffer |
| world light | `f54830a75e07e14a`, `29e98c0cf34da3f1` | one bilinear sample of the buffer (`sShadowBuffer`) |
| character light | `094a2d11253f126c`, `1ee0c80f1898d47c`, `ed28c12e694a22ff` | the same |

Of the eight world lighting permutations (`ENV_WORLD deferred_light`), two read the buffer (above), two sample
the map themselves at full size (`43013c895452930d`, `eb1eed7f602631ad`, the same filter as the resolve inlined),
and four have no real-time shadow at all (`90bd0c5affa59a89`, `ae006b18bf27a78b`, `cc18889aa0fe28b5`,
`f95e5feb0da000e2`). Three more character lighting permutations sample the map themselves (`64bb2637b1f817dd`,
`6ab9e62354140bd4`, `756d5a555222a632`): one matrix, no cascade rectangle, sixteen lookups instead of four
(`base - sum / 16`). 233 forward-lit shaders also sample the map with a coordinate from their vertex shader; they
are not touched.

**The resolve, statement by statement** (uniform rows of `fp_c3`; the two direct lighting permutations have the
same uniforms nine rows later):

- bindings: `sShadow` = `fp_t_tcb_8` (register 0), sampler nearest / clamp, no comparison; `sDepth` = `fp_t_tcb_A`.
- world position: scene depth read at 2x the pixel, `mP2W` (rows 14-17) times (ndc x, y, 2d - 1, 1), divided by w.
  That w is 1 / view depth (near plane 25, far about 1.5 km).
- shadow position: `mW2S[0]` (rows 0-3) and `mW2S[1]` (rows 4-7) times the world position.
- cascade selection: cascade 1 where `dot(S0, vS2VZ)` (row 10) > 0, a plane in cascade 0's space. In the
  captures the second matrix is identity and the plane is never crossed: one cascade.
- atlas: `vSMOf[c]` (rows 8, 9) = (scale u, scale v, offset u, offset v); uv is clamped to 0..1 first.
- comparison: by hand, `texel < min(S.z / S.w, 1)` is shadow. No bias in this shader: the only bias is the
  caster's constant.
- filter: four lookups at uv, uv + (2 texels, 0), uv + (0, 2 texels), uv + (2, 2) (`scSM2.zw`), each a bilinear
  mix of four point samples snapped to texel centres with `scSM` (texel size xy, resolution zw); plus a 2x2
  screen dither: uv is first moved by `scSM2.xy` (-1.5 texels) + (x parity, (x + y) parity) x one texel. Sixteen
  point samples; a kernel about five texels wide whatever the distance to the caster.
- output: `1 - 0.25 * sum * saturate(dot(S0, sdplane))` (row 13: fades the shadow out about 280 m away).
- `scSM` followed the binary patch in the 2048 capture (1/2048, 2048), so a 4096 map needs no shader change.

Why it looks hard and stepped: the kernel is constant in texels (0.35 cm at 1024, under 0.1 cm at 4096 with this
frustum), so every edge is equally sharp; the buffer is half size and read bilinear, which gives the stair
steps; and the 2x2 dither is still visible in it.

## 2. The module (`core/shaders/env_pcss.metal`)

`nxr_pcss(...)` returns the shadowed fraction for one pixel:

1. **Receiver plane.** The depth gradient over the map's uv from the screen derivatives of the shadow position.
   Every tap is compared against the plane's depth at that tap, less a slope-scaled bias
   (`NXR_PCSS_SLOPE_TEXELS` 1.25 texels of that gradient, slope capped at `NXR_PCSS_SLOPE_MAX`) and a small
   constant (`NXR_PCSS_BIAS` 0.02 cm). The resolve pass has no normal, so this is the normal-offset bias's planar
   equivalent computed from depth. `NXR_PCSS_CASTER_BIAS` takes the caster's own constant back out (see 5).
2. **Blocker search.** 8 gathers (32 texels) on a Vogel disk of `NXR_PCSS_MAX_RADIUS` (9 cm), turned by
   interleaved gradient noise, pooled over the 2x2 quad (`quad_shuffle`, only neighbours on the same receiver
   plane). No blocker: lit. All blocked: shadow. Neither case runs the filter.
3. **Penumbra.** Radius = `NXR_PCSS_LIGHT_SIZE` (0.085) / 2 x mean blocker distance, capped at 9 cm, never
   smaller than the pixel's own footprint in the map (so a map finer than the screen does not alias) or
   `NXR_PCSS_MIN_TEXELS`. Distances are world units: the matrix's own scale converts depth and uv, so nothing
   depends on the map's size or on how the engine fits the box.
4. **Filter.** 10 gathers, each a bilinear 2x2 comparison. Up to a 0.75-pixel radius every pixel uses the same
   disk (a contact edge has no grain); by 2 pixels each pixel's disk is fully turned.
5. **Distance LOD.** From `NXR_PCSS_LOD_NEAR` (16 m view depth) the penumbra shrinks; past `NXR_PCSS_LOD_FAR`
   (26 m) the whole thing is four bilinear lookups over the pixel's footprint and no search.

**Full-size passes.** A lighting pass that samples the map itself runs at the render size and has no buffer
filter after it. Will's decision (2026-11-28): those five shaders stay stock. The module still has the mode for
them (`NXR_PCSS_QUAD_SPLIT`: one disk a 2x2 quad, each pixel a quarter of the taps, the quad pooling both), and the
patcher applies it when a recipe entry passes `"params": {"full_size": true}`; section 4 has why it is off.

`nxr_pcss_filter(buffer, uv, s)` goes on the shadow buffer read. A 3x3-texel box placed continuously (4 gathers;
interleaved gradient noise is even over any 3x3 block), taken in proportion to how much of the box is penumbra:
all of it in a wide penumbra, none at an edge a texel or two wide, which stays the game's bilinear read. Lit and
fully shadowed pixels return before any gather.

A first version weighted the box by closeness to the centre value. Measured against a 256-tap picture it was
worse than no filter: on a clean edge it snaps towards 0 or 1 and brings the stair steps back. It was replaced.

## 3. The patcher (`core/shader_patcher/pcss.py`)

One patcher, two hooks, found by structure (reflection gives the uniform rows):

- **resolve**: after the one top-level `float X = fma(sum, -0.25, base);` whose sum depends on the shadow map, it
  adds `X = base - nxr_pcss(...)`. The shadow positions are the last terms of the two matrix products; the view
  depth comes from the scene depth fetch and `mP2W`. The game's sixteen samples then feed nothing.
- **filter**: after each top-level float sample of the shadow buffer, `v = nxr_pcss_filter(buffer, uv, v);`.

Against FE3H's stock MSL (`Fe3hOffline` in the tests): 11 shaders selected, 6 patched, 5 left stock with the
reason "sampled at the full render size".

| | shaders |
|---|---|
| resolve hook (half size) | the SDW resolve |
| buffer filter | the two buffer-reading world permutations, the three buffer-reading character permutations |
| left stock (full size) | the two direct world permutations, the three direct character permutations |
| nothing to patch | the four world permutations with no real-time shadow (not selected) |

With `full_size` the five full-size shaders patch too (11 of 11), and that is what the compile check uses.

**Compile check:** all 11 shaders with the hook in (the six of the default set and the five full-size ones); the
four patched world lighting shaders again on top of `env_light_p5`; the four world lighting shaders with no
shadow, stock, so the list of eight is whole. 23 compiles through `xcrun metal` with the chain's flags, all clean.

## 4. Preview and measurements (`core/shaders/preview/pcss_preview.m`)

A Metal harness with no game data: courtyard, pillar, crates, railing, lamp post, a standing figure, drawn through
the same four steps as the game (colour shadow map with a constant caster bias, half-size R8 resolve, bilinear
read in the lighting pass). The stock side is the game's filter written out from the decode above; the PCSS side
calls the module with the arguments the patcher emits. Build and usage are in its header. Outputs stay outside the
repository.

Checked at 1:1 in 4K frames, stock beside PCSS, 4096 map:

- boots, crate and pillar base: the shadow is sharp where it meets the caster and widens with distance; the
  stock half-size stair steps are gone;
- railing and lamp post: wide penumbrae are smooth, no banding;
- sun at 6 degrees over the flat ground: no acne on lit ground, shadows stay attached to the boots;
- 27 m away (past the LOD): matches the stock look, no line where the modes change.

Against a 256-tap, unfiltered picture of the same frame (difference in 8-bit levels of the shadow value):

| | wide penumbra rms | p99 | edges rms |
|---|---|---|---|
| stock | 79.2 | 140 | 48.8 |
| PCSS, 10 taps, no buffer filter | 8.3 | 21 | 7.6 |
| PCSS as committed | 2.9 | 8 | 10.9 |

Not zero: a faint stipple can still be found at 1:1 where a penumbra is two to four pixels wide (one spot beside
the boots in the test frame). The higher edge figure is the buffer filter widening narrow penumbrae by about a
half-size pixel, and one-pixel differences along the silhouettes of thin geometry (the rails), which the half-size
buffer has in the stock picture too.

GPU time a pass, M2 Pro, 4096 map, every pixel on the map, lowest of three batches of 50 to 80 passes. Another
session's game shared this Mac's GPU for much of the session, so each row says how it was taken: quiet means no
`dmhost` was running.

| added GPU ms (PCSS - stock) | 1440p | 1800p | 4K | taken |
|---|---|---|---|---|
| half-size resolve + buffer filter (what the daylight scenes draw) | 0.25 | 0.39 | **0.54** | quiet, three runs: 0.540, 0.543, 0.566 at 4K |
| full-size pass with `full_size` (split, 12 + 20 a quad) | 0.41 | 0.65 | **0.93** | quiet, three runs: 0.91, 0.93, 0.95 at 4K; 1.16 with the game running |
| full-size pass, split, 8 + 10 a quad | 0.31 | 0.48 | 0.74 | quiet, two runs: 0.73, 0.75 at 4K |
| full-size pass, 8 + 10 taps on every pixel (`NXR_PCSS_QUAD` 1, split off) | 0.83 | 1.21 | 1.98 | game running |
| half size, map covering 400 cm (the game's framing) | 0.36 | 0.57 | 0.56 | game running |
| half size, camera 27 m away (past the LOD) | 0.08 | 0.00 | 0.40 | game running |

What the default set adds is the first row: 0.54 ms at 4K, inside the 1.2 ms budget. The full-size rows are
the options that were weighed for the five full-size shaders before they were left stock. The
preview puts every pixel on the map; in the game the map is a 3.5 x 4.6 m box and everything off it returns before
the first tap.

**Why the full-size shaders are left stock: grain there is a tap-count limit, not a tuning miss.** With nothing to filter it
afterwards, its error against a 256-tap picture at that size (wide penumbrae, 8-bit levels rms) is 15.9 at
8 + 10 a quad, 11.0 at 8 + 16, 9.5 at 12 + 20 (what `full_size` gives), 8.0 at 12 + 24, and 6.2 with 8 + 10 on every pixel;
the half-size path with its buffer filter has 2.9. A fixed disk or a smaller turn changes nothing (the error is
the disk's own steps). Looked at 1:1 (`half=0 D:NXR_PCSS_QUAD_SPLIT=1 D:NXR_PCSS_FILTER=0
D:NXR_PCSS_PCF_TAPS=20 D:NXR_PCSS_BLOCKER_TAPS=12`): sharp at the boots, soft away from them, no banding, and a
fine even grain across the penumbra that the half-size path does not show. Usable, not clean: in budget it is
grainy, clean it costs 2 ms. Getting both needs a pass after it (a host hook), which is outside this track. None of
the five captured scenes draws one of these five shaders, so leaving them stock changes nothing seen so far.

## 5. Wiring (live track)

1. The patcher is registered (`PATCHERS['pcss']` in `core/shader_patcher/patchers.py`). Run through `apply.py`
   over the real library with `env_light_p5` + this entry and `--compile`: no compile errors, nothing written.

2. Add to `recipes/fire-emblem-three-houses/shader_patches.json`:

```json
{"id": "pcss", "patcher": "pcss",
 "what": "Contact-hardening sun shadows (core/shaders/env_pcss.metal): PCSS in the screen-space shadow resolve and a penumbra-aware filter on the shadow buffer read.",
 "select": {"role": ["SHADOW_DEPTH", "ENV_WORLD", "CHAR_CEL"], "sub": ["shadow_resolve", "deferred_light"], "stage": "ps",
            "has_samplers_any": ["sShadow", "sShadowBuffer"]},
 "members": {"shadow_map": "sShadow", "shadow": "sShadowBuffer", "depth": "sDepth"},
 "defines": {},
 "status": "offline (docs/pcss_handoff.md): compiles in every permutation, not seen live"}
```

3. In `game.json`, add `"pcss"` to a copy of the `phase5` set **after** `env_light_p5`. Order matters in the two
   buffer-reading shaders: a later patch's lines land nearest the sample, so the filter runs on the buffer's own
   value and `NXR_SHADOW_POW` on its result (a test holds this). The 4096 map (`--shadows 4096`) is assumed.
4. The five full-size shaders are left stock by this entry (reported as skipped, with the reason). To try them:
   a second entry with `"keys"` for those five and `"params": {"full_size": true}`; add
   `"defines": {"NXR_PCSS_QUAD_SPLIT": "0", "NXR_PCSS_QUAD": "1"}` for the clean 2 ms version.

Live checks, in order:

1. The Stable (strongest cast shadow), stock against `pcss`, same frame: the character's shadow sharp at the
   boots and soft at the head. If nothing changes, confirm `7b35ad356a867f43` is in the built set.
2. `NXR_PCSS_DEBUG=1` on the resolve shows the penumbra radius (black at contact, white at 9 cm).
3. Peter-panning: the caster's 2.8 cm constant bias is still there. Set `NXR_PCSS_CASTER_BIAS` to 0.004, then
   0.0055, and watch the character's own lit surfaces for acne. Offline the receiver-plane bias holds with the
   caster bias at zero; whether the character model's self-shadowing does is a live question.
4. Strict UI gate, and `DM_NVN_GPUPROF=every:300` for the resolve and lighting passes.
5. Softness is `NXR_PCSS_LIGHT_SIZE` and `NXR_PCSS_MAX_RADIUS`; the defaults were chosen on the preview scene.

## 6. Limits

- Static world shadows are baked and unaffected (section 1). Softening those is a different job (the light map,
  or a larger caster set, which is an engine question).
- The assumptions that could not be checked offline: the map's clear value is 1 (lit off the map; the scissor
  inset suggests so), and the projection stays orthographic (the kernel's world size uses the matrix scale).
- Only one frustum fit and one cascade were seen. The two-cascade path is wired from the code and compiles; it
  has never had a second matrix to run on.
- Some timings were taken on a shared GPU (section 4); the two budget rows were not (three quiet runs each).
- The five shaders that sample the map at full size keep the game's filter (sections 2 and 4).
- The budget figures are from the preview scene, not the game: measuring in the game is the live track's first
  job (`DM_NVN_GPUPROF`).
- The preview's stock side is a transcription of the game's filter, not the game.

## 7. Reproduce

```sh
python3 -m unittest core.tests.test_pcss -v        # 20 tests; core suite 119
S=<a scratch folder outside the repository>
clang -O1 -fobjc-arc -o $S/pcss_preview core/shaders/preview/pcss_preview.m -framework Metal -framework Foundation -framework ImageIO -framework CoreGraphics
$S/pcss_preview core/shaders/env_pcss.metal $S/frame                 # frame_stock.png, frame_pcss.png (3840x2160)
$S/pcss_preview core/shaders/env_pcss.metal $S/frame view=shadow     # the shadow value alone
$S/pcss_preview core/shaders/env_pcss.metal $S/x bench=100           # the timing table
```

## Shade rules (31 December 2026)

The world light has two more rules on the shadow, and both undo a soft edge where no sun reaches: `min(shadow, max(baked, 0.01))`, and `if (shadow <= 0) colour += -0.05`. The patcher
follows them with `nxr_pcss_sun` and `nxr_pcss_dark` (`find_sun`, `find_dark`). Where the baked sun is above `NXR_PCSS_SHADE_TO` the first is the game's own number. `eb1eed7f602631ad`, one
of the five full-size shaders, gets the first rule only: its filter stays the game's. So the entry now names seven shaders.
