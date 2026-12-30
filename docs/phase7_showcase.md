# phase7_showcase: the bold look

A second look beside `phase7_1440p`: the sun and the sky's light stand apart, leaves let light through, cloth shows its folds. In
`game.json` as the set `phase7_showcase`. Never the default.

Parts: `core/shaders/showcase_{light,leaf,cloth}.metal`, `core/shader_patcher/showcase.py`, and the `*_show` patches in the recipe.

## Seen live (30 Dec 2026, test host `fe3h-host`, shader chain `e467dfaeb0f3`, against `phase6_fast_1440p`)
- Battle map of the ruined lake: trees are green where they were black clumps, and the white patch on the water is water. No red log lines.
- Monastery, four views of the stable yard: brighter sun on the ground, far trees green, crates and cart readable in the shade. No red log lines.
- **Shade was blood-red** on dark soil and wood in the first run. Cause: the tone curve raised colour strength by a power, and the wood tint
  of the sky's light pushed red as well; on a dark brown both leave only red. Now the power is 1.18 / 1.06, the tint near neutral, and the
  deep shade opens a full stop. A remainder is visible in the darkest ground shadows.

## Found
- **Black trees on the battle map** (`db317250a38efe7d`, PBSTREE2). The G-buffer shader writes a baked darkness from the light map into both
  the occlusion and the sun channel (target 2 x, y), over dark leaf pictures. The lighting pass then applies the shadow map and ambient
  occlusion as well, and has no light through a leaf. `showcase_leaf` and `nxr_show_leaf` address each of these.
- **The lake is one shader**: one water surface (`08c8be382d21f7bc`) and one water light (`cc18889aa0fe28b5`). `water_light_show` replaces the
  light. `water_surface_show` is left out of the set: the patcher refuses the shader on this chain (`the normal map is not added to the
  vertex normal's x and z`), so there are no added ripples.
- An offline preview had shade far too dark. That was the preview (wrong shadow mask and a second darkening), not the look.
- A test under `DM_DETCLOCK` runs on a made-up clock. In a covered window most frames are dropped, which looks like a game at several
  times its speed. It says nothing about the speed in play.

## Open
1. The host and shader chain the installed copy uses (`ac039319bdb1`): pictures and frame cost there.
2. Rooms: the sky's blue is held back by the sun colour's luminance (`NXR_SHOW_DAY`), a guess. Check the Cathedral.
3. The ground of battle maps is still soft: its texture list is on the branch `fe3h-battle-textures`.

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
