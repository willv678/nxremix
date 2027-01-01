#!/usr/bin/env python3
"""Find candidate patch sites in a game's AArch64 code: render sizes, shadow-map sizes, memory pools, draw distances.

  python3 -m core.scanner.binary_probe <main or main.patched.bin> [--json out.json] [--tsv out.tsv]
      [--base WxH]... [--known <table.tsv>]... [--known-profile <recipe profile.py>] [--max 400]

The file is read and never written. It can be a decompressed `main` or nxnative's rewritten
`main.patched.bin` (which keeps data and these instructions at the same offsets).

What it looks for
  res      a render size, as any of the forms a compiler emits for a constant width and height:
             data pair      two 32-bit ints W, H (H at +4, or in a parallel array up to 0x40 bytes on)
             float pair     the same as two 32-bit floats
             mov pair       mov wA,#W and mov wB,#H within a few instructions (movz or the orr form)
             packed pair    mov xD,#W then movk xD,#H,lsl #32 (a {w, h} struct in one register)
           for 1920x1080, 1280x720, 1600x900, 1440x810 and (Switch 2) 2560x1440, 3840x2160,
           1024x576, 2048x1152, 960x540. --base adds a size.
  shadow   a square render-target size: mov xD,#(N << 32), or mov wD,#N inside a table of sizes or
           beside a second register given the same N (a square extent), for N in 512..8192; and
           32-bit data rectangles {1, 1, N-2, N-2} (the caster scissor). Scored up when it sits
           next to a render-size site
  pools    a memory size literal: mov wD,#imm16,lsl #16 of 64 MB or more on a 1 MB boundary, scored
           by neighbours of the same kind (pools are created together), and 64-bit data sizes of
           256 MB to 16 GB on a 2 MB boundary
  cull     what limits how far away things are drawn (core/scanner/cull_probe.py): distance tables that code
           indexes, functions named after a draw or detail distance, and code that loads such a name

Each candidate has an offset, a kind (as core/res_scaler/patcher.py names site kinds: u32, mov32,
pair_lo, pair_hi, size32, u64), the stock word, what it decodes to, and a score in 0..1. A
candidate is a place to look, not a patch: a size that appears in a table may be a UI design size
that must not change (FE3H's 2D layer divides by one). The report is a draft `res_patches` list in
score order, to be confirmed one at a time on a clone (core/res_scaler applies them all-or-nothing).

--known / --known-profile compare the candidates against sites that are already confirmed (a
patch table as core/patch_table.py reads it, or a recipe's res_scaler profile) and print recall.
"""
import argparse, importlib.util, json, struct, sys
from collections import defaultdict
from pathlib import Path

if __package__ in (None, ''): sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from core.res_scaler import arm64                                   # noqa: E402
from core.scanner import cull_probe                                # noqa: E402

RESOLUTIONS = ((1920, 1080), (1280, 720), (1600, 900), (1440, 810), (2560, 1440), (3840, 2160), (1024, 576), (2048, 1152), (960, 540))
SQUARES = (512, 768, 1024, 2048, 4096, 8192)
SMALL_SQUARES = (16, 32, 64, 128, 256, 512, 768, 1024, 2048, 4096)
MB = 1 << 20
PAIR_WINDOW = 8              # instructions between the two halves of a mov pair
PARALLEL_GAP = 0x40          # bytes between W and H when they sit in parallel arrays
POOL_MIN, POOL_NEAR = 64 * MB, 64            # bytes; instructions


def words(data):
    n = len(data) // 4
    return struct.unpack_from(f'<{n}I', data, 0)


def mov_value(word):
    """→ (rd, value, is 64-bit, form) for an instruction that loads a constant into a register, or None."""
    m = arm64.decode_mov_wide(word)
    if m and m[0] == 'movz': return m[2], m[3] << (16 * m[4]), bool(m[1]), 'movz'
    o = arm64.decode_orr_imm(word)
    if o: return o[1], o[2], bool(o[0]), 'orr'
    return None


def movk_field(word):
    """→ (rd, imm16, hw, is 64-bit) for a movk, or None."""
    m = arm64.decode_mov_wide(word)
    return (m[2], m[3], m[4], bool(m[1])) if m and m[0] == 'movk' else None


class Candidate(dict):
    def __init__(self, group, offset, kind, stock, value, form, score, note, partner=None):
        super().__init__(group=group, offset=offset, kind=kind, stock=stock, value=value, form=form, score=round(score, 3), note=note)
        if partner is not None: self['partner'] = partner


def find_res(data, ws, resolutions=RESOLUTIONS):
    """Render-size candidates → [Candidate]."""
    out = []
    by_w = {w: h for w, h in resolutions}
    widths, heights = set(by_w), {h for _, h in resolutions}
    fl = {struct.unpack('<I', struct.pack('<f', float(v)))[0]: v for v in widths | heights}
    loads = {}                                       # word index → (rd, value, is64, form) for loads of a width or a height
    for i, wd in enumerate(ws):
        # data: ints
        if wd in widths:
            h = by_w[wd]
            if i + 1 < len(ws) and ws[i + 1] == h:
                out.append(Candidate('res', i * 4, 'u32', wd, wd, 'data pair', 0.9, f'{wd}x{h}: width, height at +4', (i + 1) * 4))
                out.append(Candidate('res', (i + 1) * 4, 'u32', h, h, 'data pair', 0.9, f'{wd}x{h}: height, width at -4', i * 4))
            else:
                # parallel arrays (all widths, then all heights): the right gap is the one neighbouring entries share
                best = None
                for gap in range(2, PARALLEL_GAP // 4 + 1):
                    if i + gap < len(ws) and ws[i + gap] == h:
                        run = sum(1 for d in (-2, -1, 1, 2) if 0 <= i + d and i + d + gap < len(ws) and ws[i + d] in widths and ws[i + d + gap] == by_w[ws[i + d]])
                        if best is None or run > best[1]: best = (gap, run)
                if best:
                    gap, run = best
                    score = 0.75 if run else 0.45
                    out.append(Candidate('res', i * 4, 'u32', wd, wd, 'parallel arrays', score, f'{wd}x{h}: width, height at +{gap * 4:#x}', (i + gap) * 4))
                    out.append(Candidate('res', (i + gap) * 4, 'u32', h, h, 'parallel arrays', score, f'{wd}x{h}: height, width at -{gap * 4:#x}', i * 4))
        # data: floats
        if wd in fl and fl[wd] in widths and i + 1 < len(ws) and ws[i + 1] in fl and fl[ws[i + 1]] == by_w[fl[wd]]:
            w = fl[wd]
            out.append(Candidate('res', i * 4, 'f32', wd, float(w), 'float pair', 0.6, f'{w}.0 x {by_w[w]}.0 as floats', (i + 1) * 4))
            out.append(Candidate('res', (i + 1) * 4, 'f32', ws[i + 1], float(by_w[w]), 'float pair', 0.6, f'{w}.0 x {by_w[w]}.0 as floats', i * 4))
        # code
        mv = mov_value(wd)
        if mv:
            rd, val, is64, form = mv
            if val in widths or val in heights or (is64 and val >> 32 == val & 0xffffffff and val & 0xffffffff in widths):
                loads[i] = mv
    for i, (rd, val, is64, form) in loads.items():
        lo = val & 0xffffffff
        # packed pair: mov xD,#W (orr with W in both halves, or movz) then movk xD,#H,lsl #32
        if is64 and lo in widths and (val >> 32 in (0, lo)):
            for j in range(i + 1, min(i + 4, len(ws))):
                k = movk_field(ws[j])
                if k and k[0] == rd and k[2] == 2 and k[3] and k[1] == by_w[lo]:
                    out.append(Candidate('res', i * 4, 'pair_lo', ws[i], lo, f'{form} x{rd}', 0.95, f'{lo}x{k[1]} packed in x{rd}: low half', j * 4))
                    out.append(Candidate('res', j * 4, 'pair_hi', ws[j], k[1], f'movk x{rd}', 0.95, f'{lo}x{k[1]} packed in x{rd}: movk #H, lsl #32', i * 4))
                    break
            continue
        # mov pair: a width and its height loaded into two registers close together
        if not is64 and val in widths:
            h = by_w[val]
            near = [j for j in range(max(0, i - PAIR_WINDOW), min(len(ws), i + PAIR_WINDOW + 1))
                    if j != i and j in loads and not loads[j][2] and loads[j][1] == h and loads[j][0] != rd]
            if near:
                j = min(near, key=lambda x: abs(x - i))
                score = 0.85 if abs(j - i) <= 2 else 0.65
                out.append(Candidate('res', i * 4, 'mov32', ws[i], val, f'{form} w{rd}', score, f'{val}x{h}: mov w{rd},#{val}; height {abs(j - i)} instruction(s) away', j * 4))
                out.append(Candidate('res', j * 4, 'mov32', ws[j], h, f'{loads[j][3]} w{loads[j][0]}', score, f'{val}x{h}: mov w{loads[j][0]},#{h}', i * 4))
    return out


def find_shadow(data, ws, sizes=SQUARES):
    """Square target size candidates → [Candidate]."""
    out, hits = [], {}
    small = set(SMALL_SQUARES)
    for i, wd in enumerate(ws):
        mv = mov_value(wd)
        if not mv: continue
        rd, val, is64, form = mv
        n = val >> 32 if is64 and val & 0xffffffff == 0 else val if val < (1 << 32) else None
        if n in small: hits[i] = (rd, n, is64 and val & 0xffffffff == 0, form)
    for i, (rd, n, high, form) in hits.items():
        if n not in sizes: continue
        near = {hits[j][1] for j in range(max(0, i - 24), min(len(ws), i + 25)) if j != i and j in hits and hits[j][2] == high}
        if high:
            score = min(0.95, 0.55 + 0.15 * len(near))
            note = f'mov x{rd},#({n} << 32): a size in the high half of a {{x, size}} pair'
        else:
            # a bare `mov w,#1024` is everywhere: keep it inside a size table, or as one half of a square extent
            # (the same size loaded into two registers by neighbouring instructions: a width and a height)
            twin = any(j in hits and not hits[j][2] and hits[j][1] == n and hits[j][0] != rd for j in (i - 2, i - 1, i + 1, i + 2))
            if len(near) < 2 and not twin: continue
            score = max(min(0.5, 0.2 + 0.08 * len(near)), 0.35 if twin else 0.0)
            note = f'mov w{rd},#{n}' + (f'; the same size goes into another register beside it ({n}x{n})' if twin else '')
        if near: note += f'; other sizes within 24 instructions: {sorted(near)}'
        out.append(Candidate('shadow', i * 4, 'mov32' if not high else 'shift32', ws[i], n, form, score, note))
    for i in range(len(ws) - 3):
        if ws[i] == 1 and ws[i + 1] == 1 and ws[i + 2] == ws[i + 3] and ws[i + 2] + 2 in sizes:
            n = ws[i + 2] + 2
            out.append(Candidate('shadow', i * 4, 'rect', ws[i + 2], n, 'data rect', 0.7, f'rectangle {{1, 1, {n - 2}, {n - 2}}}: a scissor one pixel inside a {n}x{n} target', (i + 2) * 4))
    return out


def _float_like(size):
    """True when a 32-bit pattern read as a float is an everyday value (1e-4 to 1e7 in size): more likely a float constant than a byte count."""
    f = abs(struct.unpack('<f', struct.pack('<I', size & 0xffffffff))[0])
    return 1e-4 <= f <= 1e7


def _float_use(ws, i, rd):
    """True when one of the next three instructions is `fmov sN, wRd`: the constant is a float."""
    return any(w & 0xfffffc00 == 0x1e270000 and (w >> 5) & 31 == rd for w in ws[i + 1:i + 4])


def _ascii_tag_like(size):
    """True when a 32-bit size literal with zero low half looks like a packed 2-byte ASCII tag (e.g. '03', 'PN')."""
    if (size & 0xffff) != 0:
        return False
    b2, b3 = (size >> 16) & 0xff, (size >> 24) & 0xff
    def _tag_byte(b): return (0x30 <= b <= 0x39) or (0x41 <= b <= 0x5a) or b == 0x5f
    return _tag_byte(b2) and _tag_byte(b3)


_NON_GPU_HEAP_RE = ('audio', 'sound', 'voice', 'movie', 'network', 'save', 'debug', 'font')
_GPU_HEAP_RE = ('gfx', 'gpu', 'graphic', 'render', 'draw', 'texture', 'display', 'shader', 'frame', 'shadow')


def _nearby_heap_label(data, ws, i, back=8):
    """Best-effort ASCII string loaded by an `adrp`+`add` pair within `back` instructions before `i`."""
    pages = {}
    start = max(0, i - back)
    pc_base = 0
    for j in range(start, min(len(ws), i + 2)):
        w = ws[j]
        pc = j * 4
        # ADRP: op=1, immlo[30:29], 10000, immhi[23:5], rd[4:0]
        if (w & 0x9f000000) == 0x90000000:
            immlo = (w >> 29) & 3
            immhi = (w >> 5) & 0x7ffff
            imm = (immhi << 2) | immlo
            if imm & (1 << 20):
                imm -= 1 << 21
            rd = w & 31
            pages[rd] = (pc & ~0xfff) + (imm << 12) + pc_base
        # ADD (immediate, 64-bit, shift=0): 0x91000000 | (imm12 << 10) | (rn << 5) | rd
        elif (w & 0xffc00000) == 0x91000000:
            imm12 = (w >> 10) & 0xfff
            rn = (w >> 5) & 31
            if rn in pages:
                addr = pages[rn] + imm12
                if 0 <= addr < len(data) - 3:
                    end = data.find(b'\x00', addr, min(len(data), addr + 64))
                    if end > addr + 2:
                        raw = data[addr:end]
                        if all(32 <= b < 127 for b in raw):
                            s = raw.decode('ascii')
                            if any(ch.isalpha() for ch in s):
                                return s
    return None


def near_bonus(groups, span=0x1000, bonus=0.3):
    """Raise shadow and pool code candidates that sit within `span` bytes of a strong render-size code site: the
    function that sets up render targets usually also names their fixed sizes and the pools they come from."""
    anchors = sorted(c['offset'] for c in groups['res'] if c['kind'] in ('mov32', 'pair_lo', 'pair_hi') and c['score'] >= 0.8)
    if not anchors: return
    import bisect
    for g in ('shadow', 'pools'):
        for c in groups[g]:
            if c['kind'] in ('rect', 'u64'): continue
            k = bisect.bisect_left(anchors, c['offset'])
            d = min(abs(c['offset'] - anchors[j]) for j in (k - 1, k) if 0 <= j < len(anchors))
            if d <= span:
                c['score'] = round(min(0.95, c['score'] + bonus), 3); c['note'] += f'; {d:#x} bytes from a render-size site'
                c['anchored'] = True
    # a heap that holds the pools: a size literal elsewhere, at least the sum of the anchored pools and not far above it
    pools = [c for c in groups['pools'] if c.get('anchored') and not _float_like(c['value']) and c['score'] >= 0.8]
    total = sum(c['value'] for c in pools)
    heaps = []
    if len(pools) >= 2:
        for c in groups['pools']:
            if c.get('anchored') or c['kind'] != 'size32' or _float_like(c['value']): continue
            if total <= c['value'] <= total + 1024 * MB:
                c['score'] = round(min(0.9, c['score'] + 0.35), 3); heaps.append(c['value'])
                c['note'] += f'; large enough to hold the {" + ".join(str(p["value"] // MB) for p in pools)} MB pools next to the render-size code'
    # a memory region that holds such a heap: a 64-bit data size just above it
    for c in groups['pools']:
        if c['kind'] != 'u64': continue
        under = [h for h in heaps if 0 <= c['value'] - h <= 64 * MB]
        if under:
            c['score'] = 0.75; c['note'] += f'; {(c["value"] - under[-1]) // MB} MB above a {under[-1] // MB} MB heap candidate'


def find_pools(data, ws):
    """Memory size literal candidates → [Candidate]."""
    out, hits = [], {}
    for i, wd in enumerate(ws):
        m = arm64.decode_mov_wide(wd)
        if m and m[0] == 'movz' and m[4] == 1 and not m[1]:
            size = m[3] << 16
            if size >= POOL_MIN and size % MB == 0: hits[i] = (m[2], size)
    hits = {i: v for i, v in hits.items() if not _float_use(ws, i, v[0])}
    for i, (rd, size) in hits.items():
        if _ascii_tag_like(size):
            continue
        near = [hits[j][1] for j in range(max(0, i - POOL_NEAR), min(len(ws), i + POOL_NEAR + 1)) if j != i and j in hits and not _float_like(hits[j][1]) and not _ascii_tag_like(hits[j][1])]
        score = min(0.8, 0.3 + 0.2 * min(len(near), 2) + (0.1 if size >= 256 * MB else 0))
        if _float_like(size): score *= 0.3           # the same instruction loads float constants: 0x3f800000 is 1.0f and 1016 MB
        note = f'{size // MB} MB' + (f'; {len(near)} more size literal(s) within {POOL_NEAR} instructions' if near else '')
        label = _nearby_heap_label(data, ws, i)
        if label:
            low = label.lower()
            note += f"; near '{label}'"
            if any(k in low for k in _NON_GPU_HEAP_RE):
                score *= 0.35
            elif any(k in low for k in _GPU_HEAP_RE):
                score = min(0.9, score + 0.2)
        out.append(Candidate('pools', i * 4, 'size32', ws[i], size, f'movz w{rd}, lsl #16', score, note))
    for i in range(0, len(ws) - 1, 2):                # 64-bit data sizes sit on 8-byte boundaries
        v = ws[i] | (ws[i + 1] << 32)
        if 256 * MB <= v <= 16384 * MB and v % (2 * MB) == 0 and v & (v - 1):
            out.append(Candidate('pools', i * 4, 'u64', v, v, 'data u64', 0.3, f'{v // MB} MB'))
    return out


def find_aspect(data, ws=None):
    """Find 16:9 / 9:16 float32 and float64 constants commonly used for aspect-ratio / FOV locks."""
    if ws is None:
        ws = words(data)
    out = []
    # 16/9 = 1.7777777910232544 (f32 0x3fe38e39), 9/16 = 0.5625 (f32 0x3f100000)
    f32_targets = {
        struct.unpack('<I', struct.pack('<f', 16.0 / 9.0))[0]: ('wh', '16:9 (1.7778f)'),
        struct.unpack('<I', struct.pack('<f', 9.0 / 16.0))[0]: ('hw', '9:16 (0.5625f)'),
    }
    f64_targets = {
        struct.unpack('<Q', struct.pack('<d', 16.0 / 9.0))[0]: ('wh', '16:9 (1.7778d)'),
        struct.unpack('<Q', struct.pack('<d', 9.0 / 16.0))[0]: ('hw', '9:16 (0.5625d)'),
    }
    for i, wd in enumerate(ws):
        hit = f32_targets.get(wd)
        if hit:
            score = 0.75 if hit[0] == 'wh' else 0.65
            out.append(Candidate('aspect', i * 4, 'f32_aspect', wd, 16.0 / 9.0 if hit[0] == 'wh' else 9.0 / 16.0,
                                 f'data f32 ({hit[0]})', score, f'aspect constant {hit[1]}'))
    for i in range(0, len(ws) - 1, 2):
        v = ws[i] | (ws[i + 1] << 32)
        hit = f64_targets.get(v)
        if hit:
            score = 0.7 if hit[0] == 'wh' else 0.6
            out.append(Candidate('aspect', i * 4, 'f64_aspect', v, 16.0 / 9.0 if hit[0] == 'wh' else 9.0 / 16.0,
                                 f'data f64 ({hit[0]})', score, f'aspect constant {hit[1]}'))
    return out


def probe(data, resolutions=RESOLUTIONS, include_aspect=False):
    """All candidates of one file, best first within each group → {'res': [...], 'shadow': [...], 'pools': [...]} (+ 'aspect' when include_aspect=True)."""
    ws = words(data)
    groups = {'res': find_res(data, ws, resolutions), 'shadow': find_shadow(data, ws), 'pools': find_pools(data, ws)}
    if include_aspect:
        groups['aspect'] = find_aspect(data, ws)
    groups['cull'] = [Candidate('cull', c['offset'], kind, ws[c['offset'] // 4], c.get('values', 0), kind, c['score'], c['note'])
                      for kind, c in cull_probe.find_cull(data, ws)]
    near_bonus(groups)
    for g, rows in groups.items():
        seen, uniq = set(), []
        for c in sorted(rows, key=lambda c: (-c['score'], c['offset'])):
            if c['offset'] in seen: continue
            seen.add(c['offset']); uniq.append(c)
        groups[g] = uniq
    return groups


def draft_table(groups, min_score=0.6, limit=400):
    """Candidates → rows of a draft res_patches table (offset, kind, was, group, score, note). There is no `now` column:
    a draft names where to look, core/res_scaler computes the words once a site is confirmed."""
    order = tuple(g for g in ('res', 'pools', 'shadow', 'cull', 'aspect') if g in groups)
    rows = [c for g in order for c in groups[g] if c['score'] >= min_score]
    rows.sort(key=lambda c: (order.index(c['group']), -c['score'], c['offset']))
    lines = ['# DRAFT candidate sites from core/scanner/binary_probe.py. Not a patch: confirm each site before use.',
             'offset\tkind\twas\tgroup\tscore\tnote']
    for c in rows[:limit]:
        lines.append(f'{c["offset"]:#x}\t{c["kind"]}\t{c["stock"]:#x}\t{c["group"]}\t{c["score"]}\t{c["note"]}')
    return '\n'.join(lines) + '\n'


# ---- comparison with confirmed sites -------------------------------------------------------------
def known_from_table(path):
    """A core/patch_table.py table → {offset: note}."""
    out = {}
    for line in Path(path).read_text().splitlines():
        if not line.strip() or line.startswith('#') or line.startswith('offset\t'): continue
        f = line.split('\t')
        out[int(f[0], 16)] = f[4] if len(f) > 4 else ''
    return out


def known_from_profile(path):
    """A recipe's res_scaler profile (PROFILE.sites) → {offset: 'group: note'}. Its 16:10 group is left out: that is our own code, not a number to find."""
    spec = importlib.util.spec_from_file_location('nxr_probe_profile', path)
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return {s.offset: f'{s.group}: {s.note}' for s in m.PROFILE.sites if s.group != getattr(m.PROFILE, 'shape_group', None)}


def compare(groups, known, min_score=0.0):
    """→ {'found': {offset: candidate}, 'missed': {offset: note}, 'recall'} for confirmed sites."""
    by_off = {c['offset']: c for rows in groups.values() for c in rows if c['score'] >= min_score}
    found = {o: by_off[o] for o in known if o in by_off}
    missed = {o: n for o, n in known.items() if o not in by_off}
    return {'found': found, 'missed': missed, 'recall': round(len(found) / len(known), 3) if known else None}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('binary'); ap.add_argument('--json'); ap.add_argument('--tsv')
    ap.add_argument('--base', action='append', default=[], help='an extra WxH to look for')
    ap.add_argument('--aspect', action='store_true', help='also scan for 16:9 / 9:16 float constants (ultrawide)')
    ap.add_argument('--known', action='append', default=[]); ap.add_argument('--known-profile', action='append', default=[])
    ap.add_argument('--min-score', type=float, default=0.6); ap.add_argument('--max', type=int, default=400)
    a = ap.parse_args(argv)
    res = RESOLUTIONS + tuple(tuple(int(v) for v in b.lower().split('x')) for b in a.base)
    data = Path(a.binary).read_bytes()
    groups = probe(data, res, include_aspect=a.aspect)
    print(f'{a.binary}: {len(data)} bytes')
    for g, rows in groups.items():
        strong = [c for c in rows if c['score'] >= a.min_score]
        print(f'{g}: {len(rows)} candidate(s), {len(strong)} at score >= {a.min_score}')
        for c in strong[:12]: print(f'  {c["offset"]:#9x}  {c["kind"]:8s} {c["score"]:.2f}  {c["note"]}')
        if len(strong) > 12: print(f'  ... {len(strong) - 12} more')
    known = {}
    for t in a.known: known.update(known_from_table(t))
    for p in a.known_profile: known.update(known_from_profile(p))
    report = {'binary': str(a.binary), 'size': len(data), 'groups': groups}
    if known:
        cmp_ = compare(groups, known)
        strong = compare(groups, known, a.min_score)
        print(f'confirmed sites: {len(cmp_["found"])} of {len(known)} among the candidates ({len(strong["found"])} at score >= {a.min_score})')
        for o, n in sorted(cmp_['missed'].items()): print(f'  missed {o:#x}  {n}')
        report['known'] = {'sites': len(known), 'found': sorted(cmp_['found']), 'found_at_min_score': sorted(strong['found']), 'missed': {f'{o:#x}': n for o, n in cmp_['missed'].items()}, 'recall': cmp_['recall']}
    if a.json: Path(a.json).write_text(json.dumps(report, indent=1) + '\n')
    if a.tsv: Path(a.tsv).write_text(draft_table(groups, a.min_score, a.max))
    return 0


if __name__ == '__main__':
    sys.exit(main())
