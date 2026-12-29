# Added passes

A shader patch changes one pass of a game and sees only what that pass has bound. Some effects need more: the finished sky, the distances and the
sun's shadow map at once, a blur of their own, half the picture's size, or the frame before. For those, a recipe can add passes of its own.

The host (`DM_NVN_STEPS`, nxnative `dm/gfx/nvn/nvn_steps.inc` on the branch `nxremaster-next`; `nxremaster-host` does not have it; for Vulkan games its branch `vk-steps`) watches the shaders a recipe names, remembers what they have bound in this frame,
and runs our steps right before a draw the recipe names. Nothing in the game's code changes. When a scene does not draw one of the watched passes
(a menu, a cave without sun), the steps that need it are left out and the game's own picture stays.

## Files

| File | What |
|---|---|
| `core/passes/<name>.metal` | One effect. Kernels and one last fragment function, settings as `#ifndef NXR_…`. Works for every game that has the inputs. |
| `recipes/<game>/passes.json` | Where this game keeps the inputs, and where the effect goes. |
| `game.json` `shaders.passes`, `shaders.set_passes` | The file's name, and which look has which effects. |

`tools/nxremix.py apply` checks all of it (`core/added_passes.py`) and writes the host's file beside the look's shaders.

## passes.json

Shortened: a real one names every input it uses under `watch`. Full ones: `recipes/*/passes.json`.

```json
{"watch": {"distance": {"texture": 1, "keys": ["<fragment shader>"]},
           "camera": {"block": 1, "offset": 0, "bytes": 944, "keys_of": "<patch id>"}},
 "passes": [{"id": "air_light", "module": "air_light.metal", "before": "<fragment shader>", "defines": {},
             "steps": [{"name": "air_march", "kernel": "al_march", "size": 2, "in": ["distance", "sun_shadow", "camera", "sun"]},
                       {"name": "air_beams", "fragment": "al_add", "onto": "scene", "in": ["air_march", "distance", "camera", "sun"]}]}]}
```

- `watch`: a texture slot, or a piece of a number block (offset and bytes in steps of 16, at most 1024), of the fragment shaders in `keys`.
  `keys_of` takes the list of a patch in `shader_patches.json`. Slots are the ones in the pass dump (`tex reg`, `cb reg`).
  `"program": "<file>.sharcb"` (or a list of them) takes every fragment shader of a program, for a game that has a variant per place: Super Mario
  Odyssey lights its picture with one of 658. A variant that does not read the number block is skipped.
  `"stage": "vertex"` takes a piece of the vertex shader's block, where many games keep the camera. `"depth": true` in place of a slot takes the depth
  buffer the shader is drawn with, as it is when a step reads it.
- `before`: the steps run once a frame, before the first draw that uses this shader, or one of these when it is a list.
  `after` in its place: right before whatever is drawn next, onto what that shader drew to. For a pass every scene has when what follows it differs from
  place to place. Both also take `{"program": ...}`.
- `view` (beside `watch`, optional): only draws to a target at least this wide count. Super Mario Odyssey lights a 512 pixel side view first in Cap Kingdom.
- `size`: 2 is half the width and height of the first texture input. With `most`, a height in pixels, it gets smaller where the result would be higher: soft light at 4K needs no more dots than at 1800p.
- `early` in a pass: its kernels run before the draws of the passes at the same place. Draws in a row onto one picture share one pass over it, which at 4K saves about 0.7 ms. `format`: `rgba16f`, `r16f`, `rg16f`, `r8`, `rg11b10f`, `r32f`.
- `in`: watches, earlier steps, `prev:<step>` (that step's result of the frame before), or `target` (what the game is drawing to at that point).
- `onto`: a texture watch or `target`. The result is `colour.rgb + target.rgb * colour.a`; with `"mix": "mul"` it is `target.rgb * colour.rgb`. To read the target's own pixel, take `float4 now [[color(0)]]` in the fragment function; a copy made by a step before it is only needed to look at its neighbours.

A kernel gets its output as `texture(0)`, its texture inputs from `texture(1)`, `nst_params` as `buffer(0)` and the number blocks from `buffer(1)`.
What moves goes by `time` in `nst_params` (seconds), never by `frame`: games run at 30, 60 or 120. An older host gives 0 there, so a pass has to look right standing still.
A fragment gets its textures from `texture(0)`.

## A game on Vulkan

`passes.json`, the modules and the switches are the same. Three things are named in another way:

- A shader key is the first 16 hex digits of the SHA-256 of the shader's SPIR-V, as in the build's `shader/vk/vk_shaders.tsv`.
- `texture` and `block` are text: `"<set>.<binding>"`, with `.<element>` behind it for one of an array, such as `"0.0"`. A block can also be `"push"`, the push constants;
  with `"stage": "vertex"` the vertex shader's.
- `crop` on a texture or depth watch takes only part of the buffer: `"draw"`, the viewport of the watched draw, or the name of another watch, whose draw says it. `crop` beside
  `watch` does the same for `target`. For a game that draws its world into the corner of a larger buffer (Nintendo's GameCube emulator Hagi does). Depth is then also counted from the
  viewport's own depth range, so it fits the projection matrix when the game turns it round. The part must start at the top left corner of a texture that is drawn onto.

`passdump 1` through `DM_CTL` prints for each pass its targets and, for the first draw of each pipeline, the shader keys (`fs`, `vs`), the viewport, and what each slot holds. It also says
`a perspective projection from byte <n>` where a block has one: that is the `offset` of a 64 byte camera watch with `NXR_CAM_PROJ` 0. `DM_NVN_CBDUMP=<dir>` saves the blocks.

`after` runs before the next draw or at the end of the render pass, whichever comes first. A block that the GPU writes in the same submission is seen as it was before.
`recipes/pikmin-1/passes.json` is an example worked out from logs. It has not been tried in the game, and no look uses it.

## Keeping a pass cheap at 4K

The last step runs for every pixel, so a texture look saved there counts nine times one in a step with `most` 900.

- Join small and full size with one `gather` for the four small distances and one filtered look for their sum, as `sl_add`, `al_add` and `ml_add` do. `NXR_…_ASLANT` 0 reads the four one by one.
- Leave before the reads when the answer is known: sky, too far, dry, cloudy. `NXR_AL_IDLE` 1 hands the sun's block to the kernels of `air_light.metal` too, as their last input, so that they rest in rain.
- A wide mean (`al_around`) needs few dots: a `size` of 4 on top of its input's.

## Finding the inputs in a new game

1. Dump one frame's passes with `passdump 1` and its pictures with `texdump` through `DM_CTL`, and its number blocks with `DM_NVN_CBDUMP=<dir>`.
2. Distances: a full-size `R32Float` texture that the light pass reads. The scene: the 16-bit or `RG11B10` target that later passes read for bloom.
   The sun's shadow map: a square layered depth texture. Find the pass that reads all three kinds of light last.
3. The camera block: look for near and far, half the view's width at depth 1, and one 4x4 matrix for each shadow layer.
   Their rows go into the pass's `defines`: `NXR_CAM_RANGE`, `NXR_CAM_VIEW`, `NXR_CAM_SHADOW`, `NXR_CAM_ENDS`, and `NXR_SUN_WAY`, `NXR_SUN_LIGHT`,
   `NXR_SUN_HAZE` for the sun. `NXR_SUN_AIR` is the row with the colour of lit air, where a game has one. The numbers in the files are Tears of the Kingdom's.
   Try them first: Breath of the Wild has the same rows, so there the passes needed only their slots.
   The draw in `before` must come once a frame and after the light. Look at its target's size in the dump: a small one is the wrong draw. When it draws
   somewhere else but reads the lit scene, watch that texture and use it in place of `target`.
   Super Mario Odyssey is the example of another layout: centimetres (`NXR_UNIT`), normals that point in the world (`NXR_NORMALS`), rows of its own, and one
   shader variant per kingdom, so it names whole programs.
   A game that lights while it draws (Bayonetta) keeps no distances, directions or surface colours as textures. `soft_light.metal` then needs a depth watch,
   `NXR_CAM_PROJ` (the first row of the projection matrix), `NXR_NORMALS 2` (directions from the depth's slope) and `NXR_SL_GAMMA 1` with a `sl_level` step.
   Xenoblade Chronicles shows two more things to check. Its matrices lie the other way round (`NXR_CAM_ACROSS`, `NXR_ONE_ACROSS`), and its depth runs from -1 to 1
   (`NXR_CAM_GL`): read as 0 to 1, every distance came out exactly double. Soft shade still looked plausible; only the beams gave it away.
   So check distances against the game: put a point of the ground through the game's own sun shadow matrix and compare with its shadow map. They agree within half a metre
   when the distances, the view and the matrix are all right, and nothing else in the picture tests all three at once.
4. Check it by eye with the effect's `NXR_…_SHOW` setting before mixing anything into the picture. In a right set-up open air is evenly lit and
   beams start at the edges of things. Dark sky with a bright ground means that up and down are swapped.
   Look in several places of the game, not one: in Mario the first anchor existed in three kingdoms and not in a fourth, where nothing ran and the game's own
   picture passed for the result. The log says once which step was left out and why, but a step whose shader is never drawn says nothing.
   A game that brightens its picture afterwards turns these views white: lower `NXR_SL_SHOWN` until greys appear.
   Judge the finished look with `NXR_SL_SHOW 5`: on for four frames, off for four, with a mark in the corner while on. Take a burst of pictures and compare
   neighbours. Pictures from two runs differ in more than the light and flattered it in Bayonetta, where the fair pair showed that it was not worth its cost.
   Look at black clothes in a cutscene too: without surface colours the pass can take them for badly lit stone and turn them grey.
   Check how the game packs its normals even when it is a sequel: `NXR_ML_SHOW 4` colours surfaces by where they face, and the ground must stay green while the camera
   turns and tilts. Breath of the Wild looked fine for days with the wrong reading.
5. Look at the same spot in sun, rain and at night. An effect that only looks right at noon is not done.
   Put the picture before the change beside it, same spot and same hour. What nine places in Breath of the Wild showed that one did not:
   - The moon is a clear, full light of its own, a fifth as strong as the sun. `NXR_SUN_MOON` tells them apart, or moonbeams hang in the night sky as pale curtains.
   - A storm needs its haze. Far things that come out of it in full colour look lit by a sun that is not there.
   - Nothing knows the shadows far away. Take from the game's own picture which slopes are in the sun, or a mountain in shade gets sunny patches.
   Most games keep the clock and the player's place in the save. Changing them in a copy is faster than walking there (Breath of the Wild's findings say how).
   - Not every game wants every pass. Beams in Xenoblade lay a pale veil over the morning and a brown one over the evening, because the game paints its own air.
     Weaker settings only made them muddy, so it has soft light alone.
6. Measure what it costs with the frame rate uncapped (`DM_FPS_TARGET=120 DM_PRESENT_LINK=2`), in a place where nothing moves, with the steps swapped live
   (`DM_NVN_STEPS_LIVE=1`), ten seconds each and every version twice. Under a cap macOS slows the graphics chip until the work fills the frame: the same
   GPU time then shows with and without the effect.
   A game that picks its own 3D size hides the cost as well: it draws smaller and the time stays. Read the size in the log's `DLSS input` line (Xenoblade: 1680x948
   without soft light, 1536x864 with it, both at 60 fps) and judge both pictures, not the milliseconds.

## mirror_light: rain that wets the ground

`mirror_light.metal` darkens wet ground, lays puddles on flat parts and mirrors the scene in them; metal and polished floors reflect in any weather. Beyond what `far_light`
needs it wants gloss (`normals.w`), metal (`colour.w`) and a block `weather` with the wetness. To find that number, dump the number blocks in rain and in two or three dry
places and keep the values only rain changes; `NXR_WEATHER_WET` and `NXR_CAM_TO_WORLD` name the rows. `NXR_ML_SHOW 6` with `NXR_ML_RAIN 1.0` wets any place for a test.
A blade of grass is lit as if it faced up; the pass takes the real slope from the distances, or close grass turns grey. Set `NXR_ML_GLOSS` and `NXR_ML_METAL` to 0 when
`NXR_ML_SHOW 3` shows that the game keeps something else there: then the pass costs next to nothing in dry weather.
It only mirrors what is on the screen, and ground under a roof outdoors gets wet too.

Its first step, `ml_small`, keeps distances, directions and gloss at the small size for the steps after it. Give it the same `size` and `most` as `ml_trace`.

Three things made puddles look like water:

- A ray that finds nothing within reach looks up what stands far off in its direction (`NXR_ML_BEYOND`). With only the haze's colour a puddle is a flat grey patch.
- In puddles the ray's first steps are small, so the grass at the edge is mirrored.
- Raindrops make rings (`NXR_ML_RINGS`), in standing water only. On wet planks the same rings look like dents.

## finish: the one that needs nothing but the picture

`finish.metal` smooths edges, sharpens a little and makes colour richer on the finished picture, before the HUD. Put it `after` the tone map. Prefer it to
patches of the tone map when a game has more than a few of those: Super Mario Odyssey has 5,184, our patches covered two, and for weeks the "remastered"
look did nothing outside two kingdoms. Before calling a look done, list the tone maps that the dumps of several places use and see that each is covered.
It expects a tone-mapped, gamma-coded picture. `NXR_FN_SPLIT 1` leaves the left half as the game drew it.
