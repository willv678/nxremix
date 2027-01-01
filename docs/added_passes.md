# Added passes

A shader patch changes one pass of a game and sees only what that pass has bound. Some effects need more: the finished sky, the distances and the
sun's shadow map at once, a blur of their own, half the picture's size, or the frame before. For those, a recipe can add passes of its own.

The host (`DM_NVN_STEPS`, nxnative `dm/gfx/nvn/nvn_steps.inc` on the branches `nxremaster-next` and `xc1-steps`, the second without `most`; `nxremaster-host` does not have it; for Vulkan games its branch `vk-steps`) watches the shaders a recipe names, remembers what they have bound in this frame,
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
  `"any": [<watch>, <watch>]` is one thing that different shaders have in different slots, such as the distances for the many variants of a water shader; the one drawn last counts.
- `before`: the steps run once a frame, before the first draw that uses this shader, or one of these when it is a list.
  `after` in its place: right before whatever is drawn next, onto what that shader drew to. For a pass every scene has when what follows it differs from
  place to place. Both also take `{"program": ...}`.
- `view` (beside `watch`, optional): only draws to a target at least this wide count. Super Mario Odyssey lights a 512 pixel side view first in Cap Kingdom.
- `size`: 2 is half the width and height of the first texture input. With `most`, a height in pixels, it gets smaller where the result would be higher: soft light at 4K needs no more dots than at 1800p.
- `early` in a pass: its kernels run before the draws of the passes at the same place. Draws in a row onto one picture share one pass over it, which at 4K saves about 0.7 ms. `format`: `rgba16f`, `r16f`, `rg16f`, `r8`, `rg11b10f`, `r32f`.
- `"jitter": true` at one kernel step: the host moves the game's view by a part of a pixel each frame, eight places in turn, for a step that joins frames. Only draws with a depth test onto a target of that step's size move.
  `nst_params.shake` is 1 to 8, 0 for not moved; a host without the word leaves it at 0. NVN only.
- `"from_height": 2160` in a pass: only where the picture is at least this high, for what a 4K picture at 30 fps has room for and a 1440p one at 60 has not. `"replaces": ["<pass>"]` names what it stands in for there.
- `"idle": true` in a pass: in a frame where it has nothing to add, the host leaves out all its steps, the last draw over the whole picture too. See below.
- `in`: watches, earlier steps, `prev:<step>` (that step's result of the frame before), or `target` (what the game is drawing to at that point).
- `onto`: a texture watch or `target`. The result is `colour.rgb + target.rgb * colour.a`; with `"mix": "mul"` it is `target.rgb * colour.rgb`. To read the target's own pixel, take `float4 now [[color(0)]]` in the fragment function; a copy made by a step before it is only needed to look at its neighbours.

A kernel gets its output as `texture(0)`, its texture inputs from `texture(1)`, `nst_params` as `buffer(0)` and the number blocks from `buffer(1)`.
What moves goes by `time` in `nst_params` (seconds), never by `frame`: games run at 30, 60 or 120. An older host gives 0 there, so a pass has to look right standing still.
A fragment gets its textures from `texture(0)`.

A host that meets a word it does not know drops the whole file and says so only in its log. `added_passes.host_lacks` finds that before an app is made: a new word needs a row in its `HOST_SAYS`.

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
`recipes/pikmin-1/passes.json` is an example. Its inputs were seen to be right in the game; its place and settings (look `light_trial`) wait for a live look.

An emulated GameCube game often reads its own picture of the frame before (Pikmin's blur does). Put the steps `after` the copy it is made with, or the light is added again every frame.

## Keeping a pass cheap at 4K

The last step runs for every pixel, so a texture look saved there counts nine times one in a step with `most` 900.

- Join small and full size with one `gather` for the four small distances and one filtered look for their sum, as `sl_add`, `al_add` and `ml_add` do. `NXR_…_ASLANT` 0 reads the four one by one.
- Leave before the reads when the answer is known: sky, too far, dry, cloudy. `NXR_AL_IDLE` 1 hands the sun's block to the kernels of `air_light.metal` too, as their last input, so that they rest in rain.
- A wide mean (`al_around`) needs few dots: a `size` of 4 on top of its input's.

### A pass with nothing to add costs nothing: `idle`

An early return in the last fragment still costs a pass over every pixel, and at 4K reading and writing the target back. With `"idle": true` the host skips the pass's steps before it encodes them.

- The rules stand in the module, beside the function they copy: `// idle with NXR_AL_ONE 0: sun[NXR_SUN_LIGHT].xyz <= 0.665*sun[NXR_SUN_WAY].w`. Several letters mean the largest of them, `with` names
  the settings the rule is for, and one rule of several is enough. `sun` and `weather` must be the names of those blocks under `watch`.
- `steps.txt` gets them as numbers: `idle sun:4,5,6<=0.665*sun:3`. The host tests them on the bytes it copied for this frame, the same ones the shaders get, so nothing comes late or from another frame.
- A rule may only hold where the shader adds nothing. Keep the shader's own early return: it covers what the rule leaves, and hosts without `idle`.
- A step that reads a resting step rests too, and `prev:` starts again after a rest.
- A pass that always has something to do is refused by `apply`: `mirror_light` in a game with gloss or metal (Tears of the Kingdom), `air_light` with `NXR_AL_ONE`. A tuning view (`NXR_…_SHOW`) is never idle.
- A host from before 2026-12-29 does not know the word. It says `[RED] ... unknown word before in` and draws no added passes at all: build the host first, then `apply`.
- The log says once per step `added step air_beams rests from frame N`; a pass dump has a line for each one that rests.

## Finding the inputs in a new game

NVN games only, and the recipe's `host_ref` must be `nxremaster-next` (see "Moving a game to `nxremaster-next`" below).

**1. Take a dump** in a wide outdoor view with the sun out and a character in it, then read it:

```zsh
python3 tools/nxremix.py dump --game <game> --keys '20:A*6/4' --at 60 --name noon
```

It keeps `shot.png`, the log, the number blocks (`cb/`) and every picture the frame drew (`tex/<number>.png`) in `<work>/dumps/noon`, and names what it
recognises by its form: the surfaces the game keeps, the light shaders with their slots, the first full-size draw behind the light, the tone map, the distances, the sun's shadow map,
and in the number blocks the rows that can be a projection, near and far, half the view, a turn or a shadow matrix, with the setting each belongs to. `--read` says it again
without starting the game. Every line is a candidate. Open the pictures it numbers: colours, directions and gloss are told apart by eye.

**2. Let the dump propose a `passes.json`:** `draft-light --game <game> --name noon`. It starts no game. For every part it says what it chose, how sure it is, why, and the
alternatives in order; `--pick <part>=<number>` takes another one, `--also <dump>` adds the shaders of a second place, `--write` puts it in the recipe (not over passes that its looks still use). The draft and the settings of the
check pictures (`checks.json`) are in `<work>/light-draft`. Then go on with step 7. How it decides, and how often it was right: "How `draft-light` decides" below. Steps 3 to 6 are for what it gets wrong, and for effects other than `soft_light`.

By hand instead: copy the `passes.json` of the game that is most alike and change its slots, keys and rows.
Name it in `game.json`: `"passes": "passes.json"` under `shaders`, and later `"set_passes": {"remastered": ["soft_light"]}`:

| What the dump shows | Copy | Settings it needed |
|---|---|---|
| Surfaces kept; near and far, half the view and the shadow matrices all in one block of 944 bytes | Breath of the Wild | None for the rows: 14, 17, 42 and 58 are the defaults. The sun is in the block after it, from byte 64 |
| Surfaces kept; the rows are elsewhere; thousands of variants of the light shader | Super Mario Odyssey | `NXR_CAM_RANGE`, `NXR_CAM_VIEW`, `NXR_CAM_TURN`; whole programs in `watch`; `NXR_UNIT 0.01`, for a world in centimetres; `view` |
| Surfaces kept; a projection matrix and no near and far; no full-size distances | Xenoblade Chronicles (its `soft_light`) | `NXR_CAM_PROJ`, a `"depth": true` watch, `NXR_CAM_GL`, `NXR_CAM_ACROSS` |
| Surfaces kept; no projection of its own, only one matrix from the world to the screen in the vertex shaders' block; reversed depth | Three Houses | `NXR_CAM_WORLD 1` beside `NXR_CAM_PROJ`, a camera watch with `"stage": "vertex"`, `NXR_NORMALS 5`. `draft-light` finds all of it. `clouds.metal` and `showcase.metal` read the same matrix with the same settings |
| No surfaces kept: the game lights while it draws | Bayonetta, Pikmin 1 | A depth watch, `NXR_CAM_PROJ`, `NXR_NORMALS 2`, `NXR_SL_GAMMA 1` with a `sl_level` step. It hardly showed in Bayonetta: try it last |

**3. Settle the four conventions.** Each looks almost right when it is wrong.

| Question | Seen so far | How to tell |
|---|---|---|
| How are directions packed? `NXR_NORMALS` | 0: packed, towards the camera (Tears of the Kingdom). 1: two channels, in the world, turned by the rows from `NXR_CAM_TURN` (Mario). 2: none, from the depth's slope. 3: plain, `2 * rgb - 1` (Breath of the Wild, Xenoblade). 4: plain, in the world. 5: two channels, in the view (Three Houses) | Read the light shader's Metal source where it samples the slot. Then `NXR_SL_SHOW 3`, or `NXR_ML_SHOW 4`: the ground stays green while the camera turns and tilts. A sequel may differ: Breath of the Wild was wrong for days |
| Does depth run from -1 to 1? `NXR_CAM_GL` | 1 in Xenoblade; the matrices of both Zeldas and Mario are of that kind too. 0 in Bayonetta | `dump` says it when the block also holds near. Wrong, every distance is double or half |
| Does the matrix lie across? `NXR_CAM_ACROSS`, `NXR_ONE_ACROSS` | Xenoblade, Three Houses | `dump` tries both |
| Is depth reversed (1 near, 0 far)? | Three Houses. The formula follows the matrix, and with `NXR_CAM_WORLD` so does the look for the sky | `dump` says "reversed depth" |

**4. The sun**, for `air_light`, `far_light` and `mirror_light`: `NXR_SUN_WAY` is the row with a direction of length 1 that changes with the hour, `NXR_SUN_LIGHT` its colour,
`NXR_SUN_HAZE` the haze and `NXR_SUN_AIR` the colour of lit air, where a game has one. Dump the same place at two hours: these rows change, the camera's do not.
`NXR_SUN_MOON` tells the moon from the sun: it is a clear light of its own, a fifth as strong, and without this moonbeams hang in the night as pale curtains.

**5. The weather**, for `mirror_light`: one dump in rain, two or three in dry places, then `dump --name rain --dry noon --dry night --dry cave`. It lists the numbers only rain has. In Breath of the Wild
z is a switch (1) and w beside it the wetness (0.8, rising slowly): `NXR_WEATHER_WET` names the row, and the pass reads its w, with x as "no rain falls here": 1 on every dry day and under a roof. It does **not** mean indoors, though dumps of a wet field and a dry room make it look so. Another layout needs a change in `mirror_light.metal`.

**How enclosed the camera is**, for light that differs in rooms. Compare the number blocks of at least four enclosed places (room, cave, shrine) with four outside, **dry and wet, day and night**, and keep only
what splits all of them. Two places are not enough: "rain against room" gave the wrong number.
**Then count the number in every frame of a walk with the camera turning, inside and outside, before a pass believes it.** One dump a place is one frame. In Tears of the Kingdom the camera's near end split twelve dumps cleanly and was wrong:
outdoors it moves all the time and falls below its value in rooms, so the whole look went off and on as the player walked. Prefer a number that means what you ask. There it is the wind: the game keeps the wind in the open and what of it is left
where the player stands (`NXR_SHELTER`, a block with the first in row 2 w and the second in row 1 z). A game with grass or cloth that moves is likely to have such a pair: `dump` outdoors names it on the line `wind`. Breath of the Wild has the same one in a shorter block.

**6. Where it goes.** `before` a draw that comes once a frame, behind the light, onto the full-size scene. A small target means the wrong draw. When it draws somewhere else but reads the
lit scene, watch that texture and use it in place of `target`. `finish` goes `after` the tone map.

**7. Prove it before judging a picture.** Name the pass in `compare` (`--b stock+soft_light --define-b soft_light:NXR_SL_SHOW=4`), and look in this order:

1. Distances (`NXR_SL_SHOW 4`): a band a metre. Count a character's height.
2. Directions (`NXR_SL_SHOW 3`), while the camera turns.
3. Shade (`NXR_SL_SHOW 1`): in corners and under things, nothing on the sky, and flat walls and open ground white. Grey there means distances or directions are read wrongly. White all over: lower `NXR_SL_SHOWN`.
4. The sun (`NXR_AL_SHOW 1`): open air evenly lit, beams from the edges of things. Dark sky over bright ground means up and down are swapped. The hard proof: put a point of the ground through the
   game's own shadow matrix and compare with its shadow map. Within half a metre, distances, view and matrix are all right; nothing else tests all three.
5. Other places. In Mario the first anchor was in three kingdoms and missing in a fourth, where nothing ran and the game's own picture passed for the result. The log says once which
   step was left out and why, but a step whose shader is never drawn says nothing.

## How `draft-light` decides

It goes by what each draw does, never by a shader's name (`core/scanner/draft_light.py`).

| Part | Rule |
|---|---|
| The world | The picture most solid things are drawn to: depth written, no blending |
| Lit afterwards or while drawn | Afterwards when a draw over the whole picture reads two or more of the surfaces the world was drawn to |
| Where it goes | `before` the next draw over the whole picture behind the light (or behind the solid world). `after` the light when it is a single draw and water, glass or smoke follow it: those have no distance of their own |
| The picture | What the lights, or the solid things, draw onto. A copy of the depth buffer is never taken: its format says what it is |
| Distances | A full-size texture made from the depth buffer that the lights read, with near and far and half the view in one of their blocks. Otherwise the depth buffer, with a projection of the picture's shape, or, when no block has one, a matrix from the world straight to the screen |
| Depth from 0 or from -1 | The game's own word in the log (`depth mode near=`) |
| Directions, colours | By format (two fine channels or ten bits: directions; sRGB: colours) and by who else reads them. The packing of eight-bit directions only shows in a picture, which `dump` saves; without it the choice is a guess. With a matrix from the world the picture is tried each way: what is seen must face the camera, and level ground must point straight up in the world. Facing the camera is not enough: a wrong way passed that in one place with 97 % and only a dump of a second place, looked at from another height, showed it |
| Length of a unit | The one that puts near and far where a game's camera has them. A guess: count a character's height |

Its first choice beside what was found by hand (2026-12-29, `python3 -m core.scanner.score_light`; `-`: the dumps cannot tell):

| Game | Full dumps | Place | Picture | Distances | Camera | Depth runs | Directions | Colours | Gamma | Unit |
|---|---|---|---|---|---|---|---|---|---|---|
| Tears of the Kingdom | 2 | yes | yes | yes | - | - | 2nd | yes | yes | - |
| Breath of the Wild | 9 (4 with blocks) | yes | yes | yes | yes | - | yes, by luck | yes | yes | yes |
| Super Mario Odyssey | 6 (3 with blocks) | yes | yes | yes | yes | - | yes | yes | yes | yes |
| Bayonetta | 2 (1 with blocks) | yes | yes | yes | yes | yes | yes, none kept | - | yes | yes |
| Pikmin 1 (Vulkan) | 1 | yes | yes | yes | yes | yes | yes, none kept | - | yes | 2nd |
| Xenoblade, kept out while the rules were written | 1 | **no** | yes | yes | yes | yes | **4th** | yes | yes | yes |
| Xenoblade, after two rules were added for it | 1 | yes | yes | yes | yes | yes | yes | yes | yes | yes |
| Three Houses, as it came (2026-12-30) | 1 | yes | yes | yes | **none** | - | **wrong** | yes | yes | - |
| Three Houses, after the matrix from the world was added | 1 | yes | yes | yes | yes | yes | yes, proved | yes | yes | yes |

Expect a new game to look like the first Xenoblade row: most parts right, one or two to pick. The place it chose there was a later draw over the same picture, behind 20 see-through things. Three Houses is the first game whose
draft ran as it was written: distances, directions and shade were right in the first run, on its newer host (nxnative branch `fe3h-host`), at 1.2 to 1.8 ms. "By luck": plain directions are tried first, and that game has them. The strengths are start settings, not fitted ones.

It cannot help when the world is drawn without a depth buffer, or when no draw covers the picture behind it. It warns when the world fills only a part of its buffer in an NVN game, and when the picture has more than eight bits but no surface colours are kept.

## Which effects, and when to stop

| Effect | Suits | Leave it out when |
|---|---|---|
| `soft_light` | A game that lights its surfaces itself and has corners, grass, rooms. In four of five games | The light is painted into the textures (Bayonetta: 2 to 3 ms for hardly anything), or black clothes turn grey |
| `air_light` | Outdoor worlds with a low sun, trees and a layered sun shadow map (both Zeldas) | The game paints its own air. Mario got a grey veil, Xenoblade a pale one in the morning and a brown one in the evening; weaker settings only made it muddy |
| `far_light` | Land you can see for a kilometre | Closed levels |
| `sun_contact` | A game with a known sun and grass, straw, pebbles or planks that its shadow map is too coarse for | No sun, or a picture whose sun and sky light cannot be told apart |
| `mirror_light` | Rain, with a number that says how wet the world is | No weather, or a game that wets its ground itself |
| `water_light` | Lakes, rivers and a sea that the game draws into the pictures its light reads, with a mark of their own | Water is drawn see-through after the light: nothing says where it is |
| `finish` | Any game, above all one with many tone maps | The picture is already crisp and saturated |

Start with `soft_light`, then `finish`; the sun effects only after those hold. Judge like this:

- **On and off in one run**: `NXR_SL_SHOW 5` (four frames on, four off, a mark in the corner while on), neighbours of a burst of pictures. Two runs differ in more than the light, and flattered it in Bayonetta.
- **The same places by day, in the evening, at night and in rain**, plus indoors and a face in a cutscene. Most games keep the clock and the player's place in the save: change them in a copy (Breath of the Wild's findings say how).
- **The game's own colours stay.** No grey veil over open land, no orange or brown cast on trees and cliffs, no black caves, nothing that glows gone dull. A storm keeps its haze, or far things look lit by a sun that is not there.
  Take from the game's picture which far slopes are in the sun, or a mountain in shade gets sunny patches.
- **Say in one sentence what a player gains.** If you cannot, or two tries at the settings did not remove a veil or a cast, stop: write it down as a dead end and ship without it.

Before calling it done, measure each effect alone and all together at every resolution offered, in the heaviest place, standing still:

- Frame rate uncapped (`DM_FPS_TARGET=120 DM_PRESENT_LINK=2`), steps swapped live (`DM_NVN_STEPS_LIVE=1`), ten seconds each, every version twice. Under a cap macOS slows the graphics chip until the work
  fills the frame, and the same GPU time shows with and without the effect.
- A game that picks its own 3D size hides the cost: it draws smaller and the time stays. Read the size in the log's `DLSS input` line (Xenoblade: 1680x948 without soft light, 1536x864 with it) and judge both pictures.
- To expect on an M2 Pro at 1440p: `soft_light` with `air_light` 2.0 ms, `far_light` 0.1 to 0.2, `mirror_light` 0.25 dry and 0.8 in rain. At 4K `soft_light` alone took 2.8 in Breath of the Wild before it was made cheaper.

## Moving a game to `nxremaster-next`

A new NVN game: `import-nsp <file> --branch nxremaster-next` from the start. A recipe that uses `nxremaster-host`:

```zsh
python3 tools/nxremix.py import-nsp <the same file> --branch nxremaster-next --dry-run      # then without --dry-run
```

Another branch has another shader chain, and a host ignores the libraries of a chain that is not its own, so the whole game is built again: into `~/games/<game>-nxremaster-next` and an app of its own. The build used until
now stays. Then `game.json` gets the new `chain`, `app`, `build`, `work`, `host`, `nxnative` and `host_ref`, the two tables also accept the longer game code (68 bytes in Mario), and the test save is copied. `status` must
show no PROBLEM; then apply the size and look again, run `check` on the old route and compare the pictures. Shader keys and addresses stayed the same in the games moved so far. A finished app (`player`) or a recipe with
its `own_host` is moved by hand. To go back, copy `<new work>/game.before.json` over `game.json`. A Vulkan game stays on `nxremaster-host`: only that has `DM_VK_RES`.

The games on this branch were moved by hand in these steps; the command that does them has run in tests only.

## soft_light: how strong

`NXR_SL_SHADE` 1 is what a corner really hides within reach, as ray casting says; a flat surface has no shade at any strength (`core/tests/test_soft_light.py`). Above 1 deepens corners only, and turns the tightest ones black: from
2 on, whatever is half closed. Until 2026-12-29 a flat wall counted as almost half closed by itself, so a strength noted before that does not compare: 0.6 then is 0.9 to 1.0 now, with the same depth in corners.

## soft_light: two things a game can switch on

- `NXR_SL_KEEP 1`: bounced light is held to a share of the light a surface has already, so dark stone beside sunlit ground keeps its darkness. `sl_gather` then takes the surface
  colours as one more texture, after `soft_small`.
- `NXR_SL_LAMPS 8`: the strongest glowing things on the screen light what stands around them, with a shadow from the strongest. `sl_tiles` (size 16, in: small, target, colours, camera)
  finds what is brighter than its own colour explains, `sl_lamps` (size 2, in: tiles, camera) keeps the strongest, and `sl_gather` takes them as its last texture.
  Indoors is told by `NXR_SHELTER` 1 with the wind block last; without one, `NXR_SL_ROOM` names the row of the camera block whose x is the near end. A lamp outside the picture gives nothing; it fades out at the edge.

Both are off by default. A game that keeps its picture in gamma (`NXR_SL_GAMMA`) cannot use them yet.

## sun_contact: the small shadows of the sun

`sun_contact.metal` gives a blade of grass, a pebble, a hand and the edge of a plank the shadow that the game's map is too coarse for, by following the way to the sun for half a metre through the picture's distances.
Beyond the map's last layer (`NXR_CAM_ENDS`) it looks a quarter of the distance far, for trees and hills. Only sunlight goes, so a shadow keeps the light of the sky. There are two places for it:

- **Before the light**, where the sun's shadow has a picture of its own in red, green or blue: `sc_march`, `sc_smooth`, `sc_mask` onto that picture with `"mix": "mul"`. Breath of the Wild: `after` the blur of the occlusion
  that shares the picture. This is the better one: the game works out the light itself, and it costs less. The keys of `camera` and `sun` must then include a shader that draws before the light.
- **After it**, where it has not: `sc_march_left`, `sc_smooth`, `sc_add` onto the lit picture. The pass works out the sun's part as the game does (colour, not metal, sun, slope, the game's shadow, haze) and takes away no more than that.
  Tears of the Kingdom keeps its shadow in an alpha channel, which steps cannot write; a host that could would open the first way there.

- It rests under cloud, by moonlight and indoors (`// idle`), and by itself in shade.
- Strength, as `NXR_SC_STRENGTH` / `NXR_SC_REACH` / `NXR_SC_FAR`: mild 0.45 / 0.3 / 0.4, main 0.7 / 0.45 / 0.6 (the default), strong 0.95 / 0.6 / 0.85.
- A blade of grass is lit as if it faced up, so each one shades the next. Full strength out to the horizon turned a bright meadow olive in an earlier try inside the light shaders: hence 0.7, and `NXR_SC_AWAY` from 45 metres on.
- What is not in the picture casts nothing: the shadow of a post whose top is outside is short, and such shadows fade at the edge. Behind something thin the sun gets past (`NXR_SC_THICK`).
- Look at `NXR_SC_SHOW` 1 (the shadows alone: open ground must be white), 2 (the sun's part of the light: nothing in the game's own shade) and 5 (on and off by turns). 1 and 2 are for `sc_add`; `sc_mask` knows 5.

## water_light: lakes that mirror the shore

`water_light.metal` holds three passes. `water_light` mirrors what stands on the screen in the water and lays a steady path of sun on the ripples, `water_depth` gives shallow water the colour of its depth,
and `water_bed` keeps the bottom's distances for `water_depth` in a game whose water writes its own over them (Tears of the Kingdom).

- It needs `kind`, the picture in which the game marks its materials, and `NXR_WL_KIND`, the mark: 51/255 in Tears of the Kingdom, 22/255 in Breath of the Wild. Look for a constant in the first output of the
  shaders in the game's water file, then list every shader that writes it: those are the keys of the watch `water`. No kernel reads that watch. It is there so that frames without a water draw cost nothing.
- The trace takes the water for a level mirror and looks along the mirrored ray at 540 dots of height. The game's own ripples then bend that picture at full size, so it stays sharp at 4K and calm in motion.
- Where a ray meets nothing the game's own reflection stays, the sky above all. Foam, waterfalls and the last hand's breadth at the shore get none: the game's gloss and directions say where.
- Strength, as `NXR_WL_STRENGTH` / `NXR_WL_DEPTH` / `NXR_WL_GLITTER`: mild 0.5 / 0.2 / 0.06, main 0.75 / 0.35 / 0.10, strong 1.0 / 0.55 / 0.16. `water_depth` takes the second one, `water_light` the others.
- Look first at `NXR_WL_SHOW` 2 (water blue, nothing else marked), then 3 on `water_depth` (a band a metre), then 1 (what is mirrored), then 5 (on and off by turns, in both passes).

## mirror_light: rain that wets the ground

`mirror_light.metal` darkens wet ground, lays puddles on flat parts and mirrors the scene in them; metal and polished floors reflect in any weather. Beyond what `far_light`
needs it wants gloss (`normals.w`), metal (`colour.w`) and a block `weather` with the wetness; `NXR_WEATHER_WET` and `NXR_CAM_TO_WORLD` name the rows. `NXR_ML_SHOW 6` with `NXR_ML_RAIN 1.0` wets any place for a test.
A blade of grass is lit as if it faced up; the pass takes the real slope from the distances, or close grass turns grey. Set `NXR_ML_GLOSS` and `NXR_ML_METAL` to 0 when
`NXR_ML_SHOW 3` shows that the game keeps something else there: then the pass costs next to nothing in dry weather.
It only mirrors what is on the screen, and ground under a roof outdoors gets wet too.

Its first step, `ml_small`, keeps distances, directions and gloss at the small size for the steps after it. Give it the same `size` and `most` as `ml_trace`.

Three things made puddles look like water:

- A ray that finds nothing within reach looks up what stands far off in its direction (`NXR_ML_BEYOND`). With only the haze's colour a puddle is a flat grey patch.
- In puddles the ray's first steps are small, so the grass at the edge is mirrored.
- Raindrops make rings (`NXR_ML_RINGS`), in standing water only. On wet planks the same rings look like dents.

## showcase: light for pictures and films

`showcase.metal` changes the light so far that it shows on a phone. It is a look of its own (`showcase` in Tears of the Kingdom), never a quiet part of `remastered`.

- `sh_key` takes the lit picture apart into sun, light from everywhere else and haze, and puts them together in other shares: `NXR_SH_KEY`, `NXR_SH_FILL`, `NXR_SH_HAZE` (near) and `NXR_SH_HAZE_FAR`. It needs the game's sun
  shadow and its haze as pictures (`sun_left`, `air_left`, `haze_left`), and goes behind `sun_contact` and `soft_light`. It does the work of `far_light`: leave that out.
- `sh_small`, `sh_wide` and `sh_finish` go onto the finished picture before the tone curve (`NXR_TONE`), as the last pass there. Leave out other contrast patches: two curves make shade black.
- For a portrait `sh_lens` and `sh_focus_put` run before those (look `showcase_portrait`, `NXR_SH_LENS`).
- Look first at `NXR_SH_SHOW` 1 (the sun alone), 2 (the rest), 4 (the haze: nothing near, the sky's colour far away). If 4 shows anything else, the slot is wrong and the look with it. Then 5, on and off by turns.
- Less haze and less fill show more at the size of a thumbnail than any added detail.
- Shade: `NXR_SH_FORM` gives what faces the sky more light and what faces down less, with a fixed warm tint from below (not traced: real bounce comes from `soft_light`). `NXR_SH_OPEN` draws a cool edge where a near thing stands
  before land or sky at least 6 m behind it; `NXR_SH_DAPPLE` brightens spots of sun under a tree. `NXR_SH_RELIEF` reads small relief out of the colour picture: painted dark lines count as cracks, whether they are or not.
- Rain and cloud (`NXR_SH_GREY`, `NXR_SH_WET`) and night (`NXR_SH_MOON`) are told apart by the sun block alone: strength at or below `NXR_SUN_MOON` is night, a light weak for its strength is cloud. 0 leaves that weather as the game drew it.
- The haze pictures are half size. Read at an edge they mix two distances and a rock takes on the haze of the water behind it, so `sh_half` picks the dot at the pixel's own distance. `NXR_SH_GLOW_HOLD` makes glow give way on dark things.

### Making it for another game

1. Get `soft_light` and `air_light` right first (`draft-light`). The showcase needs the same inputs, plus what the game's shadow leaves of the sun and what haze leaves of the light.
2. Shoot the game's own look, the present look and the new one from one save at the same second. Shrink the sheet to 400 pixels wide. If the difference does not show there, detail will not save it.
3. In order of effect: less light from everywhere else, less haze near by, a sky that is not burnt out, then rim, sheen and glow.
4. Use the tuning views (`NXR_SH_SHOW`) in the game before judging a picture. Three columns that look alike may mean that the pass drew nothing: look for `rests` in the log, too.
5. Faults seen, and their causes: far islands like white paper (the sky was graded, the haze before them not: grade by the share of haze); pink sand (a red sun made cooler); figures lost in the shade (fill under 0.5).
6. Look at a room, rain, night, a beach at sunset, a shaded place and, where the player can fly, the view from high up before offering it. A look tuned on the ground can fail there: taking the haze away shows where the land ends (`NXR_SH_HAZE_HIGH` brings it back with height).

## clouds: a sky with real volume

`clouds.metal` marches through heaped clouds and lights them with the game's sun. It needs the distance picture, the camera block and the sun block.
A sun whose direction is kept in the world, without a strength, takes `NXR_SUN_WORLD 1`; a game that keeps no colour of its air takes `NXR_SUN_HAZE -1`. `NXR_CL_SKY` has to lie before the game's own sky: Three Houses draws it as a plane with depth, about a kilometre away.
To keep clouds out of menus and rooms, watch the sun in the block of the game's sky shader: no sky drawn, no sun seen, no clouds.
Many games draw near clouds, smoke and sparks into a small picture first and lay it over the scene in one draw. Watch that picture and give it to `sh_finish` last, with `NXR_SH_NEAR_PIC 1`: the sky is then graded behind it, and our clouds stand behind the game's near ones. Look at snow, rain and far islands after that: their cover can be in the same picture.
Look at the game's own sky first. Three Houses has painted clouds that move and suit it, and ours only cost time there.

- Four steps: `cl_camera` keeps the camera for the next frame, `cl_board` makes the noise once, `cl_march` draws at a third of the size, `cl_keep` joins it with the frames before. `sh_finish` with `NXR_SH_CLOUD_PIC` 1 puts the result on the sky; a look without it uses the fragment `cl_add`.
- For another game: `nxremix.py add-sky --game <game> --write` makes the passes and the look from what `passes.json` names (`camera`, `sun`, `distance`, `scene`). In Breath of the Wild it took settings alone.
- No block for the sun: `NXR_SUN_OWN` 1. The way to it is then a row of the camera block (`NXR_CAM_SUN`), its colour a setting (`NXR_SUN_SET`), and it counts as night when the haze is dark (`NXR_SUN_DARK`). `add-sky` does this for a recipe whose beams use `NXR_AL_ONE`.
- A camera block with only the way from the world to the view: `NXR_CAM_FROM_WORLD`. Another unit of length: `NXR_UNIT`. How enclosed the camera is: `NXR_SHELTER` 1 with the wind block as the last input, or `NXR_CAM_ROOM` 0 for a game that has neither; then see for yourself what the clouds do in caves and rooms. Without either the near end is asked, which is right only in a game that never moves it outdoors.
- Clouds like black smoke in a bright picture, or glaring ones: the game counts brightness on another scale. `NXR_CL_WHITE` sets it; 0 takes it from the haze, which is the default without a sun block and follows a game whose places each have their own exposure (Super Mario Odyssey).
- Timing: let two looks take turns more than once. The chip changes its clock between runs, and one pair can say 4 ms too much or too little.
- `add-sky --sky <metres>` for a game that sees less far than 24 km, `--only-clouds` for one whose own sky colours should stay.
- No picture of what haze leaves: `NXR_SH_AIR_PIC` 0. Far land is then graded by its distance (`NXR_SH_HAZE_LAND`).
- Where to put it: behind the draw that blends the game's sky, before particles and beams. `NXR_CL_SKY` is the distance from which there is only sky.
- `NXR_CL_COVER` (dry) and `NXR_CL_COVER_GREY` (rain) say how much sky they take, `NXR_CL_BASE` and `NXR_CL_TALL` how high they stand, `NXR_CL_SUN` and `NXR_CL_SHADE` how bright they are.
- Water: `water_light` with `NXR_WL_CLOUDS` 1 and `prev:heap_keep` as its last picture shows the clouds where a ray meets nothing else.
- The random start of the march and the random length of the looks toward the sun need separate sequences. Tied together they draw horizontal lines across a near cloud.
- A kept picture must mend itself. Games with a changing resolution cut it off, and the loss shows as smooth clouds or none. Every dot of the board has a mark, and one without it is made again.
- `time` starts again every 3600 s. What moves with it must come back to the same place by then: `NXR_CL_WIND` counts whole maps an hour.
- Try it at several clock times and with the camera turning. A comment at the end of a line that swallows the next statement gives an empty sky and no error.

## Joining frames

`join_frames.metal` puts eight frames together: edges without stairs, and fine things that hold still. It needs the picture before the HUD (best: what the game's own edge filter reads), the distances, and a camera block with
the turn to the world and the place of the eye, as `clouds.metal` takes it. Put it `after` the game's own edge filter, with `"jitter": true` at `jf_keep`, and leave `finish` out beside it.

- What moves by itself has no way back to the frame before. The pass learns where that is and leaves the game's own smoothed picture there. To see the map, return `alone` from `jf_put`: grass and people white, the rest black. A white sky
  or road means the picture is noisy there.
- Check grass in wind, someone running with the camera turning, and flight. Stills hide both faults it can have, smears and flicker.
- To judge it, switch it on and off every few frames within one run. Two runs never show the same picture.
- It costs about 2.4 ms at 4K on an M2 Pro with the edge smoothing inside, 1.4 more than `finish` alone.

## finish: the one that needs nothing but the picture

`finish.metal` smooths edges, sharpens a little and makes colour richer on the finished picture, before the HUD. Put it `after` the tone map. Prefer it to
patches of the tone map when a game has more than a few of those: Super Mario Odyssey has 5,184, our patches covered two, and for weeks the "remastered"
look did nothing outside two kingdoms. Before calling a look done, list the tone maps that the dumps of several places use and see that each is covered.
`NXR_FN_LEAF` (0 to 1, off by default) turns dull yellow-brown grass toward green, by hue: richer colour alone makes such ground orange. Wood, stone, skin and clear yellow stay.
It expects a tone-mapped, gamma-coded picture. `NXR_FN_SPLIT 1` leaves the left half as the game drew it.
