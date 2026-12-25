"""Bayonetta 1.0.0 (010076F0049A2000): 120 fps at the right speed.

The game counts frames: at 120 fps everything ran twice as fast. It has one master speed (the float at `main+0xf00360`,
1.0) that characters, effects, slow motion and the mission clock are multiplied by, and that nothing ever changes. At
0.5 those run right at 120. Everything else is made to follow it here:

  - whole subsystems that ignore it (camera, particles, HUD, stage scripts and so on) run on every second frame: GATED
  - objects that hand the player a fixed 1.0 hand over the master speed: FIXED
  - blends into and out of slow motion scale their fixed step
  - single per-frame steps seen running on every frame: half a step (FRACTIONS), or a count on every second (COUNTDOWNS)
  - the controller is read on the frames those subsystems run on, so no press is lost between them

At a master speed of 1.0 every one of these does what the original does, so one file serves 60 and 120. The host writes
the speed it wants for each frame at `main+0xf00364` (nxnative dm/host/hle_fpslock.c) and the game takes it at the start
of its frame: 0.5 at 120 fps; 1.0 at 60, when a scene is too heavy, and for one frame to catch up after a late one.

Offsets, our own code, and the original words needed to put the file back: no other game code here.
"""
import struct

SPEED, WANT = 0xf00360, 0xf00364      # the master speed, and the one the host wants next (0 in the original)
CODE, CODE_END = 0x9e16a0, 0x9e1698 + 603 * 4                 # unused space at the end of the text
FRAMES = 0x104fc98                    # GOT slot of the frame counters: +0 in a level, +4 since the start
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

# field += or -= a constant, once a frame (place, original word, the register with the field)
FRACTIONS = (
    (0x26768, 0x1e292802, 0), (0x28c74, 0x1e202820, 0), (0xdab24, 0x1e212800, 0), (0x14dd20, 0x1e212800, 0),
    (0x14dd74, 0x1e212800, 0), (0x2ee2c4, 0x1e202840, 0), (0x475240, 0x1e202840, 0), (0x4753bc, 0x1e212800, 0),
    (0x4a28f4, 0x1e203820, 1), (0x4b5604, 0x1e202820, 1), (0x4beb68, 0x1e202820, 1), (0x5cce84, 0x1e212800, 0),
    (0x5ce7f4, 0x1e212800, 0), (0x5dec2c, 0x1e212800, 0), (0x615384, 0x1e212841, 2), (0x616b24, 0x1e212800, 0),
    (0x636e94, 0x1e212800, 0), (0x61537c, 0x1e222800, 0),
)

# counter -= 1, once a frame (place, original word). 0x8e1438 is not here on purpose: with it, + no longer skips the opening
COUNTDOWNS = (
    (0x2f80c, 0x71000508), (0x30d88, 0x71000529), (0x30dbc, 0x71000508), (0x51cb0, 0x71000508), (0xd5bc4, 0x71000669),
    (0x1b7e58, 0x71000508), (0x1ba5c8, 0x71000529), (0x1bc820, 0x71000508), (0x2045fc, 0x71000508), (0x225570, 0x71000508),
    (0x4dd83c, 0x71000508), (0x4e222c, 0x71000508), (0x4e4768, 0x71000508), (0x5da6dc, 0x71000529), (0x5daa60, 0x71000529),
    (0x5daa88, 0x7100054a), (0x5dbb00, 0x71000508), (0x5dbb1c, 0x71000508), (0x5dbc40, 0x71000529), (0x8c2eb8, 0x71000508),
    (0x8c310c, 0x71000508), (0x8d1a7c, 0x71000508),
)


def _bl(at, to, op=0x94000000): return op | (((to - at) >> 2) & 0x3ffffff)
def _b(at, to): return _bl(at, to, 0x14000000)
def _adrp(reg, at, to):
    page = (to >> 12) - (at >> 12)
    return 0x90000000 | ((page & 3) << 29) | (((page >> 2) & 0x7ffff) << 5) | reg
def _ldr_x(t, n, off): return 0xf9400000 | ((off >> 3) << 10) | (n << 5) | t
def _ldr_w(t, n, off): return 0xb9400000 | ((off >> 2) << 10) | (n << 5) | t
def _str_w(t, n, off): return 0xb9000000 | ((off >> 2) << 10) | (n << 5) | t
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
        assert self.at < CODE_END
        return start


def _gates(p):
    for target, sites in [*GATED, (None, SCRIPTS)]:
        c = p.at
        p.code(f'gate for {target:#x}' if target else 'gate for the stage scripts', [
            _adrp(16, c, SPEED), _ldr_w(16, 16, SPEED & 0xfff), _tbnz(16, 23, 6),              # speed 1.0: always run
            _adrp(16, c + 12, FRAMES), _ldr_x(16, 16, FRAMES & 0xfff), _ldr_w(16, 16, 0), _tbz(16, 0, 2), RET,
            _b(c + 32, target) if target else BR_X8])
        for s in sites: p.put(s, 'once-a-frame call -> its gate', _bl(s, target) if target else BLR_X8, _bl(s, c))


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
    for site, old, field in FRACTIONS:
        d, n, m, sub = old & 31, (old >> 5) & 31, (old >> 16) & 31, (old >> 12) & 1
        step, c = (m if field == n else n), p.at
        p.code('step x master speed', [_adrp(16, c, SPEED), _ldr_s(31, 16, SPEED & 0xfff),
                                       (0x1f008000 if sub else 0x1f000000) | (31 << 16) | (field << 10) | (step << 5) | d, _b(c + 12, site + 4)])
        p.put(site, 'per-frame step', old, _b(site, c))
    for site, old in COUNTDOWNS:
        d, n, c = old & 31, (old >> 5) & 31, p.at
        p.code('count on every second frame', [
            _adrp(16, c, FRAMES), _ldr_x(16, 16, FRAMES & 0xfff), _ldr_w(16, 16, 4), _adrp(17, c + 12, SPEED), _ldr_w(17, 17, SPEED & 0xfff),
            0x2a400000 | (17 << 16) | (23 << 10) | (16 << 5) | 16, 0x12000000 | (16 << 5) | 16,          # speed 1.0, or an odd frame
            0x7100001f | (n << 5), 0x1a9f1400 | (16 << 5) | 16, 0x6b000000 | (16 << 16) | (n << 5) | d, _b(c + 40, site + 4)])
        p.put(site, 'per-frame count', old, _b(site, c))


def _controller(p):
    """Takes the speed the host wants; reads the controller on the frames the gated subsystems run on; on the others keeps
    what is held and clears pressed / released / repeat, so all code sees a press once. Never two frames without a reading
    (bit 0 of the speed)."""
    c, w = p.at, []
    w += [_adrp(8, c, SPEED), _ldr_w(11, 8, SPEED & 0xfff), _ldr_w(9, 8, WANT & 0xfff), 0x7100013f, 0x1a890169, 0x121f7929]      # wanted, or as it is when 0; bit 0 off
    read = 47                                                                             # where the reading starts below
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


def table():
    """{offset: (what, original bytes, {'120': new bytes})}, as in the recipes' other patch tables."""
    p = _Patch()
    p.put(0x63b18, 'start-up no longer sets the speed to 1.0', 0xbd000108, NOP)
    _gates(p); _speeds(p); _steps(p); _controller(p)
    p.put(WANT, 'the speed the host wants', 0, 0x3f800000)
    h = lambda w: struct.pack('<I', w).hex()
    return {o: (what, h(old), {'120': h(new)}) for o, (what, old, new) in p.words.items()}


FPS = table()
