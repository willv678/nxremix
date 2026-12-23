# Remake textures with an image model

Plain upscaling was not worth it on Pikmin: in a blind test the user could not tell the two apart. Repainting with an
image model (Nano Banana) made a difference you can see. `tools/remake_textures.py` does the work around the model.

1. Get the originals out as PNGs, into a folder outside this repository (Pikmin: `tools/pikmin_textures.py export`).
2. Look at them. Pick what covers most of the screen: ground, walls, bark. Write `materials.json`, one line per texture,
   saying what the surface really is. Set `"wrap": true` if it repeats.
3. `split <originals> <job> --style "..." --materials materials.json`. The style is the look of *this* game: Pikmin is "a
   photorealistic macro nature game, seen at the scale of an insect in a real garden"; Fire Emblem is stylized fantasy.
4. Make the pieces, either way or both:
   - **`auto <job>`**, if the `agy` command (Antigravity) is installed and signed in. It stops when the image quota is used
     up and says when it resets. That quota is separate from the one `agy usage` shows; we got 12 images from one window.
   - **By hand, any image model.** For each folder in `<job>/todo`, attach one picture and paste `prompt.txt`. Save the
     results into `<job>/drop` under any name, then `collect <job>`. An agent should tell the user those two paths and wait.
5. `join <job> <out>`, then pack `<out>` the way the game needs (Pikmin: `tools/pikmin_textures.py pack`).
6. Compare in the game, same place and same moment, with `core/critic/compare.py`. Look at it moving as well: fine grass can
   shimmer. Show the user before making more.

`collect` refuses a result whose shapes moved. `join` takes the colours in the large from the original, which is what
keeps a remake from looking washed out. The pictures are game images: tell the user which service they go to, and never
commit them.
