#!/usr/bin/env python3
"""core/shader_patcher/apply.py with the `pcss` patcher in the table.

  python3 -m core.shader_patcher.apply_pcss --title <id> --extract ... --library ... --roles ... --patches <file> [--only pcss] [--compile] [--out <dir>]

The same command line and output as apply.py. It exists so a patch file that names `pcss` can be applied (and compile
checked) before the two registration lines are in patchers.py (docs/pcss_handoff.md, section 5); once they are, use
apply.py and delete this file.
"""
import sys
from pathlib import Path

if __package__ in (None, ''): sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from core.shader_patcher import apply, pcss                              # noqa: E402

if __name__ == '__main__':
    pcss.register()
    sys.exit(apply.main())
