# Scene-adaptive grade: handoff (2026-11-27, offline track)

Branch `worktree-adaptive-grade`. Nothing here was run in the game: every number below comes from captured frames
and the Metal compiler. `game.json`, `shader_patches.json`, `MORNING_BRIEF.md` and `docs/phase5.md` are untouched;
adopting this is three small edits listed under "To adopt".

## What is in the branch

| file | what |
|---|---|
| `core/shaders/adaptive_grade.metal` | the module: environment weights, grade, guard, key relay |
| `core/shader_patcher/adaptive_grade.py` | patchers `adaptive_grade` (composite) and `grade_key` (the game's adaptation pass) |
| `core/shaders/adaptive_grade_ref.py` | Python reference of the module's math, tunables read from its `#define`s |
| `core/shaders/preview/grade_cal.m`, `grade_cal.py` | Metal calibration harness and its driver |
| `core/tests/test_adaptive_grade.py` | 24 tests (core suite: 123 pass, 5 skipped as before) |
| `recipes/fire-emblem-three-houses/adaptive_grade_patches.json` | proposed patches `sun_post_ag`, `adaptive_grade`, `grade_key` and set `phase5_ag` |
| `recipes/fire-emblem-three-houses/grade_cal_scenes.json` | the eight frames the harness runs over (paths in the work folder) |

## How it decides where it is

The brief asked for classification from quarter-size luminance taps, the sky share and the adapted exposure. Two
findings changed that:

1. **Taps cannot pay for it.** 24 scene and depth taps per 2x2 quad (six a pixel) cost **2.0 ms at 4K** in the
   harness; even two taps a pixel cost 0.55 ms. The budget was 0.4 ms for everything.
2. **FE3H's adapted exposure carries nothing.** Its adaptation pass (`9d57cbd5a45eb396`) clamps the exposure to
   `vExposureRange`, which is (1.0, 1.0) in the Stable dump (`dumps/3d_scene/C3_cb`): the 1x1 texture the composite
   samples always holds 1.0. Only the Stable was dumped; other scenes were not checked.

But the game still measures the frame every frame for that unused adaptation: quarter-size scene (`2e7a0d00b92877b6`),
`log2(Rec.601 luminance + fLumDelta)` into 64x64 (`f0f32908b7dfc45d`, fLumDelta 1.0), averaged to 1x1. So:

- **`grade_key`** patches the adaptation pass to pack that mean luminance into the low bits of the exposure it
  writes (R32Float): exposure in steps of 1/1024, the key in the fraction, low-passed frame to frame (8% a frame).
  A shader that does not unpack sees an exposure off by at most 0.05%.
- **`adaptive_grade`** reads the key from the sample the composite already takes, and the sky share from
  post_light's `nxr_pl_sky` (already computed). No new taps.

Weights (always sum to 1): `outdoor = lit + open - lit*open`, `w_exterior = outdoor * sunny`,
`w_shaded = outdoor * (1 - sunny)`, `w_interior = 1 - outdoor`, with `lit`, `sunny` smoothsteps of the key and `open`
a smoothstep of the sky share; plus `dark` (toe protection, covers night maps). It classifies by light level, which
works because the exposure is fixed. `nxr_ag_env_taps` keeps the tap version for a game with no such pass (2 ms).

## The grade

On luminance in stops around 0.18, chromaticity kept; then a guard after the tonemap.

- Exterior: shadows down up to 0.22 stops around -3.2 stops (nothing at black), highlight roll-off with a golden tint,
  haze from 45 m (10%), bloom weight 0.38.
- Interior: no haze, roll-off from +1 stop with a warm tint, bloom 0.55, what post_light added on polished floors
  (G-buffer gloss and up-normal gate) times 1.5.
- Shaded: 20% more slope around the frame's own key, at most 0.1 stop anywhere, the key maps to itself. No local
  filter: a sharpening-style clarity was rejected because it amplifies texture grain.
- Dark: 0.45 stop toe lift below -2.5 stops.
- Bloom added is `b / (1 + 0.6 * luminance(b))`, so a flooding window gets less.
- Guard: largest channel bent under 0.985 (sRGB code 253), black lifted to code 1.

## Results on captured frames

`python3 core/shaders/preview/grade_cal.py --scenes recipes/fire-emblem-three-houses/grade_cal_scenes.json --work <work> --time 60`
writes `/tmp/nxr_grade_cal/<scene>_strip.png`, `_crop.png`, `_after.png` and `summary.json`. Stable, Marketplace,
Greenhouse, Academy, Cathedral are the final Phase 5 frames (`runs/p5F_*`); Fishing, Entrance, Dining only exist as
Phase 3 frames (`runs/w13_final_*`), so their keys are about half a stop brighter indoors than Phase 5 lighting
would give. (`captures/` holds only Stable-era frames, so the harness reads `runs/`.)

| scene | key | ext | int | shd | dark | p01 | p05 | p50 | p95 | clip % | crush % |
|---|---|---|---|---|---|---|---|---|---|---|---|
| stable | -2.21 | 1.00 | 0.00 | 0.00 | 0.00 | 1 > 2 | 9 > 7 | 113 > 113 | 169 > 169 | 0 > 0 | 0.377 > 0 |
| marketplace | -1.74 | 1.00 | 0.00 | 0.00 | 0.00 | 0 > 1 | 7 > 5 | 116 > 116 | 205 > 202 | 0 > 0 | 0.747 > 0 |
| fishing | -1.88 | 1.00 | 0.00 | 0.00 | 0.00 | 0 > 1 | 5 > 4 | 108 > 108 | 201 > 199 | 0.021 > 0 | 1.026 > 0 |
| academy | -2.71 | 0.06 | 0.00 | 0.94 | 0.00 | 2 > 3 | 16 > 16 | 81 > 78 | 145 > 149 | 0.025 > 0 | 0.213 > 0 |
| entrance | -4.00 | 0.00 | 1.00 | 0.00 | 1.00 | 0 > 1 | 1 > 3 | 33 > 33 | 75 > 75 | 0 > 0 | 1.959 > 0 |
| greenhouse | -2.36 | 0.81 | 0.00 | 0.19 | 0.00 | 0 > 1 | 3 > 3 | 88 > 87 | 180 > 178 | 0.614 > 0 | 1.743 > 0 |
| dining | -3.31 | 0.00 | 0.92 | 0.08 | 0.42 | 0 > 1 | 3 > 4 | 42 > 42 | 127 > 127 | 0.003 > 0 | 0.615 > 0 |
| cathedral | -3.56 | 0.00 | 1.00 | 0.00 | 0.90 | 0 > 1 | 1 > 2 | 34 > 34 | 126 > 127 | 0.228 > 0 | 3.683 > 0 |

Statistics are as `core/critic/compare.py` counts them, outside the `explore_hud` boxes; "before" crush includes HUD
text outlines (only the HUD's opaque cores are boxed). Sky share was 0 in all eight (stand-in depth, see limits).

By eye, at half size and 1:1: the Cathedral stays dark, its window keeps a warm tone instead of flat white, with a
slightly grey top where the frame was already clipped; the Marketplace is the same picture with slightly deeper
shadow; the Greenhouse's windows glow a little less; the Academy's mortar and stone separate more with no grain or
halo. The change is small everywhere. The dark square around the day counter in the crops is the harness's HUD box,
not the shader.

### Cost (GPU, 4K, Apple M2 Pro, harness)

| | ms |
|---|---|
| tonemap alone (AgX) | 0.46 |
| module, interior (no haze) | +0.42 |
| module, exterior or shaded (haze: one depth sample) | +0.54 |
| its bloom taps (replace post_light's seven, not extra) | +0.35 |

**The 0.4 ms budget is not met on its own: 0.42 to 0.54 ms.** In set `phase5_ag` sun_post's own haze is off, which
removes its depth sample, so the net change against `phase5` should be near 0.4 ms, but that is an estimate, not a
measurement. Timings on this Mac were noisy (other GPU work); these are the fastest of 60 interleaved runs. Measure
live with `DM_NVN_GPUPROF=every:300`. If it must come down: drop the module's haze and keep sun_post's (-0.12 ms).

## Guarantees and their limits

- `clip_pct == 0` and `crush_pct == 0` hold for the value the composite writes after AgX, for any HDR input and any
  weights (tests `Guard`). They do not cover anything the game applies after its white scale (HSV, sepia, limb
  darkening in the other permutations) or the UI.
- Transitions: 0.02 stops of key moves any grey by at most 2 codes; a full-stop cut in the measurement spreads over
  about 60 frames, worst frame 6 codes. One twelfth-step of post_light's sky share moves a grey by at most 3 codes:
  that input is quantised, so "zero popping" is bounded, not exact.
- The shader and the Python reference agree to 2e-4 (`test_the_shader_agrees_with_the_reference`, GPU probe).
- Patched into the real composites `1abcf3e67b889673`, `b62363f4324d97db`, `d173c968bf96d599` and the adaptation pass
  `9d57cbd5a45eb396`: all compile with `xcrun metal` (`Fe3h` tests).

## Not verified, needs a live run

1. **The relay itself.** That the adaptation pass runs in every scene, that its target stays R32Float, and that the
   packed value survives to the composite. If nothing is packed the module falls back to a fixed daylight key
   (shaded grade, no toe), so it degrades to non-adaptive, not broken.
2. **Key thresholds.** Keys here come from inverting AgX on finished frames (post effects and HUD included), so the
   game's own numbers will differ by a few tenths of a stop. The Academy sits 0.19 stops from the interior ramp and
   the Cathedral 0.16 from the other side. `NXR_AG_DEBUG 1` draws the weights as a bar along the top; re-fit
   `NXR_AG_KEY_LIT` / `NXR_AG_KEY_SUN` / `NXR_AG_DARK` from that.
3. **Haze and the sky share.** No depth dump exists for these frames; the harness uses a stand-in (blue upper frame =
   sky, ground plane capped at 30 m), so haze was never visible offline.
4. **Reflection boost.** No G-buffer offline: compiled, never seen.
5. **Night and sunset maps.** No captures. By the math an open-sky dark frame gets the shaded grade with full toe.
6. **Exposure range in other scenes.** If a scene uses a real range, the key is still absolute (measured / exposure),
   but that path is untested.
7. **Strict UI gate** on the new set.

## To adopt

1. `core/shader_patcher/patchers.py`: `from . import adaptive_grade  # noqa: E402,F401` after the sun_post import.
2. Copy the three entries of `adaptive_grade_patches.json` into `shader_patches.json`.
3. Add set `phase5_ag` to `game.json` (order matters: `adaptive_grade` after `agx_hdr` and `sun_post_ag`).

Then `nxremix.py apply --shaders phase5_ag`, check the debug bar on the five scenes, GPUPROF, UI gate.
