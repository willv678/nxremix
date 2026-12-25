# The Legend of Zelda: Breath of the Wild

Version 1.9.0 with its DLC (`01007EF00011E000`). On the Switch the world is drawn at 900p and 30 fps.

| | Switch | Here (M2 Pro) |
|---|---|---|
| Frame rate | 30 | 60 (nxnative's frame step) |
| World size | 1600x900, lower when busy | 2560x1440, or 2560x1600 on a 16:10 screen |
| People, animals, enemies, items | the game's own distance | the same; 1.5 times as far as a choice, at 30 fps for part of a walk |
| Edges | the game's own smoothing, with speckles on faces | ours in its place |
| Grass | thinned with distance | thinned half as much |
| Sun shadows | 3 maps of 896 | 3 maps of 4096, reaching twice as far |

GPU time is 11 to 14 ms of the 16.7 ms a frame has, so there is a little room left for better light.

```zsh
python3 tools/nxremix.py apply --game breath-of-the-wild --res 1440p --shadows 4096 --grass-dist far --shaders remastered
python3 tools/nxremix.py run --game breath-of-the-wild
```

For 16:10 add `--env DM_SCREEN_ASPECT=1.6 --env DM_SCREEN_WIDTH=2560`; the app has a setting for it. 1800p and 4K work but fall to 30 fps in tall grass.

What was found in the game and how is in [REPORT.md](REPORT.md). The shader roles and patches are still the tool's first guess: no look has been made yet.
