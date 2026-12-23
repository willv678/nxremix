# Pikmin 1 (Switch 1, Vulkan / Hagi)

- **Title ID:** `0100AA80194B0000` (`1.0.0`)
- **Backend:** Vulkan / Hagi (`shader/vk/`)
- **What it is:** Nintendo's own GameCube emulator, "Hagi". It draws the 3D world into a 640x528 buffer times a scale, then
  enlarges that to the output. Output size and world size are separate.
- **Real 4K:** `apply --res 4k`, then `run`. The output is 3840x2160 (18 words) and the world buffer 3840x3168 (8 words). `run`
  serves the game a copy of its `hagi.config` with `Upscale` set to 6 (`romfs_edits` in `game.json`) and starts it docked.
  1440p uses 4. Without the last two parts the world stays 1280 wide, which this recipe wrongly called native 4K before.
- **Seen live:** the Day 5 landing at the Impact Site, 30 fps (the game's own rate), no crash. Not tried: other levels, a full
  day, caves, movies.
- **World textures:** `tools/pikmin_textures.py export practice <folder>` writes a level's textures with their IDs in the names.
  Keep only the ones you remake, then `pack` them into `<work>/texture-overlay`, which `run` picks up. Keep each PNG under
  3.5 MB (pack does): a bigger one hangs the game silently.
- **Remaking them:** [playbooks/remake_textures.md](../../playbooks/remake_textures.md). The Impact Site's main ground (texture 2) is
  remade with Nano Banana and seen in one still scene at 4K: visible blades, no crash, not yet judged in motion. The rest is open.
- **Window size:** `run` sets `DM_VK_RES` from the patched output size, so the two always match. It needs the nxnative branch in
  `game.json` `host_ref`.
