# ASTRAL CHAIN (01007300020FA000), update 1.0.1

The Switch draws it at 1600x900 and 30 fps. Here: 2560x1440 at 60 with smoother edges, or 1920x1080 at up to 120 fps.
Needs the base game and update 1.0.1: the frame rate patch is for that version only.

What is known, measured and ruled out: [REPORT.md](REPORT.md) (made from `findings.json`).

- **Resolution.** The host makes the game's render targets larger (`target_scale`). Shaders that count in pixels, the lamp lists per
  screen tile among them, need `ac_pixels` (patcher `pixel_scale`), also in the original look: without it the GPU hangs at any size above 900p.
- **Frame rate.** In nxnative's profile for this game, not here. Cutscenes the game steps itself stay at 30.
- **Seen so far:** the motorcycle mission and the first steps on foot. Everything after that is not checked.
