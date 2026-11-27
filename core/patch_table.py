#!/usr/bin/env python3
"""Apply a table of binary patches to one file, checking every old value first.

  patch_table.py <table.tsv> <file> [--check] [--revert]

Table columns (tab separated, '#' comments, one header row): offset, kind (u32 or u64,
little endian), was, now, note. A row already holding `now` is left alone, so applying twice
is harmless. Any row holding neither `was` nor `now` stops the run before anything is written.
--check reports the state of each row and writes nothing. --revert writes `was` back.
"""
import struct, sys
from pathlib import Path

FMT = {'u32': '<I', 'u64': '<Q'}


def rows(table: Path):
    out = []
    for line in table.read_text().splitlines():
        if not line.strip() or line.startswith('#') or line.startswith('offset\t'): continue
        off, kind, was, now, *note = line.split('\t')
        out.append((int(off, 16), FMT[kind], int(was, 16), int(now, 16), note[0] if note else ''))
    return out


def main():
    args = [a for a in sys.argv[1:] if not a.startswith('--')]
    if len(args) != 2: sys.exit(__doc__)
    check, revert = '--check' in sys.argv, '--revert' in sys.argv
    table, target = Path(args[0]), Path(args[1])
    data = bytearray(target.read_bytes()); todo = []; bad = 0
    for off, fmt, was, now, note in rows(table):
        if revert: was, now = now, was
        cur = struct.unpack_from(fmt, data, off)[0]
        state = 'done' if cur == now else 'todo' if cur == was else 'UNEXPECTED'
        if check or state == 'UNEXPECTED': print(f'{off:#x}\t{state}\t{cur:#x}\t{note}')
        if state == 'UNEXPECTED': bad += 1
        if state == 'todo': todo.append((off, fmt, now))
    if bad: sys.exit(f'{bad} rows hold neither value: nothing written')
    if check: return
    for off, fmt, now in todo: struct.pack_into(fmt, data, off, now)
    if todo: target.write_bytes(data)
    print(f'{target}: {len(todo)} rows written, {len(rows(table)) - len(todo)} already in place')


if __name__ == '__main__': main()
