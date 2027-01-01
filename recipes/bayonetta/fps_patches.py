"""Bayonetta 1.0.0 (010076F0049A2000): 120 fps at the right speed.

The game counts frames: at 120 fps everything ran twice as fast. It has one master speed (the float at `main+0xf00360`,
1.0) that characters, effects, slow motion and the mission clock are multiplied by, and that nothing ever changes. At
0.5 those run right at 120. Everything else is made to follow it here:

  - whole subsystems that ignore it (camera, particles, HUD, stage scripts and so on) run on every second frame: GATED
  - objects that hand the player a fixed 1.0 hand over the master speed: FIXED, FIXED_STATES
  - blends into and out of slow motion scale their fixed step
  - single per-frame steps seen running on every frame: half a step (FRACTIONS), or a count on every second (COUNTDOWNS)
  - the same found by reading the code and not yet by playing: MORE_STEPS, MORE_COUNTDOWNS, places that move by a speed of
    their own (MOVES), and speeds multiplied by 0.9 or so on every frame, which take the root of it (DAMPED)
  - the camera is worked out on every second frame and shown half way in between on the others
  - the controller is read on the frames those subsystems run on, so no press is lost between them

At a master speed of 1.0 every one of these does what the original does, so one file serves 60 and 120. The host writes
the speed it wants for each frame at `main+0xf00364` (nxnative dm/host/hle_fpslock.c) and the game takes it at the start
of its frame: 0.5 at 120 fps; 1.0 at 60, when a scene is too heavy, and for one frame to catch up after a late one.

Offsets, our own code, and the original words needed to put the file back: no other game code here.
"""
import struct

SPEED, WANT = 0xf00360, 0xf00364      # the master speed, and the one the host wants next (0 in the original)
CODE, CODE_END = 0x9e16a0, 0x9e2000                           # unused space at the end of the text
FRAMES = 0x104fc98                    # GOT slot of the frame counters: +0 in a level, +4 since the start
CAMERA = 0x47de400                    # unused memory behind the game's own: 1 while a blend is shown, true eye and look-at, what is shown
STEP = CAMERA + 0x80                  # the speed for fixed steps right now: 1.0 inside a gated subsystem, else the master speed
CAMERA_ODD = True                     # the camera's frames: the ones after the gated subsystems'
MASTER = 0x104e890                    # GOT slot of the master speed
NOP, RET, BLR_X8, BR_X8 = 0xd503201f, 0xd65f03c0, 0xd63f0100, 0xd61f0100

# subsystem → the places that call it once a frame
GATED = (
    (0x1fbf0c, (0x76ebb8,)),
    (0x1f6398, (0x76ebc4,)),
    (0x1f78f8, (0x76ebdc,)),
    (0x76c300, (0x76ebec,)),
    (0x8ac4b8, (0x76eba0,)),
    (0xb77d4, (0xdbc5c,)),
    (0x1f91d4, (0xdbc74,)),
    (0x201734, (0xdbc80,)),
    (0xb8e84, (0xdbc8c,)),
    (0x1f8234, (0xdbc98,)),
    (0x1fc9fc, (0xdbca4,)),
    (0x2002dc, (0xdbca8,)),
    (0xfd6d0, (0xdbd34,)),
    (0x766f64, (0xdbe04,)),
    (0x877754, (0xdbd38,)),
    (0x50cbc, (0xdbd3c,)),
    (0x5824c, (0xdbd40,)),
    (0x1c82e4, (0x1d6fd4,)),
)
SCRIPTS = (0xdbccc, 0xdbce8, 0xdbd04, 0xdbd20)                # the four stage script calls (blr x8)

# mov w8/w9, #0x3f800000: the fixed 1.0 an animated object hands the player (place, register)
FIXED = (
    (0x27d1d0, 8), (0x27d90c, 8), (0x27dd34, 8), (0x281534, 8), (0x281964, 8), (0x2821d0, 8),
    (0x283330, 8), (0x4f18b4, 8), (0x4f18ec, 8), (0x4f1bc8, 8), (0x4f1c08, 8), (0x4f2854, 8),
    (0x4f28a8, 8), (0x4f2ae4, 8), (0x4f2b1c, 8), (0x58237c, 8), (0x582440, 8), (0x5fff80, 9),
    (0x65fc84, 8), (0x6813a8, 8), (0x682f24, 8), (0x698638, 8), (0x699dc8, 8), (0x69af10, 8),
    (0x6e37b4, 8), (0x6ecc44, 8), (0x6edbc4, 8), (0x6f6924, 9), (0x701c90, 8), (0x702864, 8),
    (0x705dd8, 8), (0x707240, 8), (0x708270, 8), (0x708464, 8), (0x7097f0, 8), (0x7099c4, 8),
    (0x70ab30, 8), (0x70b11c, 8), (0x70ba00, 8), (0x70bbd4, 8),
)

# the same 1.0, written by states of enemies and objects into their own speed (+0x7d0) and the speed of their animation (+0x58c)
# on every frame: held, thrown, falling and finishing-move states, one copy per kind of enemy. {register: places}
FIXED_STATES = {
    8: (0x2898d8, 0x28a62c, 0x28aaa8, 0x28b030, 0x28e604, 0x2a75d8, 0x2b300c, 0x2c50a0, 0x2c54d0, 0x2cb274, 0x2d2580,
        0x2e4a74, 0x2e55b0, 0x2f8a48, 0x2f8e10, 0x2f90fc, 0x313e20, 0x3147c4, 0x314ec8, 0x32076c, 0x320ff4, 0x3212e8,
        0x32d95c, 0x32dbc8, 0x3359e8, 0x335df4, 0x3579d4, 0x390778, 0x3bbbe0, 0x402cd0, 0x40fe38, 0x442984, 0x44340c,
        0x4436f8, 0x443968, 0x443fec, 0x455924, 0x45945c, 0x459634, 0x4698c8, 0x469acc, 0x47d120, 0x4b6f8c, 0x4c4068,
        0x5a3778, 0x5a3c50, 0x5a6dd8, 0x5a7060, 0x5ab738, 0x5abe08, 0x5ac094, 0x5b9d4c, 0x5cc030, 0x5cce64, 0x5ccfb8,
        0x5cd130, 0x5cd2a8, 0x5cd62c, 0x646c6c),
    9: (0x289f64, 0x2afb34, 0x2d2964, 0x2e4ea8, 0x2e52a0, 0x3141b4, 0x314b14, 0x320c3c, 0x348ac0, 0x363bc8, 0x36eb40,
        0x3ca7ac, 0x3ecf5c, 0x443a4c, 0x4556e8, 0x5ab410),
    10: (0x2d2c00, 0x443008),
}
FIXED += tuple((site, reg) for reg, sites in FIXED_STATES.items() for site in sites)

# field += or -= a constant, once a frame (place, original word, the register with the field)
FRACTIONS = (
    (0x26768, 0x1e292802, 0), (0x28c74, 0x1e202820, 0), (0xdab24, 0x1e212800, 0), (0x14dd20, 0x1e212800, 0),
    (0x14dd74, 0x1e212800, 0), (0x2ee2c4, 0x1e202840, 0), (0x475240, 0x1e202840, 0), (0x4753bc, 0x1e212800, 0),
    (0x4b5604, 0x1e202820, 1), (0x4beb68, 0x1e202820, 1), (0x5cce84, 0x1e212800, 0),
    (0x5ce7f4, 0x1e212800, 0), (0x5dec2c, 0x1e212800, 0), (0x615384, 0x1e212841, 2), (0x616b24, 0x1e212800, 0),
    (0x636e94, 0x1e212800, 0), (0x61537c, 0x1e222800, 0),
)

# every timer of the game that counts down by a fixed 1.0 a frame: loaded, compared with 0, one taken off, stored back. Found by
# tools/frame_timers.py, not one by one: 69 of them are +0x840, the pause before something may hit again. Timers that take off a
# speed they got from the game (0xdb76c, +0x7d0) are right already and must not be here
TIMERS = (
    (0x51d4c, 0x1e282800, 0), (0x523a8, 0x1e212800, 0), (0x58e80, 0x1e212800, 0), (0xb7848, 0x1e212800, 0),
    (0xee484, 0x1e212800, 0), (0x11a084, 0x1e212800, 0), (0x11a118, 0x1e212800, 0), (0x11a250, 0x1e212800, 0),
    (0x11a448, 0x1e212800, 0), (0x11a468, 0x1e212800, 0), (0x11a4e8, 0x1e212800, 0), (0x1487e0, 0x1e212800, 0),
    (0x1488bc, 0x1e212800, 0), (0x1b8180, 0x1e212800, 0), (0x1b819c, 0x1e212800, 0), (0x1ec27c, 0x1e212800, 0),
    (0x228ff0, 0x1e212800, 0), (0x229138, 0x1e212800, 0), (0x23e548, 0x1e212800, 0), (0x23e7a4, 0x1e212800, 0),
    (0x23e80c, 0x1e212800, 0), (0x244f40, 0x1e212800, 0), (0x249c74, 0x1e222821, 1), (0x251ff8, 0x1e212800, 0),
    (0x267934, 0x1e212800, 0), (0x28acac, 0x1e212800, 0), (0x28acec, 0x1e212800, 0), (0x28d3cc, 0x1e212800, 0),
    (0x298330, 0x1e212800, 0), (0x29997c, 0x1e212800, 0), (0x2a3850, 0x1e212800, 0), (0x2b57b0, 0x1e282800, 0),
    (0x2c7e80, 0x1e212800, 0), (0x2c7fb4, 0x1e212800, 0), (0x2cc850, 0x1e222821, 1), (0x2d480c, 0x1e212800, 0),
    (0x2ea890, 0x1e212800, 0), (0x2eab34, 0x1e212800, 0), (0x2fc6d8, 0x1e212800, 0), (0x2fca1c, 0x1e212800, 0),
    (0x30448c, 0x1e212800, 0), (0x324e34, 0x1e212800, 0), (0x32515c, 0x1e212800, 0), (0x325764, 0x1e212800, 0),
    (0x32f3d0, 0x1e212800, 0), (0x32fb48, 0x1e212800, 0), (0x335bb4, 0x1e212800, 0), (0x338290, 0x1e212800, 0),
    (0x3385b8, 0x1e212800, 0), (0x33bda4, 0x1e212800, 0), (0x33bdd8, 0x1e222821, 1), (0x33d73c, 0x1e212800, 0),
    (0x33d770, 0x1e222821, 1), (0x34070c, 0x1e212800, 0), (0x340934, 0x1e212800, 0), (0x371384, 0x1e212800, 0),
    (0x3749dc, 0x1e212800, 0), (0x374c94, 0x1e212800, 0), (0x3aba1c, 0x1e212800, 0), (0x3b92a0, 0x1e222821, 1),
    (0x3b939c, 0x1e212800, 0), (0x3b9ff4, 0x1e212800, 0), (0x3ba0dc, 0x1e212800, 0), (0x3be7f8, 0x1e212800, 0),
    (0x3bf35c, 0x1e212800, 0), (0x3bf45c, 0x1e212800, 0), (0x3c0e7c, 0x1e212800, 0), (0x3c70e0, 0x1e212800, 0),
    (0x3dacc8, 0x1e212800, 0), (0x3f0a44, 0x1e212800, 0), (0x3f6830, 0x1e212800, 0), (0x4050b0, 0x1e212800, 0),
    (0x40539c, 0x1e212800, 0), (0x408280, 0x1e212800, 0), (0x412304, 0x1e212800, 0), (0x4125c8, 0x1e212800, 0),
    (0x421500, 0x1e212800, 0), (0x421568, 0x1e212800, 0), (0x42f484, 0x1e212800, 0), (0x431ddc, 0x1e212800, 0),
    (0x433254, 0x1e212800, 0), (0x4342c0, 0x1e212800, 0), (0x4351c4, 0x1e212800, 0), (0x436724, 0x1e212800, 0),
    (0x441bd8, 0x1e212800, 0), (0x442020, 0x1e212800, 0), (0x443868, 0x1e212800, 0), (0x44de08, 0x1e212800, 0),
    (0x44e37c, 0x1e212800, 0), (0x456d98, 0x1e212800, 0), (0x456f1c, 0x1e212800, 0), (0x457154, 0x1e212800, 0),
    (0x45a3d8, 0x1e212800, 0), (0x45a570, 0x1e212800, 0), (0x46e2dc, 0x1e212800, 0), (0x46e49c, 0x1e212800, 0),
    (0x46e7b0, 0x1e212800, 0), (0x47fefc, 0x1e212800, 0), (0x480100, 0x1e212800, 0), (0x493be4, 0x1e212800, 0),
    (0x495774, 0x1e212800, 0), (0x4a21c4, 0x1e212800, 0), (0x4a2224, 0x1e222821, 1), (0x4b9de0, 0x1e212800, 0),
    (0x4bf5e0, 0x1e212800, 0), (0x4bf7f8, 0x1e212800, 0), (0x4bfcd0, 0x1e212800, 0), (0x4c5714, 0x1e212800, 0),
    (0x4c5774, 0x1e212800, 0), (0x4c6a7c, 0x1e212800, 0), (0x4c6adc, 0x1e212800, 0), (0x4c7b78, 0x1e212800, 0),
    (0x4c7bd8, 0x1e212800, 0), (0x4c80d8, 0x1e212800, 0), (0x4c8420, 0x1e212800, 0), (0x4c93c8, 0x1e212800, 0),
    (0x4c9428, 0x1e212800, 0), (0x4c9b58, 0x1e212800, 0), (0x4ca02c, 0x1e212800, 0), (0x4caa0c, 0x1e212800, 0),
    (0x4caf24, 0x1e212800, 0), (0x4d029c, 0x1e212800, 0), (0x4d1fe0, 0x1e212800, 0), (0x500698, 0x1e212800, 0),
    (0x501350, 0x1e212800, 0), (0x5030e8, 0x1e212800, 0), (0x5045d4, 0x1e212800, 0), (0x506320, 0x1e212800, 0),
    (0x507db8, 0x1e212800, 0), (0x509b94, 0x1e212800, 0), (0x50aa5c, 0x1e212800, 0), (0x50cbe0, 0x1e212800, 0),
    (0x510cb0, 0x1e212800, 0), (0x519d90, 0x1e212800, 0), (0x51a2a0, 0x1e212800, 0), (0x51d478, 0x1e212800, 0),
    (0x522d40, 0x1e212800, 0), (0x524110, 0x1e212800, 0), (0x52688c, 0x1e212800, 0), (0x52a028, 0x1e212800, 0),
    (0x52b8d0, 0x1e212800, 0), (0x52ba18, 0x1e212800, 0), (0x52fb58, 0x1e212800, 0), (0x531180, 0x1e212800, 0),
    (0x537478, 0x1e212800, 0), (0x542f6c, 0x1e212800, 0), (0x548248, 0x1e212800, 0), (0x5482a8, 0x1e212800, 0),
    (0x54cda0, 0x1e212800, 0), (0x5524e8, 0x1e212800, 0), (0x562924, 0x1e212800, 0), (0x562ac8, 0x1e212800, 0),
    (0x566168, 0x1e212800, 0), (0x568814, 0x1e212800, 0), (0x56c7c8, 0x1e212800, 0), (0x56ea68, 0x1e212800, 0),
    (0x57b680, 0x1e212800, 0), (0x584d14, 0x1e212800, 0), (0x588e3c, 0x1e212800, 0), (0x5922dc, 0x1e282800, 0),
    (0x592374, 0x1e282800, 0), (0x593040, 0x1e212800, 0), (0x5933e0, 0x1e212800, 0), (0x593630, 0x1e222800, 0),
    (0x597468, 0x1e222800, 0), (0x5982f0, 0x1e212800, 0), (0x5a13ec, 0x1e212800, 0), (0x5a2888, 0x1e212800, 0),
    (0x5a38c4, 0x1e212800, 0), (0x5a3ad0, 0x1e212800, 0), (0x5a4c84, 0x1e212800, 0), (0x5a4d68, 0x1e212800, 0),
    (0x5a7bfc, 0x1e212800, 0), (0x5a7ca4, 0x1e212800, 0), (0x5a9ad4, 0x1e212800, 0), (0x5a9cd4, 0x1e212800, 0),
    (0x5ad2cc, 0x1e212800, 0), (0x5ad550, 0x1e212800, 0), (0x5b7d18, 0x1e212800, 0), (0x5be418, 0x1e212800, 0),
    (0x5bf0d4, 0x1e212800, 0), (0x5c570c, 0x1e212800, 0), (0x5c5e6c, 0x1e212800, 0), (0x5c5f1c, 0x1e232800, 0),
    (0x5c651c, 0x1e232800, 0), (0x5c6574, 0x1e212800, 0), (0x5c69c0, 0x1e212800, 0), (0x5c7410, 0x1e212800, 0),
    (0x5cc470, 0x1e212800, 0), (0x5da668, 0x1e212800, 0), (0x5dab30, 0x1e212800, 0), (0x5dab54, 0x1e212800, 0),
    (0x5dae0c, 0x1e212800, 0), (0x5dbe14, 0x1e212800, 0), (0x5defd0, 0x1e212800, 0), (0x5f65c4, 0x1e212800, 0),
    (0x5f7254, 0x1e212800, 0), (0x5fe7b0, 0x1e212800, 0), (0x5fea90, 0x1e212800, 0), (0x606ce0, 0x1e212800, 0),
    (0x606d04, 0x1e212800, 0), (0x606d28, 0x1e212800, 0), (0x606d4c, 0x1e212800, 0), (0x606d70, 0x1e212800, 0),
    (0x606d94, 0x1e212800, 0), (0x606f1c, 0x1e212800, 0), (0x615950, 0x1e212800, 0), (0x615ea8, 0x1e212800, 0),
    (0x6219ac, 0x1e212800, 0), (0x62563c, 0x1e212800, 0), (0x641c30, 0x1e212800, 0), (0x648aa8, 0x1e212800, 0),
    (0x648cf0, 0x1e212800, 0), (0x64ea9c, 0x1e212800, 0), (0x65446c, 0x1e212800, 0), (0x656e64, 0x1e212800, 0),
    (0x656f44, 0x1e212800, 0), (0x658234, 0x1e212800, 0), (0x662f04, 0x1e222821, 1), (0x716090, 0x1e212800, 0),
    (0x76ed20, 0x1e212800, 0), (0x7d3630, 0x1e212800, 0), (0x7da194, 0x1e212800, 0), (0x824960, 0x1e212800, 0),
    (0x8259d8, 0x1e212800, 0), (0x82faa8, 0x1e292800, 0), (0x837314, 0x1e212800, 0), (0x837334, 0x1e212800, 0),
    (0x84f9fc, 0x1e212800, 0), (0x850960, 0x1e212800, 0), (0x88f66c, 0x1e212800, 0), (0x89eaf8, 0x1e212800, 0),
    (0x8a1f34, 0x1e212800, 0),
)

# other steps by a fixed amount, seen on every frame in one chapter or another: fades, charge, spinning and flickering things
STEPS = (
    (0x3087c, 0x1e213841, 2), (0x31044, 0x1e212800, 0), (0xdb8d4, 0x1e212800, 0), (0x140bb8, 0x1e212800, 0),
    (0x15650c, 0x1e212800, 0), (0x267a64, 0x1e212800, 0), (0x268474, 0x1e212800, 0), (0x296a90, 0x1e202840, 0),
    (0x296b18, 0x1e212800, 0), (0x2b5964, 0x1e212800, 0), (0x2bb8a8, 0x1e212800, 0), (0x2bba1c, 0x1e212802, 0),
    (0x2bba28, 0x1e212800, 0), (0x2bba60, 0x1e212800, 0), (0x300798, 0x1e202840, 0), (0x306898, 0x1e202840, 0),
    (0x329b88, 0x1e202840, 0), (0x3bab9c, 0x1e242860, 3), (0x3e6678, 0x1e212801, 0), (0x40746c, 0x1e202820, 0),
    (0x4b7d04, 0x1e222800, 0), (0x4f315c, 0x1e212800, 0), (0x4f35dc, 0x1e212800, 0), (0x4f4bc8, 0x1e202820, 1),
    (0x4f6b40, 0x1e212800, 0), (0x4f7eec, 0x1e212800, 0), (0x5053a8, 0x1e212800, 0), (0x50aa98, 0x1e212800, 0),
    (0x551e24, 0x1e212800, 0), (0x552138, 0x1e212800, 0), (0x5522e8, 0x1e212800, 0), (0x554564, 0x1e212800, 0),
    (0x570068, 0x1e222821, 1), (0x570ad8, 0x1e212800, 0), (0x585964, 0x1e212800, 0), (0x591f28, 0x1e212800, 0),
    (0x592200, 0x1e292800, 0), (0x595f18, 0x1e212800, 0), (0x595fd4, 0x1e212800, 0), (0x5b4be0, 0x1e222821, 1),
    (0x5cd028, 0x1e212800, 0), (0x5f8b58, 0x1e212800, 0), (0x60e7f4, 0x1e212800, 0), (0x6219f4, 0x1e212800, 0),
    (0x655eb0, 0x1e222800, 0), (0x660c54, 0x1e212800, 0), (0x662d4c, 0x1e212800, 0), (0x663a90, 0x1e212800, 0),
    (0x67409c, 0x1e212800, 0), (0x6740b8, 0x1e202821, 1), (0x6c94b0, 0x1e232842, 2),
    (0x4eb41c, 0x1e212800, 0), (0x4f5c9c, 0x1e212800, 0), (0x5ccbb0, 0x1e202820, 1),
)

# timers and steps in functions that never saved the link register
LEAF_TIMERS = (
    (0x140f14, 0x1e212800, 0), (0x1f41c0, 0x1e222821, 1), (0x1f7920, 0x1e202821, 1), (0x1fc6c8, 0x1e212800, 0),
    (0x359e70, 0x1e212800, 0), (0x50f5c0, 0x1e212800, 0), (0x606ddc, 0x1e212800, 0), (0x606e00, 0x1e212800, 0),
    (0x606e24, 0x1e212800, 0), (0x606e48, 0x1e212800, 0), (0x606e70, 0x1e212800, 0), (0x606e94, 0x1e212800, 0),
    (0x606eb8, 0x1e212800, 0), (0x606ee0, 0x1e212800, 0),
)

# counter -= 1, once a frame (place, original word). 0x8e1438 is not here on purpose: with it, + no longer skips the opening
COUNTDOWNS = (
    (0x2f80c, 0x71000508), (0x30d88, 0x71000529), (0x30dbc, 0x71000508), (0x51cb0, 0x71000508), (0xd5bc4, 0x71000669),
    (0x1b7e58, 0x71000508), (0x1ba5c8, 0x71000529), (0x1bc820, 0x71000508), (0x2045fc, 0x71000508), (0x225570, 0x71000508),
    (0x4dd83c, 0x71000508), (0x4e222c, 0x71000508), (0x4e4768, 0x71000508), (0x5da6dc, 0x71000529), (0x5daa60, 0x71000529),
    (0x5daa88, 0x7100054a), (0x5dbb00, 0x71000508), (0x5dbb1c, 0x71000508), (0x5dbc40, 0x71000529), (0x8c2eb8, 0x71000508),
    (0x8c310c, 0x71000508), (0x8d1a7c, 0x71000508),
    (0x11b908, 0x5100052a), (0x124080, 0x51000509), (0x135274, 0x51000509), (0x1ba544, 0x51000509), (0x1cf974, 0x71000508), (0x1cf9f8, 0x71000508),
    (0x267648, 0x51000508), (0x27cf10, 0x71000508), (0x27d3ec, 0x71000508), (0x27f410, 0x71000508), (0x304244, 0x51000508), (0x31cdb8, 0x71000508),
    (0x57b60c, 0x71000508), (0x5c059c, 0x71000508), (0x5da6a8, 0x51000529),
)

# the enemies' own countdown (+0x7d4), one copy per kind of enemy, all with the same code around it
COUNTDOWNS += tuple((site, 0x71000508) for site in (
    0x27c7ac, 0x27dc1c, 0x27e03c, 0x27e630, 0x27ee64, 0x280150, 0x280874, 0x281420, 0x281684, 0x28200c,
    0x283000, 0x2832e4, 0x2e0540, 0x2e085c, 0x2e0cd4, 0x2e0f64, 0x2e1344, 0x2e23a0, 0x2e2544, 0x2e2ad0,
    0x2e2d68, 0x2e32e0, 0x30e040, 0x30e3f0, 0x30ea40, 0x30ef20, 0x30f5f8, 0x30fa7c, 0x3103ac, 0x310530,
    0x310c2c, 0x31100c, 0x31167c, 0x3118fc, 0x31cc2c, 0x31cfa8, 0x31d154, 0x31df04, 0x363e3c, 0x3feee4,
    0x43e634, 0x4590ec, 0x465ce8, 0x465e9c, 0x466124, 0x466244, 0x4664c8, 0x46665c, 0x466a10, 0x466f64,
    0x5527b8, 0x5538e8,
))

# and these by reading the code: pauses and stages of enemies, the player and objects. {original word: places}
MORE_COUNTDOWNS = {
    0x51000508: (0x417dbc, 0x4186d0, 0x41900c, 0x4198e8, 0x4d9f4c, 0x4e18f8, 0x678f38, 0x6b1f74, 0x716014, 0x733f88),
    0x51000509: (0x592f18, 0x738048),
    0x51000529: (0x5da6c4, 0x5dbc0c, 0x5dbc28, 0x6169a0),
    0x71000508: (0x281dc4, 0x2a2e78, 0x2cb3f8, 0x2e2910, 0x3109f4, 0x31d2fc, 0x31d758, 0x348c58, 0x357bb8, 0x363dac, 0x397df4,
        0x398304, 0x39bb50, 0x39bfb8, 0x3a6f98, 0x3a7918, 0x402bb8, 0x4592e4, 0x4667ec, 0x47b2e8, 0x4b8140, 0x5118b0,
        0x512784, 0x52445c, 0x5271f4, 0x55b034, 0x5b5358, 0x5cdec4, 0x5d8194, 0x5d86ac, 0x6021a4),
    0x71000529: (0x375994, 0x607990, 0x60dcec, 0x613e30, 0x6537ac),
}
COUNTDOWNS += tuple((site, word) for word, sites in MORE_COUNTDOWNS.items() for site in sites)

# the same without a saved link register
LEAF_COUNTDOWNS = (
    (0x102584, 0x51000529), (0x13afa0, 0x71000508), (0x156a44, 0x71000508),
)

# counter += 1, once a frame: how long something has been there, and the play time kept in the save
COUNTUPS = ((0x50ab98, 0x11000509), (0x87b7b8, 0x11000529))       # the first has no saved link register

# more steps by a fixed amount, found by reading the code and not by playing: {(original word, register with the field): places}.
# Every one loads a field, adds or takes off a constant and stores it back, each time its object is updated: the pauses of enemies
# (+0x840, +0x804, +0xde0 and so on), fades, spins, scrolling textures, the slow drop of the gauge in "press the button again
# and again" scenes (+0.2 a press, -0.01 a frame), and things moved or turned by a speed that is their own (+= another field).
# Not here on purpose: steps taken once (a press, a hit, a change of state), angles brought back into range, loops
MORE_STEPS = {
    (0x1e202820, 0): (0x477540, 0x62f7f8, 0x6748f0),
    (0x1e202820, 1): (0x2f0448, 0x35d278, 0x4af4a4, 0x4b5abc, 0x5499b0, 0x568014, 0x5b6734, 0x608670, 0x645ac0, 0x675e1c),
    (0x1e202821, 1): (0x306458, 0x709b74, 0x70bda4),
    (0x1e202840, 2): (0x577368, 0x73acfc),
    (0x1e202900, 8): (0x3569e4, 0x356bd0, 0x356bf4, 0x5a6f34, 0x5abf50),
    (0x1e203820, 1): (0x562978, 0x5cddc0),
    (0x1e212800, 0): (0x1fc808, 0x1fdf88, 0x1fdfa4, 0x1fdfc0, 0x1fdfdc, 0x1fdff8, 0x1fe014, 0x1fe030, 0x1fe04c, 0x1fe068,
        0x228e88, 0x22c0e4, 0x2334d0, 0x23352c, 0x240b34, 0x240b60, 0x241ee4, 0x24ba2c, 0x255a04, 0x2676ac, 0x2681e0,
        0x28d3a4, 0x2983ac, 0x299a34, 0x2a9d00, 0x2a9d10, 0x2b312c, 0x2bb9ec, 0x2bff24, 0x2bff4c, 0x2c3a18, 0x2c7e2c,
        0x2cb034, 0x2cb05c, 0x2cc988, 0x2cce68, 0x2d45d8, 0x2d4984, 0x2ea418, 0x2ea97c, 0x2fc7dc, 0x304260, 0x304578,
        0x304954, 0x320980, 0x324a98, 0x324f20, 0x32f78c, 0x338394, 0x348d14, 0x353f4c, 0x354050, 0x357c0c, 0x35cf68,
        0x35d2ac, 0x3600b8, 0x367a44, 0x367d30, 0x36d854, 0x36d880, 0x375ac8, 0x375b60, 0x38148c, 0x390830, 0x3b4638,
        0x3b4aa0, 0x3b4ae0, 0x3d044c, 0x3d80cc, 0x3d80f8, 0x3e6b0c, 0x3e70ac, 0x42c120, 0x42c170, 0x42c1bc, 0x42e220,
        0x42e244, 0x44df04, 0x44ef38, 0x45700c, 0x457090, 0x4572e8, 0x466e0c, 0x466fb4, 0x469a30, 0x46df14, 0x4753e4,
        0x4754e8, 0x475510, 0x47b9d0, 0x4ac8b8, 0x4b6bd4, 0x4b6bfc, 0x4b6c2c, 0x4b6c54, 0x4b6c84, 0x4b6cac, 0x4b7d74,
        0x4bd1d0, 0x4bd218, 0x4bf1c4, 0x4bf644, 0x4c0278, 0x4c0338, 0x4c0424, 0x4c0974, 0x4c49ac, 0x4c5e54, 0x4c9840,
        0x4ca608, 0x4d0d74, 0x4d0e7c, 0x4d0fd0, 0x4d1980, 0x4d1a88, 0x4d1bdc, 0x4d458c, 0x4d4654, 0x4eb3ac, 0x4f47c8,
        0x4f58a4, 0x4f5dd0, 0x4f6728, 0x4f71a0, 0x5032e4, 0x5114b8, 0x511a28, 0x511edc, 0x51221c, 0x5124f8, 0x5125a8,
        0x5125e0, 0x51ac44, 0x520a98, 0x5214b4, 0x522658, 0x522934, 0x522cf0, 0x524edc, 0x528d78, 0x529d7c, 0x529d98,
        0x52b500, 0x532984, 0x5344dc, 0x535c74, 0x535f0c, 0x537f18, 0x5391e8, 0x53ace0, 0x54679c, 0x54999c, 0x549d34,
        0x54af84, 0x54b11c, 0x54e15c, 0x5520d0, 0x55210c, 0x552188, 0x5521bc, 0x552218, 0x5555f4, 0x55cb68, 0x56245c,
        0x56264c, 0x56296c, 0x564464, 0x568170, 0x568854, 0x56dd84, 0x575250, 0x576cd0, 0x57cc64, 0x57cd28, 0x584e44,
        0x584e88, 0x586e84, 0x589b1c, 0x591410, 0x5914d4, 0x591594, 0x591684, 0x591b8c, 0x592090, 0x59806c, 0x59d51c,
        0x59d5f8, 0x59d818, 0x59da54, 0x59dbe0, 0x59e204, 0x59ff4c, 0x5a4b48, 0x5a4e4c, 0x5a7d88, 0x5a99d8, 0x5a9dc0,
        0x5b6720, 0x5b8630, 0x5b8ce4, 0x5b93b4, 0x5b9654, 0x5bbd10, 0x5bc294, 0x5bc9e0, 0x5bca18, 0x5bf8e0, 0x5bfe00,
        0x5bfe18, 0x5c0118, 0x5c0140, 0x5c5ff0, 0x5c6a8c, 0x5c76e8, 0x5cf0bc, 0x5decb4, 0x5ded4c, 0x5e1748, 0x5f61ac,
        0x5f9d88, 0x5fb398, 0x5fc794, 0x5fd190, 0x60c2d8, 0x60c348, 0x614f50, 0x614f6c, 0x615ec8, 0x621940, 0x634aac,
        0x6362d4, 0x63a62c, 0x63a8b0, 0x64678c, 0x64d8d8, 0x64d98c, 0x6502bc, 0x65a52c, 0x65c23c, 0x65deb4, 0x674594,
        0x68af78, 0x68afe4, 0x6a9490, 0x6a970c, 0x6b0c00, 0x6b1494, 0x6bb244, 0x6bbc40, 0x6bc6d0, 0x6c11e4, 0x6f5604,
        0x6f5670, 0x703594, 0x7037b0, 0x70e704, 0x70f668, 0x7154a8, 0x715740, 0x7158e4, 0x717808, 0x71784c, 0x7327c0,
        0x732868, 0x733054, 0x7330c0, 0x74aa0c, 0x74aa1c, 0x765c90, 0x765d58, 0x7b65a0, 0x7b65e0, 0x7b661c, 0x7b6658,
        0x7b9734, 0x7ba0a8, 0x7ba1f4, 0x7ba21c, 0x7bb738, 0x7bd2c4, 0x7bd300, 0x7cbdbc, 0x7cbdec, 0x7cee88, 0x7ceecc,
        0x7d8a78, 0x802028, 0x802750, 0x86bf98, 0x89e614, 0x89fb90),
    (0x1e212800, 1): (0x528d5c, 0x528eb4, 0x528ec4, 0x52b968, 0x5933f0, 0x5b8618, 0x744e4c, 0x7455d0, 0x75b4c4, 0x75bca8),
    (0x1e212801, 0): (0x23ff74, 0x2b3130, 0x348d18, 0x357c10, 0x390834, 0x51d230, 0x5272ac, 0x577360, 0x61fb08),
    (0x1e212802, 0): (0x2bb9e0,),
    (0x1e212803, 0): (0x240dc8, 0x4dd6f4, 0x4dd75c, 0x4e2104, 0x4e216c, 0x4e4638, 0x4e46a8, 0x4ed9dc, 0x4eda40, 0x4ee0e8,
        0x4ee14c, 0x7bc328, 0x7bee00, 0x7bee40, 0x7bf08c, 0x7bf0cc),
    (0x1e212841, 2): (0x583c30, 0x608654),
    (0x1e212862, 3): (0x4bf188, 0x59d8f0),
    (0x1e222800, 0): (0x228190, 0x2281e4, 0x23337c, 0x3d0058, 0x3d0658, 0x4af490, 0x566a58, 0x591a78, 0x5b67e8, 0x89fb70),
    (0x1e222821, 1): (0x228198, 0x2281ec, 0x3418d4, 0x3418f0, 0x376fec, 0x377008, 0x3b7a10, 0x3b7a2c, 0x3b7b8c, 0x3b7ba8,
        0x4542f8, 0x454314, 0x457bbc, 0x457bd8, 0x491924, 0x491940, 0x4a7f7c, 0x4a88f8, 0x4d9b68, 0x4d9b94, 0x4e1f90,
        0x4e2004, 0x50749c, 0x511dd8, 0x5122e0, 0x5236b4, 0x523cc4, 0x558744, 0x558760, 0x5624d0, 0x562590, 0x575258,
        0x591874, 0x591a90, 0x5bdfac, 0x5f9d5c, 0x631ecc, 0x631ee0, 0x631ef8, 0x6c1190),
    (0x1e222862, 3): (0x3698f8, 0x4bf1cc, 0x73ad04),
    (0x1e232800, 0): (0x277f60, 0x55290c, 0x591ae0, 0x6ba958),
    (0x1e232821, 1): (0x2a5c54, 0x3b88e4, 0x3d0064, 0x3d0664, 0x4bf1d8, 0x5cd964, 0x73ad78),
    (0x1e232842, 2): (0x277f20, 0x529c74, 0x59de38),
    (0x1e282800, 0): (0x2b5758, 0x4c0904, 0x53036c, 0x54c4d0, 0x54c9f0, 0x54cb58, 0x591804, 0x59187c),
    (0x1e282821, 1): (0x495078, 0x4950b4, 0x883b98, 0x883c08, 0x883c9c, 0x883d0c, 0x883d7c, 0x883dec, 0x883e5c, 0x883ecc),
    (0x1e292800, 0): (0x539c30,),
    (0x1e292821, 1): (0x496a0c, 0x496a4c, 0x54c524, 0x54c994, 0x63365c, 0x633698, 0x637134, 0x637164, 0x63f1f8, 0x63f234,
        0x65a7e4, 0x65a814),
    (0x1e2a2821, 1): (0x636a74, 0x636ab0, 0x6375f8, 0x637634, 0x65c5c0, 0x65c5fc, 0x65e238, 0x65e274),
}

# the same for four floats at once: position += velocity, with a velocity that does not know the game's speed. as above
MOVES = {
    (0x4e20d420, 1): (0x59f5c4,),
    (0x4e20d421, 1): (0x5911fc, 0x67c004),
    (0x4e21d400, 0): (0x492af8, 0x519fe0, 0x521560, 0x58246c),
    (0x4e21d441, 2): (0x59361c, 0x5c6520),
    (0x4e22d400, 0): (0x59f834,),
    (0x4e22d421, 1): (0x51a1b0, 0x562640, 0x59f82c),
    (0x4e23d442, 2): (0x591aa4, 0x59f5bc),
}

# what is multiplied by a constant below 1 every frame (velocities that die out, blends toward a target): at half speed the square
# root of the constant, so two frames do what one did. The place is the load of the constant. {original word: places}
DAMPED = {
    0xbd46d501: (0x289b34, 0x2e5058, 0x314388, 0x320dc0, 0x460d20, 0x5ab3c8),
    0xbd46d503: (0x278b28, 0x278f04, 0x567130),
    0xbd46d521: (0x320900, 0x4431b0),
    0xbd46d523: (0x60863c,),
    0xbd475503: (0x6c0de8,),
    0xbd483101: (0x28e560, 0x492ad0, 0x608528),
    0xbd483103: (0x4093d8, 0x6c0e3c),
    0xbd483121: (0x4774ec, 0x6097c4, 0x62f7a4, 0x674898, 0x67c00c, 0x6c10c8, 0x744df4, 0x745578, 0x75b46c, 0x75bc50),
    0xbd483122: (0x2f042c, 0x5272b0, 0x645aa0, 0x675df0),
    0xbd483128: (0x528ed4,),
    0xbd483142: (0x477528, 0x62f7e0, 0x6748d8, 0x744e24, 0x7455a8, 0x75b49c, 0x75bc80),
    0xbd48e902: (0x591aac,),
    0xbd4b1102: (0x583c34,),
}

WITH_X9 = (0x606d70, 0x606d94)        # x16 or x17 is in use, x9 is free


def _bl(at, to, op=0x94000000): return op | (((to - at) >> 2) & 0x3ffffff)
def _b(at, to): return _bl(at, to, 0x14000000)
def _adrp(reg, at, to):
    page = (to >> 12) - (at >> 12)
    return 0x90000000 | ((page & 3) << 29) | (((page >> 2) & 0x7ffff) << 5) | reg
def _ldr_x(t, n, off): return 0xf9400000 | ((off >> 3) << 10) | (n << 5) | t
def _ldr_w(t, n, off): return 0xb9400000 | ((off >> 2) << 10) | (n << 5) | t
def _str_w(t, n, off): return 0xb9000000 | ((off >> 2) << 10) | (n << 5) | t
def _str_s(t, n, off): return 0xbd000000 | ((off >> 2) << 10) | (n << 5) | t
def _ldr_s(t, n, off): return 0xbd400000 | ((off >> 2) << 10) | (n << 5) | t
def _tbnz(t, bit, words): return 0x37000000 | (bit << 19) | ((words & 0x3fff) << 5) | t
def _tbz(t, bit, words): return 0x36000000 | (bit << 19) | ((words & 0x3fff) << 5) | t
def _fmadd(d, n, m, a): return 0x1f000000 | (m << 16) | (a << 10) | (n << 5) | d


class _Patch:
    def __init__(self): self.words, self.at = {}, CODE         # {place: (what, original word, new word)}
    def put(self, place, what, old, new):
        assert place not in self.words, hex(place)
        self.words[place] = (what, old, new)
    def code(self, what, words):
        start = self.at
        for w in words: self.put(self.at, what, 0, w); self.at += 4
        assert self.at <= CODE_END, 'no room left for our code'
        return start


def _gates(p):
    c = p.at
    fmov_s31 = lambda half: 0x1e2c101f if half else 0x1e2e101f                              # 0.5, 1.0
    check = p.code('gate: the shared check', [
        _adrp(17, c, STEP), _ldr_w(17, 17, STEP & 0xfff), _tbnz(17, 23, 6),                    # speed 1.0, or inside a gate: always run
        _adrp(17, c + 12, FRAMES), _ldr_x(17, 17, FRAMES & 0xfff), _ldr_w(17, 17, 0), _tbz(17, 0, 3), RET, 0xd61f0200,     # br x16
        0xf81f0ffe, _adrp(17, c + 40, STEP), fmov_s31(False), _str_s(31, 17, STEP & 0xfff), 0xd63f0200,                    # blr x16
        _adrp(17, c + 56, STEP), fmov_s31(True), _str_s(31, 17, STEP & 0xfff), 0xf84107fe, RET])
    for target, sites in GATED:
        c = p.at
        p.code('gates', [_adrp(16, c, target), 0x91000210 | ((target & 0xfff) << 10), _b(c + 8, check)])
        for s in sites: p.put(s, 'once-a-frame call -> its gate', _bl(s, target), _bl(s, c))
    c = p.at
    p.code('gates', [0xaa0803f0, _b(c + 4, check)])                                            # mov x16, x8: the stage scripts
    for s in SCRIPTS: p.put(s, 'once-a-frame call -> its gate', BLR_X8, _bl(s, c))


def _speeds(p):
    # objects with a speed of their own (+0x44) skipped the master speed, in both getters
    for site, old, end in ((0xdb798, 0xb9401509, 0xdb828), (0xdd5a4, 0xb9401509, None)):
        c = p.at
        p.code('own speed x master speed', [
            _adrp(16, c, MASTER), _ldr_x(16, 16, MASTER & 0xfff), _ldr_s(1, 16, 0), _ldr_s(0, 8, 0x14), 0x1e210800,
            0xbd000000 | ((0xc >> 2) << 10) | (8 << 5), _b(c + 24, end) if end else RET])
        p.put(site, 'own speed -> with the master speed', old, _b(site, c))
    # blends into and out of slow motion: step x master speed (s2)
    what = 'slow motion blend: step x master speed'
    p.put(0xdd8e0, what, _ldr_s(1, 0, 0x4c), _ldr_s(3, 0, 0x4c)); p.put(0xdd8ec, what, 0x1e212800, _fmadd(0, 0, 2, 3))
    for b in (0xdd954, 0xdd9c0):
        p.put(b, what, 0x1e2e1002, 0x1e2e1003); p.put(b + 0x10, what, 0x1e222020, 0x1e232020)
        p.put(b + 0x18, what, _ldr_s(2, 0, 0x10), _ldr_s(3, 0, 0x10)); p.put(b + 0x1c, what, 0x1e222821, _fmadd(1, 1, 2, 3))
    stub = {}
    for site, reg in FIXED:
        if reg not in stub:
            stub[reg] = p.at
            p.code('the master speed as a float', [_adrp(reg, p.at, MASTER), _ldr_x(reg, reg, MASTER & 0xfff), _ldr_w(reg, reg, 0), RET])
        p.put(site, 'fixed 1.0 -> master speed', 0x32091be0 | reg, _bl(site, stub[reg]))


def _steps(p):
    """Each place calls a small helper, shared by every place with the same instruction. That needs lr, x16, x17 and s31 to
    be free there (checked by following the code from each place). Where lr is in use the helper goes back by x17 (LEAF_)."""
    shared = {}
    def fix(site, old, key, what, body, leaf=False, way=None):
        """body(c, r): the words of the helper at c, r its first scratch register"""
        r = 9 if site in WITH_X9 else 16
        key += (r, leaf)
        if key not in shared:
            shared[key] = p.at
            w = body(p.at, r)
            p.code(what, w + [way(p.at + 4 * len(w)) if way else 0xd61f0220 if leaf else RET])          # br x17
        if leaf:
            c, back = p.at, site + 4
            p.code('the way back', [_adrp(17, c, back), 0x91000231 | ((back & 0xfff) << 10), _b(c + 8, shared[key])])
            p.put(site, what, old, _b(site, c))
        else:
            p.put(site, what, old, _bl(site, shared[key]))
    leaves = {row[0] for row in LEAF_TIMERS + LEAF_COUNTDOWNS + COUNTUPS[:1]}
    more = tuple((site, word, field) for (word, field), sites in MORE_STEPS.items() for site in sites)
    for site, old, field in FRACTIONS + TIMERS + STEPS + LEAF_TIMERS + more:
        d, n, m, sub = old & 31, (old >> 5) & 31, (old >> 16) & 31, (old >> 12) & 1
        step = m if field == n else n
        fix(site, old, (old, field), 'per-frame step x master speed', lambda c, r: [
            _adrp(r, c, STEP), _ldr_s(31, r, STEP & 0xfff),
            (0x1f008000 if sub else 0x1f000000) | (31 << 16) | (field << 10) | (step << 5) | d], site in leaves)
    for (word, field), sites in MOVES.items():                                              # the same for four floats
        d, n, m = word & 31, (word >> 5) & 31, (word >> 16) & 31
        step = m if field == n else n
        for site in sites:
            fix(site, word, (word, field), 'per-frame move x master speed', lambda c, r: [
                _adrp(r, c, STEP), _ldr_s(31, r, STEP & 0xfff), 0x4f9f901f | (step << 5),       # fmul v31.4s, step, v31.s[0]
                0x4e20d400 | (31 << 16) | (field << 5) | d])
    root = {}
    for word, sites in DAMPED.items():
        k = word & 31
        if k not in root:
            root[k] = p.at
            p.code('per-frame damping: its root at half speed', [
                _adrp(16, p.at, STEP), _ldr_w(16, 16, STEP & 0xfff), _tbnz(16, 23, 2), 0x1e21c000 | (k << 5) | k, RET])    # fsqrt
        for site in sites:
            fix(site, word, (word,), 'per-frame damping: its root at half speed', lambda c, r: [word], way=lambda c: _b(c, root[k]))
    def odd(c):
        """x16 = 1 on the frames a count goes on: all of them at speed 1.0 or inside a gate, else every second one"""
        return [_adrp(16, c, STEP), _ldr_w(16, 16, STEP & 0xfff), 0xd3575e10,                 # ubfx x16, x16, #23, #1
                0x35000000 | (4 << 5) | 16, _adrp(16, c + 16, FRAMES), _ldr_x(16, 16, FRAMES & 0xfff), _ldr_w(16, 16, 4), 0x12000210]
    shared_odd = p.at
    p.code('per-frame count: is it a frame to count', odd(shared_odd) + [0xd61f0220])        # br x17
    def count(site, c):
        """the shared words, or a copy of them where x17 is the way back"""
        return odd(c) if site in leaves else [0x10000051, _b(c + 4, shared_odd)]              # adr x17, #8
    for site, old in COUNTDOWNS + LEAF_COUNTDOWNS:
        d, n = old & 31, (old >> 5) & 31                                                    # at 0 it always goes on to "over"
        fix(site, old, (d, n), 'per-frame count: on every second frame', lambda c, r: count(site, c) + [
            0x7100001f | (n << 5), 0x1a9f1610, 0x6b100000 | (n << 5) | d], site in leaves)     # 1 when the count is at 0
    for site, old in COUNTUPS:
        d, n = old & 31, (old >> 5) & 31
        fix(site, old, (d, n, 'up'), 'per-frame count: on every second frame', lambda c, r: count(site, c) + [
            0x0b100000 | (n << 5) | d], site in leaves)

def _controller(p):
    """Takes the speed the host wants; reads the controller on the frames the gated subsystems run on; on the others keeps
    what is held and clears pressed / released / repeat, so all code sees a press once. Never two frames without a reading
    (bit 0 of the speed)."""
    c, w = p.at, []
    w += [_adrp(8, c, SPEED), _ldr_w(11, 8, SPEED & 0xfff), _ldr_w(9, 8, WANT & 0xfff), 0x7100013f, 0x1a890169, 0x121f7929]      # wanted, or as it is when 0; bit 0 off
    w += [_adrp(12, c + 4 * len(w), STEP), _str_w(9, 12, STEP & 0xfff)]
    read = 49                                                                             # where the reading starts below
    w.append(_tbnz(9, 23, read - len(w)))
    w += [_adrp(10, c + 4 * len(w), FRAMES), _ldr_x(10, 10, FRAMES & 0xfff), _ldr_w(10, 10, 0)]
    w.append(_tbnz(10, 0, read - len(w))); w.append(_tbnz(11, 0, read - len(w)))
    w += [0x32000129, _str_w(9, 8, SPEED & 0xfff)]
    for slot, n in ((0x104e8e8, 5), (0x1050f80, 5), (0x1056df8, 5), (0x10515b0, 1)):       # the pads and their copies
        w += [_adrp(12, c + 4 * len(w), slot), _ldr_x(12, 12, slot & 0xfff), 0x52800000 | (n << 5) | 13,
              0x2900fd9f, _str_w(31, 12, 0xc), 0x9100018c | (0x290 << 10), 0x710005ad, 0x54000001 | ((-4 & 0x7ffff) << 5)]
    w.append(RET); assert len(w) == read
    w += [_str_w(9, 8, SPEED & 0xfff), _b(c + 4 * (len(w) + 1), 0x8a8084)]
    p.code('controller at 120 fps', w); p.put(0xd7108, 'controller reading', _bl(0xd7108, 0x8a8084), _bl(0xd7108, c))


def _camera(p):
    """The camera is a job of its own (0x1258, once a frame) and turned twice as fast at 120. Here it is worked out on every
    second frame, with its own speed at 1.0, and the view shown is half way between the last two results, then the last
    one: right speed, and it still moves 120 times a second. A jump (a cut) is shown at once. Cutscene cameras (+0x2e0) and
    a master speed of 1.0 go the original way."""
    EYE = 0x1b0
    ldp_q = lambda a, b, n, off: 0xad400000 | ((off >> 4) << 15) | (b << 10) | (n << 5) | a
    stp_q = lambda a, b, n, off: 0xad000000 | ((off >> 4) << 15) | (b << 10) | (n << 5) | a
    add_i = lambda d, n, v: 0x91000000 | (v << 10) | (n << 5) | d
    w, fix, label = [], [], {}
    at = lambda: p.at + 4 * len(w)
    def jump(op, to): fix.append((len(w), op, to)); w.append(0)
    def page(): w.append(_adrp(8, at(), CAMERA)); w.append(add_i(8, 8, CAMERA & 0xfff))
    def call(to): w.append(_bl(at(), to))
    w += [0xa9bf7bf3, 0xaa0003f3]; page()                                                  # stp x19, x30, [sp, #-16]! ; mov x19, x0
    w.append(_ldr_x(12, 19, 0x1470)); jump(0xb400000c, 'pads')                             # the player, and what it saw pressed:
    w += [0x52800000 | (0x65e4 << 5) | 13, 0x72a00000 | (9 << 5) | 13, 0xb8606800 | (13 << 16) | (12 << 5) | 12,
          _ldr_w(11, 8, 4), 0x2a0c016b, _str_w(11, 8, 4)]; label['pads'] = len(w)          #   kept until the camera next runs
    w.append(_ldr_w(9, 8, 0)); jump(0x34000009, 'clean')                                   # the view shown last was a blend:
    w += [ldp_q(0, 1, 19, EYE), ldp_q(2, 3, 8, 48), 0x6ea08c42, 0x6ea18c63, 0x4e231c42, 0x6eb1a842, 0x1e26004a]           #   still the one we left?
    jump(0x3400000a, 'clean')                                                              #   no: the game placed the camera, keep that
    w += [ldp_q(0, 1, 8, 16), stp_q(0, 1, 19, EYE)]; label['clean'] = len(w)               #   yes: the true one goes back in
    w.append(_str_w(31, 8, 0))
    w += [_adrp(10, at(), SPEED), _ldr_w(10, 10, SPEED & 0xfff)]; jump(0x37000000 | (23 << 19) | 10, 'original')
    w.append(_ldr_x(10, 19, 0x2e0)); jump(0xb500000a, 'original')
    jump(0x34000009, 'work')
    w.append(_adrp(10, at(), FRAMES)); w += [_ldr_x(10, 10, FRAMES & 0xfff), _ldr_w(10, 10, 0)]; jump((0x37000000 if CAMERA_ODD else 0x36000000) | 10, 'work')
    for to, frm in ((0x280, 0x200), (0x170, 0xb0)):                                        # second frame: keep the last matrices, as 0x1258 does
        w += [add_i(0, 19, to), add_i(1, 19, frm), 0x52800802]; call(0x9e08e8)             # memcpy, 0x40 bytes
    jump(0x14000000, 'view')
    label['work'] = len(w)
    w += [ldp_q(0, 1, 19, EYE), stp_q(0, 1, 8, 48), 0x52800029, _str_w(9, 8, 0), 0xaa1303e0]; call(0x1258); page(); w.append(_str_w(31, 8, 4))
    w += [ldp_q(0, 1, 19, EYE), stp_q(0, 1, 8, 16), ldp_q(2, 3, 8, 48),
          0x4ea0d444, 0x4ea1d465, 0x6e24dc84, 0x4e25cca4, 0x6e24d484, 0x7e30d884,          # |moved|^2 of both points
          0x1e221005]; w.append(0x1e252080)                                                # fmov s5, #4 ; fcmp s4, s5
    w.append(stp_q(0, 1, 8, 48)); jump(0x5400000c, 'done')
    w += [0x4e22d400, 0x4e23d421, 0x4f03f402, 0x6e22dc00, 0x6e22dc21, stp_q(0, 1, 19, EYE), stp_q(0, 1, 8, 48)]    # the mean
    label['view'] = len(w)
    w += [0xaa1303e0, _ldr_x(8, 19, 0), _ldr_x(8, 8, 0x28), BLR_X8]
    label['done'] = len(w)
    w += [0xa8c17bf3, RET]
    label['original'] = len(w)
    w += [_str_w(31, 8, 4), 0xaa1303e0, 0xa8c17bf3]; w.append(_b(at(), 0x1258))
    for i, op, to in fix:
        n = label[to] - i
        w[i] = op | (n & 0x3ffffff) if op == 0x14000000 else op | ((n & 0x3fff) << 5) if op >> 25 == 0x1b else op | ((n & 0x7ffff) << 5)
    c = p.code('camera on every second frame, half way in between', w)
    p.put(0x176c, 'camera update', _bl(0x176c, 0x1258), _bl(0x176c, c))
    c = p.at
    p.code("camera's own speed", [_adrp(16, c, CAMERA), _ldr_w(16, 16, CAMERA & 0xfff), _ldr_w(9, 9, 0), 0x34000050, 0x52a7f009, RET])
    p.put(0x12d4, 'camera reads the master speed', _ldr_w(9, 9, 0), _bl(0x12d4, c))
    c = p.at
    p.code("camera's presses", [0xf81f0ffe, _bl(c + 4, 0x6e30), _adrp(8, c + 8, CAMERA), _ldr_w(9, 8, (CAMERA & 0xfff) + 4),
                                _ldr_w(10, 20, 4), 0x2a090149, _str_w(9, 20, 4), 0xf84107fe, RET])
    p.put(0x3dec, "camera copies the player's pad", _bl(0x3dec, 0x6e30), _bl(0x3dec, c))


def table():
    """{offset: (what, original bytes, {'120': new bytes})}, as in the recipes' other patch tables."""
    p = _Patch()
    p.put(0x63b18, 'start-up no longer sets the speed to 1.0', 0xbd000108, NOP)
    _gates(p); _speeds(p); _steps(p); _controller(p); _camera(p)
    p.put(WANT, 'the speed the host wants', 0, 0x3f800000)
    h = lambda w: struct.pack('<I', w).hex()
    return {o: (what, h(old), {'120': h(new)}) for o, (what, old, new) in p.words.items()}


FPS = table()
