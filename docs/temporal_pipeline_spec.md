# Temporal pipeline: FE3H's camera, and the host hooks a temporal pass needs (2026-11-27)

Offline work. Nothing here was run in the game. Sources: the engine reflection of all 1372 shaders with a role
(`core/shader_classify/camera_layout.py`), four one-frame constant-buffer dumps in the work folder
(`dumps/3d_scene/{B,C3,C3b,stable_stock}`), and nxnative's `nxremix-gbuf` worktree, read only.
Every number in sections 1 and 2 is asserted by `core/tests/test_temporal_reproject.py` (classes `Fe3hReflection`,
`Fe3hDumps`), so it can be re-read on this Mac with one command:

```
python3 -m unittest core.tests.test_temporal_reproject -v
python3 -m core.shader_classify.camera_layout --title 010055D009F78000 \
    --extract ~/games/FE3H-nxnative/010055D009F78000_build/extract/v327680 \
    --roles recipes/fire-emblem-three-houses/shader_roles.json \
    --dumps ~/games/FE3H-nxnative/010055D009F78000-work/nxremix/dumps/3d_scene --tag C3
```

## 1. Answers

| question | answer |
|---|---|
| Where is `viewProj`? | KTGL calls it `mW2P` (world to projection). Uniform block 0 of the vertex stage, a 64-byte column-major `mat4`, at byte 16, 0 or 32 depending on the shader. All 121 G-buffer vertex shaders (world and characters) have it: `recipes/fire-emblem-three-houses/camera_uniforms.tsv`. |
| Where is `invViewProj`? | `mP2W`, block 0 of the pixel stage of the two full-screen deferred lighting shaders, with `mV2W` (inverse view) always 64 bytes after it and `vEye` (`cameraPos`) in the same block. Table in section 2. |
| Where is the view matrix? | `mWV`: three `vec4` rows (a 3x4) in the G-buffer pixel shaders and the light-culling compute shaders. It also follows from `mW2P` alone (section 3). |
| Does the composite have any of them? | No. The three composite shaders (`1abcf3e67b889673`, `b62363f4324d97db`, `d173c968bf96d599`) have no matrix, no camera position and no depth sampler. |
| Does FE3H write a velocity target? | No. No uniform or sampler of any shader is a velocity, a motion vector, a history buffer or a previous-frame matrix. The only thing the game keeps across frames is the adapted exposure (`smplAdaptedLumLast`). |
| Can the host compute camera motion vectors? | Yes: `prev mW2P * inverse(this mW2P)`, from one 64-byte capture a frame. Under 0.1 pixel of error at 4K (section 4). Things that move on their own are not covered (section 7). |

## 2. Layout

Conventions, from the dumps (the cross-checks in `camera_layout.check()` hold on all four):

- A `mat4` is stored column-major: bytes 0 to 15 are column 0. `clip = mW2P * float4(world, 1)`.
- The projection is OpenGL-shaped with the depth range turned round: the view looks down its -z, clip w is the view
  depth `d`, ndc y is up, ndc z runs from +1 at the near plane to -1 at the far plane. The depth buffer holds
  `raw = (ndc z + 1) / 2`, so `d = 25.004 / (raw + 0.0001667)`: the two constants the modules already carry.
  Vertical field of view 40 degrees (`tan` 0.36397), near 25, far 150000 (cm).
- Screen: `uv = (0.5 + 0.5 ndc.x, 0.5 - 0.5 ndc.y)`, origin top-left (as the sun relay of Phase 4 already assumes).
- World units are centimetres and the camera sits about 3e4 from the origin, so a float matrix carries about 2e-3 cm
  of rounding in its translation.

Where each uniform is, by kind of shader (block, byte offset, number of shaders):

| uniform | type | shaders | block: offset |
|---|---|---|---|
| `mW2P` | mat4 | world G-buffer vs (67) | 0: 16 (47), 0 (12), 32 (8) |
| | | character G-buffer vs (54) | 0: 16 (34), 32 (20) |
| | | character G-buffer ps (58) | 0: 16 |
| | | forward, outline, cloud and effect vs | 0: 0, 16, 32, 64, 112 or 128 |
| | | shadow map vs (4) | 0: 0. This one is the light's matrix, not the camera's. |
| `mWV` | vec4[3] | world G-buffer ps (128) | 0: 16 (57), 0 (49), 32 (20), 48 (2) |
| | | light culling cs (25) | 0: 0, with `mP2V` at 64 |
| `mP2W`, `mV2W` | mat4 | world deferred light ps (8) | 0: 944 / 1008 (4), 1168 / 1232 (2), 912 / 976 (1), 992 / 1056 (1) |
| | | character deferred light ps (9) | 0: 2000 / 2064 (4), 2032 / 2096 (2), 2112 / 2176 (2), 2144 / 2208 (1) |
| `vEye` | vec4 | world deferred light ps (8) | 0: 96 |
| | | character deferred light ps (9) | 0: 80 (6), 112 (3) |

The two lighting shaders every dumped exploration frame draws with, in one pass right after the G-buffer:

| shader | `mP2W` | `mV2W` | `vEye` |
|---|---|---|---|
| world deferred light `f54830a75e07e14a` | 0: 944 | 0: 1008 | 0: 96 |
| character deferred light `094a2d11253f126c` | 0: 2000 | 0: 2064 | 0: 80 |

Checked on the dumps: `mW2P * mP2W` is the identity to 1e-4; `vEye` is `mV2W`'s translation to 1e-8; `mWV * mV2W` is
the identity to 1e-3 (floats); and within one frame the G-buffer, outline, cloud and effect passes all hold the same
`mW2P`, bit for bit.

## 3. Hook H1: the camera block

The one hook everything else needs. Proposed switch: `DM_NXR_CAMERA=<file>` (with `DM_EXPOSE_SCENE_DEPTH=1`), where the
file is `camera_uniforms.tsv`: `shader key, stage, uniform block, byte offset, name`.

1. At a draw whose vertex shader key is in the table, the first time in a frame: copy 64 bytes from the bound block
   (`S.ubo[stage][block].addr + offset`, the pointer `DM_NVN_CBDUMP` already reads) into `cur`. Capture at the
   G-buffer draw, not at the lighting pass: the half-size kernel hook (section 5) runs as the lighting pass opens,
   before any of its draws.
2. At the first capture of a frame, in double precision: `reproj = prev * inverse(cur)`; if the 64 bytes equal last
   frame's, write the identity itself and set the still flag.
3. From `cur` alone: the view rows are rows 0 and 1 brought to unit length and row 3 negated; the eye is
   `-R^T t` (`temporal_reference.view_from_w2p`, checked against the dumped `mWV` and `vEye`).
4. Put the 160 bytes below in fragment buffer slot 26 of every later pass of the frame (27 is the grass block, 28 to
   30 are the host's own), and in buffer 0 of a host kernel. Before the first capture of a frame, and in frames with
   no capture (2D screens, movies), the block is all zeros.
5. History is not usable (`flags.y = 0`) on the first frame with a camera, and after a cut. The host cannot see a
   cut; a workable rule is a jump of the eye by more than a few metres or a turn of the forward axis by more than
   about 25 degrees in one frame. To be tuned live.

```
struct nxr_camera            // core/shaders/nxr_camera.metal; bytes made by temporal_reference.camera_block()
{
    float4x4 reproj;   //   0  this frame's ndc -> last frame's clip
    float4 wv[3];      //  64  this frame's world-to-view rows (mWV)
    float4 eye;        // 112  camera position, w = 1
    float4 jitter;     // 128  this frame's sub-pixel offset (xy) and last frame's (zw), pixels; 0 without H3
    float4 flags;      // 144  x: a camera this frame; y: reproj usable; z: camera did not move; w: frame counter
};
```

A test runs a shader that returns each field and compares it with the bytes Python packed, so the offsets above are
what Metal's layout gives.

What H1 alone buys, before any history: `ssgi_bounce` takes the receiver's normal from the G-buffer (4 fewer depth
taps a pixel) and skips sources seen from behind (`ssgi.apply(..., camera_buffer=26)`, compiled against the three
real composites); SSR and contact shadows could take real normals the same way.

## 4. Precision

`reproj` is near the identity and survives as floats: evaluating the block at a pixel gives the same position as
projecting the world point with last frame's matrix to 2e-4 pixel at 4K. The game's own matrices are floats; against
exact cameras the worst error measured was 0.09 pixel at 4K for anything further than 1 m (200 random camera pairs,
4000 points; the test runs 60 pairs and allows 0.25). On the two dumped frames of the same scene (8550 and 8642, the camera drifted) it is under 0.01 pixel.
Multiplying `prev * inverse(cur)` in single precision is what would lose it: do it in double on the host.

## 5. Hook H2: history for a host pass

The composite cannot keep history: it writes one target, the frame. A signal needs a pass of its own that reads last
frame's result. That pass exists as an uncommitted hook in the `nxremix-gbuf` worktree's working tree
(`DM_NXR_HALF_KERNEL`: a compute kernel at half size, run after the G-buffer, output in fragment slot 5). Today it
gets the scene depth and nothing else. For a temporal resolve it needs, beside the camera block in buffer 0:

| kernel texture | what | cost to the host |
|---|---|---|
| 2 | the G-buffer normal target (what slot 4 already exposes) | a binding |
| 3 | last frame's output of this kernel | keep two output textures and swap them |
| 4 | last frame's scene depth | keep last frame's depth copy one frame longer |
| 5 | last frame's lit scene (the texture the composite reads as `smplScene`) | a binding, if the game does not reuse it within the frame: to be checked in a pass dump |

With those, GTAO and the bounce gather move into the kernel at half size and accumulate there
(`nxr_tr_accumulate`); the composite only upsamples. The bounce then gathers from last frame's lit scene, reprojected,
which is the usual way and also gives it a second bounce for free. This is also the "host-side half-resolution GTAO
pass" the Phase 5 brief lists as the largest remaining cut.

`temporal_reproject.metal` is written for both homes: plain functions that take textures and the block as
arguments, and under `NXR_TR_KERNEL` two kernels in the shape above (`nxr_tr_resolve_kernel`,
`nxr_tr_motion_kernel`), which compile.

## 6. Hook H3: motion vectors and MetalFX's temporal scaler

nxnative already drives `MTL4FXTemporalScaler` for NVN2 games' DLSS (`dlss_eval` in `nvn_mtl.m`: colour, depth,
motion, jitter, `depthReversed`, `motionVectorScaleX/Y`). FE3H could use the same scaler with:

- motion: `nxr_tr_motion_kernel` (RG16Float, last frame minus this frame, pixels of the scene, y down). Which sign
  the scaler wants goes into `motionVectorScale`; take it from the DLSS path rather than from this document.
- depth: the scene depth, `depthReversed = YES`.
- colour: the pre-UI frame.

Three things stand between that and a better picture, in the order they would bite:

1. **UI.** FE3H draws its UI into the frame after the composite, at the render size. A temporal scaler at present
   would move UI pixels by the scene's motion under them. The scaler has to run between the composite and the UI,
   which means the UI is drawn at the output size. Whether the game's render-target table (`docs/res4k.md`, the 9x10
   size table at `0x4c92f0`) can hold 3D targets at 1440p under a 4K UI target is the first thing to find out; if it
   can, the game's own blit between the two is the place the scaler replaces.
2. **Jitter.** The game renders every frame on the same sample grid, so a temporal scaler has nothing new to add
   from frame to frame: without jitter expect it to match the spatial scaler, not beat it. A proposal that needs no
   change to any matrix: offset the viewport of the G-buffer pass by a sub-pixel amount each frame (Metal viewports
   take fractions) and report it in `jitter`. Untested, and the full-screen passes after it would read the G-buffer
   texel for texel, which is what makes it plausible.
3. **Things that move.** Camera-only vectors are wrong on characters and cloth. The G-buffer's material bits could
   feed the scaler's reactive mask so it trusts the new frame there. Untested.

H3 is the largest of the three hooks and the least certain. H1 then H2 give the denoising; H3 is a separate bet.

## 7. What the shader module does and does not do

`core/shaders/temporal_reproject.metal`:

| function | does |
|---|---|
| `nxr_tr_prev(uv, raw, cam)` | last frame's uv and raw depth of this pixel's surface point; the same texel exactly when the camera is still |
| `nxr_tr_motion` | that minus uv |
| `nxr_tr_valid(prev, prev_depth, cam)` | 0 off screen, behind the camera, with no usable history, or where last frame's depth there is more than 3% from the depth the point should have had |
| `nxr_tr_moments`, `nxr_tr_clip` | mean and deviation of the 3x3 around the pixel; history clipped along the line to the mean into mean +- 1.25 deviations (keeps its hue), and reports how far it was moved |
| `nxr_tr_resolve` | running mean with the count in alpha; a new frame never weighs less than 1/17 |
| `nxr_tr_accumulate` | all of it for a signal in a texture; a clip that moved the history a whole box width halves its count |

Measured on the shader itself (run on the GPU over made-up frames by `core/shaders/preview/fx_run.m`, against the
Python reference): with a still camera 8 frames cut the noise by 2.9 (2.8 would be the plain mean); with a camera
drifting a pixel a frame history is found under the motion and the noise falls by 3.5 over 6 frames away from the
uncovered edge; a region whose depth changed restarts at one frame; sixteen frames of a bright value over a now flat,
dark neighbourhood leave no ghost.

Limits, stated plainly:

- Static-world motion only. A character walking is reprojected as if it stood still; the depth test and the clip are
  what catch it, and the noise returns on those pixels for a few frames.
- The clip assumes the signal's neighbourhood is representative. A one-pixel-wide feature flickers under it.
- History is sampled bilinearly, which softens it a little each frame of motion. A sharper filter is a later choice.
- None of this has run in the game. The module's arithmetic is checked; its look is not.

## 8. Open questions for a live session

1. Is the camera block's cut rule good enough for FE3H's scene changes and dialogue cuts?
2. Does the game reuse the lit scene texture within a frame (H2, kernel texture 5)?
3. Can 3D and UI targets have different sizes (H3, point 1)?
4. Battle maps and cutscenes: the same shaders and offsets? The table covers every G-buffer vertex shader in the
   shader map, but only exploration frames were dumped.
