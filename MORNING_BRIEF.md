# Morning brief: overnight remaster run (2026-11-27)

## Play it now

```
cd ~/dev/nx-remix
python3 tools/nxremix.py run --game fire-emblem-three-houses
```

That starts FE3H windowed, with audio, on the **4K preset** (the default, applied now): native
3840x2160, the full remaster look, 22 to 30 fps. It loads a sandbox copy of the seed save (File 3),
never your real save; nothing you do in it is kept. Stop it with
`python3 tools/nxremix.py stop --game fire-emblem-three-houses`.

For **smooth play** (the same look at 1440p, about 56 fps), switch first (no rebuild, a few
seconds), then run the same command:

```
python3 tools/nxremix.py apply --game fire-emblem-three-houses --res 1440p --shaders phase3_1440p
```

Back to 4K: `apply --res 4k --shaders phase3`. `status` shows what is applied.

## The showcase

```
open ~/games/FE3H-nxnative/010055D009F78000-work/nxremix/report/morning_showcase/index.html
```

Eight Monastery scenes, stock 1080p against the 4K quality preset, with a drag slider, a
full-resolution toggle and 1:1 crops. It is a local page (it holds game frames, so it was not
published anywhere).

## What landed (nx-remix `main`, nothing pushed)

| what | commits |
|---|---|
| Wave 0, the dirt fix: replacement maps were read at the game normal map's uv, not the albedo's (another uv set, axes swapped); now read at the albedo uv and carried into the normal map's frame. Normals layered over the game's own (whiteout) instead of replacing them; per-texture `relief`. Softer character rim. | `ec9fc66` |
| Eight repeatable scene routes (`scenes/tour.py`): Stable, Greenhouse, Marketplace, Entrance Hall, Officers Academy, Cathedral, Dining Hall, Fishing Pond. Frame-counted navigation with a still-field check and retries. | `fa14b51`, `5608dd8`, `b93b134` |
| 334 more textures dumped and classified (VLM plus hand fixes: 64 data maps, 25 cutouts, 44 character textures); 191 world PBR sets in `<work>/pbr-cache-v4` (3.5 GB). | `9e57cd7` |
| Hero materials: 7 crafted sets (rubble wall, paving, square paving, cobbles, two plank sets, stone wall), a lit offline preview, and a fix for a tile-border ridge that every learned height map had. | `4f518ab`, `fbfc88b`, `ad27852` |
| Exact parallax: the camera (40 degree vertical FOV) and the sun (30 degrees up) recovered from constant-buffer dumps, so a per-pixel view ray, sun-side self-shadow, and a grazing and distance fade (this fixed smeared cobbles). | `b123255`, `c41fa8d` |
| Hero round 3: ten more crafted surfaces (greenhouse flagstones with a new `flat_tops` key that removes their lumpy tops, five brick walls, two carved relief panels, three plank sets); 17 crafted in all. | `6330671` |
| Material fixes found by looking at every final frame: shallower relief on cobbles and paving, polished marble flat and glossy, crafted albedo colour taken from the source (the upscaler had added red speckle to the joints). | `4b5d8ed`, `4ab1bc5`, `bec5bf2` |
| CLI: recipe host is the combined nxnative build, `--experimental-grass`, `phase3_1440p`, the 1440p tier verified live through `nxremix.py run`. | `b93b134`, `1cea28a` |
| Final frames: `runs/w13_final_*` (seven scenes) and `runs/w9_final_stable`. | |
| Showcase generator (`tools/showcase.py`), Switch 2 blueprint (`docs/switch2_fortunes_weave_blueprint.md`), findings in `docs/phase3.md`. | `2ba2be6`, `445477a`, `1cea28a` |

nxnative (branches only, never merged into main, never pushed; proposed PRs, described in
`docs/nxremix_hooks_proposal.md` on each branch): `nxremix-ctl` (frame-counted `DM_CTL` lines
`mark`, `~f<n>` presses, `waitframes`, `shotf`, `shotat`; `ovrstats` override coverage),
`nxremix-grass` (shell grass host side), `nxremix-overnight` (both merged, `cdf477e2`),
`nxremix-grass2` (shell depth bias and register mask, `a69686e2`). The recipe runs
`nxremix-grass2`'s dmhost.

## Checks

- **Strict UI gate at zero tolerance passes on all three scenes with the recipe's own mask file:
  0 of 368,401 HUD pixels changed, max difference 0** (Stable, Greenhouse, Marketplace; 4K stock
  shaders against the 4K preset; `report/final/ui_*_recipe_tol0.png`). The mask's minimap boxes were
  corrected to its stated contract (opaque cores only): they had included the round minimap's
  see-through corners and anti-aliased ring, checked against stock frames of all eight scenes. The
  Marketplace pair uses stock shaders with the same host switches, because those switches move one
  NPC map marker 2 px whatever the shaders. At the 1440p tier (Stable, stock shaders against
  `phase3_1440p`): also 0 of 165,592 HUD pixels changed (`report/final/ui_stable_1440_tol0.png`).
- Tone: Stable p50 105 → 103, no clipping; Greenhouse p50 67 → 78 (brighter lattice sunlight, 0.4%
  clipped); Marketplace p50 123 → 113.
- Final re-verification at 08:40 (`runs/w28_cli1440`, `runs/w29_cli4k`): 1440p Marketplace 2560x1440,
  pool 4096, 55.6 fps, 73 overrides bound; 4K Greenhouse 3840x2160, pool 6144, 25 fps, 71 bound; no new
  red lines, clean stops. All suites green at the end: core and CLI 90, res_scaler 32, critic 42,
  assets 134 (pytest), showcase 4; nxnative host tests (every counter 0 failed) and t_remix_grass 18/18.
- Both presets verified live through `nxremix.py run` itself: 1440p (2560x1440, 56 fps) and 4K
  (3840x2160, 29 fps on the Stable), 90 of 191 overrides bound, clean stop, no host left behind.
- No crash in any of about 45 live runs; the same four stock "reflection conversion" red lines as
  the stock game, nothing new.
- Offline suites green: core and CLI (89), res_scaler (32), critic (41), assets (133), showcase (4);
  nxnative host tests and the grass and KTX2 GPU tests green on `nxremix-grass2`.

## Performance (Marketplace, GPU ms per frame, median after arrival)

| configuration | GPU ms | fps |
|---|---|---|
| 4K, stock shaders | 15.6 | 56 |
| 4K, AgX + GTAO + rim + new albedo | 25.2 | 40 |
| 4K, + new normal and roughness, no parallax | 27.3 | 36 |
| 4K, + cheaper parallax (`phase3lite`) | 33.0 | 30 |
| 4K, full preset (`phase3`) | 37.4 | 26 |
| 4K, full preset, 2048 shadow map | 36.9 | 27 |
| **1440p, full preset** | **15.1** | **56** |
| 1800p, full preset (`phase3_1800p`) | 25.1 | 38.5 |

All eight scenes at 4K: 22 to 30 fps. The 4096 shadow map costs 0.4 to 0.5 ms (Marketplace and Stable)
and is the default. 1800p needed a larger pool than computed: 4352 MB crashed at start, 6144 runs; the
recipe now records the verified pools. Switch with `apply --res 1800p --shaders phase3_1800p`.
Parallax is the biggest single cost (about 10 ms at 4K).

## Tried and left out, honestly

- **Shell grass** went through three rounds. Round 1 drew a black carpet through the Academy paving
  (a lawn mesh under the floor); a depth bias fixed it. Round 1 on the real courtyard lawn failed
  the visual gate (vertical smears, layer banding). Round 2 (root-coloured painted blades, no
  banding, distance fade) passes it live on open lawns: see `runs/w18_grass2_1/shots/walk_00.png`.
  A row of black blades at a paving step edge (the buried lawn's black baked light,
  `runs/w20_lawn_on_1/shots/walk_00.png`) led to round 3: no blades where the root's baked light is
  black. Live, the paving that grew spikes before is clean (`runs/w21_lawn_on_1`); that exact step
  edge was not re-framed. It is a toggle,
  not the default (about 4 ms at 4K; all eight scenes and the courtyard lawn checked with it on):
  `apply --game fire-emblem-three-houses --shaders phase3g`, then `run --game fire-emblem-three-houses --grass`.
- **Bloom**: the module widens the game's own bloom, and these daylight scenes have none to widen.
  It changes nothing yet; a real sun bloom needs a host-side blur pass.
- **CC0 photo materials**: palette-matched Poly Haven sets clash with the painted style on stone
  (crisp photo stones, near-black gaps). Not used; the crafted path won.
- **4K at 60**: not reached with parallax on. The play preset is 1440p for that reason.

## Next, in order of value

1. Parallax cost at 4K: a half-resolution height march or cheaper far layers (10 ms to win).
2. Shell grass: check more lawns (the Cathedral grounds, the training grounds) and make it default if they hold up.
3. A sun bloom from a host-side downsample of the scene (the module is ready to take it).
4. More crafted sets: the agent's rejects (two pavings, four walls, two cobbles) were too close to the plain cache to promote; the Dining Hall tables sit in an atlas.
5. MetalFX at present (`DM_PRESENT_UPSCALE=metalfx`) on top of the 1440p preset, for a 4K window.
6. Switch 2: `docs/switch2_fortunes_weave_blueprint.md` (Phase 0 is 9 steps; the shader patchers
   and the res profile need Switch 2 variants; it needs your go-ahead for an app build).

Game-derived outputs are in `~/games/FE3H-nxnative/010055D009F78000-work/nxremix/`
(`runs/w9_final_*` are the showcase frames, `report/final/` the UI gate sheets, `report/morning_showcase/`, `pbr-cache-v4/`). None are in git.
