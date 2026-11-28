#!/usr/bin/env python3
"""Offline check of the character next-gen patches against a game's real shaders. Nothing is launched.

  python3 -m core.shader_patcher.char_nextgen_verify --title <id> --extract <build>/extract/<version> \\
      --library <build>/shader/cache/b-<chain> --roles recipes/<game>/shader_roles.json \\
      --patches recipes/<game>/char_nextgen_patches.json [--base recipes/<game>/shader_patches.json --with <patch id>]... \\
      [--no-compile] [--out <dir outside the repository>]

Two passes over the stock MSL, read from the library in place:
  recipe   the patches as the recipe selects them, chained after the --with patches of --base (char_npr_p5);
  all      the char_nextgen patch on every shader that has its ramp sampler, cloth included (passthrough), so the
           hooks are proven to be found and to compile in every permutation.
Each patched shader is then compiled with the Metal compiler, one at a time on one core, with the build's own flags.
Any diagnostic at all (error or warning) fails the check. Exit status 0 only when every selected shader was patched
and compiled silently.
"""
import argparse, json, subprocess, sys, tempfile, time
from collections import Counter
from pathlib import Path

if __package__ in (None, ''): sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from core.shader_patcher import apply as apply_mod                      # noqa: E402
from core.shader_patcher import char_nextgen                            # noqa: E402,F401  (registers the patchers)


def diagnostics(text, min_os='26.0'):
    """Everything the Metal compiler prints for one shader ('' = silent)."""
    with tempfile.TemporaryDirectory() as w:
        src = Path(w) / 'u.metal'; src.write_text(text)
        r = subprocess.run(['xcrun', '-sdk', 'macosx', 'metal', *apply_mod.METAL, f'-mmacosx-version-min={min_os}', str(src), '-o', str(Path(w) / 'u.air')],
                           capture_output=True, text=True)
        return (r.stderr + ('' if r.returncode == 0 else f'\nexit {r.returncode}')).strip()


def all_pass(patches, patch_id='char_nextgen'):
    """The char_nextgen patch widened to every shader with its ramp sampler."""
    p = json.loads(json.dumps(next(x for x in patches['patches'] if x['id'] == patch_id)))
    p['id'] = patch_id + '_all'; p['select'].pop('has_samplers_any', None); p.setdefault('params', {})['passthrough'] = True
    return p


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for a in ('--title', '--extract', '--library', '--roles', '--patches'): ap.add_argument(a, required=True)
    ap.add_argument('--base'); ap.add_argument('--with', dest='with_', action='append', default=[])
    ap.add_argument('--no-compile', action='store_true'); ap.add_argument('--out')
    a = ap.parse_args()
    roles = json.loads(Path(a.roles).read_text()); ours = json.loads(Path(a.patches).read_text())
    base = [p for p in json.loads(Path(a.base).read_text())['patches'] if p['id'] in a.with_] if a.base else []
    if len(base) != len(a.with_): raise SystemExit(f'--with: not all of {a.with_} are in {a.base}')
    passes = {'recipe': base + ours['patches'], 'all': base + [all_pass(ours)]}
    bad = 0
    for name, plist in passes.items():
        report, texts = apply_mod.run(a.title, a.extract, a.library, roles, {'patches': plist}, out=(Path(a.out) / name) if a.out else None)
        print(f'[{name}] {len(texts)} shader(s) patched')
        for pid, r in report.items():
            print(f'  {pid}: selected {r["selected"]}, patched {r["patched"]}, hooks {dict(r["hooks"])}')
            for why, n in r['notes'].most_common(): print(f'      {n} with {why}')
            for why, n in r['skipped'].most_common(): print(f'      SKIPPED {n}: {why}'); bad += n
        if a.no_compile: continue
        t0, noisy = time.time(), Counter()
        for i, (key, text) in enumerate(sorted(texts.items())):
            d = diagnostics(text)
            if d:
                noisy['error' if 'error' in d or 'exit' in d else 'warning'] += 1
                if sum(noisy.values()) <= 3: print(f'      {key}: {d[:600]}')
        bad += sum(noisy.values())
        print(f'  compiled {len(texts)} in {time.time() - t0:.0f} s: {noisy["error"]} with errors, {noisy["warning"]} with warnings')
    print('OK' if not bad else f'FAILED ({bad})')
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
