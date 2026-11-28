"""Structural features of one translated shader (the MSL nxnative's offline chain emits).

The chain's MSL comes from decompiled console shader code, so it carries no engine names: locals
are `_123`, textures are `fp_t_tcb_10`, uniforms are rows of a float4 array. What survives is
structure, and that is what this module reads:

  stage and entry kind        vertex / fragment / kernel
  outputs                     colour attachment count, depth output, position, real varyings
  inputs                      interpolant or attribute count, integer attributes, gl_FragCoord
  textures                    declared textures by Metal type (2D, array, cube, depth, ...)
  texture taps                every sample / read / gather in the body, with its coordinate class:
                                varying    the coordinate comes from stage inputs only
                                dependent  it was computed from another texture fetch (a lookup table, a ramp)
                                const      it depends on no input and no fetch (a 1x1 exposure texture)
                                screen     it comes from gl_FragCoord
  output channels             which colour channels are written a literal (unused G-buffer slots)
  math                        counts of the calls the decompiler leaves (exp2, log2, rsqrt, fma, ...)
  tone-curve markers          literal sets of the usual curves (Hable, ACES fit, Reinhard), sRGB
                              encode constants, luma weights
  vertex position             whether clip-space w is a literal or a copied attribute (2D, full screen)
                              or computed (a projection)

`extract(text, reflection=None)` returns a plain dict (JSON-serialisable) and never raises on MSL it
does not understand: an unknown shape gives a mostly empty feature set, and the classifier then
says OTHER with a low score. Nothing is written anywhere.
"""
import re
from collections import Counter

IN, TEX, UNI, FRAG, LIT = 1, 2, 4, 8, 16

_TEX_DECL = re.compile(r'\b(texture(?:1d|2d|3d|cube)(?:_array|_ms|_ms_array)?|depth(?:2d|cube)(?:_array|_ms|_ms_array)?|texture_buffer)<[^>]*>\s*&?\s*(\w+)')
_ENTRY = re.compile(r'^(vertex|fragment|kernel)\b[^\n]*\bmain0\w*\(', re.M)
_STRUCT = r'struct %s\s*\{(.*?)\n\};'
_DECL = re.compile(r'^\s*(?:const\s+)?([\w:<>]+(?:\s*<[^=;]*>)?)\s+(_\d+)\s*=\s*(.*);\s*$')
_ASSIGN = re.compile(r'^\s*(_\d+)\s*=\s*(.*);\s*$')
_OUTW = re.compile(r'^\s*out\.(\w+)(?:\.([xyzw]{1,4}))?\s*=\s*(.*);\s*$')
_VAR = re.compile(r'(?<![\w.])_\d+\b')
_FETCH = re.compile(r'((?:\w+\.)*\w+)\.(sample_compare|sample|read|gather_compare|gather)\(')
_FLOAT = re.compile(r'(?<![\w.])-?\d+\.\d+(?:e[+-]?\d+)?')
_UNIFORM = re.compile(r'\._m\d+\[|\b[a-z]p_c\d+\b')
_MATH = ('exp2', 'log2', 'exp', 'log', 'pow', 'sqrt', 'rsqrt', 'fma', 'sin', 'cos', 'atan2', 'floor', 'fract', 'abs', 'select',
         'normalize', 'dot', 'cross', 'reflect', 'mix', 'clamp', 'saturate', 'smoothstep', 'dfdx', 'dfdy', 'fwidth', 'length')
STAGE_OF_ENTRY = {'vertex': 'vs', 'fragment': 'ps', 'kernel': 'cs'}

# literal sets of the common tone curves, as (name, values, how many must be present)
TONE_SETS = (
    ('hable_folded', (0.30, 0.03), 2),            # A*x+B and A*x+C*B after constant folding (B=0.30, C*B=0.03)
    ('hable_folded_alt', (0.50, 0.05), 2),
    ('hable_raw', (0.15, 0.50, 0.10, 0.20, 0.02, 0.30), 5),
    ('aces_fit', (2.51, 0.03, 2.43, 0.59, 0.14), 4),
    ('aces_rrt', (0.59719, 0.35458, 0.04823, 1.60475), 3),
    ('agx', (0.842479, 0.0784336, 0.0792237), 2),
)
SRGB_SETS = (('srgb_encode', (1.055, 0.055, 0.0031308, 12.92), 2), ('gamma_22', (2.2, 0.4545), 1), ('srgb_pow', (0.41666,), 1))
LUMA_SETS = (('rec709', (0.2126, 0.7152, 0.0722)), ('rec601', (0.299, 0.587, 0.114)), ('rec709_b', (0.2125, 0.7154, 0.0721)))


def split_args(s):
    """Top-level comma split of an argument list."""
    out, depth, cur = [], 0, []
    for ch in s:
        if ch in '([{': depth += 1
        elif ch in ')]}': depth -= 1
        if ch == ',' and depth == 0: out.append(''.join(cur).strip()); cur = []
        else: cur.append(ch)
    if cur and ''.join(cur).strip(): out.append(''.join(cur).strip())
    return out


def call_args(text, open_paren):
    """(argument text, index after the closing parenthesis) of the call whose `(` is at open_paren."""
    depth = 0
    for i in range(open_paren, len(text)):
        if text[i] == '(': depth += 1
        elif text[i] == ')':
            depth -= 1
            if depth == 0: return text[open_paren + 1:i], i + 1
    return text[open_paren + 1:], len(text)


def function_body(text, start):
    """Lines of the brace block that opens at or after `start`."""
    i = text.find('{', start)
    if i < 0: return []
    depth = 0
    for j in range(i, len(text)):
        if text[j] == '{': depth += 1
        elif text[j] == '}':
            depth -= 1
            if depth == 0: return text[i + 1:j].split('\n')
    return text[i + 1:].split('\n')


def find_body(text):
    """The statements that are the shader: the chain's shared body `dm_body_main0`, else the first entry point."""
    m = re.search(r'^static[^\n]*\bdm_body_main0\(', text, re.M)
    if m: return function_body(text, m.end())
    m = _ENTRY.search(text) or re.search(r'^\w[^\n;]*\bmain0\(', text, re.M)
    return function_body(text, m.end()) if m else []


def _close(a, b): return abs(a - b) <= 1e-4 * max(1.0, abs(b))


def _has(values, want): return any(_close(v, want) for v in values)


def literal_markers(lits):
    """→ (tone curve names, sRGB encode names, luma weight names) present in a set of float literals."""
    tone = [n for n, vals, need in TONE_SETS if sum(_has(lits, v) for v in vals) >= need]
    srgb = [n for n, vals, need in SRGB_SETS if sum(_has(lits, v) for v in vals) >= need]
    luma = [n for n, vals in LUMA_SETS if all(_has(lits, v) for v in vals)]
    return tone, srgb, luma


def _struct(text, name):
    m = re.search(_STRUCT % re.escape(name), text, re.S)
    return m[1] if m else ''


def extract(text, reflection=None):
    """One shader's MSL (and, when at hand, nxnative's reflection JSON for it) → feature dict."""
    r = reflection or {}
    f = {'chars': len(text)}
    entry = _ENTRY.search(text)
    f['stage'] = r.get('stage') or (STAGE_OF_ENTRY.get(entry[1]) if entry else None)

    # ---- interface ---------------------------------------------------------------------------
    out_s, in_s = _struct(text, 'main0_out'), _struct(text, 'main0_in')
    f['colors'] = len(set(re.findall(r'\[\[color\((\d+)\)', out_s)))
    f['color_names'] = {m[1]: int(m[2]) for m in re.finditer(r'(\w+)\s*\[\[color\((\d+)\)', out_s)}
    f['depth_out'] = bool(re.search(r'\[\[depth\(', out_s))
    f['position_out'] = '[[position' in out_s
    f['varyings_out'] = len([n for n in re.findall(r'(\w+)\s*\[\[user\(', out_s) if not n.startswith('dm_pad')])
    f['inputs'] = len(re.findall(r'\[\[(?:user|attribute)\(', in_s))
    f['int_inputs'] = len(re.findall(r'\b(?:u?int[234]?|u?short[234]?)\s+\w+\s*\[\[(?:user|attribute)\(', in_s))
    if r.get('vertex_inputs'):
        f['inputs'] = max(f['inputs'], len(r['vertex_inputs']))
        f['int_inputs'] = max(f['int_inputs'], sum(1 for v in r['vertex_inputs'] if 'int' in v.get('msl_type', '')))
    tex = {}
    for kind, name in _TEX_DECL.findall(text): tex.setdefault(name, kind)
    f['textures'] = len(tex)
    f['texture_kinds'] = dict(Counter(tex.values()))

    # ---- body --------------------------------------------------------------------------------
    body = find_body(text)
    f['statements'] = sum(1 for l in body if l.strip().endswith(';'))
    joined = '\n'.join(body)
    f['fragcoord'] = 'gl_FragCoord' in joined
    f['discard'] = joined.count('discard_fragment')
    f['loops'] = len(re.findall(r'\b(?:for|while)\s*\(|\bdo\b\s*\{?', joined))
    f['math'] = {fn: n for fn in _MATH if (n := len(re.findall(r'(?<![\w.])' + fn + r'\(', joined)))}
    f['reciprocals'] = len(re.findall(r'=\s*1\.0\s*/\s*_\d+;', joined))
    f['uniform_buffers'] = len(set(re.findall(r'\b([a-z]p_c\d+)\b', joined)))
    f['uniform_dynamic_index'] = bool(re.search(r'\._m\d+\[[^\]\n]*_\d+[^\]\n]*\]', joined))
    lits = [float(x) for x in set(_FLOAT.findall(joined))]
    f['literals'] = len(lits)
    tone, srgb, luma = literal_markers(lits)
    f['tone'], f['srgb'], f['luma'] = tone, srgb, luma
    f['reinhard'] = len(re.findall(r'(_\d+) / \((?:1\.0 \+ \1|\1 \+ 1\.0)\)', joined))

    # ---- dataflow: what each local was computed from -------------------------------------------
    flags, fetch_var = {}, {}

    def expr_flags(e):
        v = 0
        if 'gl_FragCoord' in e: v |= FRAG
        if re.search(r'\bin\.', e): v |= IN
        if _FETCH.search(e): v |= TEX
        if _UNIFORM.search(e): v |= UNI
        for x in _VAR.findall(e): v |= flags.get(x, 0)
        return v

    taps, out_writes = [], {}
    for _ in range(2):                                   # second round settles the few forward references (loop variables)
        taps, out_writes = [], {}
        for l in body:
            m = _DECL.match(l) or _ASSIGN.match(l)
            var, e = (m[m.lastindex - 1], m[m.lastindex]) if m else (None, None)
            o = None if m else _OUTW.match(l)
            if o: e = o[3]
            if e is None:
                e = l                                       # a bare statement can still fetch (`if (tex.sample(...).w < x)`)
            for fm in _FETCH.finditer(e):
                name, op = fm[1].split('.')[-1], fm[2]
                args, _end = call_args(e, fm.end() - 1)
                a = split_args(args)
                coord = (a[0] if op == 'read' else a[1]) if len(a) > (0 if op == 'read' else 1) else ''
                cf = expr_flags(coord) & ~UNI
                cls = 'dependent' if cf & TEX else 'screen' if cf & FRAG and not cf & IN else 'varying' if cf & (IN | FRAG) else 'const'
                taps.append({'texture': name, 'op': op, 'coord': cls, 'lod': 'level(' in args, 'var': var})
            if var:
                flags[var] = flags.get(var, 0) | expr_flags(e)
            elif o:
                out_writes.setdefault(o[1], []).append((o[2], o[3].strip()))
    f['taps'] = len(taps)
    f['tap_ops'] = dict(Counter(t['op'] for t in taps))
    f['tap_coords'] = dict(Counter(t['coord'] for t in taps))
    per_tex = Counter(t['texture'] for t in taps)
    f['textures_tapped'] = len(per_tex)
    f['max_taps_one_texture'] = max(per_tex.values(), default=0)
    f['tapped_kinds'] = dict(Counter(tex.get(n, 'unknown') for n in per_tex))
    f['dependent_2d_taps'] = sum(1 for t in taps if t['coord'] == 'dependent' and tex.get(t['texture'], '').startswith('texture2d') and t['op'] == 'sample')
    f['const_taps'] = sum(1 for t in taps if t['coord'] == 'const' and t['op'] != 'read')
    f['compare_taps'] = sum(1 for t in taps if 'compare' in t['op'])

    # ---- colour outputs: literal channels, and how many channels carry computed values ------------
    lit, computed = {}, {}
    for name, idx in f['color_names'].items():
        chans = {}
        for sw, e in out_writes.get(name, []):
            is_lit = bool(re.fullmatch(r'-?\d+\.\d+(?:e[+-]?\d+)?', e))
            if sw is None:
                parts = split_args(e[e.index('(') + 1:e.rindex(')')]) if re.match(r'float4\(.*\)$', e) else []
                for i, ch in enumerate('xyzw'):
                    chans[ch] = parts[i] if len(parts) == 4 and re.fullmatch(r'-?\d+\.\d+(?:e[+-]?\d+)?', parts[i]) else None
            else:
                for ch in sw: chans[ch] = e if is_lit else None
        lit[idx] = ''.join(ch for ch in 'xyzw' if chans.get(ch) is not None)
        computed[idx] = sum(1 for ch in 'xyzw' if ch in chans and chans[ch] is None)
    f['literal_channels'] = {str(k): v for k, v in sorted(lit.items())}
    f['computed_channels'] = {str(k): v for k, v in sorted(computed.items())}
    f['computed_channels_total'] = sum(computed.values())

    # ---- vertex position ----------------------------------------------------------------------------
    if f['position_out']:
        w = [e for sw, e in out_writes.get('gl_Position', []) if sw == 'w']
        xy = [e for sw, e in out_writes.get('gl_Position', []) if sw in ('x', 'y')]
        last = w[-1] if w else ''
        wf = expr_flags(last) if last else 0
        f['position_w'] = ('literal' if not last or re.fullmatch(r'-?\d+\.\d+', last) else
                           'computed' if wf & UNI else 'input' if wf & IN else 'literal')
        f['position_xy_uniform'] = any(expr_flags(e) & UNI for e in xy[2:] or xy)
    return f
