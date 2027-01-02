# The remaster ladder

Every improvement we know how to make to a Switch game, in the order to try them. Work down a section, one
row at a time, and judge each row in the game before the next. This list is not closed: add a row when you
find a new trick.

Each recipe's `findings.json` records where that game stands on each row, by the `id` in the first column, and
`tools/report.py` prints it in the recipe's `REPORT.md`. The states:

| state | meaning |
|---|---|
| `done` | seen working in the game |
| `partial` | works in some scenes or some assets only |
| `possible` | nothing known stands in the way; the note says what is ready |
| `blocked` | tried or studied, and something specific stops it; the note says what |
| `untried` | nobody has looked (a row left out of `findings.json` counts as this) |

GPU costs were measured on an M2 Pro in FE3H unless the row says otherwise. "not measured" means exactly that.
Games on Vulkan (`"backend": "vulkan"`) cannot use the shader rows or the added passes: both are for NVN only. Their way to `native_res` is the config file or
`res_profile.py`, with the host switch `DM_VK_RES`.
`DM_EXPOSE_SCENE_DEPTH`, `DM_EXPOSE_SCENE_GBUF` and `DM_TEX_OVERRIDE_DIR` were made for Fire Emblem and have been used only there. In any other game take the added pass where a row names one.

When to stop: `skills/nxremaster/SKILL.md`, "When it is done". Sections A and the distance rows of C are the job; the rest is for a player who asks.

## A. Clean image and smooth play

Try these first. They need the least per-game work and every later row looks better on top of them.

| id | what the player notices | what the game must give us | what does it | GPU cost | how to check |
|---|---|---|---|---|---|
| `native_res` | Crisp edges everywhere (1440p, 4K) | First try the host switch `DM_TARGET_SCALE=2` (`game.json` `target_scale`): no patch, HUD stays right (Bayonetta). If the GPU hangs, shaders count in pixels: patcher `pixel_scale` (Astral Chain). Only if that looks wrong: render size, clamp, crop and memory pool sites | `res_profile.py` with `core/res_scaler`; `playbooks/viewport_2d_scaling.md` | Follows pixel count | Pass dump: the G-buffer has the new size. The picture fills the frame, HUD included |
| `aniso` | Sharp floors and walls at a low angle | Nothing | Host switch `DM_NVN_ANISO=16` | not measured | Compare a floor seen at a low angle |
| `shaders_ahead` | No hitches in new areas | Nothing | nxnative builds every shader before the first start | none | No missing keys in `shader_missing.txt` |
| `edge_aa` | Less shimmer on ropes, hair and railings | The composite shader before the UI | `finish` as an added pass (every scene at once; `NXR_FN_CONTRAST` and `NXR_FN_COLOUR` 0 leave the colours alone); else the `aa_cas` patcher (`cas.metal`, `edge_aa.metal`). Also where the game smooths edges itself: old console filters look at four pixels, and long edges stay stairs at 4K. Then `finish` goes `after` the game's own filter with `NXR_FN_LONG`. Judge it by switching it on and off within one run: two runs never show the same picture | not measured | Thin lines in motion, not only in stills |
| `mip_bias` | Distant surfaces keep their detail | Texture samples in the material shaders | `mip_bias` in `core/shader_patcher/char_nextgen.py` (characters only) | not measured | Distant character faces; look for shimmer in motion |
| `present_upscale` | Closer to 4K on a 4K screen at a lower render size | Nothing (NVN games) | Host switch `DM_PRESENT_UPSCALE=metalfx` | not measured | Fullscreen on a 4K display; HUD text stays clean |
| `fps60` | A 30 fps game at 60 | Game logic that is separate from drawing, or takes a time step | nxnative's per-game cuts; read the game's note there first | Twice the frames | Time a stopwatch in the game against a real one: it must read 1.00x |
| `fps120` | Smoother and more responsive than 60 | The same | A per-game patch: `playbooks/fps120.md`, `tools/frame_timers.py` | Twice the frames | The same stopwatch test. Raw 120 Hz on a fixed-step game runs it at 2x speed |
| `input_lag` | Snappier controls | Nothing | Host switches `DM_PRESENT_LATENCY`, `DM_PRESENT_DEPTH`. Measure before changing | none | Press to picture, filmed at 240 fps |
| `ultrawide` | Fills wide monitors | Aspect ratio sites | `f32_aspect` / `f64_aspect` sites in `core/res_scaler` | Follows pixel count | Culling at the new screen edges, HUD anchors |
| `tall` | A 16:10 MacBook screen filled, nothing stretched | The cameras' ratio, the output size, and menus in Nintendo layout files (`.bflyt` in `.blarc` / `.arc`) | `launcher.tall`, a `layouts` entry in `romfs_edits`, `core/assets/layout.py` (`python3 -m core.assets.layout` lists what it would move), host support for `DM_SCREEN_ASPECT` | Follows pixel count | Every kind of screen once: title, loading, map, inventory, dialogue. Rows of buttons that came apart, strips at the top and bottom |
| `temporal` | No crawling edges; near-4K looks at 1440p cost | Motion vectors, camera jitter, a pass that can keep history | `join_frames` as an added pass (docs/added_passes.md, Joining frames); needs the distances, the camera and a host with `jitter` | about 2.4 ms at 4K | Ghosting behind moving characters |

Frame generation is not on this list on purpose. It adds delay between the button and the picture, and that costs
more than the extra frames give. Slow, turn-based games may be worth another look later.

## B. Light

The biggest jump in looks. **Added passes** (`docs/added_passes.md`) come first: they need a dump and a `passes.json`, which `draft-light` proposes from the dump. The rest are
Metal shader patches and need confirmed shader roles (`playbooks/shader_classification.md`).

| id | what the player notices | what the game must give us | what does it | GPU cost | how to check |
|---|---|---|---|---|---|
| `tonemap` | No grey haze, deeper colour, highlights that do not clip | The composite (the tone curve), before the UI | `finish` when the game has many tone maps; `filmic_to_agx` or `epd_agx`; `adaptive_grade` for a grade that follows the scene | under 0.5 ms | HUD pixels unchanged (`core/critic/compare.py --strict-ui`); skin tones still right |
| `shadow_res` | Sharper sun shadows | Shadow target, viewport and scissor sites | `shadow_patches.py`; `playbooks/shadow_unlock.md` | about 0.5 ms for 4096 over 2048 | Pass dump shows the size; no missing casters |
| `shadow_soft` | Shadows soften with distance from what casts them | The shader that reads the shadow map | `pcss` (`env_pcss.metal`) | not measured | A pole: hard at its foot, soft at its tip |
| `contact_shadows` | Small things sit on the ground | Scene depth in the composite, sun direction | `sun_post` with `post_light.metal` | not measured | Table legs, kerbs; no dark halos |
| `ao` | Depth in corners and creases | Scene depth in the composite (`DM_EXPOSE_SCENE_DEPTH`) | `scene_ao` (`gtao.metal`), half size with `DM_HALF_RES_AO`. For Nintendo's Zelda engine `corner_light`, inside the last light passes: no host switch, 1 ms at 1440p on an M2 Pro. **Better: `soft_light`, an added pass** (`docs/added_passes.md`): shade and bounce in one, on any game whose light pass binds distances, normals and colour | about 5 to 7 ms full size at 4K | No halos around characters; none on the sky |
| `bounce` | A red carpet tints the wall beside it | G-buffer and last frame's light, a camera block | `soft_light` (added pass, with `ao`); `ssgi_bounce`, half size | not measured alone; all of phase 6 adds 2 to 4 ms at 1800p | Colour near bright surfaces; no speckle on dark pillars |
| `god_rays` | Shafts of light through windows and trees; bloom only where it should be | The bloom chain, sun direction | **`air_light` (added pass)** when the game has a sun shadow map: see `volumetric`. Without one `sun_post`, `bloom_bright`, `post_light.metal`; `god_rays_fx` is the generic one. Shafts guessed from the bright sky on the screen (`sun_rays`) appear at night and in rain: do not use them | not measured | Shafts stay behind objects; interiors do not glow |
| `reflections` | Marble and lakes mirror the scene | Normal and gloss in the G-buffer (`DM_EXPOSE_SCENE_GBUF`) | `post_light.metal`; `mirror_light` is the one that runs as an added pass; `ssr_fx` is an older generic one | not measured | Only glossy floors; nothing on skin or cloth |
| `hdr_out` | Sun, fire and magic really glow on an HDR screen | Nothing | `"hdr": true` in `launcher`: nxnative widens the finished picture (`DM_HDR`, `DM_HDR_GLOW`). Nobody has judged it on a screen yet | not measured | On an HDR display, with a UI that stays at normal white |
| `volumetric` | Light and mist with real depth | Distances, the camera block with its shadow matrices, the sun block and the shadow map, each bound in any draw of the frame | `air_light`, an added pass (`docs/added_passes.md`); in Tears of the Kingdom | 2.0 ms at 1440p on an M2 Pro with `soft_light` | One save from rain through sunset into a rainy night. Beams only while the sun is out; near leaves and trunks keep their colour; no veil over open land |
| `far_view` | Mountains, castles and islands far away have their own colours and shape, not one flat blue | Distances, colours, normals, the camera and sun blocks | `far_light`, an added pass (`docs/added_passes.md`); in Tears of the Kingdom | 0.1 to 0.2 ms at 1440p on an M2 Pro | Near things unchanged; some haze must stay, or the far looks near. Check something that glows by itself: it must not lose its colour |
| `shadow_lights` | Torches and spells cast shadows | The engine's light list | Not built, hard | not measured | Night scenes |
| `raytrace` | Reflections of things off the screen | Scene geometry, a Mac with ray tracing hardware (M3 or later) | Research only | not measured | - |

## C. World and materials

| id | what the player notices | what the game must give us | what does it | GPU cost | how to check |
|---|---|---|---|---|---|
| `draw_dist` | People, props and grass stop popping in | Distance tables, or the function that holds the far limit | `core/scanner/cull_probe.py` finds candidates; a `draw` group in the shadow module, applied with `--draw-dist far` | not measured | First set the value absurdly short: if nothing vanishes it is the wrong site. Then walk one route and look at the point where things used to appear |
| `shadow_dist` | Shadows stop fading in near you | The cascade split or shadow far distance | Not built; `cull_probe.py` lists shadow distance names, then look near the shadow sites | not measured | Walk towards a long row of posts |
| `textures` | Stone looks like stone up close | Texture dumps by hash, a rules file | `playbooks/remake_textures.md`; `core/assets`, `import-pack`, `upscale-char`; then `env_pbr` for depth and gloss | not measured | Seams, wrong colour, things that now look wet |
| `detail` | Ground and rock keep fine grain up close instead of turning to mush | Ground kept as layers of one texture and drawn very large (look for one array texture that hundreds of draws bind) | `detail_layers`: reads the same layer again, about five times smaller, where it is stretched. No files, no memory | about 0.4 ms at 1440p (Breath of the Wild) | Rock and dirt at Link's feet; paving and carved floors must be in `skip` |
| `relief` | Cobbles have height; no visible tile grid | Replaced materials with height | `env_pbr` parallax, `env_hextile` | about 5 to 10 ms at 4K | Low angles; edges of the parallax range |
| `grass` | Real blades instead of a painted lawn | Grass textures tagged in the rules | `shell_grass.metal`, `foliage_v2.metal`, host shell drawing | about 4 ms at 4K, 13 ms in the later version | From above as well as from the ground |
| `water_sky` | Ripples, foam, moving clouds | Water and sky shader roles | `clouds` by `add-sky` (section 4 of the skill), `water_surface`, `water_light`, `sky_clouds` | about 3 ms for water at 1800p; clouds and sky 1 to 2 ms at 1440p | Shorelines; the horizon line |
| `weather` | Wet ground and puddles in rain, snow that builds up | A number that says how wet the world is (dump the number blocks in rain and in dry weather and compare), normals, distances, the view-to-world rows | Rain: `mirror_light`, an added pass (`docs/added_passes.md`). Snow: not built | 0.8 ms in full rain, 0.25 ms dry (1440p, M2 Pro) | Grass up close (no grey blades), rain starting and stopping, under roofs |
| `models` | Round barrels, no flat props | Model files and a way to replace them | Not built, hard | not measured | - |

## D. Characters and effects

| id | what the player notices | what the game must give us | what does it | GPU cost | how to check |
|---|---|---|---|---|---|
| `char_light` | Characters stand out from the background | Character lighting shaders | `char_npr`, `backlit_wrap` | not measured alone | Faces in dialogue: no grey, no blown whites |
| `char_materials` | Hair shine, soft skin, metal that looks like metal | A way to tell materials apart | `char_tag`, `char_nextgen` | not measured | Skin next to hair next to armour |
| `effects` | Clean ink lines, smoke without hard cuts | Outline and particle shaders, scene depth | Not built | not measured | Smoke against a wall |
| `dof` | Film look in story scenes | Depth, a cutscene flag | Not built | not measured | Never during play |
| `portraits_ui` | Sharp dialogue scenes and menus | UI and portrait textures | `export-prompts` / `import-pack` | none | Text is still the game's own; no changed letters |
| `movies` | Cutscenes match the game | Movie files in RomFS | Not built (`DM_ROMFS_OVERLAY` can replace the files) | none | Length and sound unchanged |

## Check that native 4K is native

A 3840x2160 swap chain and a full frame prove nothing about the 3D scene. Pikmin passed both for weeks while its world was
drawn 1280 wide and enlarged. Zoom in on a slanted edge of a model (not the HUD): at real 4K each step is 1 pixel wide. Steps
of 2 or 3 give the true width: 3840 / 3 = 1280. Then list the depth buffers (`DM_VK_LOG=1` for Vulkan games). Look for a scale
in the game's config files before patching code, and check whether nxnative's guessed profile runs the game in handheld mode.

## Taste: better than the original, or it does not ship

A patch that compiles, runs and changes the picture is not done. It is done when the picture beats the original.

1. **Stock is the opponent.** Same save, same place, settled (not during a fade). `core/critic/compare.py` must pass; it
   fails a washed-out frame by itself. Passing only means "not broken". It cannot tell you the result looks good.
2. **Look at both pictures** and write down what is better. If you cannot name it, revert it.
3. **Fix the weakest thing first.** Grading and haze over blurry textures only make blurry textures paler. When the
   textures are the problem, textures come before any row in section B.
4. **One change at a time**, so a bad one can be removed. Never add a full-screen effect to hide a lack of detail.
5. **At least three scenes**: bright, dark and indoors. A grade tuned on one picture is wrong in the others.
6. **The player decides.** Show them the pair blind (A or B). Until they have picked it, the state is `partial`, not `done`.

What the textures need depends on the game:

| the source | what works |
|---|---|
| Decent but soft (FE3H, Mario) | Upscale locked to the source colours, then normal and gloss maps |
| Small but good photos (Pikmin 1's levels, 256 to 1024 pixels) | 4x upscale with the source colours locked, plus very light grain borrowed from the texture itself. Strong grain turned bark to grit. Fix the draw resolution first: at 1280 wide the gain was invisible |
| Tiny (GameCube era, 32 to 128 pixels) | Upscaling only gives smooth blur. Remake each surface from the original as a reference, same colours, same tiling. Do the few dozen that fill the screen, not all of them |
| Text, HUD, faces | Do not generate. Clean upscale only |

Judge the first five surfaces in the game before making fifty.

## Before calling a game done

- **Modes.** Quality, Normal and Performance, only those the game holds. Keep the game's own art direction: Mario should not
  look like Three Houses.
- **A switch for every feature**, and a before/after pair from the same frame.
- **Speed.** Hold the game's frame rate in its heaviest scene, not only in a quiet one.
- **Motion.** Judge a moving clip too: stills hide shimmer.
- **Added light.** The places, hours and costs under "Which effects, and when to stop" in `docs/added_passes.md`.
- **Report.** Fill in `findings.json`, dead ends included, and run `python3 tools/report.py`.
