# Changelog

## 1.0.0 (not released yet)

The first version meant for someone else's Mac.

- **One download.** The app brings everything it needs: no Xcode, no Homebrew, no Terminal. Open it, add a game file, press Play.
  It is not notarized, so macOS blocks it the first time. Allow it in System Settings, Privacy & Security, Open Anyway.
- **One engine for all games.** Every game runs on the same version of nxnative. Before, games needed different ones.
- **For people who work on the project: setup in one command.** `nxremix.py setup` says what is missing, asks, and gets it. nxnative comes without its history: about 200 MB, not 2.3 GB.
  Setup also finds an Xcode that is installed but not in use.
- **Clear answers when a game cannot be added:** no key file, a key file that does not fit, a folder without a game, only an update, two games at once, too
  little space, or an update the remaster is not for. Most are said before anything is downloaded or built.
- **Showcase, a bolder look for Tears of the Kingdom.** Tall clouds lit by the game's own sun, mirrored in open water, a deeper sky, stronger sunlight and
  shade. It follows the hour and the weather: gold evenings, dark thunderstorms, sun showers, snow. 1440p at 60 fps on an M2 Pro.
- **16:10 for Fire Emblem: Three Houses.** It fills a MacBook's screen: more of the world above and below, menus in their places, nothing stretched. Settings, Screen shape.
- **No long stop at the first spell** in Three Houses. A recipe can now bring the list of what the Mac should prepare before you play.
- **A cleaner picture** in Tears of the Kingdom. Showcase no longer covers cloth, wood and stone with dark specks, and draws no pale line around things in front of the sky. Long edges are a little smoother, in Remastered too.
- **Textures repainted on your own Mac.** `paint_local.py` turns blurred wood, stone and bark into sharp ones and keeps their shapes and colours, without an account. First used in Tears of the Kingdom.
- **No pale ghost around Link on wet floors** in Tears of the Kingdom, and in every game with our rain.
- **Link's edges are smooth in the inventory** in Tears of the Kingdom, where the original draws him with hard steps.
- **Edges that hold still** in Tears of the Kingdom. At 4K, Showcase joins eight frames into one: branches, ropes and far roofs no longer crawl as you move.
- **Soft shadows indoors** in Three Houses. In dim halls a character's shadow was a black cut-out with ragged edges, in the original too. It now has a soft edge, and the floor shows through.
- **Clean dark clothes** in Three Houses. Both looks scattered pale squares over them; the light from sunlit ground is now a smooth glow.
- **Notice boards and the market tent** in Three Houses redrawn. For a sheet of many things, `remake_textures.py join --keep` leaves the parts a model got wrong as they were.
- **Four glowing materials** in Three Houses that were never drawn now are.
- **No more black patches on floors** in Three Houses' two looks, and two floors redrawn that had come out looking painted.
- **Every remade texture in Three Houses looked at beside its original.** `remake_textures.py sheets` lays them out for any game.
- **Each look says what it is**, in one line under its name in Settings.
- **The same sky in Breath of the Wild and Super Mario Odyssey,** as a look you can pick. Mario's Moon and night kingdom keep their own.
- **The look holds steady while you walk** in Tears of the Kingdom and Breath of the Wild. It used to take a camera close to the ground for a room. For new games, `dump` names the number that tells indoors from outdoors,
  and `add-sky` uses it.
- **For coding agents: `add-sky`** gives a recipe that sky in one command, from the inputs it already names, and says which one is missing.
- **Bayonetta's 120 fps is tested.** A script plays the openings of all 18 places at 60 and at 120 and compares clocks, moves and enemies: the same speed
  everywhere. Still marked as testing until a whole chapter was played by hand.
- **Adding a game works from nothing.** Drop a file or folder on the app. It recognises the game, uses the nxnative its
  remaster needs, keeps the Mac awake while it builds, and starts from a copy of your save, or a new game.
- **Xenoblade Chronicles is ready after adding it.** Its finished app is made as the last step; before, you had to run a script. An app you already have is never replaced.
- **Xenoblade Chronicles has soft shade and bounced light,** as a Lighting setting, in every app made from now on. An app made before plays on as it is.
- **A shorter way to a new game's remaster, for coding agents.** `seed` makes the test save, `dump` writes down one frame and names where the game keeps its
  camera, sun and light, `import-nsp --branch` moves a game to the nxnative with added light, and `compare` takes added light by name.
- **Added light for a new game starts from a draft.** `draft-light` reads a dumped frame and proposes where soft light goes and what it reads, says how sure it is, and names the pictures that prove it.
  Its latest game, Three Houses, was new to it: with two rules added for that engine, the draft ran in the game as written.
- **The app is a launcher.** A picture of the chosen game with Play and its mode on top, your games below, settings in the same window.
  Keyboard and controller work.
  Add Game is in the top bar; Change Picture in the menu beside it puts your own picture behind a game.
  Every action has a place in the menu bar and a key: Command-P plays, Command-1 to 3 pick a mode, Command-comma opens the settings.
- **A first screen that shows where games go:** empty places, and the first one adds a game.
- **Lighter while you play.** The launcher looks for changes every 15 seconds instead of every 2 when it is not in front.
- **One broken game no longer hides the others.** It stays on the shelf and says why.
- **Modes at a glance.** Each mode shows its resolution and frame rate, such as 1440p@60.
- **Change resolution and frame rate while you play,** first in Tears of the Kingdom. Command-comma, or both sticks pressed, opens a small
  panel: 1080p to 4K, and 30, 60 or up to 120 fps, all from the next frame. What you pick is kept for next time.
- **Tears of the Kingdom up to 120 fps,** at the game's own speed. The game used to leave the graphics chip idle for a sixth of every
  frame; now it does not. On an M2 Pro in thick grass, with the new light: 1080p about 95 fps, 1440p 68, 4K 39.
  A game you added before is updated the first time you press Play, once, in about a minute.
- **Breath of the Wild has the light of Tears of the Kingdom.** Beams of sunlight, soft shade in grass and corners, a far view with its own colours,
  and evenings of gold against cool shade. Nights and storms stay dark.
- **Breath of the Wild from 1080p to 4K, and up to 120 fps.** On an M2 Pro with the new light: 1440p holds 60 (72 to 80 without a limit),
  1080p reaches 83 to 102, and 4K is for 30. The same panel changes both while you play,
  and a 16:10 picture fills a MacBook's screen up to 3840x2400.
- **Tears of the Kingdom fills a MacBook's screen.** Screen shape 16:10 shows more above and below; nothing is stretched. Menus, map and HUD move
  out to the new edges, from the game's own layout files, so other Nintendo games can use the same tool.
- **Tears of the Kingdom's sizes are real now.** The game drew its world at 80 percent of the chosen size all the time, so 1440p was 1152p.
  That step is off: 1440p is 1440p, and still 60 fps.
- **Sunlight you can see in Tears of the Kingdom.** Real beams through trees and towers: each one follows the game's own sun shadows, so leaves cut it
  and it is gone in rain, under cloud and at night. Grass, corners and rooms have soft shade, and light bounces from bright surfaces.
- **The haze is gone from Tears of the Kingdom's distance.** Trees, cliffs and sky islands keep their shape and colour, evenings are gold against cool shade,
  and cloudy skies are blue-grey instead of green.
- **Rain makes the ground wet in both Zeldas.** Wood, stone and soil turn dark, and puddles mirror what stands around them, with rings where the drops fall.
- **Breath of the Wild keeps its greens by day.** The sun rays used to lay a brown veil over trees and cliffs.
- **Breath of the Wild's new light reads surfaces correctly.** Soft shade and the far view used to fall on the wrong sides of things; cliffs and trees have more shape now.
- **The sky keeps its clouds.** Our contrast had burnt out bright evening skies and turned floating islands near the sun into white shapes.
- **You can see far in Tears of the Kingdom.** Hyrule Castle, Death Mountain and the islands in the sky have their own colours and shape again
  instead of one flat blue. Some haze stays, and everything near you is as it was.
- **Mario Odyssey's new look reaches every kingdom.** Soft shade, clean edges and richer colour; before, only Cap Kingdom and the Dark Side
  changed. 4K now holds 60 fps too, as Quality.
- Fixed: Mario Odyssey closed while loading New Donk City at 4K.
- **For recipes: passes of your own inside a game's frame** (`docs/added_passes.md`). The light effects above and a general finish (edges, sharpness, colour) are the first, and work for any game whose
  distances, shadow map and camera a recipe names.
- **Tears of the Kingdom has real shadows by day.** The pale veil over daylight is gone and colours are fuller, for a hundredth of a frame.
  Nights and caves look as before.
- **Setup starts on a new Mac.** The first command failed on the Python that macOS comes with. Now it runs there and gets a newer one.
- **See whether a change is worth it.** `nxremix.py compare` plays the same route with two looks and shows pictures under a slider, and the cost.
- **Your shelf, your order.** Drag a cover to another place. A larger library gets more rows and a search field.
- **A clear way out of the settings.** Back is at the top left, where every Mac app has it.
- **Your own mix.** Change a setting that a mode controls and it becomes Custom, beside the modes. It stays beside the modes until Reset to Default removes it.
- **A picture for every game.** Checking a new game saves a screenshot from it for the top of the launcher. It stays on your Mac.
- Fixed: Tears of the Kingdom at its original resolution stopped the launcher from listing any game.
- **Modes instead of a wall of settings:** Quality, Normal and Performance. A game shows only the ones it was measured to hold.
  The single settings are still there, under Advanced.
- **Your own AI can remaster a game.** Remaster with AI copies instructions that point it at the skill, the playbooks and the recipes.
- **Tears of the Kingdom:** trees, buildings and enemies that appear 60 percent farther out, sharper sun shadows, grass and rocks with real depth, finer ground, and clear air
  where the Switch has a grey-green haze.
- **Seven remasters:** Tears of the Kingdom, Breath of the Wild, Super Mario Odyssey, Three Houses, Xenoblade Chronicles, Pikmin 1, and an early Bayonetta.
- **Bayonetta at 120 fps** at the right game speed, as a testing option: characters, camera, cutscenes, Witch Time and every
  button press were checked against 60 fps. 412 timers that count frames are corrected, so enemies no longer hit twice as often;
  the opening of every chapter was run at 120. Nobody has played it through at 120 yet.
- **Bayonetta at 1440p**, up from 720p, still 120 fps on an M2 Pro. The game itself is not changed: the picture is drawn larger
  in the graphics layer. Edges are smoothed too, at no cost that shows. 4K runs at 60 fps.
- **Games without a remaster can be sharper too.** The same larger picture is offered for most games you add (1.5x, 2x, 3x).
  Tried with Mario Odyssey's untouched code at 4K.
- **Games nobody has worked on.** Two were tried straight from their files: Shantae (to its title screen) and Downwell (its first
  scene, walking about). The app says plainly when a game has not been tried. These two draw with OpenGL, so they get no
  resolution choice.
- **Breath of the Wild's ground and cliffs stay sharp up close**, with stones and cracks where there was a smear. It also has cleaner edges, and grass that is thicker and reaches further, all at almost no cost. The game's own edge smoothing left speckles on faces; ours
  takes its place. People, animals and items appear from 1.5 times as far. That used to drop walks into new areas to 30 fps; it no longer does.
- **Breath of the Wild no longer drops to 30 fps when you stand still.** macOS was slowing the graphics chip down. Tested without a window so far.
- **Xenoblade has a Colour setting.** Vibrant, the default, makes the fields greener and the sky bluer and leaves skin and menus alone. Original is one click away.
- **HDR** as a setting in every game, for HDR screens such as a MacBook Pro's: the sun, fire and magic glow, the rest stays as it is. Off by default:
  it runs at full speed, but nobody has judged the picture yet.
- **One command checks a game.** `nxremix.py check` runs it for a minute without a window and says in plain words if it is fine.
- **Mario Odyssey's look is calmer.** It had turned skin orange in the opening and laid a grey haze over the Moon Kingdom.

Known problems are on each game's page (`recipes/<game>/REPORT.md`) and in the README's table.
