# The Legend of Zelda: Breath of the Wild

Version 1.9.0 with its DLC (`01007EF00011E000`). On the Switch the world is drawn at 900p and 30 fps.

| | Switch | Here (M2 Pro) |
|---|---|---|
| Frame rate | 30 | 60, or up to 120 at the game's own speed |
| World size | 1600x900, lower when busy | up to 3840x2160, or 3840x2400 on a 16:10 screen, changed while you play |
| People, animals, enemies, items | the game's own distance | the same; 1.5 times as far as a choice |
| Edges | the game's own smoothing, with speckles on faces | ours in its place |
| Grass | thinned with distance | thinned half as much |
| Sun shadows | 3 maps of 896 | 3 maps of 4096, reaching twice as far |

Speed with the remastered look, no cap, M2 Pro, no window (from a tower / in a field):

| | 1440p | 1800p | 4K |
|---|---|---|---|
| fps | 105 / 103 | 91 / 87 | 75 / 69 |

A minute of running, with a fight: 4K holds 60 the whole way; 1440p averages 102, its slowest second 91.
Not checked above 60 yet: shrines, cutscenes, puzzles with physics, and how even it looks in a real window.

```zsh
python3 tools/nxremix.py apply --game breath-of-the-wild --res 4k --shadows 4096 --grass-dist far --shaders remastered
python3 tools/nxremix.py run --game breath-of-the-wild
```

For 16:10 add `--env DM_SCREEN_ASPECT=1.6 --env DM_SCREEN_WIDTH=3840`; the app has a setting for it.

What was found in the game and how is in [REPORT.md](REPORT.md). The shader roles and patches are still the tool's first guess: no look has been made yet.
