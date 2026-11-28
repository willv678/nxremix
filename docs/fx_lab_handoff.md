# FX lab handoff: screen-space bounce, FE3H's camera, temporal reprojection (2026-11-27)

Branch `worktree-fx-ssgi-motion`. Offline only: the game was never started, no recipe file that `main` also edits
was touched (`game.json`, `MORNING_BRIEF.md`, `docs/phase5.md`), nothing was pushed. Everything below is new files.

What "verified" means here: the shaders compile inside FE3H's three real composite shaders on top of the full
Phase 5 set, and their arithmetic was executed on this Mac's GPU over made-up frames and compared with a Python
reference. What it does not mean: nobody has seen any of it in the game. The look, the noise and the frame time are
unknown until a live session runs the steps in section 4.

## 1. What is here

| file | what |
|---|---|
| `core/shaders/ssgi_bounce.metal` | The bounce: cosine-weighted rays marched over the scene depth, lit scene colour gathered where they land, added to shade. Off by default (`NXR_SSGI_STRENGTH 0.0`). |
| `core/shader_patcher/ssgi.py` | Its patcher. Follows `sun_post` with post_light and reuses its depth (slot 1), G-buffer (slot 4), scene texture, exposure and sky fraction. No new host hook. |
| `core/shaders/ssgi_reference.py` | The same steps in pure Python, and a made-up room (floor, two walls). |
| `core/shaders/temporal_reproject.metal`, `nxr_camera.metal` | Reprojection, validity, neighbourhood clip, running mean; the 160-byte camera block. Two host kernels under `NXR_TR_KERNEL`. |
| `core/shaders/temporal_reference.py` | Python reference, a camera of FE3H's shape, and `camera_block()`: the bytes the host hook must produce. |
| `core/shader_classify/camera_layout.py` | Survey of camera uniforms by shader role; decodes constant-buffer dumps and cross-checks them. |
| `recipes/fire-emblem-three-houses/camera_uniforms.tsv` | Where `mW2P` is in each of the 121 G-buffer vertex shaders (key, stage, block, offset). Reflection data only. |
| `core/shaders/preview/fx_run.m`, `core/tests/fx_harness.py` | Runs a fragment function on the GPU over raw float inputs and returns raw floats. Built into a temporary folder by the tests. |
| `core/tests/test_ssgi_bounce.py` (21), `test_temporal_reproject.py` (28) | The tests. |
| `docs/temporal_pipeline_spec.md` | The camera layout and the three host hooks. |

```
python3 -m unittest core.tests.test_ssgi_bounce core.tests.test_temporal_reproject -v     # 49 tests, about 15 s
python3 -m unittest discover -s core/tests -t .                                            # 148 (99 before); 5 skips are the older numpy tests
```

## 2. The bounce in one page

For each pixel that is not sky and nearer than 120 m: a few directions drawn with density cos / pi about its normal,
each marched 5 steps (quadratic, 500 cm or 60% of the pixel's depth at most). Where a ray first goes behind the
depth buffer, the scene point there is accepted if it lies within about 25 degrees of the ray; its lit colour
(`smplScene * exposure`) is what arrives. Anything else brings nothing. The mean over the rays times an albedo is
added.

- **Energy.** With that density the Lambert integral is albedo times the mean radiance, and a miss counts as zero.
  Every gate is in 0..1, the albedo is at most `NXR_SSGI_ALBEDO` (0.6), the result is capped
  (`NXR_SSGI_MAX` 0.35). So at strength 1 or under the module only adds light, per channel never more than
  albedo times the brightest radiance a ray found. Asserted on the shader's own GPU output.
- **Why it should not wash out shade or light up interiors.** Only radiance above 0.30 to 0.75 is a source
  (sunlit ground, a lit window); bright receivers take none (fades from 0.45 to 1.10); with no sky in frame the
  bounce is halved; a source in the receiver's own plane is skipped. In the test room a wall beside a sunlit floor
  takes a warm bounce at its foot that dies out up the wall, the floor itself takes none, and the same room with no
  sunlit patch is returned bit for bit.
- **Sharing.** Each pixel of a 2x2 quad marches one ray in its own quarter of the azimuths and elevations; the quad
  averages the four by depth and normal. Four stratified rays for the taps of one.
- **Radiance source.** The lit scene texture, not the bloom texture: `bloom_bright` keeps only what is above 1.3, so
  the quarter-size chain does not hold sunlit floors. The brief suggested the bloom buffer; it would have gathered
  windows and sky and nothing else.
- **Normals.** The G-buffer normal is in world space and the composite has no view matrix (spec, section 1). Until
  hook H1 exists, the receiver's normal is rebuilt from depth and the G-buffer is used only for the parallel-plane
  test, which needs no matrix. With H1 (`camera_buffer=26`) the G-buffer normal is used directly and back-facing
  sources are skipped. Both paths compile against the real composites and match the reference on the GPU.

A wrong turn worth knowing about: the first hit test compared view depths ("behind the scene by less than the step").
It rejected floors seen at a grazing angle, which is exactly the floor-to-wall case, and half the room stayed dark.
The cone test replaced it.

## 3. Estimated GPU cost

Not measured: no game run, and no benchmark on this Mac while other sessions time theirs. Extrapolated from Phase 5's
per-pass numbers (quad GTAO, 6 far-scattered depth taps a pixel, is about 5 ms of the 4K composite).

The bounce at one ray a pixel costs up to 6 scattered depth taps, plus 5 local depth taps and a G-buffer tap, plus a
scene tap and a G-buffer tap on a hit. Rays that leave the frame or hit early stop sooner.

| render size | bounce, 1 ray a pixel | with 2 rays |
|---|---|---|
| 4K | 4 to 6 ms | 7 to 10 ms |
| 1800p | 2.8 to 4.2 ms | 5 to 7 ms |
| 1440p | 1.8 to 2.7 ms | 3 to 4.5 ms |

With the camera block (H1) the 4 normal-rebuild taps go: about 0.5 ms less at 4K.

What that does to the tiers: 1440p has 0.8 to 3.5 ms of headroom under 16.7 ms, so the Officers Academy would fall
under 60 fps; 1800p would go from 41-48 to roughly 36-43 fps; 4K from 28-38 to about 25-32. As a composite effect the
bounce costs a tier. At half size in a host pass (a quarter of the pixels, spec section 5) it would be 1 to 1.5 ms at
4K, with a temporal resolve of about 0.5 to 1 ms. That is where it belongs; the composite version is the one that
needs no host work.

Expect grain: four rays a quad is a noisy estimate of a hemisphere. The gates and the cap keep it small, but it will
show the way the SSR grain does until it is accumulated over frames.

## 4. Integration steps (for a session that may run the game)

**a. Register the patcher.** In `core/shader_patcher/patchers.py`, after the `sun_post` registration:

```python
from .ssgi import ssgi_bounce  # noqa: E402
PATCHERS['ssgi_bounce'] = ssgi_bounce
```

**b. Add the patch.** In `recipes/fire-emblem-three-houses/shader_patches.json`, anywhere after `sun_post_p5`
(patches apply in file order and this one needs that one's hook):

```json
{"id": "ssgi_bounce", "patcher": "ssgi_bounce",
 "what": "One bounce of coloured indirect light in the pre-UI composite, ahead of the haze (core/shaders/ssgi_bounce.metal).",
 "select": {"role": "POST_PRE_UI", "sub": "post", "stage": "ps", "has_samplers": ["smplScene", "smplAdaptedLumLast"], "has_filmic_curve": true},
 "defines": {"NXR_SSGI_STRENGTH": "1.0"},
 "needs_host": "as sun_post_p5 (nxremix-gbuf: DM_EXPOSE_SCENE_DEPTH=1, DM_EXPOSE_SCENE_GBUF=1)",
 "status": "compiles offline on the three composites; not seen live"}
```

**c. Add a set.** In `game.json`, `shaders.sets`: `"phase6_gi": [<the phase5 list>, "ssgi_bounce"]`.

Steps a to c were run in memory against the real library: 3 selected, 3 patched (`1abcf3e67b889673`,
`b62363f4324d97db`, `d173c968bf96d599`), all compile with the whole Phase 5 set.

**d. First live look.** `NXR_SSGI_DEBUG 1` shows the bounce alone on black. On the Stable and the Marketplace it
should be a warm band at the foot of shaded walls next to sunlit ground and nothing on the ground itself. If the
whole frame glows, raise `NXR_SSGI_SRC`; if nothing shows, the composite's HDR units are lower than assumed and
`NXR_SSGI_SRC` should come down (the defaults assume sunlit ground near 0.8 to 1.3, the range `bloom_bright` was
tuned in).

**e. Then, in order:** strict UI gate on the five scenes (the hook is pre-UI, so it should stay at zero);
`DM_NVN_GPUPROF=every:300` for the real cost against section 3; the Cathedral for interiors (`NXR_SSGI_INDOOR`).

**f. Tunables most likely to move:** `NXR_SSGI_SRC`, `NXR_SSGI_RECV`, `NXR_SSGI_ALBEDO`, `NXR_SSGI_REACH` (500 cm),
`NXR_SSGI_RAYS`. Keep `NXR_SSGI_STRENGTH` at 1 or under or the energy bound no longer holds.

**g. Temporal.** Nothing to integrate until a host hook exists. Order: H1 (camera block, about the size of
`DM_EXPOSE_SCENE_GBUF`), then H2 (history for the half-size kernel that is already in the `nxremix-gbuf` working
tree), then H3 (MetalFX temporal, a separate and larger bet). `docs/temporal_pipeline_spec.md` has the block's bytes,
the capture rule and the table file. `temporal_reference.camera_block()` is the reference the host's C should match;
`test_the_shader_reads_the_block_where_python_wrote_it` pins the layout.

## 5. FE3H's camera, in short

`viewProj` is `mW2P` in the G-buffer vertex shaders' block 0 (byte 16, 0 or 32); `invViewProj` and `cameraPos` are
`mP2W` and `vEye` in the deferred lighting shaders' block 0; the composite has none of them; the game writes no
velocity target and no shader has a previous-frame matrix. Camera motion vectors from `prev * inverse(cur)` are
accurate to under 0.1 pixel at 4K if multiplied in double. Full tables and the checks behind them are in the spec.

## 6. Not done, and risks

- No live run of anything. This is the main one.
- The brief asked for the bounce "inside sun_post (or a half-res pass)". It is in the composite beside sun_post. A
  half-size version needs host work (H2) and was specified, not built.
- The receiver's albedo is a guess from its own colour (hue from the pixel, 0.6 on its brightest channel), because
  the albedo target is not exposed. Exposing it would be another `DM_EXPOSE_SCENE_GBUF`-style slot.
- FE3H already has light propagation volumes (`sLPVBuffer`) in its lighting. The bounce may double some of what the
  game already adds near bright surfaces. Only a live A/B will tell.
- Screen space only: a sunlit floor outside the frame bounces nothing, so the bounce can change as the camera turns.
- Temporal reprojection covers camera motion only; characters rely on the depth test and the clip.
- Another session has uncommitted work in nxnative's `nxremix-gbuf` worktree (the half-size kernel) and untracked
  files in `nxremix-p6-host`. Read only from here; nothing there was touched.
