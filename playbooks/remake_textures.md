# Remake textures with an image model

Plain upscaling was not worth it on Pikmin: in a blind test the user could not tell the two apart. Repainting with an
image model (Nano Banana) made a difference you can see. `tools/remake_textures.py` does the work around the model.
It and `core/assets/texpack.py` need numpy and Pillow: run `sh core/assets/setup_venv.sh --minimal` once and start them with
`core/assets/.venv/bin/python`.

1. Get the originals out as PNGs, into a folder outside this repository (Pikmin: `tools/pikmin_textures.py export`).
2. Look at them. Pick what covers most of the screen: ground, walls, bark. Write `materials.json`, one line per texture,
   saying what the surface really is. Set `"wrap": true` if it repeats.
3. `split <originals> <job> --style "..." --materials materials.json`. The style is the look of *this* game: Pikmin is "a
   photorealistic macro nature game, seen at the scale of an insect in a real garden"; Fire Emblem is stylized fantasy.
4. Make the pieces, either way or both:
   - **`auto <job>`**, if the `agy` command (Antigravity) is installed and signed in. It stops when the image quota is used
     up and says when it resets. That quota is separate from the one `agy usage` shows; we got 12 images from one window.
   - **`core/assets/paint_local.py`: on this Mac, no account, no quota**, 45 seconds for a 512 texture on an M2 Pro. It takes the place of `split` to `join`:
     originals and `materials.json` in, finished pictures out. `--get-model` fetches 2.7 GB once. On stone it was as good as Nano Banana.
     It paints over Real-ESRGAN's enlargement: over the plain picture compression blocks become tiny bricks, over a blurred one all stays blurred.
     Start with small textures: a 128 pixel shutter became painted wood with nails, 1024 stone hardly changed. Four times as large needs strength .2, or shapes are invented. Look at all of them: about one in ten is refused.
   - **By hand, any image model.** For each folder in `<job>/todo`, attach one picture and paste `prompt.txt`. Save the
     results into `<job>/drop` under any name, then `collect <job>`. An agent should tell the user those two paths and wait.
5. `join <job> <out>`, then pack `<out>` the way the game needs (Pikmin: `tools/pikmin_textures.py pack`).
6. **Look at every one: `sheets <originals> <remade> <out>`**, original above, remake below. The checks pass what an eye refuses at once. In Three Houses
   4 of 191 had been in the game for weeks: slate as brush strokes, outlines drawn around inlays, cork as big flakes with a torn edge, a square seam
   in canvas. What the description must say for them: "photographed", what must not appear (outline, bevel, torn edge), and for a sheet of several
   things that each stays inside its own rectangle. Gloss and bumps are made from the new picture again: the old ones keep the fault.
   One part of a sheet wrong (leather that became bark, a lost word)? `join --keep keep.json` leaves those rectangles the game's own.
   Not sure where a texture is used? Pack it in one loud colour in a test copy and walk around.
   No good remake yet? Leave the texture out; the game's own is better than a broken one.
7. Compare in the game, same place and same moment, with `core/critic/compare.py`. Look at it moving as well: fine grass can
   shimmer. Show the user before making more.

`collect` refuses a result whose shapes moved. `join` takes the colours in the large from the original, which is what
keeps a remake from looking washed out. The pictures are game images: tell the user which service they go to, and never
commit them.

## NVN games: swap textures as the game loads them

No file format to work out: the host recognises a texture by its content (`DM_NVN_TEXPACK`, on nxnative's
branches `nxremaster-host`, `nxremaster-next` and `xc1-next`).

1. Run once with `DM_NVN_TEXPACK_DUMP=<folder>`, then `core/assets/texpack.py decode`.
2. `texpack.py names`, `pack`, and run with that pack: each surface shows the key of what it is made of. Do this before remaking
   anything. In Xenoblade the picture that mattered most was stretched over a whole cliff and easy to miss.
3. `texpack.py up` (Real-ESRGAN on this Mac, free). A soft picture is halved first; crisp ones are not. Without that step rock came
   out almost as it went in. Nano Banana made cartoon pebbles of the same rock.
   Painted characters: `up --anime` (the drawing model). They gain more than walls do.
4. `texpack.py pairs`: games stream a large copy near the player and draw a small one from afar. Replace both.
5. `texpack.py pack`, then compare at the screen's own pixels, not in a shrunken picture.

**All characters without playing** (Monolith Soft's `.wismt` files: Xenoblade): `core/assets/monolith.py scan`, `up`, `pack` read them
from the romfs image and work out the same keys the running game has. Pictures up to 512 are made 4 times as large: townspeople
and creatures gain far more than the party, whose textures were 1024 to begin with. For another engine, write the reader of its
model files and check its keys against a `DM_NVN_TEXPACK_DUMP` before remaking anything.

**All pictures with their names** (Nintendo's own games with a `TexToGo` folder in the romfs: Tears of the Kingdom): `core/assets/textogo.py`.
1. `scan --dump`: how many textures of a running game it names; they must agree in size, format and key.
2. **`gain` before anything is redrawn**: a test pack that turns a surface red where the game's texture is too small for the screen. In Tears of
   the Kingdom at 4K people and gear stay grey and walls, planks, stone and rooms are red. All 2,977 textures of people were redrawn
   first, and nobody could see it.
3. Red does not mean that enlarging helps. 285 walls and planks were made larger there (`up`): almost nothing to see, soft paint stays soft.
   The same wall **repainted** by an image model (steps above, 4 pictures for a 512 texture) is plainly better.
4. `codes` and `seen`: image models have a quota, so paint what fills the screen. Nine runs at one place give every texture its share of the picture.
   Then `export` those by name, `split`, `auto`, `join`, and `pack --painted <out>`.
5. `up` for other games: painted people must shrink back to the original (`same_when_small`): without that the drawing network wiped the blush off
   Link's skin. Walls and wood must not: it brings the compression blotches back. Look at skin and soft shade, not at outlines: those always look good.
6. Look at cut-out things (torn plaster, flowers, leaves) in the game: a black box around them means the see-through part was lost.

A recipe names its pack in `game.json`: `"texture_pack": "textures/people.nxtp"` (in the game's work folder). The next start uses it if the
file is there, for every look but the original.

Switch 1 block order, colour formats (BC1, BC3, BC7), 2D textures. Normal maps stay as they are.
