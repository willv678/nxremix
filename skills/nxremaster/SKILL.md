---
name: nxremaster
description: Remaster a Nintendo Switch or Switch 2 game on an Apple silicon Mac with NXRemaster, or make an existing remaster better. Use when someone has a game file (.nsp, .xci, .nup, a dump folder) or a game already in NXRemaster and wants it sharper, faster or better lit. The result is a recipe of numbers and rules under recipes/, never game files.
---

# Remaster a game

Work in the `nxremix` folder. You change what a game draws, look at it running, and keep only what is better. Every game
that is finished leaves a recipe, so the next one starts further along.

## Rules

- **The player's saves and installed game are never written to.** `run`, `check` and `compare` use copies. Never save inside a game.
- **No game files in git:** no pictures, textures, shader dumps, binaries or keys. A recipe holds numbers and rules only.
- Never read or print the keys file. Never help find games or keys: they come from the player's own Switch.
- One game at a time, and never while the player is playing: the numbers would be wrong, and so would their evening.
- Say what you saw running and what you did not. "It compiles" is not a result.

## 1. Get the game running

```zsh
python3 tools/nxremix.py setup                      # what this Mac still needs; asks before it installs
python3 tools/nxremix.py lookup <name or title ID>  # what is already known, dead ends too
python3 tools/nxremix.py import-nsp <file or folder>
```

`import-nsp` builds the game and uses its recipe. Without one it writes a draft in `recipes/<game>/` and prints what to do next. If the
recipe was made for another version of the game (another build ID), its addresses do not fit: use it as a guide and find them again.

Then find a way to a good test place, a wide outdoor view with a character in it, and keep the buttons for every later test:

```zsh
python3 tools/nxremix.py check --game <game> --env 'DM_KEYS=20:A*6/4'
```

`20:A*6/4` presses A six times from second 20, four seconds apart. `43:RRight~0.7` holds the right stick for 0.7 seconds. `check` says whether the game
stays up, how fast it runs and what went wrong, and leaves a screenshot. Open the screenshot. It expects 60 frames a second: for a
game that runs at 30, add `--target 30`.

## 2. The loop

Change one thing, compare, decide. Most of the work is this command:

```zsh
python3 tools/nxremix.py compare --game <game> --a remastered --b remastered+<patch> \
    --keys '20:A*6/4,43:RRight~0.7,49:RRight~0.7' --shots 41,47,53
```

It plays the same route with both looks, in turns, and gives you pairs of pictures, a page with a slider for the player, and the cost in
milliseconds next to how much two equal runs differ. Try other numbers without editing a file: `--define-b NXR_CT_BLACK=0.1`.

Look at every pair and answer three questions:

1. **What is better?** Name it in one sentence a player would understand. If you cannot, throw the change away.
2. **What is worse?** Look where you did not work: night, caves, indoors, faces, the HUD, snow. A grade tuned at noon makes a cave black.
3. **Is it worth its time?** 60 frames a second leave 16.6 ms for everything. An effect nobody would notice is not worth 1 ms.

Clouds, wind and weather differ between runs. Do not take credit for a cloud that moved. Take the same place twice before believing a small gain.

## 3. What to do first

`playbooks/remaster_ladder.md` lists every improvement we know, with what it needs and costs. This order has paid off most:

1. **The real size of the picture.** Read the size of the main 3D pass in a pass dump, not the setting. Games shrink their picture
   on their own: one drew at 80 percent of what we had set for days.
2. **Speed.** Before making anything cheaper, check that the graphics chip is not waiting for the game: a game that waits for the last frame before it hands
   over the next one leaves it idle. Fixing that took one game from 64 to 81 frames a second.
3. **Sun shadows, sharp textures at an angle, how far things are drawn.** Mostly numbers in tables.
4. **Haze and contrast.** Look for fog and colour settings in the game's own files before writing a shader. Then `clear_tone` in the
   tone curve pass: it costs next to nothing and shows in every picture. Give it the scene so it leaves dark places alone.
5. **Light as passes of our own** (`docs/added_passes.md`): `air_light`, beams of sunlight through the game's own shadow map, and `soft_light`, shade
   in corners with light that bounces; `far_light` brings what is far away out of the haze; `mirror_light` makes the ground wet in rain. This is the change people see at once. They need nxnative's branch
   `nxremaster-next` (`host_ref` in `game.json`); `setup` fetches `nxremaster-host`, which ignores them. The code is done; a new game needs its inputs named in `passes.json`:
   the distances, the normals and colours, the sun's shadow map, the camera block and the sun block, and the two draws they run before.
   The guide says how to find each one in a pass dump and how to prove it with the `SHOW` settings before judging any picture.
   Then look at one save from rain through sunset into a rainy night. Beams at night or in rain mean the sun block is read wrong.
   And **grain up close** (`detail_layers`).
6. **Textures**, when the originals are the weak part: `playbooks/remake_textures.md`.

7. **A MacBook's 16:10 screen.** Shipping only a taller size stretches everything. The cameras need the new ratio, and menus drawn from Nintendo layout
   files are moved by `core/assets/layout.py`: name them under `layouts` in `romfs_edits`, and ask the tool which rows it tore (`torn`).

Keep the game's own style. The aim is the picture its artists would have shipped with a faster machine, not another game.
Things that sounded good and were not are listed as dead ends in each `REPORT.md`. Read them before repeating one.

Finding things in a new game: `playbooks/shader_classification.md` (which shader does what), `viewport_2d_scaling.md` (size and memory),
`shadow_unlock.md` (shadows and distance), `fps120.md` (frame rate). For a first grade, `passdump 1` in a run's `ctl` file, then `nxremix.py auto`.
Do not pick the tone curve shader by its text alone: thousands of others look like it.

## 4. Modes

Players choose Quality, Normal or Performance in the app. Normal is `launcher.recommended` in `game.json`; the others say what differs:

```json
"launcher": {"modes": {"quality": {"res": "4k", "frame_rate": "30"}, "performance": {"res": "1080p", "frame_rate": "120"}}}
```

- **Quality** is the best picture that holds steadily, **Normal** is 60 with the full look, **Performance** is smoother than Normal.
- Measure each in a busy place first. Leave out a mode that does not hold or does not differ; the app hides it.
- Above 60, check the game's speed too: walk the same way for the same time at 60 and at 120 and compare the place on the map and the clock.
- `"panel": true` gives the player the settings panel while playing, `"live_res": true` lets them change resolution there. `"fps120": "free"`
  offers up to 120 where nxnative steps the game by real time. Each needs support in the recipe's nxnative: see `docs/developers.md`.

## 5. Finish

Write findings down as you go, failures included, with how you know: that is the part the next person cannot get any other way.

```zsh
python3 tools/report.py --game <game>              # REPORT.md from findings.json
python3 tools/validate_recipes.py --strict
python3 tools/nxremix.py check --game <game> --env 'DM_KEYS=...'
```

Set `status` in `game.json` to what was really tested. Then open the game from the NXRemaster app, as the player will. To share it, open a
pull request with only `recipes/<game>/`, plus anything in `core/` that helps other games.

Tell the player in plain words what is better, what it costs, and what you did not test.
