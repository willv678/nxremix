<h1 align="center">
  <img src="docs/img/wordmark-light.png#gh-light-mode-only" height="72" alt="NXRemaster">
  <img src="docs/img/wordmark-dark.png#gh-dark-mode-only" height="72" alt="NXRemaster">
</h1>

<p align="center">
  <b>Your own Switch games on your Mac, looking and running better than they did on the Switch.</b><br>
  Open the app, pick a game, press Play.
</p>

NXRemaster is not an emulator and not an upscaler. [nxnative](https://github.com/seedds/nxnative) runs the game's own code
directly on Apple silicon. NXRemaster changes the game itself: how large it draws, how sharp its shadows are, how far you can
see, how its light works, and in some games how many frames a second it runs at. No made-up frames, so nothing feels slower.

## Why not an emulator?

An emulator is made to play the game as it was. Use one if that is what you want: it runs far more games than this does.

NXRemaster is for a few games, done properly:

- **The game itself is changed, not the finished picture.** Tears of the Kingdom draws trees and enemies 60 percent farther out, has sun shadows of
  2048 instead of 800, and has no grey veil over daylight. A filter on top cannot do that.
- **Nothing to tune.** Quality, Normal and Performance are measured for each game. Press Play.
- **Change your mind while playing.** In Tears of the Kingdom, resolution and frame rate change from the next frame, up to 4K and up to 120 fps.
- **Less stutter.** The game's shaders are built before you start, not while you walk into a new area.
- **It grows.** Each remaster is a small open recipe. Your own AI can read them all and use what worked in one game on the next: see
  [Add a game, or make one better](#add-a-game-or-make-one-better).

## The games

| Game | On the Switch | With NXRemaster |
|---|---|---|
| **The Legend of Zelda: Breath of the Wild** (1.9.0) | 900p, 30 fps | 1440p, 60 fps. 4K at 30, or up to 120 fps, changed while you play. Beams of sunlight, soft shade, and distance with its own colours instead of haze. Much sharper sun shadows that reach twice as far; thicker grass. People, animals and items from 1.5 times as far. A full 16:10 picture on a MacBook |
| **The Legend of Zelda: Tears of the Kingdom** (1.4.3, new) | up to 900p, 30 fps | 1440p, 60 fps. Up to 4K, or up to 120 fps, changed while you play. Sharper sun shadows, shafts of light when the sun is low, real contrast and clear air where the Switch puts a grey haze. Sharper ground, and grass and rocks with real depth. Tried on a four-minute walk, and in the sky and the Depths |
| **Super Mario Odyssey** (1.0.0) | 900p, 60 fps | 1440p or 4K, 60 fps. Sharper shadows, soft shade, clean edges and richer colour in every kingdom. Known: a rare crash in Cap Kingdom |
| **Fire Emblem: Three Houses** (1.2.0) | 30 fps | 60 fps, drawn at 1152p and enlarged by MetalFX. New lighting, corner shading, light shafts, sharper shadows, a longer view. The redrawn textures the author plays with are made from the game's own, so they are not included |
| **Xenoblade Chronicles** (2.0.0, Switch 2 Edition) | 3D up to 720p | 3D up to 1080p at 60 fps, finer shadows, grass and creatures from much further away. A finished app of its own, made when you add the game |
| **Pikmin 1** (1.0.0) | 30 fps | 1440p or 4K, still 30 fps. Real sun shadows and corner shading, which the game never had |
| **Bayonetta** (1.0, early) | 720p, 60 fps | 1440p, 60 fps with smooth edges and sharper floors and walls. 120 fps at the right speed is there to test |

A remaster fits only the version in brackets. NXRemaster does not start another version of these games.

- **Mario, Pikmin 1 and Bayonetta** are for the game without its update. Add only the game's own file.
- **Both Zeldas and Three Houses** need exactly the update in brackets. Put the game and that update in one folder and add the folder.
- **Xenoblade Chronicles** is the Switch 2 Edition, not the first Switch version.

Measured on an M2 Pro. Each game's page (`recipes/<game>/REPORT.md`) says what was tested and what was not. Every game also has an HDR switch for HDR screens, such as a
MacBook Pro's: the sun, fire and magic glow. It is new, and off until you turn it on.

Other games that nxnative can run may work too: no remaster, but often a sharper picture (1.5 to 3 times the original size).

## What you need

- A Mac with Apple silicon and macOS 26 or later. All testing was on an M2 Pro with 32 GB.
- [Xcode](https://apps.apple.com/app/xcode/id497799835) and [Homebrew](https://brew.sh). Both are free. Open Xcode once after installing it.
- Your own games, copied from your own Switch (`.nsp`, `.xci` or `.nup`), and its `prod.keys` file. A `.nup` needs no keys. This project has no games and no keys, and will not
  help you find any.
- Free disk space: 2 to 5 GB for the tools, besides Xcode. For each game about twice its size plus 10 GB. The finished game goes to Applications, and
  the unpacked files stay in the `games` folder in your home folder, because later updates use them.

## Install

```zsh
git clone https://github.com/willv678/nxremix.git && cd nxremix
python3 tools/nxremix.py setup      # says what is missing, and asks before it installs anything
bash app/mac/build.sh               # puts NXRemaster in Applications
```

Setup downloads nxnative (about 200 MB) into a folder beside `nxremix`.

Then open NXRemaster, press **Add Game** and choose your `prod.keys` once. Then drop a game file on the window, or a folder with the game, its
update and its DLC. Each game is rebuilt for your Mac once. That took 4 to 20 minutes for the games above that we timed on an M2 Pro, and size says little: Pikmin 1
took 17, Three Houses 4. The Mac stays awake for it.

Keep the `nxremix` folder and the `nxnative` folders beside it: the app uses them. Do not move or rename them.

To get a newer NXRemaster, run `git pull` in the `nxremix` folder and then `bash app/mac/build.sh`.

Xenoblade Chronicles becomes a finished app of its own. Adding the game makes that app too, as the last step. An app that is already there is left as it is.

## Add a game, or make one better

Pick a game in the app and choose **Remaster with AI**. It copies instructions for Claude Code, Codex or another AI that can work on your Mac. The AI
gets the method, everything the finished games taught us, and a tool that plays the same scene before and after a change, so you
can both see whether it was worth it. You can also open this folder in Claude Code and ask.

What it makes is yours. If it is good, [share the recipe](CONTRIBUTING.md): it holds no game files.

## Your saves

NXRemaster plays with **a copy** of your save and never changes the original in nxnative's folder. Progress you make in
NXRemaster stays in NXRemaster. The one exception is Xenoblade Chronicles, a finished app of its own that plays with your save.

## When something is wrong

Open an [issue](https://github.com/willv678/nxremix/issues/new/choose) with the game, your Mac and what happened. Never attach
game files, keys or saves. `python3 tools/nxremix.py setup --check` and `python3 tools/nxremix.py check --game <game>` (it runs
the game for a minute) say a lot; add what they print. `<game>` is the name of its folder in `recipes`, such as `super-mario-odyssey`.

## More

- [For developers](docs/developers.md): the tools, the commands, how to add a game
- [Contributing](CONTRIBUTING.md): a recipe holds numbers and rules, never anything from a game
- [Where the look is going](docs/targets.md)

MIT license. Not affiliated with Nintendo or any game publisher.
