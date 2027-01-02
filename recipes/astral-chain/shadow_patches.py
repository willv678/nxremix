"""ASTRAL CHAIN (01007300020FA000): shadow-map size table. DRAFT written by tools/nxremix_init.py: no site is confirmed yet.

Same interface as recipes/fire-emblem-three-houses/patch_binary.py (GROUPS, state, plan), which is what
tools/nxremix.py calls. Fill SHADOW from the `shadow` rows of res_candidates.tsv once a site is confirmed:
  offset: (what, stock bytes as hex, {'2048': bytes as hex, '4096': ...})
and add the sizes to game.json `shadows.sizes`. A shadow map is rarely one word: FE3H needed the target
size, a second fixed object and the caster's scissor rectangle (docs/phase1.md).
"""
SIZE = (14678748,)       # another nxnative makes a file of another size: add it here

SHADOW = {}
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
    if len(data) not in SIZE: problems.append(f'file is {len(data)} bytes, expected {SIZE}')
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
