# Phase 6 live (2026-11-28)

Phase 6 runs live as `phase6_fast` at 1800p on the pinned host: six scenes captured, 0 changed HUD pixels in each.
It is 2 to 4 ms slower than Phase 5, not faster. Details in `docs/phase6.md`.

- Merged `worktree-p6-bringup` (`ba7feb6`) and `worktree-showcase-site` (`d50c4c6`) into `main`; the Lake Teutates
  route and the red enemy preview fix are kept.
- Greenhouse window shafts fixed (about half the strength, warm instead of leaf green, depth-gated).
- The camera block never fired at first, and the half-size bounce speckled. Cause: the host compared the table's
  16-digit keys with live keys that end in `_b`. Fixed in nxnative `worktree-nxremix-p6-host` `c1c00f42`, host
  rebuilt; history is usable and the speckle is gone.
- `phase6_fast_water` (opt-in): water patches seen clean on the lake, +3.1 ms there.
- Tests after the merges: core 469, tools 206, critic 42, assets 195, all pass.
- Not done: 4K, the sky clouds judged live, a frame-time drop.
- Applied now: `phase6_fast` at 1800p. Launch: `python3 tools/nxremix.py run --game fire-emblem-three-houses`.

| scene | Phase 5 1800p | Phase 6 1800p |
|---|---|---|
| Stable | 19.4 ms (52 fps) | 22.0 ms (45 fps) |
| Marketplace | 23.1 ms (43 fps) | 26.8 ms (37 fps) |
| Greenhouse | 24.4 ms (41 fps) | 28.2 ms (35 fps) |
| Officers Academy | 25.8 ms (39 fps) | 30.2 ms (33 fps) |
| Cathedral | 22.3 ms (45 fps) | 24.5 ms (41 fps) |
| Battlefield (Lake Teutates) | 22.9 ms (44 fps) | 24.6 ms (41 fps) |

Phase 6 is `phase6_fast`. Phase 5 is this session's `phase5_1800p` with the shaft fix (battlefield: Phase 5's own run).

# Morning brief: Phase 5, light in the air and on the floor (2026-11-27)

## Play it now

```
cd ~/dev/nx-remix
python3 tools/nxremix.py run --game fire-emblem-three-houses --env DM_PRESENT_UPSCALE=metalfx
```

That starts FE3H on the **Phase 5 preset at 1800p, MetalFX-scaled to a 4K screen** (applied now: `--res 1800p --shaders
phase5_1800p`, cache `pbr-cache-p5`, host nxnative `nxremix-gbuf`), windowed, with sound: **41 to 48 fps** in the three
heaviest scenes. (MetalFX acts when the window is larger than the picture: fullscreen on a 4K display.) Sandbox copy of
the seed save; nothing is kept. Stop with `python3 tools/nxremix.py stop --game fire-emblem-three-houses`.

Native 4K (28 to 38 fps): `python3 tools/nxremix.py apply --game fire-emblem-three-houses --res 4k --shaders phase5`,
then `run` as above (launched and stopped once through this exact path to check it). A locked 60: `--res 1440p --shaders
phase5_1440p`. Phase 4 is still there: `--shaders phase4`.

## The showcase

```
open ~/games/FE3H-nxnative/010055D009F78000-work/nxremix/report/morning_showcase/index.html
```

Eleven sliders: stock 1080p vs Phase 5 and Phase 4 vs Phase 5 for the Stable, Greenhouse, Marketplace, Officers Academy
and Cathedral, plus the Lake Teutates battlefield (stock vs Phase 5, 1800p), with full-size crops (Cathedral reflections and shaft, Greenhouse shafts, Stable contact shadows).
Local only (game frames). The Phase 4 showcase moved to `report/morning_showcase_phase4/`.

## What landed (details in `docs/phase5.md`)

| what | where |
|---|---|
| **Where the 4K frame went**: per-pass GPU timing showed the composite at 17.6 ms of 33 (bloom 8.2, GTAO 7.0); parallax's whole pass is 4.6 ms. | `DM_NVN_GPUPROF`, `docs/phase5.md` 1 |
| **Bloom through the game's own quarter-size chain**: its bright pass rethresholded (1.3, soft knee); walls and floors stop glowing, windows and sky still do. Replaces 8 ms of full-size taps. | `bloom_bright`, `core/shaders/bloom_bright.metal` |
| **Haze that knows it is indoors**: from 45 m, scaled by a sky fraction (quad-shared depth grid); interiors keep 10%. The Cathedral nave and the Marketplace gate are crisp again. | `sun_post_p5`, `post_light.metal` |
| **Window god rays**: shafts marched over the bloom texture towards the sun's screen direction (from above when none is relayed). Greenhouse lattice and the Cathedral's altar window. | `post_light.metal` |
| **SSR on polished floors**: new host hook exposes the G-buffer (normal + gloss) to the composite; reflections gated on gloss and a world-up normal; quad-shared 16-step march with refinement. The Cathedral aisle mirrors the characters and pews. | `DM_EXPOSE_SCENE_GBUF` (nxnative `nxremix-gbuf`, `5ec33c0e`, proposed PR, not pushed), `post_light.metal` |
| **Contact shadows**: short depth march towards the relayed sun, within 30 m; no halo or acne seen. | `post_light.metal` |
| **Quad-shared GTAO**: four directions per 2x2 quad for the taps of one. | `gtao_p5` |
| **Deeper sun shadows**: shadow power now reaches the game's own sun term (1.35). | `env_light_p5` |
| **Character grounding**: Fresnel key rim towards a warm back light, warm ground bounce; tuned down once when it speckled cloth. | `char_npr_p5` |
| **Steeper parallax LOD**: off past 10 m, 14 layers at most (0.5 ms). | `env_pbr_p5` |
| **Textures**: `pbr-cache-v5` checked live on five scenes; `pbr-cache-p5` = v5 with the Marketplace cobbles and paving from p4 (measurably sharper live). | `<work>/pbr-cache-p5` |

## Checks

- **Strict UI gate, zero tolerance: 0 of 368,401 HUD pixels changed, max difference 0** on all five scenes (Stable,
  Marketplace, Greenhouse, Officers Academy, Cathedral; final set and cache against 4K stock shaders, best pair over
  frame-counted bursts), on the grass run (Academy), and on the battlefield's HUD panels (403,730 pixels).
- Contact shadows judged at full size on the Stable (sawhorse, kerb), Marketplace (bench and table legs, post base) and
  Greenhouse (pot base, kerb foot): grounded, no halo or acne; a fine dither shows on vertical faces where the
  occlusion is partial.
- Offline suites green: core 99 (new `test_post_light.py`), res_scaler 32, critic 42, CLI 30, assets 143.
- About 45 live runs today; only the four stock `[RED]` shader-reflection lines, no crash.

## Performance (GPU ms, median over 240 frames after arrival)

| scene | Phase 4 4K | Phase 5 4K | Phase 5 1800p | Phase 5 1440p |
|---|---|---|---|---|
| Stable | 36.8 (27 fps) | 26.1 (38) | | |
| Marketplace | 39.0 (26) | 30.7 (33) | 22.0 (45) | 14.5 (60) |
| Greenhouse | 41.1 (24) | 32.7 (31) | | |
| Officers Academy | 44.4 (23) | 35.1 (28) | 24.7 (41) | 15.9 (60) |
| Cathedral | 35.4 (28) | 28.8 (35) | 20.7 (48) | 13.2 (60) |

## Honest notes

- **Native 4K at 40-60 fps was not reached; 4K output at 41-48 fps was** (1800p rendered, MetalFX to the 4K screen). Native
  4K is about 9 ms faster than Phase 4 but sits at 28-38 fps: the G-buffer (5-12 ms by scene) and world lighting
  (4-7 ms) alone are 15-19 ms in the Academy at 4K, before any post, so native 4K at 40 fps would need the game's own
  passes cut, not only ours. A host-side lower-resolution GTAO pass is the next cut of ours. 1440p is a locked 60.
- **"Half-res post" was done without a new host pass**: the bloom and the shafts use the game's own quarter-size chain;
  GTAO, SSR, contact shadows and the sky test share work across each 2x2 quad. A real half-size render target would
  need a host change; it was not needed for these.
- **Battlefield reached** through the calendar from File 3 (`scenes/battle_lake.sh`: Sunday, Battle, Battle at Lake
  Teutates), not the Remire save (the save list ignores injected presses). 44 fps at 1800p, HUD panels pixel-identical.
  It caught a real regression: the red enemy previews turned grey (Phase 5's character key rim plus AgX); fixed with a
  red guard, checked live.
- **Shell grass on the battlefield**: the ground textures are tagged and the terrain shaders now take the grass hook
  (16 of 19), and the host draws the shells (+4.9 ms), but from the battle map's steep camera no blades show: shells move
  up the screen, which only works for eye-level cameras. On the monastery lawn it works (+13.6 ms at 4K, opt-in).
- **v5 textures**: good on walls, flagstones, the Cathedral marble and planks; the Marketplace cobbles and paving read
  softer than the Phase 4 sets, so those two stay on p4.
- Nits: faint dotted grain in the SSR on the Cathedral's side marble; a fine contact-shadow dither on some vertical faces;
  Greenhouse shafts read slightly green.
- Run limit: boot to the save list takes about 150 s, so each run had a 360-600 s hard limit instead of 120-180 s. The
  run wrapper never kills another session's game: it refuses to start while any `dmhost` runs and kills only its own.

## Also tried today, not adopted

- **Half-resolution GTAO in a host pass** (nxnative `350ef43a` + `a675ffeb`, `DM_NXR_HALF_KERNEL`, set `phase5h`): the
  host now runs our kernel right after the G-buffer pass (0.9-2 ms) and the composite reads it from slot 5. One slice:
  26.7 ms in the Cathedral (from 28.8) but a cross-hatch on the floor; two slices and a 3x3 filter: clean except faint
  streaks, and 28.8 ms. No faster than the quad-shared GTAO at equal quality, so not adopted.
- **Shell grass** (`phase5g`, `run --grass`): works on Phase 5 (blades on the Academy lawn, no artifacts, UI gate 0) but
  costs +13.6 ms at 4K. Opt-in.

## Next

1. Make the half-size pass pay: temporal accumulation (keep last frame's AO, reproject by depth) on top of the fixed trigger.
2. Shell grass for steep cameras (battle maps): shells offset along the surface normal instead of up the screen.
3. Tame the SSR grain on the side marble (a thicker hit window or a 2x2 blur of the hit mask).

Game-derived outputs: `~/games/FE3H-nxnative/010055D009F78000-work/nxremix/` (`runs/p5*`, `p5/`, `report/p5/`,
`report/morning_showcase/`, `pbr-cache-p5/`). None are in git. Nothing pushed.
