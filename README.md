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

## The games

| Game | On the Switch | With NXRemaster |
|---|---|---|
| **The Legend of Zelda: Breath of the Wild** (1.9.0) | 900p, 30 fps | 1440p, 60 fps. Cleaner edges and faces; much sharper sun shadows that reach twice as far; thicker grass. As a choice, people, animals and items from 1.5 times as far. Known: a dip of a few seconds when a new area loads |
| **The Legend of Zelda: Tears of the Kingdom** (1.4.3, new) | up to 900p, 30 fps | 1440p, 60 fps. Sharper sun shadows, and clear air where the Switch puts a grey-green haze. Sharper ground, and grass and rocks with real depth. Tried on a four-minute walk, and in the sky and the Depths |
| **Super Mario Odyssey** (1.0.0) | 900p, 60 fps | 1440p, 60 fps. Sharper shadows and surfaces, richer light and colour in two kingdoms. Known: a crash in Cap Kingdom |
| **Fire Emblem: Three Houses** (1.2.0) | 30 fps | 60 fps. New lighting, corner shading, light shafts, sharper shadows, a longer view. The redrawn textures in our pictures are made from the game's own, so they cannot be included |
| **Xenoblade Chronicles** (Switch 2 Edition) | 3D up to 720p | 3D up to 1080p at 60 fps, finer shadows, grass and creatures from much further away |
| **Pikmin 1** | 30 fps | 1440p or 4K, still 30 fps. Real sun shadows and corner shading, which the game never had |
| **Bayonetta** (early) | 720p, 60 fps | 1440p, 60 fps with smooth edges and sharper floors and walls. 120 fps at the right speed is there to test |

Measured on an M2 Pro. Each game's page says what was tested and what was not. Every game also has an HDR switch for HDR screens, such as a
MacBook Pro's: the sun, fire and magic glow. It is new, and off until you turn it on.

Other games that nxnative can run may work too: no remaster, but often a sharper picture (1.5 to 3 times the original size).

## What you need

- A Mac with Apple silicon and macOS 26 or later. All testing was on an M2 Pro with 32 GB.
- [Xcode](https://apps.apple.com/app/xcode/id497799835) and [Homebrew](https://brew.sh). Both are free.
- Your own games, copied from your own Switch, and its `prod.keys` file. This project has no games and no keys, and will not
  help you find any.
- Free disk space: about twice the size of a game plus 10 GB while it is being added.

## Install

```zsh
git clone https://github.com/willv678/nxremix.git && cd nxremix
python3 tools/nxremix.py setup      # says what is missing, and asks before it installs anything
bash app/mac/build.sh               # puts NXRemaster in Applications
```

Then open NXRemaster and drop a game file on it, or a folder with the game, its update and its add-ons. The first time, a game
is rebuilt for your Mac. A small game takes a few minutes, a big one like Super Mario Odyssey about 20 (on an M2 Pro). The Mac stays awake for it.

Keep the `nxremix` folder: the app uses it.

## Your saves

NXRemaster plays with **a copy** of your save and never changes the original in nxnative's folder. Progress you make in
NXRemaster stays in NXRemaster. The one exception is Xenoblade Chronicles, a finished app of its own that plays with your save.

## When something is wrong

Open an [issue](https://github.com/willv678/nxremix/issues/new/choose) with the game, your Mac and what happened. Never attach
game files, keys or saves. `python3 tools/nxremix.py setup --check` and `python3 tools/nxremix.py check --game <game>` (it runs
the game for a minute) say a lot; add what they print.

## More

- [For developers](docs/developers.md): the tools, the commands, how to add a game
- [Contributing](CONTRIBUTING.md): a recipe holds numbers and rules, never anything from a game
- [Where the look is going](docs/targets.md)

MIT license. Not affiliated with Nintendo or any game publisher.
