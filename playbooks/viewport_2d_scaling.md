# Playbook: making the 2D layer and movies follow a raised internal resolution

Worked example: Fire Emblem: Three Houses 1.2.0 (`010055D009F78000`), nxnative's `main.patched.bin`.
Found offline: reading the binary, Track 1's existing screenshots and one pass dump. `output` and
`ui2d` have since run live at 3840x2160 and work (docs/phase1.md, round 2); `text` was not needed. The tool is
`core/res_scaler/` (`python3 -m core.res_scaler --help`).

## The symptom
After the render size is raised (docs/res4k.md: swap chain and 3D at 3840x2160), three things stay
at 1920x1080 in the top-left quarter of the frame:
- the opening and attract movies,
- the title screen (throne image, logo, "Press any button"),
- the 2D layer in general (save list, HUD), drawn at 1x pixel size.

One cause was expected (a hard-coded 1920x1080 viewport). There are two, and neither is a viewport.

## What was found

### 1. The 2D layer is drawn in pixels, and its scale is a ratio of two ladder entries
- The engine's 2D vertex shader is compiled at run time; its source is a string in `main`
  (`0x18682d3`): `position.xy = ktglPosition0.xy * ktglViewport.xy + ktglViewport.zw`.
- `ktglViewport` is filled wherever the viewport is set (`0x9d0b20`, also `0x9cf930`, `0x9d0030`,
  `0x9d4770`, `0x9d5720`): `(2*S/width, -2*S/height, -1, 1)`. `S` is a pair at command buffer
  `+0x2888` that is set to 1.0 once (`0x9cd288`) and never written again. So 2D coordinates are
  viewport pixels. The 4K pass dump confirms it: the UI passes carry `0.000520833, -0.000925926`
  (2/3840, -2/2160) on a 3840x2160 viewport.
- The game lays its 2D out for 1920x1080 and scales it itself. The scale lives in the 2D manager
  (`[0x1aa88c8] + 0x14090`, four floats: x, y, x, y) and is applied per draw command by
  `0x3851a0` when it is not 1.0. That is how handheld (1280x720) works.
- Two places compute that scale each frame:
  - the 2D stage, `0x4b4810` at `0x4b4a84`: `ladder[stage_index] / ladder[0]`
    (the stage to ladder index map is at `0xd13b50`; two-view stages double the y scale);
  - the 3D pass, `0x4bf230` at `0x4bfa5c`: `ladder[stage] / ladder[0]`, or `/ ladder[7]` for the
    two-view stages.
- `ladder[0]` (`0x1a2f750`) is used here as the design size. The resolution patch rewrites it to
  the target, so the ratio is 1.0 at any target and the 2D layer stays at 1x. That is the bug.

### 2. The movie frame is drawn at the per-mode output size, which was never patched
- A second size table, one entry per render mode: widths at `0xd13e00`, heights at `0xd13e20`
  (modes 0..5: 1920, 1280, 1280, 1920, 1920, 1280 by 1080, 720, 720, 1080, 1080, 720). Mode 0 is
  1080p docked, 2 is 720p handheld, 3 and 5 are their two-view forms, 1 and 4 are never selected.
- The render thread (`0x50f8c0`) reads the current mode's size (`0x4b03e0`) every frame and hands
  it to `0x4c91f0`, which calls `nvnWindowSetCrop(0, 0, w, h)` when the size differs from the one
  cached at device `+0x2240` / `+0x2244`. The cache starts at 1920x1080
  (`0x4c86c4 mov x8,#0x78000000780`, `0x4c86c8 movk x8,#0x438,lsl #32`).
- The movie frame ("full-screen image drawn before the frame", `0x4b4810` at `0x4b48c8`) is a
  quad with the rectangle `{0, 0, device+0x2240, device+0x2244}` in pixels: 1920x1080 in a 4K frame.
- The same table seeds each view's viewport (`0x4b0510`, `0x4b3900`, `0x4bf230` at `0x4bfd50`).

### Things that looked like the cause and are not
- The display size table `0xcb9f50` (already patched by `res`): cameras use it for aspect ratio
  and viewport rectangle, UI code passes it as a pixel limit for text. It does not scale the 2D layer.
- The 1920.0 / 1080.0 float pairs at `0x50d290` and `0x520738`: full-screen fade rectangles in
  design coordinates. They scale with everything else once the 2D scale is right.
- The 45 float and 18 integer 1920 / 1080 immediates elsewhere in the code: layout constants in
  design coordinates.

## The patch
Groups in `recipes/fire-emblem-three-houses/fe3h_120.py`. `W`, `H` are the target; the 4K column is the
"2x scale patch". Ready-made tables: `core/res_scaler/tables/` (`..._2160p_2d_only.tsv` holds just
the two new groups, to lay over a binary that already has Track 1's 4K rows).

### `output`: movie rectangle, window crop, default viewport
| offset | stock | patched | 4K word |
|---|---|---|---|
| 0xd13e00 | 1920 (mode 0 width) | W | 0xf00 |
| 0xd13e20 | 1080 (mode 0 height) | H | 0x870 |
| 0xd13e10 | 1920 (mode 4 width) | W | 0xf00 |
| 0xd13e30 | 1080 (mode 4 height) | H | 0x870 |
| 0x4c86c4 | b2190fe8 `mov x8,#0x78000000780` | `mov x8,#W` | b2180fe8 |
| 0x4c86c8 | f2c08708 `movk x8,#0x438,lsl #32` | `movk x8,#H,lsl #32` | f2c10e08 |

The cache start value moves with the table so the two stay equal and the game makes no crop call
at boot, exactly as stock. Modes 3 and 5 (two views) are left alone on purpose: see "Not covered".

### `ui2d`: divide by the design size, not by ladder entry 0
The words are the same at every resolution. Ladder entry 7 is `{1920, 540}` (the two-view size) and
is not touched by any group, so it supplies 1920 and half of 1080 without adding data.

| offset | stock | patched |
|---|---|---|
| 0x4b4aa4 | 2d400d42 `ldp s2,s3,[x10]` | 2d470d42 `ldp s2,s3,[x10,#0x38]` |
| 0x4b4ab8 | 7e21d821 `ucvtf s1,s1` | 7f3fe421 `ucvtf s1,s1,#1` |
| 0x4bfa74 | 321d0bea `mov w10,#0x38` | b9403d2a `ldr w10,[x9,#0x3c]` |
| 0x4bfa7c | 9a8a83e8 `csel x8,xzr,x10,hi` | 1a9f97e8 `cset w8,hi` |
| 0x4bfa80 | 8b080128 `add x8,x9,x8` | 1ac8214a `lsl w10,w10,w8` |
| 0x4bfa88 | 2d400d02 `ldp s2,s3,[x8]` | bd403922 `ldr s2,[x9,#0x38]` |
| 0x4bfaa8 | 7e21d863 `ucvtf s3,s3` | 1e230143 `ucvtf s3,w10` |

- 2D stage (first two rows): the divisor becomes `{1920, 540}` and the height is halved before the
  divide, so y = (h/2)/540 = h/1080. The two-view doubling that follows is unchanged.
- 3D pass (five rows): `w10` = 540 shifted left by one for a single view (1080) and by zero for
  two views (540, which is what stock divides by there); x always divides by 1920.
- At the stock size both compute exactly what the stock code computes (docked 1.0, handheld
  2/3, two-view 1.0). At a target they give W/1920 and H/1080. A test models this.
- Checked: no branch lands inside either block, the flags from `cmp w9,#2` are still live at the
  `cset`, `x8` and `x9` are rewritten before their next read, `w10` is a scratch in the stock code.

### `text` (optional, not in the default set)
`0x389a10` scales some text by 1.0 docked or 2/3 handheld, chosen from the handheld flag. The
display-scale getter `0x53b780` returns display width / 1920, which is the same two values in
stock and W/1920 at a target.

| offset | stock | patched |
|---|---|---|
| 0x389a50 | 9406c748 `bl 0x53b770` | 9406c74c `bl 0x53b780` |
| 0x389a54 | d0004968 `adrp x8,#0xcb7000` | 14000007 `b 0x389a70` |

Add it (`--with text`) only if some text is the wrong size after `ui2d`.

## Any 16:9 target, not just 4K
`python3 -m core.res_scaler <clone>/main.patched.bin --res 1440p | 1800p | 2160p | WxH`
(`--res 1080p` and `--revert` restore stock). Width must be a multiple of 64 and height of 36 so
the half and quarter targets stay whole.

### Encodings
- Data ints: the value.
- `mov wD,#v` (render target row 4): `movz`, `0x52800000 | v << 5 | D`. Any v below 65536.
- `mov x8,#(W | H << 32)` (swap chain, output size): the game uses `orr x8,xzr,#(W | W << 32)` then
  `movk x8,#H,lsl #32`. An orr immediate must be a rotated run of ones: 1920 (0x780) and 3840
  (0xf00) are, 2560 (0xa00) and 3200 (0xc80) are not. Where it is not, `movz x8,#W`
  (`0xd2800000 | W << 5 | 8`) leaves the same value once the movk has run. The patcher keeps the
  orr form where it exists, so 1080p and 4K give the bytes already in the game and in Track 1's table.
- `movk x8,#H,lsl #32`: `0xf2c00000 | H << 5 | 8`.
- Pool and heap sizes: `movz wD,#(size >> 16),lsl #16`, `0x52a00000 | (size >> 16) << 5 | D`. Sizes are
  multiples of 64 KB below 4 GB; the main heap is a 32-bit load, which caps the target at
  4416x2484 (the patcher refuses anything larger).

| site | 1440p | 1800p | 4K |
|---|---|---|---|
| 0x4c94e4 `mov w16,#W` | 52814010 | 52819010 | 5281e010 |
| 0x4c94e8 `mov w0,#H` | 5280b400 | 5280e100 | 52810e00 |
| 0x4c8978, 0x4c86c4 `mov x8,#W` | d2814008 (movz) | d2819008 (movz) | b2180fe8 (orr) |
| 0x4c897c, 0x4c86c8 `movk x8,#H,lsl #32` | f2c0b408 | f2c0e108 | f2c10e08 |

### Memory per tier
Render targets grow with the pixel count; models and textures do not. Each pool gets its
pixel-proportional share of the growth that ran live at 4K (A +256 MB, B +1024 MB), rounded up
to 16 MB. The main heap and region 1 grow by the sum.

| tier | pool A `0x4c880c` | pool B `0x4c882c` | main heap `0x50d844` | region 1 `0x1a38fb8` | added | `DM_APP_POOL_MB` |
|---|---|---|---|---|---|---|
| 1080p | 0x13600000 | 0x60800000 | 0x8c800000 | 0x8ce00000 | 0 | unset |
| 1440p | 0x18600000 (+80 MB) | 0x71800000 (+272 MB) | 0xa2800000 | 0xa2e00000 | 352 MB | 4096 (run live) |
| 1800p | 0x1d600000 (+160 MB) | 0x86800000 (+608 MB) | 0xbc800000 | 0xbce00000 | 768 MB | 6144 (run live; the computed 4352 crashes at start) |
| 4K | 0x23600000 (+256 MB) | 0xa0800000 (+1024 MB) | 0xdc800000 | 0xdce00000 | 1280 MB | 6144 (run live) |

`DM_APP_POOL_MB` = the profile's 3285 MB + the added memory + 256 MB of slack, rounded up to
256 MB. For 4K that formula gives 4864; only 6144 has been run, so 6144 stays the recommendation
until 4864 is tried. At 1800p the formula's 4352 crashed at start and 6144 runs: try the computed value, do not trust it. `--tiers` prints
this table.

## Not covered
- Two-view modes (render modes 3 and 5, ladder entries 7 to 9) keep their stock sizes. With mode
  3's output size left at 1920x1080 the game should crop the window to the top-left 1920x1080 for
  those scenes and show them at stock quality. Not seen live.
- Dynamic-resolution levels 1 to 4 (1600x900 down to 1120x630) keep their stock sizes: if the
  game ever drops a level at 4K it drops a long way.
- The 2D scale path (`0x3851a0` with a scale other than 1.0) has only ever run on a Switch in
  handheld, with a scale below 1. Scaling up is new.

## Menus at another shape (16:10)
Done for Three Houses; `recipes/fire-emblem-three-houses/screen_16x10.s` is the example.
1. **The 3D camera first.** Keep the width, see more above and below: multiply the tangent of half the vertical angle by (16/9) / (16/10). Shaders and host
   effects that were given that angle need the new one (`patches_for_viewport` does it for `*_TAN_HALF_FOV_Y`).
2. **Give the menus a taller page, not a stretched one.** 1920x1080 becomes 1920x1200: every piece moves down by 60. Then the exceptions, in this order: from top to
   bottom (stretch), as wide as the screen (reach the real edge), a picture in a corner or a thin strip (stay at the edge).
3. **Log what touches an edge before choosing a rule.** Put `nop` on the path of pieces at 0 or 1080, set `DM_PROBE` on it, play through menus and a fight, and read the list.
   Three Houses has nine such pieces; a guess from one screen broke the turn counter.
4. **Labels on people and things** go through a projection of their own: give it the new box.
5. **Nintendo's layout library (`ui2d` in the binary's strings)** draws menus with depth. Its panes carry their size; see the finding `ui2d-fullscreen-panes`.
6. **Movies** stay 16:9. Draw black over the whole screen first: the scene behind can already be there.
7. **New code** goes in the empty space after the game's own (a run of zeros before the read-only data). Write it as a `.s` file with `s_<address>` and `e_<address>` labels;
   `python3 -m core.res_scaler.asm <file.s> <stock binary>` prints the recipe's table. It holds our words and a checksum of what was there, never the game's code.
8. The recipe's sites go in one group, `Profile.shape_group`; `apply --shape 16:10` turns it on, `--shape 16:9` puts the game's own bytes back.
9. Look at every kind of screen: title, save list, movie, loading, map, shop, dialogue, battle, combat, results.

## Live checks for Track 1 (in order, stop at the first failure)
1. Clone `Resources/dm`, apply `--res 2160p`, start with `DM_APP_POOL_MB=6144`. Boot to the logo
   movie: the movie should fill the frame.
2. Title screen: throne, logo and "Press any button" should fill the frame at 2x.
3. Save list and a 3D scene: HUD at 2x in the right places; compare against the 1080p shot scaled
   2x (`core/critic`).
4. If something in step 2 or 3 is at the wrong size, revert one group at a time
   (`--revert --groups ui2d`) to find which.
5. Then 1440p with `DM_APP_POOL_MB=4096`: boot, title, save list, 3D scene, and read the pool
   peaks with the `DM_PROBE` set from docs/res4k.md.

## The method, for the next game
1. Start from evidence that costs nothing: existing screenshots (which elements are 1x, which are
   placed right) and a pass dump (viewport, scissor and the first vertex constants of the UI passes).
   Here that showed a full-size viewport with a pixel-space transform, which rules out a viewport bug.
2. Find the 2D vertex transform. Engines that compile shaders at run time keep the source in the
   executable: search for `gl_Position`. Then find who fills the uniform.
3. Ask how the game handles its own second resolution (handheld). There is always a mechanism:
   find the 2/3 constant, the handheld flag's readers, or the scale's writers. A resolution patch
   should feed that mechanism instead of adding one.
4. List every reader of every size table before patching one. A table entry used as "the full
   size" in one place can be "the design size" in another.
5. Prefer patches that compute the stock result at the stock size. They can be checked by
   arithmetic, and the stock run stays a valid control.
6. For each instruction block changed: no branch into it, flags and registers checked to the next
   write, no overlap with nxnative's own rewrites (`main.changed.tsv`), stock bytes confirmed in the
   installed binary.
