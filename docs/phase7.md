# Phase 7: Three Houses opened up

What the newest pictures lack, what the `phase7_1440p` look changes, what the newer host needs, and which textures are missing.
The look in use, `phase6_fast_1440p`, stays the default and is unchanged. Nothing here has been seen in the running game yet.

## The ten weakest things, most visible first

1. **Black shade.** Rooms, pews, bushes and cloaks end as black shapes. Shade was darkened three times over: in the light
   (ambient 0.62), in the grade (0.22 stops) and in the tone curve (power 1.25).
2. **Faces and cloth.** Orange patches on chin and nose, red specks on collars, white outlines on cloaks. The warm shadow ramp adds
   0.075 red against 0.022 green and 0.008 blue to every half-lit pixel, cloth too.
3. **Blood-red shade on warm ground.** The tone curve sends a scene brown of 1 : 0.66 : 0.42 out as 1 : 0.41 : 0.14 three stops down.
4. **Stair-stepped outlines.** The game has no edge filter.
5. **Battle maps: muddy ground, flat walls.** No texture of the one captured map was redrawn (below).
6. **Lake water** is flat grey-white in shallow places; the water set adds a striped pattern.
7. **Olive cast** on stone indoors.
8. **Plants** are flat cards.
9. **Sky and distance** are plain; the cloud patch was never seen in the game.
10. **Portraits, menus and small papers** are the console's.

## What `phase7_1440p` changes

| Patch | Instead of | Change |
|---|---|---|
| `rich_tone` | `agx_hdr` | Same middle greys and highlights, deep shade opened by up to 0.75 stops, black stays black, one hue in sun and shade |
| `env_light_p7` | `env_light_p5` | Ambient 0.80 (was 0.62), fills 0.78 (0.65), shadow edge power 1.12 (1.35); the sun as it was |
| `adaptive_grade_p7` | `adaptive_grade` | No darker shadows outdoors, a little more lift in dark rooms |
| `char_npr_p7` | `char_npr_p6_crisp` | Warm shadow ramp at 0.35, softer back light |
| `scene_aa` | nothing | Edge filter on the scene before occlusion, bloom and tone |

It runs on the host and shader chain of the look in use. `core/shaders/preview/rich_tone.py` shows the tone curve and the edge
filter on pictures already taken; it cannot show the light or the characters.

## The newer host

The nxnative branch `fe3h-host` (from `nxremaster-next`) has the hooks this recipe needs: scene depth, G-buffer, texture overrides,
camera block, half-size occlusion and bounce. Shell grass is not there: the draw path it used was rewritten. The game's code has to
be rewritten for this host (its file is 160 bytes longer) and all 1,372 shaders built for its chain, e467dfaeb0f3.
`scenes/live_ab.py prepare` does both in a folder of its own, and `play` switches the two looks live and saves pairs.
Shaders are not loaded again while the game runs, so both looks sit in one library (`tools/ab_shaders.py`), and the host's
`DM_CAMERA_BLOCK_AB` picks one.

## Battlefield textures to redraw

Checked against the files: 275 textures were captured on Lake Teutates. 9 of them have a redrawn version, all shared with other
places; of the 248 seen only there, none has. No other battle map was captured, so nothing is known about those. The table is the
large scenery colour maps; faces, clothes, weapons, masks and normal maps are left out on purpose.

Order: ground first (it fills most of a battle picture), then walls, then plants. Send the original with each prompt. Every prompt
starts and ends with the same words:

> Redraw this game texture at four times its size. Keep the layout, every edge, the average colour and the brightness exactly where
> they are; add only finer detail. **[subject]**. Flat even light, no cast shadows, no highlights, no text, no border.
> Painted realism that fits an anime-styled fantasy game, not a photograph.

Ground and walls add: *It repeats: the left edge must continue on the right and the top on the bottom.*
Plants and bark with a cut-out add: *Keep the outline exactly; put the plain background colour where it is empty.* The original's
alpha is then put back, enlarged, instead of the generator's.

| Texture | Size now | Kind | What it is | [subject] |
|---|---|---|---|---|
| `0f3188dad92008ad` | 1024x1024 | ground | dry grass and earth, the open field | short wild grass over dark earth: clumps of fresh and dry blades, small stones, a few clover leaves |
| `61a4efd4f60396f4` | 1024x1024 | ground | mossy rock and grass, slopes | weathered grey rock breaking through deep green moss and short grass |
| `9a0366f82fd2d986` | 1024x1024 | ground | brown rock, cliffs | layered brown rock face with clean cracks, warm grey highlights, dust in the hollows |
| `ec8ad686e59fbf5e` | 1024x1024 | ground | square paving, the ruined platform | square cut limestone flags with worn corners, thin dark joints, moss in some joints |
| `f15d5f2599ca7694` | 1024x1024 | ground | worn mixed paving | large and small worn stone slabs, dusty mauve grey, chipped edges |
| `5d8e5bc9bc633f28` | 512x512 | ground | broken stone | tightly packed split fieldstone, sandy grey, crisp facets |
| `c1d73032cfa9843e` | 512x512 | ground | blue-grey rubble | blue grey rubble with sharp broken faces |
| `0cd9e98024cc6cf8` | 1024x1024 | wall | pale rounded blocks | courses of pale limestone blocks with rounded edges, moss low on some |
| `d5584ba68c51db1a` | 1024x1024 | wall | sand-coloured blocks | courses of sand coloured ashlar, slight colour change from stone to stone |
| `a06d94695e95bd85` | 1024x1024 | wall | field stones over a carved band | fieldstone wall above a carved meander frieze; keep the frieze pixel for pixel in place |
| `f512922b1bed5db5` | 1024x1024 | wall | carved mouldings | horizontal carved stone mouldings with a running arch ornament, crisp chisel edges |
| `7e2c6e7737938e35` | 1024x1024 | wall | pale moulded wall | smooth pale sandstone with thin carved bands, faint rain streaks |
| `ad8fe3b41330e18e` | 512x512 | wall | ledge over blocks | sandstone ledge over small ashlar blocks, dark under the ledge |
| `8c396be5ca4c6cda` | 512x512 | wall | grey-green blocks with a ledge | old grey green ashlar with a stone ledge, lichen spots |
| `216431c6af7e0d61` | 1024x512 | wall | pale stone steps | long pale stone courses with softly worn upper edges |
| `0268b7050fbec53a` | 1024x512 | wall | mossy blocks | limestone blocks with bright moss in the joints |
| `12c9ccf41ca82873` | 1024x512 | wall | white blocks with grass | white limestone courses with grass tufts growing from the joints |
| `fd84d963166f158c` | 512x512 | wall | stained plaster | old lime plaster with water stains and hairline cracks |
| `de5c26e34ed28261` | 512x512 | wall | veined marble | pale grey marble with fine white and ochre veins |
| `bfcfe00c110813e5` | 512x512 | plant (cut-out) | pine branches | pine branches with separate needles, lit green tips over darker inner needles |
| `fdf64679189e5859` | 512x512 | plant (cut-out) | leafy twigs | leafy twigs with small round leaves, visible veins, light and dark sides |
| `f3bec5d6769782b4` | 512x512 | bark (cut-out) | bark and a cut trunk | deeply furrowed brown bark, rings on the cut end |
| `1b460ca637c781c4` | 512x512 | bark | dark bark and a knot | dark fibrous bark with a healed knot |

Before one goes in: tile it 3x3 and look for seams, compare its average colour with the original's (within 3 of 255 a channel), and
class it `ENV_PBR` in `texture_rules.yaml`. Whether each really repeats was judged from the picture, not from the game's use of it:
`a06d94695e95bd85`, `f512922b1bed5db5`, `7e2c6e7737938e35`, `ad8fe3b41330e18e` and `8c396be5ca4c6cda` are bands that may repeat
sideways only.
