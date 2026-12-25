"""Bayonetta 1.0.0 (010076F0049A2000): 120 fps at the right speed.

The game counts frames: at 120 fps everything ran twice as fast. It has one master speed (the float at `main+0xf00360`,
1.0) that characters, effects, slow motion and the mission clock are multiplied by, and that nothing ever changes. At
0.5 those run right at 120. Everything else is made to follow it here:

  - whole subsystems that ignore it (camera, particles, HUD, stage scripts and so on) run on every second frame: GATED
  - objects that hand the player a fixed 1.0 hand over the master speed: FIXED
  - blends into and out of slow motion scale their fixed step
  - single per-frame steps seen running on every frame: half a step (FRACTIONS), or a count on every second (COUNTDOWNS)
  - the camera is worked out on every second frame and shown half way in between on the others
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
CAMERA = 0x47de400                    # unused memory behind the game's own: 1 while a blend is shown, true eye and look-at, what is shown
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
    c = p.at
    check = p.code('gate: the shared check', [
        _adrp(17, c, SPEED), _ldr_w(17, 17, SPEED & 0xfff), _tbnz(17, 23, 6),                  # speed 1.0: always run
        _adrp(17, c + 12, FRAMES), _ldr_x(17, 17, FRAMES & 0xfff), _ldr_w(17, 17, 0), _tbz(17, 0, 2), RET, 0xd61f0200])    # br x16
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
