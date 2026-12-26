# The Legend of Zelda: Tears of the Kingdom

Version 1.4.3 (`0100F2C0115B6000`). On the Switch the world is drawn at up to 900p and 30 fps.

| | Switch | Here (M2 Pro) |
|---|---|---|
| Frame rate | 30 | 60 (nxnative's frame step) |
| World size | 1600x900, lower when busy | 2560x1440 |
| Sun shadows | 4 maps of 800 | 4 maps of 2048 (4096 as a choice) |
| Depth | flat grass | corner shading between blades, rocks and feet |
| Ground up close | smeared | fine grain from the same texture |
| Air | grey-green haze from behind the camera on | clear up close, haze in the distance |
| Trees, plants, enemies, buildings | trees and enemies appear at 150 m | at 240 m, everything else 60 percent farther too |
| Busy views | - | the world is drawn at 80 to 90 percent for as long as 1440p would drop below 60 fps |

GPU time is about 12.5 ms of the 16.7 ms a frame has.

```zsh
python3 tools/nxremix.py apply --game tears-of-the-kingdom --res 1440p --shadows 2048 --shaders remastered
python3 tools/nxremix.py check --game tears-of-the-kingdom --env "DM_KEYS=20:A*6/4"
```

The game must be built with this recipe's host (`game.json` `host_ref`): it is newer than the other recipes' host.

What was found in the game and how is in [REPORT.md](REPORT.md). Tested so far: standing in a tower, and four minutes of
running, climbing and menus in Hyrule Field at 59.8 fps, all without a window. A minute each on the Great Sky
Island and in the Depths, both reached by the map, also hold 60 fps. Not yet: caves, towns, a boss, a window.
