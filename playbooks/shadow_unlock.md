# Playbook: find and raise a game's shadow-map resolution

Goal: the offset and replacement bytes that change the shadow map's size in the game's own
render-target setup, found offline, plus the list of live checks that decide whether the change
is safe. Worked example: FE3H 1.2.0, 1024 → 2048 / 4096 (`recipes/fire-emblem-three-houses/patch_binary.py --shadow`).

State for FE3H: works live at 2048 (docs/phase1.md, round 2). The size alone is not enough: the caster
pass's viewport and scissor do not follow it. `patch_binary.py --shadow` carries the size, a fixed
1024x1024 object made after the target loop (`0x4c9cd8`) and the scissor rectangle (`0xcb9c00`).
Finding them: search the data for the scissor the pass dump shows (`{1, 1, size - 2, size - 2}` as four
ints), and the code for a width / height pair of the stock size near the render target setup, in every
encoding (`movz` and the `orr` immediate form). 4096 ran live too and cost about 0.5 ms more.

## 1. Identify the shadow map in a pass dump
In any 3D frame's dump, look for a square target that is cleared and bound depth-only, early in
the frame, with a low serial (created once at start-up, not per frame):

```
[pass] ... P 241175 c0 ser=126 fmt=55 1024x1024 clear
[pass] ... P 241175 d  ser=127 fmt=252 1024x1024 clear      # depth cleared to 1: its own forward-Z depth
```

Confirm from the shader side: a shader that samples a texture named for it. FE3H's `SDW`
technique (`7b35ad356a867f43`) samples `sShadow` and `sDepth` with `mW2S` (two cascades), `scSM`,
`scSM2`, `vSMOf`, and writes the 960x540 screen-space shadow buffer the lighting passes read.

## 2. Find the size in the binary
Start from something already located. For FE3H, docs/res4k.md had the render-target setup
function (`0x4c92f0`) from the 1920x1080 table it reads. Disassemble its head
(`dm/tools/sdis.py` with the work folder's venv):

```
0x4c931c  mov  x8, #0x40000000000     ; {0, 1024}   → table[4], table[5]
0x4c9324  mov  x8, #0x30000000300
0x4c932c  movk x8, #0x800             ; {2048, 768} → table[6], table[7]
0x4c9340  mov  w8, #0x20              ; 32          → table[8]
...
0x4c9504  cmp  x8, #5                 ; rows 5..8: square, size = table[row], for every render mode
0x4c950c  ldr  w20, [x15, x8, lsl #2]
```

Rows 0 to 4 are fractions of the display size; rows 5 to 8 are fixed squares: 1024, 2048, 768,
32. Cross-check with the dump: among the low-serial (start-up) targets the frame uses there is
exactly one 1024x1024 pair (the shadow map, serials 126 / 127) and one 768x768 target (serial
158), matching rows 5 and 7. Row 5 is the shadow map.

If there is no known function to start from: scan the text for `mov`/`orr` immediates equal to the
size found in step 1 and keep the sites that sit in a function which also creates the display-size
targets.

## 3. Encode the patch
`mov x8, #(size << 32)` is `orr x8, xzr, #imm` with a single set bit: `0xb2400000 | immr << 16 |
0x3e8`, bit = 64 - immr.

| size | bit | immr | file bytes |
|---|---|---|---|
| 1024 (stock) | 42 | 22 | `e8 03 56 b2` |
| 2048 | 43 | 21 | `e8 03 55 b2` |
| 4096 | 44 | 20 | `e8 03 54 b2` |

Disassemble the new bytes before trusting them (done; also a unit test). The patcher checks the
site holds the stock word or one of its own, and changes nothing otherwise.

```sh
cp -R "/Applications/Fire Emblem Three Houses.app/Contents/Resources/dm" <work>/dm-shadow   # live track only
python3 recipes/fire-emblem-three-houses/patch_binary.py <work>/dm-shadow/main.patched.bin --shadow 2048
python3 recipes/fire-emblem-three-houses/patch_binary.py <work>/dm-shadow/main.patched.bin --status
```

## 3b. Check the shaders for a hard-coded size (done for FE3H: none)
A resolution baked into a shader would survive a binary patch. Search every pixel shader that
samples the shadow map for a literal texel size (`0.0009765625`, `1024.0`, the neighbours) and for
`get_width()` on that texture. FE3H: 241 shaders sample `sShadow`; none has such a literal and none
reads the texture's size; all of them read the uniform `scSM`. This is a test
(`Fe3hOffline.test_shadow_texel_size_comes_from_a_uniform`). So no shadow-texel shader patch is
needed or shipped. If check 3 below shows the engine leaves `scSM` at 1024, the fallback is a
shader patch that replaces the `scSM` reads with values from `get_width()` of the bound map.

## 4. Live checks for a new size
Start with 2048: it costs 4x the memory of stock, not 16x.
1. Boot to a 3D scene (`tools/nxremix.py apply --shadows 2048`, then `check`; `nxr.py` is for Fire Emblem only). Crash-free is the first gate.
   The 4K render patch crashes at title → menu from an exhausted allocator (docs/res4k.md); a
   4096 shadow map adds two 4096x4096 targets (colour + depth) to the same pools, so test the
   shadow patch alone before combining them.
2. `tools/nxremix.py dump`: in Fire Emblem serials 126 / 127 must now read `2048x2048`, and the shadow pass's viewport and
   scissor must cover the whole target. If the viewport stays 1024, the casters' viewport is set
   from a constant elsewhere and needs its own site.
3. `DM_NVN_CBDUMP_KEY=7b35ad356a867f43` before and after: uniforms `scSM` (block offset `0xb0`)
   and `scSM2` (`0xc0`) of the shadow resolve. Read from the shaders: `scSM.xy` are the filter-tap
   offsets (one texel) and `scSM.zw` scale a coordinate to texel space, so at stock they should
   read about (1/1024, 1/1024, 1024, 1024). If they did not change with the patch, shadows are
   filtered at the wrong scale: find where the engine fills them. Not resolved offline: the engine sets uniforms through a semantic table (`scSM` is entry
   `0x1aa3610` of the name table at `0x1aa35c0`...), not by direct reference, and the setter was
   not traced.
4. A same-scene crop of a shadow edge, stock vs patched, unscaled.

Seen and left alone: three places (`0xa176a8`, `0xa27afc`, `0xa2e8f0`) write a constant `1024.0f`
into a parameter block next to values converted from integers. They sit in the clustered culling
code, not the shadow code; they are noted here in case check 3 shows a stale 1024.

## LOD and culling distances (FE3H): not constants in `main`
Searched for and not found as patchable constants. What exists instead:
- Grass: uniforms `g_fFarClipBegin`, `g_fFarClipEnd`, `g_fFarScaleBegin`, `g_fFarScaleEnd`
  (technique `PBSGRASS2`), set per scene.
- `vFadeDist`, `vFarClip`, `vTessDistanceLOD` exist as uniform names; no texture-LOD or draw-distance
  constant is referenced by name, and `nvnSamplerBuilderSetLodBias` is reached through NVN's
  function table, so its callers cannot be listed statically.
- So these distances are data (map / model parameters in the archive) or computed. To pin one:
  `DM_NVN_CBDUMP_KEY=<a PBSGRASS2 vertex shader key>` in a field scene gives the live values; then
  search the scene's data for those floats, or scale the uniform in the vertex shader with a
  shader patch instead of a binary patch. That is a live-track task; no LOD patch is shipped.
