# Water P6 handoff: ripples, Fresnel, sun glitter, depth absorption (offline track, 2026-11-27)

Branch `worktree-water`. Everything here was done offline: FE3H was never started, nothing ran live, and
`game.json`, `MORNING_BRIEF.md` and `docs/phase5.md` are untouched. The patch is not in any shader set yet;
section 6 lists what wiring it in takes.

State in one line: FE3H's water is two shaders; both are patched by structure, compile with no warning and build
into Metal libraries through `psrebuild.py` (stock and on top of the Phase 5 set), and the module is drawn and timed
in an offline preview at 0.53 ms for a full 4K screen of water (confirmed once on an idle GPU). It has not been
seen in the game, which this track was not allowed to start.

## 1. FE3H's water shaders

Method: every shader of `shader_map.tsv` (1372) described through `core/shader_classify/ktgl_reflect.py`
(technique, features, sampler and uniform names), searched for water, river, refraction, reflection, wave and
scroll names, then the MSL of the candidates read from the build's library (`b-ac039319bdb1.img`; the work
folder's `msl-stock` copy has no `.metal` sources). All read in place, nothing written there.

### Matched: two pixel shaders (and their vertex shaders)

| key | stage | technique | role | what it is |
|---|---|---|---|---|
| `08c8be382d21f7bc` | ps | `SRIVER-GbNPtRrSt` | ENV_WORLD / gbuffer | the water surface, written to the G-buffer |
| `4b10158fd1e5911f` | vs | `SRIVER-GbNPtRrSt` | ENV_WORLD / gbuffer | its vertex shader (not patched) |
| `cc18889aa0fe28b5` | ps | `PBDS-CllHfLpvOfRr` | ENV_WORLD / deferred_light | the water's lighting pass, with refraction |
| `a69280d6447e5a10` | vs | `PBDS-CllHfLpvOfRr` | ENV_WORLD / deferred_light | its vertex shader (not patched) |

The pass dumps behind `shader_roles.json` saw the surface pair in 12 G-buffer passes and the lighting pair in one
colour pass. The surface's pipeline is in the `pso_user.tsv` of nearly every run, the fishing pond runs included.
There is one water path in the game, not one per scene: pond, river and moat all go through these two.

**`08c8be382d21f7bc` (surface, G-buffer).** 292 lines, three colour targets.

- Samplers: `sRiverNormalMap` slot 0 (`fp_t_tcb_8`), the only texture it reads. `sRiverDepthMap` (slot 2) is in
  the reflection but this permutation does not sample it.
- Inputs: locn0 `.xy` surface uv, `.zw` normal map uv (both scrolled by the vertex shader); locn2 the vertex
  normal (`.w` a distance fade). The vertex shader also writes the world position to locn1, which the pixel
  shader does not take.
- Uniforms (`fp_c3` row): `mWV` 1-3, `fRrRefractiveIndex` 7.x, `fRrTransparency` 7.y, `vRrParam` 8, `vD2Z` 9,
  `vRrCameraPos` 10, `vRrCameraDir` 11, `vSurfaceColorScale` 12, `vAmbParam` 13, `vAlbedoColor` 14,
  `vReflectance` 15.
- What it does: one `.yw` sample of the normal map, doubled and added to the vertex normal's x and z, normalized,
  turned to view space and packed octahedral into target 1 xy. Target 1 z (gloss) is `vReflectance.w`. Target 0 is
  `vAlbedoColor` with alpha 0. Target 2 xy is the refractive index and the transparency.
- So: a single scrolling normal fetch. There is no second fetch, no time uniform, no cubemap and no blending
  here. The "dual scrolling uv" exists only as the two uv sets of locn0, and the second one is unused.
- Vertex side (`4b10158fd1e5911f`, for reference): `vSurfaceUVScale` 8 / `vSurfaceUVOffset` 9 make the surface
  uv. The normal uv is world xz times `vNormalParam` 5 plus `vSurfaceNormalUVOffset` 11 when
  `vSurfaceNormalUVScale` 10 z is not above 0, and the patch's own coordinates times row 10 plus row 11 when it is.

**`cc18889aa0fe28b5` (lighting with refraction).** 1569 lines, one colour target (the HDR light buffer).

| sampler | slot | member | use |
|---|---|---|---|
| `sLPVBuffer` | 0 | `fp_t_tcb_8` (array) | light propagation volume |
| `sRefractionMap` | 1 | `fp_t_tcb_A` | the scene behind the water |
| `sDepthMap` | 2 | `fp_t_tcb_C` | the depth behind the water |
| `sDepth` | 3 | `fp_t_tcb_E` | the water's own depth |
| `sGBuf0` / `sGBuf1` / `sGBuf2` | 4 / 5 / 6 | `fp_t_tcb_10` / `12` / `14` | albedo; normal xy + gloss; refractive index + transparency |
| `sAmbDif` / `sAmbSpc0` | 8 / 9 | `fp_t_tcb_18` / `1A` (cubes) | irradiance and reflection probes |
| `tCllLight*` | 18-20 | `fp_t_tcb_2C` / `2E` / `30` | clustered lights |

- Uniforms (`fp_c3` row): `litDir` 0-2, `litCol` 3-5, `vEye` 6, `cHFog` 7, `hFogParam` 8, `vClstZPrm` 11,
  `fDiffuseScale` 44.y, `vAmdLerpParam` 46, `vCameraPos` 47, `vCameraDir` 48, `vD2Z` 49, `mRrW2T` 50-52, `fog`
  53, `Scat` 54-57, `vAmbParam` 58, `vAmbDifScl` 59, `vAmbSpcScl` 60, `vAmbSpcWgt` 61, `mP2W` 62-65, `mV2W`
  66-68.
- What it does, in order: rebuilds the world position and normal; three directional lights with a Blinn-Phong
  highlight of power `2^(10 gloss + 1)`; the reflection probe at a mip set by the gloss, weighted by
  `F0 + (max(F0, gloss) - F0)(1 - N.V)^5` with F0 the albedo's alpha (0 for water, so the weight is
  `gloss (1 - N.V)^5`); then, in a branch taken when the transparency and the refractive index are above 0, a
  refracted lookup of `sRefractionMap` (falling back to the straight one when the refracted point is in front of
  the surface) and `mix(lit albedo, refracted scene, min(exp2(-thickness / transparency), 1))`; then the specular
  is added, then height fog and scattering.
- So the stock water already has depth extinction, but one grey value for all three channels; its Fresnel has no
  floor, so it reflects nothing looking down and at most `gloss` at the horizon; and the specular and the
  reflection do not fade at the shore.

### Looked at and not water surfaces

| what | keys | why not |
|---|---|---|
| FFT wave simulation (`ENV_WORLD` / `water_sim`) | compute `316db0c601524a39`, `d1a23a3e429255b8`, `b41cd45a77de3c5a`, `0752e6c985476a5a`, `3d8bd455d9d05d3b`, `ee345850eb6dbad3`; geometry `cdf3e15ca13348cc` | built into `main`: Phillips spectrum (`fPhillipsConst`, `vWind`, `fChoppyFactor`, `fTime`). Not fragment shaders. Not seen in any pass dump; whether the monastery water runs them is a live question. |
| `PBBTRFR-*` (16 pixel shaders) | | the name looks like "refraction" but the vertex shaders carry `tree_vWindDir`, `tree_vPhase`: tree fronds. |
| `PBB-...T0TeTn` (12 pixel shaders: texture-animated colour, emissive and normal map) | `4027afe5c47cd6f0`, `3909831914d71e91`, `710f7c8f9a0a3b63`, `d9a75d27c2946607`, `3556d004e1e149b0`, `8ddebcbbd1b5211a`, `612869b41ef37d59`, `3b51c1c05541ebe6`, `6873b1c7352b6fd6`, `609171068bfcfe23`, `db5b74d52252b96d`, `37210ed902987c8b` | scrolling uv on an ordinary material. Could be a fountain sheet or a waterfall, or lava or a banner; none was seen in a pass dump, so there is nothing to tell them apart offline. Not patched. |
| `G1E-CsDHHfMNPbPtR` effects (`FxRefraction`, `sGlsRfl`, `sRTT`) | 83 ps | the general particle and effect technique; the feature list is the generator's, shared by all of them. Splashes may be among them. |
| `PBKTF-GbLmOfPtRtt2` (`sRtt`, `sRtt2`, `uvOffset0`) | 22 ps | terrain with render-target layers, not water. |

## 2. The module: `core/shaders/env_water_p6.metal`

Two parts, called from the two shaders. Every strength at 0 returns the stock value.

**Surface (`nxr_water_ripple`, `nxr_water_gloss`).** Ripple octaves in two layers, three octaves by default and up
to eight. Layer A runs on the normal map's uv, layer B on the unused surface uv, so each layer moves as the game
scrolls that uv set. Each octave is a periodic polynomial profile, `(1 - 4x^2)^3` with x the turns from the nearest
crest (a peaked crest, a long flat trough), differentiated analytically. Each octave's crest line is pushed by the
octave before it, which belongs to the other layer and crosses it, so crests wander and end; the first is pushed by
a slow wave. The ripples use no trigonometry, exponential, root or division. The eight directions are an eighth of
a half turn apart, dealt between the layers, in ascending frequency. Anti-aliasing: an octave is weighted by
`max(1 - s^2 f^2 / 2, 0)`, f being the phase it covers in one pixel, taken per direction from the uv's screen
derivatives (waves running across the view survive longer than waves running along it). That is 0 from 4.4 pixels
a wave down and never above the Gaussian it stands in for. What was filtered out goes to the G-buffer gloss by a
rational fit to Toksvig's rule on the lighting pass's own power (within 0.025 of it at gloss 0.85), so far water
gets a wider, calmer highlight instead of noise.

**Lighting (`nxr_water_schlick`, `nxr_water_fresnel`, `nxr_water_body`).** Schlick with F0 0.02 replaces the stock
reflection weight. Absorption is per channel (`NXR_WATER_ABSORB`, default 2.4 / 0.72 / 0.95 times the game's own
optical depth), with the game's own exponential, `exp2(-od k)`. The game's deep
colour is tinted towards emerald at the same luma, and the body is scaled by 1 - F. A GGX sun highlight is added
from three cosines the pass already has (N.V, N.L and V.L give N.H and V.H without building the half vector), with
one division; its lobe comes from the pass's own specular power, so it widens where the surface shader lowered the
gloss; it is capped, and skipped where it cannot reach 0.002. An edge factor, `smoothstep(0, 0.14, thickness)`,
multiplies the reflection, the glitter and the game's own specular, so at the shoreline the water is the refracted
scene alone.

| define | default | |
|---|---|---|
| `NXR_WATER_RIPPLE` / `NXR_WATER_STRENGTH` | 1 / 1 | the surface part / the lighting part |
| `NXR_WATER_OCTAVES` | 3 | 2, 3, 4, 6 or 8; cost in section 5 |
| `NXR_WATER_FREQ_A`, `NXR_WATER_FREQ_B` | 14, 19 | first octave, cycles per uv unit of each layer. **Depends on the game's uv scale, which is not known offline** |
| `NXR_WATER_LACUNARITY` | 2.3 | second octave over the first |
| `NXR_WATER_SLOPE` | 0.10 | slope of the first octave |
| `NXR_WATER_TEX_KEEP` | 0.35 | share of the game's normal map kept |
| `NXR_WATER_WANDER`, `NXR_WATER_AA`, `NXR_WATER_TOKSVIG` | 0.45, 1.0, 1.0 | crest push in wavelengths, filter footprint, variance to roughness |
| `NXR_WATER_FRESNEL`, `NXR_WATER_F0`, `NXR_WATER_REFLECT` | 1, 0.02, 1 | |
| `NXR_WATER_ABSORB`, `NXR_WATER_DEEP` | (2.4, 0.72, 0.95), (0.54, 1.10, 0.93) | |
| `NXR_WATER_EDGE` | 0.14 | shore fade, world units of thickness |
| `NXR_WATER_SUN`, `NXR_WATER_SUN_TIGHT`, `NXR_WATER_SUN_ROUGH`, `NXR_WATER_SUN_MAX`, `NXR_WATER_SUN_EPS` | 0.3, 0.35, 0.11, 16, 0.002 | |

## 3. The patcher: `core/shader_patcher/water.py`

Two patchers, registered in `patchers.PATCHERS` when the module is imported. Both find their hooks by structure
and only add lines (a test checks every stock line survives in order).

- `water_surface`: finds the one top-level two-channel sample of the normal map, follows each channel to
  `fma(c, 2.0, <vertex normal x or z>)` and `+ (-1.0)`, and right after the later of the two replaces both by
  `nxr_water_ripple(...)`. The gloss channel of target 1 goes through `nxr_water_gloss` before the return. The
  second uv set is taken when the sampled uv is the `.zw` of an input (`second_uv` in the report); otherwise layer
  B gets the first uv turned a quarter.
- `water_light`: reuses `env_light.find_sun_terms` for the world normal, the view vector and the sun's N.L; finds
  N.V, its clamp and `(1 - N.V)^5`; makes Schlick's term once after the clamp and passes every top-level
  `fma((1 - N.V)^5, ..)` through `nxr_water_fresnel` (two in FE3H); finds the refraction branch (the sample, the
  `exp2`, the three mixed channels), records the optical depth and the refracted colour inside it, and where the
  three channels are copied out after the branch replaces them by `nxr_water_body(...)`. The specular the game adds
  afterwards is found from those additions, so the edge factor can fade it. The pass's own specular power
  (`exp2(fma(gloss, 10.0, 1.0))`) is passed in where the body has it (`power` in the report).

Recipe entries: `recipes/fire-emblem-three-houses/water_p6_patches.json` (`water_surface_p6`, `water_light_p6`).

## 4. Verification

- **Compile, real shaders**: `python3 -m core.shader_patcher.water --title 010055D009F78000 --extract <build>/extract/v327680 --library <build>/shader/cache/b-ac039319bdb1.img --roles recipes/fire-emblem-three-houses/shader_roles.json --main-bin <work>/re/main.bin`
  patches `08c8be382d21f7bc` and `cc18889aa0fe28b5` and compiles both with the chain's own flags: 0 errors, 0
  warnings. With `--base <work>/cli/shaders/phase5/src` (the lighting shader as Phase 5's `env_light_p5` leaves it):
  the same. The module alone also compiles with `-Wall -Wextra`.
- **Libraries**: `tools/psrebuild.py <key> <patched msl> <scratch>/b-ac039319bdb1 --stock <build>/shader/cache/b-ac039319bdb1`
  builds `_b` and `_bx` for both keys (and for the lighting shader on top of Phase 5). The same path on the unedited
  MSL gives byte-identical files to the stock library for both keys, so it is the build the host would load. Its
  flags leave unused-function warnings on: the patched shaders give the same list as before the patch (the chain's
  own `dm_bmix`, and Phase 5's two on its file). No host loaded them: that needs the game.
- **Unit tests**: `python3 -m unittest core.tests.test_water` (23 tests): hooks and their exact placement, lines
  only added, refusals, switches, both orders with `env_light`, the formulas mirrored in Python at the module's
  defaults (profile and its slope, filter weight against the Gaussian, footprint form, Toksvig fit, absorption,
  the glitter's cosine identities and folded GGX, its early-out bound), the recipe file, and the
  real shaders when the build is on the Mac. Whole core suite: 122 pass, 5 skipped (the numpy ones, as before).
- **Preview**: `core/shaders/preview/water_preview.m` (build line in its header). A procedural pond with a pebble
  beach, ray-marched; a water pixel goes through the stock math as read from the two shaders, and the module is
  called with the same arguments as the patcher's hook lines. Inspected at full size from three cameras: from
  above the right half is dark and clear with a sand-to-emerald gradient, small separate glints and no line at the
  shore; from eye height the far water mirrors the sky and tree line and the near water shows the bed; low towards
  the sun there is a glitter path; at the far end nothing sparkles on single pixels.
  With three octaves the far water at eye height reads as a fairly regular cell pattern; 6 or 8 octaves break it
  up more. The stock side is a stand-in built from the shader's formulas with made-up art values, not the game.
- **Motion**: `core/shaders/preview/water_motion.py` draws 12 frames 1/60 s apart from the low camera, each at
  960 x 540 and at 3840 x 2160 averaged down 4 x 4 (what each pixel should be), and reports two RMS figures on the
  tonemapped picture (0..255). Flicker is the change between frames that the averaged picture's change does not
  explain; error is the plain difference from the averaged picture.

  | | far flicker | near flicker | far error | near error |
  |---|---|---|---|---|
  | stock stand-in | 1.71 | 0.86 | 17.0 | 0.89 |
  | P6, 3 octaves (default) | 1.98 | 0.56 | 38.0 | 0.77 |
  | P6, octave filter off | 3.85 | 0.56 | 36.1 | 0.63 |
  | P6, 6 octaves | 2.28 | 0.88 | 40.2 | 2.63 |
  | P6, 8 octaves | 3.01 | 1.18 | 42.0 | 2.58 |

  Reading: the octave filter halves the far water's shimmer (3.85 to 1.98). P6 at the default still shimmers a
  little more than the stock stand-in far away (1.98 against 1.71) and less near the camera; more octaves shimmer
  more. The far error is high for P6 with or without the filter: looking at the pictures, it is mostly ripples a
  few pixels long that the true average keeps and the filter removes, plus the stronger mirror contrast, not
  single-pixel noise; it is a difference from the ideal picture all the same. The preview's reflection is blurred
  over the lobe the gloss gives, as the game's probe mips do; how much the real probe blurs is not known offline.
- Not checked, because they need the game: the real normal map and probe, real camera motion, the strict UI gate,
  and anything on the real picture. No offline step can stand in for that.

## 5. Cost

`water_preview` times a full 4K screen of water without the ray march, stock side against P6 side (GPU time per
command buffer, 200 frames a side; Apple M2 Pro). The gloss comes from a uniform so neither side can fold it, as in
the game where it comes from the G-buffer. Another session's FE3H was on the same GPU for most runs, which wrecks
the medians, so the table gives the least values. One run of the default caught the GPU idle: median 0.531 and
least 0.531, the same as the least value of every shared run, so the least values can be trusted.

| | added GPU ms, full 3840 x 2160 of water |
|---|---|
| lighting part only (`NXR_WATER_RIPPLE=0`) | 0.19 |
| ripples only (`NXR_WATER_STRENGTH=0`) | 0.33 |
| 2 octaves | 0.45 |
| **3 octaves (default)** | **0.53** |
| 4 octaves | 0.59 |
| 6 octaves | 0.73 |
| 8 octaves | 0.88 |

The default is under the 0.6 ms target with water on every pixel, and so, barely, is 4 octaves; 6 and 8 are over
it for a full screen and under it while water covers less than about 82% and 68% of the frame (scaled, not
measured). The default is three octaves because of this target: 6 or 8 look less regular (section 4) and are the
better choice wherever water is a small part of the frame. The first version (eight octaves of sines and
exponentials) was 2.26 ms. What moved it: a polynomial profile, a per-layer pixel footprint, no bend pass, fewer
octaves, and fewer divisions (one version of the lighting part had seven a pixel, now one; removing plain
arithmetic barely registered). These are the preview's numbers: in the game the surface part runs in the G-buffer
pass and the lighting part in its own pass, on water pixels only, and the frame cost there has not been measured.
Measure it with `DM_NVN_GPUPROF=every:300`. The earliest timings in this session were a ray-marched 4K benchmark
run for about ten seconds while another session's game was up; they are not used here.

## 6. Wiring it in (not done here)

1. `core/shader_patcher/patchers.py`: one line at the end, next to the `env_light` and `sun_post` imports:
   `from . import water  # noqa: E402,F401`. Until then `apply.py` and `nxremix.py` do not know the two patchers.
2. Move the two entries of `water_p6_patches.json` into `shader_patches.json`, after `env_light_p5`.
3. Add `water_surface_p6` and `water_light_p6` to a set in `game.json` (a new `phase6` rather than `phase5`).
4. No host change and no new texture slot: both shaders use only what the game already binds.

## 7. First things to check live

1. **Ripple scale.** `NXR_WATER_FREQ_A` / `_B` assume the normal map repeats about every 8 m. Read the vertex
   shader's uniforms once (`DM_NVN_CBDUMP_KEY=4b10158fd1e5911f`: row 5 `vNormalParam`, rows 8 and 9 the surface
   uv) and set them so the first octave is about 0.5 m.
2. **Does the surface uv scroll?** If row 9 does not change between frames, layer B stands still while layer A
   moves through it. If the game leaves the surface uv constant, layer B is switched off. Neither is two
   travelling wave trains. The real fix is a time value in the pixel shader: a host hook (a frame counter in a
   fragment buffer, as shell grass has) would be a proposed nxnative PR, not something to add quietly.
3. **Octaves.** If the pond is a small part of the frame, as in the fishing arrival view, 6 or 8 octaves cost a
   fraction of the table above and look less regular.
4. **Two sun highlights.** Phase 5's `env_light_p5` already adds `nxr_ggx_sun` to `cc18889aa0fe28b5`, and it reads
   G-buffer target 2 as baked light and sun visibility. For water that target holds the refractive index and the
   transparency, so that term is scaled by the wrong values today. With P6 on, give `env_light_p5` `ggx: false` for
   this key (or exclude it by `sub`), and decide whether P6's sun colour should take `NXR_SUN_K`.
5. **No shadow on the glitter.** This pass has no shadow sampler; the game's own sun term on water is unshadowed
   too. Water under a bridge will glint. `NXR_WATER_SUN=0` turns it off.
6. **Edge and absorption units.** `NXR_WATER_EDGE` is in world units and assumes metres; the absorption rides on
   the game's `fRrTransparency`. If the pond goes opaque green a metre out, lower `NXR_WATER_ABSORB`.
7. **Gloss.** `vReflectance.w` is unknown offline (the preview assumes 0.85). It sets the reflection's mip and the
   glint size, and the gloss fit is tuned around that value.
8. The strict UI gate on the fishing pond, and frame time with `DM_NVN_GPUPROF`.

## 8. Files

| file | |
|---|---|
| `core/shaders/env_water_p6.metal` | the module |
| `core/shader_patcher/water.py` | the two patchers and the compile-check command |
| `core/shaders/preview/water_preview.m` | the offline preview and timing |
| `core/shaders/preview/water_motion.py` | flicker and error over consecutive frames, through the preview |
| `core/tests/test_water.py` | 23 tests |
| `recipes/fire-emblem-three-houses/water_p6_patches.json` | the recipe entries, not yet referenced |
| `docs/water_handoff.md` | this file |

Nothing game-derived is in the repository: the test fixtures are hand-written, the preview is procedural, and the
patched MSL, the built libraries and the preview pictures were written to a scratch folder outside it.
