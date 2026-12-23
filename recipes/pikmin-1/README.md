# Pikmin 1 (Switch 1, Vulkan / Hagi)

- **Title ID:** `0100AA80194B0000` (`1.0.0`)
- **Backend:** Vulkan / Hagi (`shader/vk/`)
- **Verified live:** native `2560x1440` and `3840x2160` in Day 5 gameplay, from hand-patched copies. The normal path (`apply --res 4k`, then `run`) writes the same 18 sites and was run at `3840x2160` to the title screen on 2026-12-22: full frame, seed save unchanged.
- **Window size:** `run` sets `DM_VK_RES` from the patched render size, so the two always match. It needs the nxnative branch in `game.json` `host_ref`.
- **Sites:** `0x1cd160`, `0x1dec78`, `0x2d6f14` (packed 64-bit render target), `0x155d60/68/7c/80` (output clamp), `0x1cd170/7c`, `0x1dec88/94`, `0x1cd690/98`, `0x2d73ac/b4`.
