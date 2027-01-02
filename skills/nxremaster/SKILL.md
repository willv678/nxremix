---
name: nxremaster
description: Remaster a Nintendo Switch or Switch 2 game on an Apple silicon Mac with NXRemaster, or make an existing remaster better. Use when someone has a game file (.nsp, .xci, .nup, a dump folder) or a game already in NXRemaster and wants it sharper, faster or better lit. The result is a recipe of numbers and rules under recipes/, never game files.
---

# Remaster a game

Work in a clone of the `nxremix` repository. `docs/developers.md` says how to get one; it needs Xcode and Homebrew. A player who only wants to play needs none of this: they download the app, open it, add a
game file and press Play.

You may have been sent to `~/Library/Application Support/NXRemaster/nx-remix` instead, the copy inside a downloaded app. There, start the tools with `../python/bin/python3` in place of
`python3`. It has no git and no tests, and an update of the app replaces its recipes, with your changes to them; only recipes you started for new games stay. Tell the player that before you
improve a recipe there.

You change what a game draws, look at it running, and keep only what is better. Every game
that is finished leaves a recipe, so the next one starts further along.

## When it is done

Stop when these are true. They are the whole job, and more is not better:

1. Sharper than on the Switch, at a steady frame rate and the right game speed.
2. Up to 120 frames a second, if the game allows it. This comes before 4K.
3. Sharper shadows and less pop-in, where they are numbers you can find.
4. No errors in three different scenes, one of them a fight or a crowd.
5. It works for someone else: add the game file in the app, press Play, change each setting once and see that the game really changed.

**Each of 1 to 3 gets at most an hour of work.** When the time is up, write down what you tried and why it stopped (`findings.json`), and go on.
New light, new colours and new textures (steps 4 to 6 of the ladder below) are extras: only when the player asks, and they stay only when the player likes them better side by side.

## Rules

- **The player's saves and installed game are never written to.** `run`, `check`, `compare` and `dump` use copies. Never save in a game yourself: when there is no save to test with, ask the player to make one (`seed` says how).
- **No game files in git:** no pictures, textures, shader dumps, binaries or keys. A recipe holds numbers and rules only.
- Never read or print the keys file. Never help find games or keys: they come from the player's own Switch.
- One game at a time, and never while the player is playing: the numbers would be wrong, and so would their evening.
- Say what you saw running and what you did not. "It compiles" is not a result.

All commands start with `python3 tools/nxremix.py`. Every game runs on one engine, nxnative's branch `nxremaster-one`; `setup` and `import-nsp` get it.

## 1. Build the game

```zsh
setup                          # what this Mac still needs; asks before it installs
lookup <title ID or name>      # what is known: a recipe, dead ends, games on the same engine, and NVN or Vulkan
import-nsp <file or folder>    # a game with a recipe, or a new one
```

If `lookup` finds a recipe, use it. If its build ID differs from yours, its addresses do not fit: use it as a guide. Without a recipe `import-nsp` writes a draft in `recipes/<game>/` and prints the next steps.
Its `game.json` says how the game draws:

- **No `backend`: NVN.** Everything below is open.
- **`"backend": "vulkan"`** (or `gl`): no `dump`, `auto`, shader patches, added passes or `DM_TARGET_SCALE`. Open are the size of the picture (its config files first, then `res_profile.py`), distances,
  frame rate and textures. `recipes/pikmin-1/REPORT.md` is the example. Skip step 4 and the shader rows of the ladder.

## 2. A save, a route, a dump

```zsh
status --game <game>           # no PROBLEM line
seed --game <game>             # the test save every run starts from a copy of; without one it says how to make it
check --game <game> --env 'DM_KEYS=20:A*6/4'
dump --game <game> --keys '20:A*6/4' --at 60 --name noon      # NVN only
```

Find a way to a wide outdoor view with a character in it, and keep the buttons for every later test. `20:A*6/4` presses A six times from second 20, four seconds apart; `43:RRight~0.7` holds the right stick for 0.7 seconds.
`check` says whether the game stays up, how fast it runs and what went wrong. Open its screenshot: a menu or an empty room also runs at 60. Measure a fight or a crowd before you believe a speed. For a game that runs at 30, add `--target 30`.

`dump` writes down one frame: the real size of the 3D picture, the light and tone map shaders, and where the camera, sun and shadow map are kept. Steps 3 and 4 start from it. Take a second one in another place (`--name cave`).

## 3. The ladder

`playbooks/remaster_ladder.md` lists every improvement we know, with what it needs and costs. This order has paid off most:

1. **The real size of the picture.** Read it in the dump, not in the setting: one game drew at 80 percent of what we had set for days. NVN: `check --env DM_TARGET_SCALE=2` draws larger
   without a patch, and the app offers it. If the graphics chip hangs, some shaders count in screen pixels: copy `ac_pixels` (patcher `pixel_scale`) from `recipes/astral-chain`. Only if that looks wrong: `playbooks/viewport_2d_scaling.md`.
2. **Speed.** Before making anything cheaper, check that the graphics chip is not waiting for the game. Fixing that took one game from 64 to 81 frames a second. More than the game's own rate: `playbooks/fps120.md`.
3. **Sun shadows and how far things are drawn.** Mostly numbers in tables: `playbooks/shadow_unlock.md`.
4. **Haze and contrast.** Look for fog and colour settings in the game's own files before writing a shader. Then `auto --passdump <work>/dumps/noon/log.txt` for a first grade, or `clear_tone` in the tone map. Do not pick the
   tone map by its text alone: thousands of others look like it. Which shader does what: `playbooks/shader_classification.md`.
5. **Light**: step 4. And **grain up close** (`detail_layers`).
6. **Textures**, when the originals are the weak part: `playbooks/remake_textures.md`. Look at every remade one beside its original (`remake_textures.py sheets`) before it goes in.
7. **A MacBook's 16:10 screen.** The cameras need the new ratio, and menus from Nintendo layout files are moved by `core/assets/layout.py`: name them under `layouts` in `romfs_edits`, and ask the tool which rows it tore (`torn`).

Change one thing, compare, decide:

```zsh
compare --game <game> --a remastered --b remastered+<patch or pass> \
    --keys '20:A*6/4,43:RRight~0.7,49:RRight~0.7' --shots 41,47,53
```

It plays the same route with both looks, in turns, and gives pairs of pictures, a page with a slider for the player, and the cost next to how much two equal runs differ. A new game has only `stock` until you name a set in
`game.json`. Other numbers without editing a file: `--define-b NXR_CT_BLACK=0.1`. Look at every pair:

1. **What is better?** Name it in one sentence a player would understand. If you cannot, throw the change away.
2. **What is worse?** Look where you did not work: night, caves, indoors, faces, the HUD, snow. A grade tuned at noon makes a cave black.
3. **Is it worth its time?** 60 frames a second leave 16.6 ms for everything. An effect nobody would notice is not worth 1 ms.

Clouds, wind and weather differ between runs. Take the same place twice before believing a small gain. Keep the game's own style: the picture its artists would have shipped with a faster machine, not another game.
Dead ends are listed in each `REPORT.md`. Read them before repeating one.

## 4. Light as passes of our own

The change people see at once: shade in corners with light that bounces (`soft_light`), beams of sunlight (`air_light`), a clear far view (`far_light`), wet ground (`mirror_light`), and `finish`. The code is done; a new game
needs `passes.json`, which names where it keeps the inputs. Do not write it by hand: let the dump propose it.

```zsh
draft-light --game <game> --name noon --also cave             # what it chose, how sure it is, why, and what else it could be
draft-light --game <game> --name noon --also cave --write     # puts it in the recipe; no look uses it yet
compare --game <game> --a stock --b stock+soft_light --define-b soft_light:NXR_SL_SHOW=4 --keys '20:A*6/4' --shots 58
```

A draft is a proposal. It prints three check pictures (distances, directions, shade), what each must look like, and which part to change when it does not:
`--pick normals=2` takes the second choice, with `--write --force`. Look at all three before judging any picture. When a part has no choice that works, find it by hand: `docs/added_passes.md`, "Finding the inputs in a new game".
A draft holds `soft_light` only. The other effects need the sun and the weather, which one frame does not give away: the same document, and "Which effects, and when to stop". Not every game wants every effect.

Once `passes.json` also names the sun, the biggest change for the least work is the sky:

```zsh
add-sky --game <game>              # what it would add, or which input is missing
add-sky --game <game> --write      # clouds, graded sky, glow and clouds in the water, as the look `showcase`
```

The same place by day, in the evening, at night and in rain: the game's own colours stay, no grey veil, no orange or brown cast.

## 5. Modes

Players choose Quality, Normal or Performance in the app. Normal is `launcher.recommended` in `game.json`; the others say what differs:

```json
"launcher": {"modes": {"quality": {"res": "4k", "frame_rate": "30"}, "performance": {"res": "1080p", "frame_rate": "120"}}}
```

- **Quality** is the best picture that holds steadily, **Normal** is 60 with the full look, **Performance** is smoother than Normal.
- Measure each in a busy place first. Leave out a mode that does not hold or does not differ; the app hides it.
- Above 60, check the game's speed too: walk the same way for the same time at 60 and at 120 and compare the place on the map and the clock.
- `panel`, `live_res` and `fps120` let the player change things while playing. `docs/developers.md` says what each needs.

## 6. Finish

Write findings down as you go, failures included, with how you know: that is the part the next person cannot get any other way.

```zsh
python3 tools/report.py --game <game>              # REPORT.md from findings.json
python3 tools/validate_recipes.py --strict
python3 tools/nxremix.py check --game <game> --env 'DM_KEYS=...'
```

Set `status` in `game.json` to what was really tested. Then open the game from the NXRemaster app, as the player will. To share it, open a
pull request with only `recipes/<game>/`, plus anything in `core/` that helps other games.

Tell the player in plain words what is better, what it costs, and what you did not test.
