"""The Legend of Zelda: Tears of the Kingdom 1.4.3 (0100F2C0115B6000): sun shadow size.

The world's sun shadow is four maps (near to far) of 16-bit depth. `main+0xb74508` fills a table of nine sizes for each of two
modes; the pass dump shows 800, the fourth entry of the first row, when docked. The last three of a row are 3072.

Seen live in the field at 1440p on an M2 Pro: GPU 10.9 ms a frame at 800, 11.2 at 2048, 12.1 at 4096.
Offsets and words only: no game code or data here.
"""
SIZES = (66861084, 66860288, 66860376, 66860448)

SHADOW = {
    0xb74548: ('docked sun shadow map size (movk x10, #size, lsl #16)', '0a64a0f2', {'2048': '0a00a1f2', '4096': '0a00a2f2'}),
}

# Extra room in the pools: four maps of 2 bytes a pixel
_MB = 1 << 20
POOL_HEADROOM = {'2048': {'dyn_tex': 32 * _MB}, '4096': {'dyn_tex': 128 * _MB}}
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
    if len(data) not in SIZES: problems.append(f'file is {len(data)} bytes, expected one of {SIZES}')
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
