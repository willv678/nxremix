"""A structural view of one translated pixel shader (nxnative chain MSL), and edits on it.

nxnative's chain writes every pixel shader in one shape: an argument-buffer struct
(`spvDescriptorSetBuffer0`), `main0_out` / `main0_in`, a shared body `dm_body_main0(...)` in
single-assignment form (`float _123 = ...;`), and thin `fragment` entry points that call the body.
`Msl` parses that shape (declarations, statements, calls with balanced brackets) so a patcher can
say "after each sample of this texture" or "before the body returns" instead of matching one file's
text. The same patcher then applies to every permutation that has the hook.

Edits never touch an existing statement: they insert new lines, add a module ahead of
`struct main0_out`, or append a parameter to the body and its entry points. The body keeps its
single `return out;`, which nxnative's readable-tile fold (dmsh_fetch.py) requires.
"""
import re

SET = 'spvDescriptorSet0'
_MEMBER = re.compile(r'^\s*(?P<type>[\w<>:, ]+?\*?) (?P<name>\w+) \[\[id\((?P<id>\d+)\)\]\];', re.M)
_OUT = re.compile(r'^\s*(?P<type>\w+) (?P<name>m_\d+) \[\[color\((?P<idx>\d+)\)\]\];', re.M)
_BODY = re.compile(r'^static (?:__attribute__\(\(always_inline\)\) )?main0_out dm_body_main0\((?P<params>.*)\)\n\{\n', re.M)
_ENTRY = re.compile(r'^(?P<attr>(?:\[\[[^\]]*\]\]\s*)?)fragment (?P<ret>\w+) (?P<name>\w+)\((?P<params>.*)\)\n\{\n', re.M)
_DECL = re.compile(r'^(?P<ind>\s*)(?P<type>[\w<>]+) (?P<var>_\d+) = (?P<expr>.*);$')
_VAR = re.compile(r'\b_\d+\b')
_UNIFORM = r'\(\*' + SET + r'\.(?P<buf>fp_c\d+)\)\._m0\[(?P<row>\d+)\]'
MARK = '// nxr:'


class PatchError(Exception):
    """The shader does not have the shape or the hook a patcher needs."""


def split_args(s):
    """Top-level comma split of a call's argument text."""
    out, depth, cur = [], 0, []
    for ch in s:
        if ch in '([{': depth += 1
        elif ch in ')]}': depth -= 1
        if ch == ',' and depth == 0: out.append(''.join(cur).strip()); cur = []
        else: cur.append(ch)
    if cur: out.append(''.join(cur).strip())
    return out


def call_args(text, open_paren):
    """Argument text of the call whose '(' is at open_paren → (args string, index after ')')."""
    depth = 0
    for i in range(open_paren, len(text)):
        if text[i] == '(': depth += 1
        elif text[i] == ')':
            depth -= 1
            if depth == 0: return text[open_paren + 1:i], i + 1
    raise PatchError('unbalanced call')


class Sample:
    """One `T _n = <tex>.sample(<sampler>, <coord>, ...).<swizzle>;` statement of the body."""

    def __init__(self, line, ind, type_, var, texture, sampler, coord, extra, swizzle, expr=''):
        self.line, self.ind, self.type, self.var = line, ind, type_, var
        self.texture, self.sampler, self.coord, self.extra, self.swizzle = texture, sampler, coord, extra, swizzle
        self.expr = expr     # the whole right-hand side, so a patcher can take the same sample again at another coordinate


class Msl:
    def __init__(self, text):
        self.lines = text.split('\n')
        self._inserts = {}     # line index → lines to add after it
        self._modules = []
        self._parse()

    # ---- structure -------------------------------------------------------------------------
    def _parse(self):
        text = '\n'.join(self.lines)
        ds = re.search(r'^struct spvDescriptorSetBuffer0\n\{\n(.*?)\n\};', text, re.S | re.M)
        self.members = {m['name']: (m['type'].strip(), int(m['id'])) for m in _MEMBER.finditer(ds[1])} if ds else {}
        om = re.search(r'^struct main0_out\n\{\n(.*?)\n\};', text, re.S | re.M)
        if not om: raise PatchError('no `struct main0_out`: not a pixel shader of the chain')
        self.outputs = {int(m['idx']): (m['type'], m['name']) for m in _OUT.finditer(om[1])}
        self.out_struct_line = text[:om.start()].count('\n')
        b = _BODY.search(text)
        if not b: raise PatchError('no shared body `dm_body_main0`')
        self.body_sig_line = text[:b.start()].count('\n')
        self.body_first = self.body_sig_line + 2
        try: self.body_last = next(i for i in range(self.body_first, len(self.lines)) if self.lines[i] == '}')
        except StopIteration: raise PatchError('body does not end')
        self.return_line = self.body_last - 1
        if self.lines[self.return_line].strip() != 'return out;': raise PatchError('body does not end in `return out;`')
        # A shader that cuts pixels out ends in `discard_fragment(); return out;` for the cut ones, and writes its colour inside `if (!dm_disc)`:
        # the end a patcher means is that one's
        if self.lines[self.return_line - 1].strip() == 'discard_fragment();':
            self.return_line = next((i for i in range(self.return_line - 1, self.body_first, -1) if self.lines[i].strip() == 'return out;'), self.return_line)
        self.body_params = split_args(b['params'])
        self.has_fragcoord = any(p.endswith(' gl_FragCoord') for p in self.body_params)
        self.patched = sorted({l.split(MARK + 'patched ')[1].strip() for l in self.lines if MARK + 'patched ' in l})

    def body(self):
        """(line index, text) of each body statement line."""
        return [(i, self.lines[i]) for i in range(self.body_first, self.body_last)]

    def texture(self, member):
        if member not in self.members: raise PatchError(f'no texture `{member}` in the argument buffer')
        return f'{SET}.{member}', f'{SET}.{member}Smplr', self.members[member][0]

    def uniform(self, buf, byte_offset, comps='xyzw'):
        """Expression reading `comps` of the float4 row that holds byte_offset of uniform buffer `buf`."""
        if buf not in self.members: raise PatchError(f'no uniform buffer `{buf}`')
        row, first = divmod(byte_offset, 16)
        sw = 'xyzw'[first // 4:][:len(comps)] if comps != 'xyzw' or first else 'xyzw'
        return f'(*{SET}.{buf})._m0[{row}].{sw}'

    def samples(self, member):
        """Every plain sample statement of texture `member` in the body."""
        out, needle = [], f'{SET}.{member}.sample('
        for i, l in self.body():
            m = _DECL.match(l)
            if not m or needle not in m['expr']: continue
            at = m['expr'].index(needle) + len(needle) - 1
            args, end = call_args(m['expr'], at)
            a = split_args(args)
            tail = m['expr'][end:]
            if m['expr'].startswith('dm_bs('):
                _, e2 = call_args(m['expr'], len('dm_bs'))
                tail = m['expr'][e2:]
            sw = re.fullmatch(r'\.([xyzw]{1,4})', tail)
            if len(a) < 2 or not sw: continue
            out.append(Sample(i, m['ind'], m['type'], m['var'], member, a[0], a[1], a[2:], sw[1], m['expr']))
        return out

    def reads(self, member):
        """Every `T _n = <tex>.read(...).<swizzle>;` (texel fetch) statement of texture `member`: [(line, var, type, swizzle)]."""
        out, needle = [], f'{SET}.{member}.read('
        for i, l in self.body():
            m = _DECL.match(l)
            if not m or not m['expr'].startswith(needle): continue
            _, end = call_args(m['expr'], len(needle) - 1)
            sw = re.fullmatch(r'\.([xyzw]{1,4})', m['expr'][end:])
            if sw: out.append((i, m['var'], m['type'], sw[1]))
        return out

    def deps(self):
        """{var: set of vars / texture channels / inputs its value was computed from} over the body, by
        assignment (control flow ignored). A scalar taken from one component of a texture fetch
        (`float _a = _s.y;`) is recorded as that channel: `fp_t_tcb_A.y`."""
        fetched = {}
        for mem in self.members:
            if not mem.startswith('fp_t_') or mem.endswith(('Smplr', 'Smplr_w')): continue
            for s in self.samples(mem): fetched[s.var] = (mem, s.swizzle)
            for _, var, _, sw in self.reads(mem): fetched[var] = (mem, sw)
        self._fetched = fetched
        d = {}
        for _, l in self.body():
            m = re.match(r'^\s*(?:[\w<>]+ )?(_\d+) = (.*);$', l)
            if not m: continue
            c = re.fullmatch(r'(_\d+)\.([xyzw])', m[2])
            if c and c[1] in fetched:
                mem, sw = fetched[c[1]]
                d.setdefault(m[1], set()).add(f'{mem}.{sw["xyzw".index(c[2])]}' if "xyzw".index(c[2]) < len(sw) else mem)
                continue
            src = set(_VAR.findall(m[2])) | set(re.findall(r'fp_t_\w+?(?=\.|Smplr)', m[2])) | set(re.findall(r'\bin\.m_\d+', m[2]))
            if m[1] in fetched: src = {fetched[m[1]][0]}
            d.setdefault(m[1], set()).update(src - {m[1]})
        return d

    def output_sources(self):
        """{(output member, channel): set of texture members (or `member.channel`) that feed it} (transitive, approximate)."""
        d = self.deps()
        memo = {}

        def reach(v):
            seen, stack = set(), [v]
            while stack:
                x = stack.pop()
                if x in seen: continue
                seen.add(x); stack.extend(d.get(x, ()))
            return seen
        out = {}
        for _, l in self.body():
            m = re.match(r'^\s*out\.(m_\d+)(?:\.([xyzw]))? = (.*);$', l)
            if not m: continue
            src = set()
            for v, comp in re.findall(r'\b(_\d+)\b(?:\.([xyzw])\b)?', m[3]):
                if comp and v in self._fetched and 'xyzw'.index(comp) < len(self._fetched[v][1]):
                    src.add(f'{self._fetched[v][0]}.{self._fetched[v][1]["xyzw".index(comp)]}'); continue
                if v not in memo: memo[v] = {x for x in reach(v) if x.startswith('fp_t_')}
                src |= memo[v]
            out.setdefault((m[1], m[2] or 'xyzw'), set()).update(src)
        return out

    def output_constant(self, index, channel):
        """The literal a colour output channel is set to (`out.m_44.w = 0.0;`, followed back through plain copies), or None when it is computed."""
        name = self.outputs[index][1]
        one = {}
        for _, l in self.body():
            m = re.match(r'^\s*(?:[\w<>]+ )?(_\d+) = (.*);$', l)
            if m: one[m[1]] = None if m[1] in one else m[2]
        writes = [m[1] for _, l in self.body() if (m := re.match(rf'^\s*out\.{name}\.{channel} = (.*);$', l))]
        if len(writes) != 1: return None
        e = writes[0]
        for _ in range(8):
            if re.fullmatch(r'-?\d+\.\d+(e[+-]?\d+)?', e): return float(e)
            if not re.fullmatch(r'_\d+', e) or one.get(e) is None: return None
            e = one[e]
        return None

    def pure_expr(self, expr, limit=1500):
        """`expr` with every body local replaced by its definition, down to shader inputs, uniforms and literals, so it
        can be evaluated at the top of the body. None when a local is assigned more than once, comes from a texture, or
        the result grows past `limit` characters."""
        defs, many = {}, set()
        for _, l in self.body():
            m = re.match(r'^\s*(?:[\w<>]+ )?(_\d+) = (.*);$', l)
            if not m: continue
            if m[1] in defs: many.add(m[1])
            defs[m[1]] = m[2]

        def expand(e, depth):
            if depth > 32 or len(e) > limit: raise PatchError('expression too deep')

            def one(m):
                d = defs.get(m[0])
                if d is None or m[0] in many or '.sample(' in d or '.read(' in d or 'dfd' in d: raise PatchError('not a pure local')
                return '(' + expand(d, depth + 1) + ')'
            return _VAR.sub(one, e)
        try: out = expand(expr, 0)
        except PatchError: return None
        return out if len(out) <= limit else None

    # ---- edits -----------------------------------------------------------------------------
    def insert_after(self, line, new_lines): self._inserts.setdefault(line, []).extend(new_lines)

    def insert_before_return(self, new_lines):
        """Add lines at the end of the body, ahead of the chain's blend fix-up and the return."""
        at = self.return_line - 1
        if not self.lines[at].lstrip().startswith('dm_blend'): at = self.return_line
        self.insert_after(at - 1, new_lines)

    def add_module(self, name, code):
        if any(n == name for n, _ in self._modules) or any(l.startswith(f'{MARK}module {name}') for l in self.lines): return
        self._modules.append((name, code))

    def add_entry_param(self, decl, attr):
        """Append a parameter (`depth2d<float> nxr_scene_depth`, `[[texture(1)]]`) to the body and to every fragment entry point that calls it."""
        name = decl.split()[-1]
        if any(p.split()[-1] == name for p in self.body_params): return
        self.body_params.append(decl)
        self.lines[self.body_sig_line] = re.sub(r'\)$', f', {decl})', self.lines[self.body_sig_line])
        entries = 0
        for i, l in enumerate(self.lines):
            if re.match(r'^(?:\[\[[^\]]*\]\]\s*)?fragment \w+ \w+\(', l):
                self.lines[i] = re.sub(r'\)$', f', {decl} {attr})', l); entries += 1
            elif 'dm_body_main0(' in l and i != self.body_sig_line:
                at = l.index('dm_body_main0(') + len('dm_body_main0')
                args, end = call_args(l, at)
                self.lines[i] = l[:at] + f'({args}, {name})' + l[end:]
        if not entries: raise PatchError('no fragment entry point')

    def mark(self, patcher_id): self._marks = getattr(self, '_marks', []) + [patcher_id]

    def text(self):
        out = []
        for i, l in enumerate(self.lines):
            if i == self.out_struct_line:
                for name, code in self._modules: out += [f'{MARK}module {name}', code.rstrip('\n'), f'{MARK}end {name}', '']
                for p in getattr(self, '_marks', []): out.append(f'{MARK}patched {p}')
            out.append(l)
            out += self._inserts.get(i, [])
        return '\n'.join(out)


class Kernel:
    """A compute shader's MSL for the few patchers that take one: its lines, and the same marks as a pixel shader's."""
    kernel = True

    def __init__(self, text):
        self.lines = text.split('\n')
        at = [i for i, l in enumerate(self.lines) if l.startswith('kernel void main0(')]
        if len(at) != 1: raise PatchError('no single `kernel void main0`')
        self.sig_line = at[0]
        self.patched = sorted({l.split(MARK + 'patched ')[1].strip() for l in self.lines if MARK + 'patched ' in l})
        self._marks = []

    def mark(self, patch_id): self._marks.append(f'{MARK}patched {patch_id}')
    def text(self): return '\n'.join(self._marks + self.lines)
