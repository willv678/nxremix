"""The Legend of Zelda: Breath of the Wild 1.9.0 (01007EF00011E000): sun shadow size.

The game's shadow manager is set up at `main+0x124ee94` with a table of map sizes, {480, 720, 720, 896}; docked it takes
the last one, for three maps (near, middle, far) of 16-bit depth. The word below is that last entry. `main+0x124f264` hands
the size to agl for both views.

Seen live (Great Plateau, 1440p, M2 Pro): GPU 11.0 ms a frame at 896, 11.1 at 2048 and 11.8 at 4096.
Offsets and words only: no game code or data here.
"""
SIZE = 32659460

SHADOW = {
    0x124ef04: ('docked sun shadow map size (movk x8, #size, lsl #48)', '0870e0f2', {'2048': '0800e1f2', '4096': '0800e2f2'}),
}

# Extra room in the pools, as in recipes/super-mario-odyssey/shadow_patches.py: three maps of 2 bytes a pixel
_MB = 1 << 20
POOL_HEADROOM = {
    '2048': {'dyn_tex': 32 * _MB, 'root_heap': 0, 'os_heap': 0},
    '4096': {'dyn_tex': 112 * _MB, 'root_heap': 0, 'os_heap': 0},
}
GROUPS = {'shadow': SHADOW}


def word(data, off, stock): return data[off:off + len(stock) // 2].hex()


def state(data, table):
    """→ {offset: 'stock' | <choice> | None (unknown bytes)}. With no sites yet the map reads as stock."""
    if not table: return {'no sites yet': 'stock'}
    out = {}
    for off, (_, stock, choices) in table.items():
        w = word(data, off, stock)
        out[off] = 'stock' if w == stock else next((c for c, v in choices.items() if v == w), None)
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
