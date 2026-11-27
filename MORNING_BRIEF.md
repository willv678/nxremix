# Morning brief: Phase 4, lighting overhaul (2026-11-27)

## Play it now

```
cd ~/dev/nx-remix
python3 tools/nxremix.py run --game fire-emblem-three-houses
```

That starts FE3H on the **4K Phase 4 preset** (applied now: `--res 4k --shaders phase4`, cache `pbr-cache-p4`),
23 to 30 fps. Sandbox copy of the seed save (File 3); nothing is kept. Stop with
`python3 tools/nxremix.py stop --game fire-emblem-three-houses`.

For **smooth play** (the same Phase 4 look at 1440p, 54 to 60 fps, MetalFX-scaled on a 4K screen):

```
python3 tools/nxremix.py apply --game fire-emblem-three-houses --res 1440p --shaders phase4_1440p
python3 tools/nxremix.py run --game fire-emblem-three-houses --env DM_PRESENT_UPSCALE=metalfx
```

(MetalFX only acts when the window is larger than the picture: fullscreen on a 4K display.)
Back to 4K: `apply --res 4k --shaders phase4`. Phase 3 is still there: `--shaders phase3`.

## The showcase

```
open ~/games/FE3H-nxnative/010055D009F78000-work/nxremix/report/morning_showcase/index.html
```

Fifteen sliders: stock 1080p vs Phase 4, Phase 3 vs Phase 4, and Phase 4 vs Phase 4 + Nano, for the Stable,
Greenhouse, Marketplace, Officers Academy and Cathedral. Local only (game frames). The Phase 3 showcase is kept
at `report/morning_showcase_phase3/`.

## What landed (details in `docs/phase4.md`)

| what | where |
|---|---|
| **Deferred lighting patch** (`env_light`): FE3H's world light pass (8 permutations) found by structure; sun x1.7 with a golden tint, fills x0.65, ambient x0.62 and cooler, LPV and reflection probe lowered, a GGX sun specular on stone and wood (3 daylight permutations). Characters have their own pass and are untouched. | `core/shader_patcher/env_light.py`, `core/shaders/env_light.metal` |
| **Pre-UI sun bloom, haze, shafts** (`sun_post` + `sun_relay`): bloom from the thresholded HDR scene, warm aerial haze from scene depth (12 to 60 m), sun shafts towards the game's own sun position, relayed from its light-shaft pass through four alpha texels nobody reads. All inside the composite, before any UI. | `core/shader_patcher/sun_post.py`, `core/shaders/sun_post.metal` |
| **Parallax distance LOD**: full layers to 3 m, 4 layers by 7 m, off past 12 m (returns before the first texture sample). | `core/shaders/env_pbr_sample.metal`, `pom_lod` |
| **2K hybrid hero sets**: crafted layout and colour plus CC0 fine detail; 3 of 8 accepted (cobbles, paving, planks). | `core/assets/hero.py` (`hybrid2k`), `<work>/pbr-cache-p4` |
| Sets `phase4`, `phase4_1440p`; recipe cache `pbr-cache-p4`; tour waits out slow loads. | `game.json`, `scenes/tour.py` |

## Checks

- **Strict UI gate at zero tolerance: 0 of 368,401 HUD pixels changed, max difference 0** on the Stable,
  Marketplace and Greenhouse (4K stock shaders vs `phase4`), and again with the Nano cache.
- Tone, Phase 3 to Phase 4 (p50): Stable 103 to 124, Marketplace 114 to 127, Greenhouse 79 to 88, Cathedral 36 to 47,
  Academy 92 to 87 (its arrival is mostly shade, which went deeper). Clipping unchanged; black crush down everywhere.
- About 25 live runs, no crash, only the stock red lines. Suites green: core + CLI + new patch tests, res_scaler 31,
  critic 42, assets 143.

## Performance (GPU ms, median after arrival)

| scene | Phase 3 4K | Phase 4 4K | Phase 4 1440p |
|---|---|---|---|
| Stable | 33.3 (30 fps) | 36.8 (27) | |
| Marketplace | 37.3 (27) | 39.0 (26) | 16.5 (60) |
| Greenhouse | 39.7 (25) | 41.1 (24) | |
| Officers Academy | 44.1 (23) | 44.4 (23) | 18.5 (54) |
| Cathedral | 33.0 (30) | 35.4 (28) | |

## Honest notes

- **4K at 45-60 fps was not reached.** The parallax LOD saved about 2 ms, which the new lighting and post spent.
  Native 4K needs about 15 ms more cut (GTAO or parallax would have to go). The 45-60 fps tier is 1440p with
  the full Phase 4 look.
- **The jump over Phase 3 is real but not everywhere.** It is obvious in the Greenhouse (lattice sun bloom),
  Cathedral (window bloom, warm nave air) and Stable (golden afternoon). It is modest on the Marketplace, whose
  far wall turns a little milky in the haze, and small on the Officers Academy arrival, which is mostly shade.
- **Sun shafts are wired but not seen**: in all eight arrival cameras the sun is off screen (the relay reports
  it far outside the frame), so the shafts gate themselves off. They need a camera facing the sun to judge.
- First lighting pass (sun 1.45, ambient 0.8) was too polite; the shipped values are round 2.

## Phase 4 + Nano (your 25 custom 2K sets)

Run on all five scenes with `pbr-cache-nano` (`runs/p4_N_*`): no tile seams, same frame time, UI gate 0.
- Better: Stable rubble wall (crisper stones), Greenhouse flagstones (cleaner, sharper cracks).
- Worse: Marketplace cobble field (paler, flatter, more photographic, a visible repeat at mid distance) and
  paving (pale tops); Stable dirt loses its fine grain.
- Same: Academy, Cathedral.

The recipe stays on `pbr-cache-p4`. Suggested: a merged cache taking only the Nano wall and flagstone sets.

## Next

1. Merge the good Nano sets into `pbr-cache-p4`.
2. Judge the sun shafts with a camera facing the sun (`tour.py --walk` with a camera turn).
3. Native 4K speed: half-resolution GTAO (host side) is the next big win.
4. Pull the haze back on the Marketplace-type far walls (end distance or sky-only share).

Game-derived outputs: `~/games/FE3H-nxnative/010055D009F78000-work/nxremix/` (`runs/p4_*`, `report/p4/`,
`report/morning_showcase/`, `pbr-cache-p4/`). None are in git. Nothing pushed.
