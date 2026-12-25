#!/usr/bin/env python3
"""Finds timers that count frames in a Switch game's code: the ones that run twice as fast at 120 fps.

    frame_timers.py <main.patched.bin> [--end <hex end of the code>] [--json out.json]

The pattern: a float field is loaded, a fixed 1.0 is taken off (not a speed that was loaded or returned by a call), it is stored back to the same field, and it is compared with 0 close by.
For each one it says whether the instruction can be replaced by a call to a small shared helper (`call`), needs a helper that goes
back by x17 because lr is in use (`leaf`), or neither (`own`): that decides how much free code space a patch takes. lr is
taken as saved when a save leads to the place without a restore on the way, or every way on from it restores lr or makes
a call before returning.

It reads the file and changes nothing. How the list is used: playbooks/fps120.md. Example: recipes/bayonetta/fps_patches.py.
Needs capstone and numpy.
"""
import argparse
import functools
import json
import struct
import sys

FADD, FSUB = 0x1e202800, 0x1e203800
SCRATCH = ('lr', 'x16', 'x17', 'v31')


def _name(n):
    if n in ('lr', 'x30', 'w30'): return 'lr'
    if n[0] in 'xw' and n[1:].isdigit(): return 'x' + n[1:]
    if n[0] in 'bhsdqv' and n[1:].isdigit(): return 'v' + n[1:]
    return n


class Code:
    def __init__(self, data, end=None):
        import capstone
        import numpy as np
        self.w = np.frombuffer(data[:(end or len(data)) & ~3], dtype='<u4')
        self.md = capstone.Cs(capstone.CS_ARCH_ARM64, capstone.CS_MODE_ARM); self.md.detail = True
        self.ins = functools.lru_cache(None)(self._ins); self.regs = functools.lru_cache(None)(self._regs)

    def _ins(self, i):
        return next(self.md.disasm(struct.pack('<I', int(self.w[i])), i * 4), None) if 0 <= i < len(self.w) else None

    def _regs(self, i):
        x = self.ins(i); r, w = x.regs_access()
        return {_name(x.reg_name(k)) for k in r}, {_name(x.reg_name(k)) for k in w}

    def after(self, i):
        """Where the code can go on to inside the function. Jump tables are not followed."""
        x = self.ins(i); m = x.mnemonic
        if m in ('ret', 'br'): return []
        if m == 'b':
            t = x.operands[0].imm // 4
            return [t] if abs(t - i) < 6000 else []
        if m.startswith('b.') or m in ('cbz', 'cbnz', 'tbz', 'tbnz'): return [i + 1, x.operands[-1].imm // 4]
        return [i + 1]

    def _lr(self, i, what):
        x = self.ins(i)
        return x.mnemonic in what and 'x30' in x.op_str and 'sp' in x.op_str

    def _saved_before(self, site):
        for j in range(site - 1, max(0, site - 4000), -1):
            if self.ins(j) is None: return False
            if not self._lr(j, ('stp', 'str')): continue
            seen, todo = set(), [j + 1]
            while todo and len(seen) < 8000:
                k = todo.pop()
                if k in seen: continue
                seen.add(k)
                if k == site: return True
                if self.ins(k) is None or self._lr(k, ('ldp', 'ldr')): continue
                todo += self.after(k)
        return False

    def _restored_after(self, site):
        seen, todo = set(), self.after(site)
        while todo:
            k = todo.pop()
            if k in seen: continue
            seen.add(k); x = self.ins(k)
            if x is None or len(seen) > 6000 or x.mnemonic in ('ret', 'br') or self._lr(k, ('stp', 'str')): return False
            if self._lr(k, ('ldp', 'ldr')) or x.mnemonic in ('bl', 'blr'): continue
            go = self.after(k)
            if not go: return False                       # a tail call
            todo += go
        return bool(seen)

    def in_use(self, site, regs=SCRATCH):
        """The registers whose value from before the place is still read after it."""
        out = set()
        for r in regs:
            seen, todo = set(), self.after(site)
            while todo:
                k = todo.pop()
                if k in seen: continue
                seen.add(k)
                if self.ins(k) is None or len(seen) > 3000: out.add(r); break
                read, written = self.regs(k); m = self.ins(k).mnemonic
                if m == 'blr' and r in read: out.add(r); break
                if m in ('bl', 'blr', 'ret'): continue    # a call destroys all of them; `ret` reads lr, seen to by kind()
                if r in read: out.add(r); break
                if r not in written: todo += self.after(k)
        return out

    def kind(self, at):
        i = at // 4; used = self.in_use(i)
        if not used and (self._saved_before(i) or self._restored_after(i)): return 'call'
        return 'leaf' if not used - {'lr'} else 'own'

    def constant(self, i, reg, far=400):
        """The float a register holds at a place, when the last thing that wrote it is an fmov with a number. None otherwise:
        a step that was loaded or worked out may be the object's own speed, which is right already."""
        kept = 8 <= reg < 16                              # these keep their value through calls and to the function's end
        for j in range(i - 1, max(0, i - far), -1):
            x = self.ins(j)
            if x is None or (x.mnemonic in ('ret', 'b', 'br', 'bl', 'blr') and not kept): return None
            if kept and self._lr(j, ('stp', 'str')): return None              # the function's start
            if f'v{reg}' not in self.regs(j)[1] or (kept and '[sp' in x.op_str): continue
            w = int(self.w[j])
            if (w & 0xffe01fff) != (0x1e201000 | reg): return None
            b = w >> 13 & 255; e = (b >> 6 & 1 ^ 1) << 7 | (0x7c if b >> 6 & 1 else 0) | b >> 4 & 3
            return struct.unpack('<f', struct.pack('<I', b >> 7 << 31 | e << 23 | (b & 15) << 19))[0]
        return None

    def timers(self):
        import numpy as np
        out = []
        for i in np.nonzero((self.w & 0xffe0ec00) == FADD)[0]:
            i = int(i); w = int(self.w[i]); d, n, m = w & 31, w >> 5 & 31, w >> 16 & 31; sub = (w & 0xffe0fc00) == FSUB
            near = lambda j: int(self.w[j]) if 0 <= j < len(self.w) else 0
            st = next((near(j) for j in range(i + 1, i + 14) if near(j) >> 22 == 0x2f4 and near(j) & 31 == d), None)       # str s, [x, #]
            if st is None or st >> 5 & 31 in (29, 31): continue                                                           # on the stack: no field
            where = next((j for j in range(i - 1, i - 16, -1) if near(j) >> 22 == 0x2f5 and near(j) >> 5 & 0x1ffff == st >> 5 & 0x1ffff), None)
            if where is None: continue
            f = near(where) & 31
            if any(f'v{f}' in self.regs(j)[1] for j in range(where + 1, i) if self.ins(j)): continue                      # not the field any more
            if f not in ((n,) if sub else (n, m)) or self.constant(i, m if f == n else n) != (1.0 if sub else -1.0): continue
            if not any(near(j) & 0xfffffc1f == 0x1e202008 and near(j) >> 5 & 31 in (f, d) for j in range(where, i + 22)): continue
            out.append({'at': i * 4, 'word': w, 'field_register': f, 'field': (st >> 10 & 0xfff) * 4, 'patch': self.kind(i * 4)})
        return out


def main():
    p = argparse.ArgumentParser(description=__doc__.split('\n')[0]); p.add_argument('binary'); p.add_argument('--end'); p.add_argument('--json')
    a = p.parse_args()
    try: code = Code(open(a.binary, 'rb').read(), int(a.end, 16) if a.end else None)
    except ImportError as e: sys.exit(f'{e}. Install it with: python3 -m pip install capstone numpy')
    rows = code.timers(); count = lambda key: sorted({r[key] for r in rows}, key=lambda v: -sum(r[key] == v for r in rows))
    for r in rows: print(f"{r['at']:#x}  {r['word']:#x}  field +{r['field']:#x}  s{r['field_register']}  {r['patch']}")
    print(f'{len(rows)} timers; ' + ', '.join(f"{k} {sum(r['patch'] == k for r in rows)}" for k in count('patch')), file=sys.stderr)
    print('most used fields: ' + ', '.join(f"+{k:#x} ({sum(r['field'] == k for r in rows)})" for k in count('field')[:5]), file=sys.stderr)
    if a.json: open(a.json, 'w').write(json.dumps(rows, indent=1))


if __name__ == '__main__':
    main()
