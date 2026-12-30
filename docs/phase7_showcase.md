# phase7_showcase: state

A bold second look beside `phase7_1440p`. **Work in progress: not in `game.json`, never compiled, never run.**

There: `core/shaders/showcase_{light,leaf,cloth}.metal`, `core/shader_patcher/showcase.py`, and the patches and set in
`recipes/fire-emblem-three-houses/showcase_patches.json`.

## Found
- **Black trees on the battle map** (`db317250a38efe7d`, PBSTREE2). The G-buffer shader writes a baked darkness from the light map into both
  the occlusion and the sun channel (target 2 x, y), over dark leaf pictures (linear about 0.05 to 0.15). The lighting pass then applies the
  shadow map and ambient occlusion as well, and has no light through a leaf. `showcase_leaf` and `nxr_show_leaf` address each of these.
- **The lake is one shader, not two**: the battle's pipeline list has one water surface (`08c8be382d21f7bc`) and one water light
  (`cc18889aa0fe28b5`), and the battlefield's texture dump has no wave picture. The white patch is most likely the engine's very wide sun highlight;
  elsewhere the shader reflects almost nothing. Inferred, not seen live. `water_*_show` and `nxr_show_water` address it.

## Open, in order
1. The first simulation at 500 pixels has shade much darker than `phase7_1440p`: not acceptable. Cause not found (the tone constants of
   `rich_tone_show`, the light's, or the simulation). It stands in for the shaders and cannot show trees, sheen, water or sky.
2. Compile all shaders of the set. A run was stopped before it gave a result.
   Text check without compiling, on six shaders of chain `e467dfaeb0f3`: the light, leaf, cloth and water-light hooks fit;
   `water_surface_show` is refused there (`the normal map is not added to the vertex normal's x and z`), and the haze hook does not
   find the end of the water's light pass.
3. Rooms: the blue sky fill is held back by the sun colour's luminance (`NXR_SHOW_DAY`), a guess. Check the Cathedral.
4. Add patches and set to the recipe; update the lists in `test_core.py` and `test_phase6_sets.py`; add tests for the three patchers.
5. Host: `DM_CAMERA_BLOCK_AB=2` for a third look (eye.w 3; now only 1 is read), texture replacements off for the original.
6. `tools/ab_shaders.py`: merge three looks. `live_ab.py`: the original as third look, answer the battalion box (A on "No") before the
   battle pictures, drop `battle_prep`, add a close fight if it can be reached without saving. Then `live_ab.py prepare`.
7. core/tests and `tools/validate_recipes.py --strict`.

## Commands
From the repository, with the game not running. `LIVE` is a folder `live_ab.py prepare` has filled (its `lib/` has the shader chain).

    # after step 4; about 400 shaders, several minutes of CPU
    python3 -m core.shader_patcher.apply --title 010055D009F78000 --extract <build>/extract/v327680 --library $LIVE/lib/b-e467dfaeb0f3 \
        --roles recipes/fire-emblem-three-houses/shader_roles.json --patches recipes/fire-emblem-three-houses/shader_patches.json \
        --only <each id of the set> --compile
    # after step 5, in nxnative's fe3h-host worktree
    nice -n 19 make -C dm/host GAME=010055D009F78000 dmhost -j2
    # after step 6; about 10 minutes, 1 GB, then one game
    python3 recipes/fire-emblem-three-houses/scenes/live_ab.py prepare --out <new folder> --old phase7_1440p --new phase7_showcase
    python3 recipes/fire-emblem-three-houses/scenes/live_ab.py play --out <new folder>
