"""Find what limits how far away a game draws things: distance tables, named functions, parameter names.

Used by core/scanner/binary_probe.py as its `cull` group. Three independent signals, because engines differ:

  table   a run of rising round floats (0, 500, 1000, 2000, ... 300000) that code indexes:
          `adrp`+`add` to its first entry, then `ldr sN, [table, index, lsl #2]`. Scored up when a
          bounds check nearby equals the length, and when position differences are squared after it.
          FE3H's NPC distances (0xcea540, 0xcea564, 0xcea588) are this shape.
  func    a function whose name says it: `...FarClip...`, `...LodDistance...`. Only for games that
          kept their symbols (Super Mario Odyssey has 70,000). The float constants inside it are noted.
  param   code that loads the address of a name like "FarClipDistance": the value is read from a
          game file there, and its default is set close by or in the owner's constructor.

A candidate is a place to look. Tables with the same shape hold animation curves and sound ranges too.
"""
import re, struct
from bisect import bisect_right

MIN_RUN = 4
LOOKAHEAD = 14                 # instructions between taking a table's address and loading from it
NAME = re.compile(r'(far_?clip|clip(ping)?_?(far|dist|radius|judge)|(cull|draw|view|visible|fade|lod|shadow)[a-z_]{0,12}(dist|range|far)'
                  r'|(dist|far)[a-z_]{0,12}(cull|clip|lod|fade)|lod_?(ctrl|scale|bias|level|param)|far_?(dist|length|level))', re.I)
NOT_NAME = re.compile(r'nvn|^gl_|near|sampler|texture|explode|rumble|sound|audio|typeinfo|_ZT[ISV]|_ZGV', re.I)


def as_float(word):
    return struct.unpack('<f', struct.pack('<I', word))[0]


def round_distance(word):
    """→ the float when a word is a hand-written distance (0, or 1..1e7 with at most 3 significant digits), else None."""
    if word == 0: return 0.0
    if not 0x3f800000 <= word <= 0x4b189680: return None        # 1.0 .. 1e7
    f = as_float(word)
    return f if float(f'{f:.3g}') == f else None


def find_runs(ws, min_run=MIN_RUN):
    """Runs of strictly rising round floats → [(first word index, [values])]. A 0.0 may only open a run."""
    out, i, n = [], 0, len(ws)
    while i < n:
        w = ws[i]
        if w and not 0x3f800000 <= w <= 0x4b189680: i += 1; continue
        v = round_distance(w)
        if v is None: i += 1; continue
        vals, j = [v], i + 1
        while j < n:
            x = round_distance(ws[j])
            if x is None or x <= vals[-1]: break
            vals.append(x); j += 1
        if len(vals) >= min_run: out.append((i, vals))
        i = j
    return out


def address_refs(ws, text_end=None):
    """{address: [word index]} of every `adrp`+`add` pair (the address of something), over the code."""
    refs, pages = {}, {}
    end = min(len(ws), text_end // 4) if text_end else len(ws)
    for i in range(end):
        w = ws[i]
        if w & 0x9f000000 == 0x90000000:
            imm = ((w >> 5) & 0x7ffff) << 2 | (w >> 29) & 3
            if imm >> 20: imm -= 1 << 21
            pages[w & 31] = ((i * 4 & ~0xfff) + (imm << 12), i)
        elif w & 0xffc00000 == 0x91000000:
            p = pages.get((w >> 5) & 31)
            if p and i - p[1] <= 16: refs.setdefault(p[0] + ((w >> 10) & 0xfff), []).append(i)
    return refs


def table_use(ws, i):
    """How the code after an address-taking `add` at word i uses it → (loads a float by index, bounds check values, distance maths)."""
    rd = ws[i] & 31
    load = None
    for j in range(i + 1, min(len(ws), i + 1 + LOOKAHEAD)):
        w = ws[j]
        if w & 0xffe00c00 == 0xbc600800 and (w >> 5) & 31 == rd: load = j; break      # ldr sT, [rd, index]
        if w == 0xd65f03c0: break                                                     # ret
    bounds = set()
    for w in ws[max(0, i - 24):i + 8]:
        if w & 0x7f80001f == 0x7100001f: bounds.add((w >> 10) & 0xfff)                # cmp wN/xN, #imm
    subs = squares = 0
    if load is not None:
        for w in ws[load:load + 40]:
            if w & 0xffe0fc00 == 0x1e203800: subs += 1                                # fsub s
            if w & 0xffe0fc00 == 0x1e200800 and (w >> 5) & 31 == (w >> 16) & 31: squares += 1      # fmul s, n, n
    return load is not None, bounds, subs >= 2 and squares >= 2


def find_tables(ws, refs):
    """Distance table candidates → [dict(offset, values, score, note, readers)]."""
    out = []
    for start, vals in find_runs(ws):
        # code may point into the middle of a run: a table that follows another rising one
        starts = [k for k in range(len(vals)) if (start + k) * 4 in refs and len(vals) - k >= MIN_RUN]
        for n, k in enumerate(starts):
            stop = starts[n + 1] if n + 1 < len(starts) else len(vals)
            v = vals[k:stop]
            if len(v) < MIN_RUN: continue
            readers = refs[(start + k) * 4]
            uses = [table_use(ws, i) for i in readers]
            indexed = any(u[0] for u in uses)
            bounded = any(u[0] and (len(v) in u[1] or len(v) - 1 in u[1]) for u in uses)
            maths = any(u[2] for u in uses)
            score = 0.25 + 0.3 * indexed + 0.2 * bounded + 0.1 * maths + (0.1 if v[-1] >= 100 else -0.15)
            steps = {round(b - a, 3) for a, b in zip(v, v[1:])}
            if len(steps) == 1: score -= 0.2                       # 1, 2, 3, 4: a counter or a curve's time axis
            why = [s for s, on in (('indexed by code', indexed), ('bounds check matches its length', bounded), ('squared position differences follow', maths)) if on]
            shown = ', '.join(f'{x:g}' for x in v[:12]) + (', ...' if len(v) > 12 else '')
            out.append({'offset': (start + k) * 4, 'values': v, 'score': max(0.05, min(0.95, score)), 'readers': [i * 4 for i in readers],
                        'note': f'{len(v)} rising distances: {shown}; read at ' + ', '.join(f'{i * 4:#x}' for i in readers[:4]) + (f' ({"; ".join(why)})' if why else '')})
    return out


def symbols(data):
    """Defined functions of the module's dynamic symbol table → sorted [(address, size, mangled name)]; [] without one."""
    try:
        mod = struct.unpack_from('<I', data, 4)[0]
        if data[mod:mod + 4] != b'MOD0': return []
        dyn, tags = mod + struct.unpack_from('<i', data, mod + 4)[0], {}
        for i in range(4096):
            t, v = struct.unpack_from('<qQ', data, dyn + i * 16)
            if t == 0: break
            tags.setdefault(t, v)
        symtab, strtab = tags[6], tags[5]
        count = struct.unpack_from('<I', data, tags[4] + 4)[0] if 4 in tags else (strtab - symtab) // 24
        out = {}
        for i in range(1, count):
            name, info, _, shndx, value, size = struct.unpack_from('<IBBHQQ', data, symtab + i * 24)
            if shndx and info & 15 == 2 and size:
                out[value] = (size, data[strtab + name:data.index(b'\0', strtab + name)].decode('latin1'))
        return sorted((a, s, n) for a, (s, n) in out.items())
    except (struct.error, KeyError, ValueError):
        return []


def plain_name(mangled):
    """`_ZN2al12ClippingJudge6updateEv` → `al::ClippingJudge::update` (names only, no argument types)."""
    m = re.match(r'_ZNK?', mangled)
    s = mangled[m.end():] if m else mangled[2:] if mangled.startswith('_Z') else ''
    parts = []
    while s and s[0].isdigit():
        d = re.match(r'\d+', s)[0]; n = int(d); parts.append(s[len(d):len(d) + n]); s = s[len(d) + n:]
    if parts and re.match(r'C[123]', s): parts.append(parts[-1])
    elif parts and re.match(r'D[012]', s): parts.append('~' + parts[-1])
    return '::'.join(parts) or mangled


def float_constants(data, ws, start, size):
    """Float constants a function loads: from read-only data, or built with mov/movk → [(value, address)]."""
    out, pages, regs = [], {}, {}
    for i in range(start // 4, min(len(ws), (start + size) // 4)):
        w = ws[i]; rd, rn = w & 31, (w >> 5) & 31
        if w & 0x9f000000 == 0x90000000:
            imm = ((w >> 5) & 0x7ffff) << 2 | (w >> 29) & 3
            pages[rd] = (i * 4 & ~0xfff) + ((imm - (1 << 21) if imm >> 20 else imm) << 12)
        elif w & 0xffc00000 == 0xbd400000 and rn in pages:                                  # ldr sT, [page, #lo]
            a = pages[rn] + ((w >> 10) & 0xfff) * 4
            if a + 4 <= len(data): out.append((as_float(struct.unpack_from('<I', data, a)[0]), a))
        elif w & 0x7f800000 in (0x52800000, 0x72800000):                                    # movz / movk
            hw = 16 * ((w >> 21) & 3); imm = (w >> 5) & 0xffff
            keep = regs.get(rd, (0, 0))[0] & ~(0xffff << hw) if w & 0x20000000 else 0
            regs[rd] = (keep | imm << hw, i * 4)
    for v, a in regs.values():
        for part in {v & 0xffffffff, v >> 32}:
            if 0x3f800000 <= part <= 0x4b189680 and part & 0xff == 0: out.append((as_float(part), a))
    return out


def find_named(data, ws, syms):
    """Functions named after a draw or detail distance → [dict(offset, score, note)]."""
    out = []
    for a, size, name in syms:
        plain = plain_name(name)
        if NOT_NAME.search(plain) or not NAME.search(plain) or a + 4 > len(data): continue
        consts = [(v, at) for v, at in float_constants(data, ws, a, size) if round_distance(struct.unpack('<I', struct.pack('<f', v))[0]) or 0 < v < 100]
        far = [c for c in consts if c[0] >= 100]
        score = 0.45 + (0.3 if far else 0.1 if consts else 0) + (0.1 if re.search(r'dist|far', plain, re.I) else 0)
        note = plain + (': constants ' + ', '.join(f'{v:g} at {at:#x}' for v, at in consts[:6]) if consts else '')
        out.append({'offset': a, 'score': score, 'note': note})
    return out


def find_params(data, refs, syms):
    """Code that takes the address of a parameter name such as "FarClipDistance" → [dict(offset, score, note)]."""
    starts = [s[0] for s in syms]
    out = []
    for m in re.finditer(rb'[A-Za-z_][A-Za-z0-9_]{4,47}\0', data):
        text = m[0][:-1].decode()
        if text.startswith('_Z') or m.start() not in refs or not NAME.search(text) or NOT_NAME.search(text): continue
        for i in refs[m.start()]:
            k = bisect_right(starts, i * 4) - 1
            inside = k >= 0 and i * 4 < syms[k][0] + syms[k][1]
            out.append({'offset': i * 4, 'score': 0.65, 'note': f'loads the name "{text}"' + (f' in {plain_name(syms[k][2])}' if inside else '')})
    return out


def find_cull(data, ws, text_end=None):
    """→ [(kind, dict)] for the three signals."""
    refs = address_refs(ws, text_end)
    syms = symbols(data)
    return ([('f32_table', c) for c in find_tables(ws, refs)] + [('func', c) for c in find_named(data, ws, syms)]
            + [('param', c) for c in find_params(data, refs, syms)])
