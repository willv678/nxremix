"""The Legend of Zelda: Breath of the Wild 1.9.0 (01007EF00011E000): sun shadow size and draw distance.

The game's shadow manager is set up at `main+0x124ee94` with a table of map sizes, {480, 720, 720, 896}; docked it takes
the last one, for three maps (near, middle, far) of 16-bit depth. The word below is that last entry. `main+0x124f264` hands
the size to agl for both views.

Seen live (Great Plateau, 1440p, M2 Pro): GPU 11.0 ms a frame at 896, 11.1 at 2048 and 11.8 at 4096.
Offsets and words only: no game code or data here.
"""
SIZE = 32659460

SHADOW = {
    0x124ef04: ('docked sun shadow map size (movk x8, #size, lsl #48)', '0870e0f2', {'2048': '0800e1f2', '4096': '0800e2f2'}),
    0x124f034: ('outdoor sun shadow distance, 120 -> 240 (mov w11, #0x42f00000)', '0b5ea852', {'2048': '0b6ea852', '4096': '0b6ea852'}),
}

# How far away people, animals, enemies and items appear. `ksys::act` works it out at main+0x10b0f70: the actor's own
# `traverseDist` when it has one, else a size table (0x1724c74, 0x1724cec). The far trees, hills and buildings are other
# models and are always there. Loading a save puts every actor in one of two lists of 512 with no check for a full list:
# stock fills 326 to 332 and `far` 366 to 411 (four saves on the Great Plateau). Twice the distance reached 533, and
# crashed at main+0x151a358 before the lists were made larger. They are the last members of their object, so the object
# grows and they move behind it.
DRAW = {
    0x10b1060: ("calcTraverseDist's factor: movi d0, #0 -> fmov s0, #1.5", '00e4002f', {'far': '00102f1e'}),
    0x10b1064: ('the stored traverseDist x 1.5: fadd s0, s8, s0 -> fmul s0, s8, s0', '0029201e', {'far': '0009201e'}),
    0x1518550: ('the object that ends with the two actor lists: 0x21a0 -> 0x7000 bytes', '00348452', {'far': '00008e52'}),
    0x1518624: ('first list: storage at +0x3000 (add x21, x19, #3, lsl #12)', '75420691', {'far': '750e4091'}),
    0x1518644: ('first list: 512 -> 1024 entries', '01408052', {'far': '01808052'}),
    0x1518654: ('second list: 512 -> 1024 entries', '01408052', {'far': '01808052'}),
    0x1518660: ('second list: storage at +0x5000', '08348252', {'far': '08008a52'}),
}

# How thick the grass stays. Every tuft carries a number from 0 to 1; the terrain code multiplies it by 1000 and leaves the
# tuft out when the result is over a limit that falls with distance. Half the factor keeps more of them. Seen live in one
# field: 4000 leaves it almost bare, 500 is fuller than the original, 100 is lush but grass further out goes missing.
# The lead (a constant of 1000 in the Wii U version) is from Cemu's community graphic packs, CC0.
GRASS = {
    0x1496bb8: ('grass thinning, 1000 -> 500 (mov w3, #0x447a0000)', '438fa852', {'far': '437fa852'}),
    0x1497084: ('grass thinning, 1000 -> 500 (mov w3, #0x447a0000)', '438fa852', {'far': '437fa852'}),
    0x14984e4: ('grass thinning, 1000 -> 500 (mov w8, #0x447a0000)', '488fa852', {'far': '487fa852'}),
    0x1498fa4: ('grass thinning, 1000 -> 500 (mov w11, #0x447a0000)', '4b8fa852', {'far': '4b7fa852'}),
    0x1499d6c: ('grass thinning, 1000 -> 500 (mov w16, #0x447a0000)', '508fa852', {'far': '507fa852'}),
    0x1499f48: ('grass thinning, 1000 -> 500 (mov w16, #0x447a0000)', '508fa852', {'far': '507fa852'}),
    # two rows of six floats at 0x1728fc8, one for each kind of grass: the third is where it starts, the fifth where it ends
    0x1728fd8: ('near grass ends at, 50.8 -> 90 m', '33334b42', {'far': '0000b442'}),
    0x1728fdc: ('near grass fades out over, 20 -> 30 m', '0000a041', {'far': '0000f041'}),
    0x1728ff0: ('far grass ends at, 120 -> 200 m', '0000f042', {'far': '00004843'}),
    0x1728ff4: ('far grass fades out over, 24 -> 40 m', '0000c041', {'far': '00002042'}),
}

# Extra room in the pools, as in recipes/super-mario-odyssey/shadow_patches.py: three maps of 2 bytes a pixel
_MB = 1 << 20
POOL_HEADROOM = {
    '2048': {'dyn_tex': 32 * _MB, 'root_heap': 0, 'os_heap': 0},
    '4096': {'dyn_tex': 112 * _MB, 'root_heap': 0, 'os_heap': 0},
}
GROUPS = {'shadow': SHADOW, 'draw': DRAW, 'grass': GRASS}


def word(data, off, stock): return data[off:off + len(stock) // 2].hex()


def state(data, table):
    """→ {offset: 'stock' | <choice> | None (unknown bytes)}. With no sites yet the map reads as stock."""
    if not table: return {'no sites yet': 'stock'}
    out = {}
    held = {off: {c for c, v in {'stock': stock, **choices}.items() if v == word(data, off, stock)} for off, (_, stock, choices) in table.items()}
    both = set.intersection(*held.values())             # two choices can share a word: the choice all sites agree on is the one
    for off, fits in held.items():
        out[off] = next((c for c in fits if c in both), None) or next(iter(sorted(fits)), None)
    return out


def plan(data, wanted):
    """wanted: {group: choice or 'stock'} → ([(offset, new bytes)], [problems]). Nothing is written here."""
    writes, problems = [], []
    if len(data) != SIZE: problems.append(f'file is {len(data)} bytes, expected {SIZE}')
    for group, choice in wanted.items():
        table = GROUPS[group]
        if not table and choice != 'stock': problems.append('no shadow-map site is confirmed for this game yet (shadow_patches.py)'); continue
        for off, st in state(data, table).items() if table else ():
            what, stock, choices = table[off]
            if st is None: problems.append(f'{off:#x} ({what}): unknown bytes {word(data, off, stock)}, expected {stock}'); continue
            new = stock if choice == 'stock' else choices.get(choice)
            if new is None: problems.append(f'{off:#x}: no `{choice}` word in group {group}'); continue
            if word(data, off, stock) != new: writes.append((off, bytes.fromhex(new)))
    return writes, problems
