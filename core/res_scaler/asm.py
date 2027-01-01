"""Our own code over a game's: an assembly file turned into `code` sites (patcher.py).

  python3 -m core.res_scaler.asm <file.s> <stock binary>     prints the CODE table of a recipe

The file starts with `.set B, <address of its first byte>` and marks each piece with `s_<hex address>:` and `e_<hex address>:`; `.org` puts it there.
A recipe keeps the new words and a checksum of what was there, never the game's own code: undoing takes the kept original.
"""
from __future__ import annotations
import hashlib, re, struct, subprocess, sys, tempfile
from pathlib import Path


def digest(data: bytes) -> str: return hashlib.sha256(data).hexdigest()[:16]


def pieces(source: Path) -> list[tuple[int, tuple]]:
    """[(address, words)] of every marked piece. Needs Apple's command line tools."""
    text = Path(source).read_text(); base = int(re.search(r'^\.set B, *(\w+)', text, re.M)[1], 0)
    with tempfile.TemporaryDirectory() as d:
        o = Path(d) / 'a.o'
        subprocess.run(['clang', '-arch', 'arm64', '-c', str(source), '-o', str(o)], check=True)
        syms = {p[2]: int(p[0], 16) for p in map(str.split, subprocess.run(['nm', str(o)], check=True, capture_output=True, text=True).stdout.splitlines()) if len(p) == 3}
        size, off = re.search(r'sectname __text.*?size (0x\w+)\s+offset (\d+)', subprocess.run(['otool', '-l', str(o)], check=True, capture_output=True, text=True).stdout, re.S).groups()
        code = o.read_bytes()[int(off):int(off) + int(size, 16)]
    out = []
    for name, at in sorted(syms.items(), key=lambda s: s[1]):
        if not (m := re.fullmatch(r's_([0-9a-f]+)', name)): continue
        a, end = int(m[1], 16), syms[f'e_{m[1]}']
        if at != a - base: raise ValueError(f'{name} is at {at + base:#x}')
        out.append((a, struct.unpack(f'<{(end - at) // 4}I', code[at:end])))
    return out


def table(source: Path, stock: bytes) -> str:
    rows = []
    for a, words in pieces(source):
        lines = [', '.join(f'{w:#010x}' for w in words[i:i + 12]) for i in range(0, len(words), 12)]
        rows.append(f"    ({a:#x}, '{digest(stock[a:a + 4 * len(words)])}', (\n        " + ',\n        '.join(lines) + ',)),')
    return 'CODE = (\n' + '\n'.join(rows) + '\n)\n'


if __name__ == '__main__': print(table(Path(sys.argv[1]), Path(sys.argv[2]).expanduser().read_bytes()), end='')
