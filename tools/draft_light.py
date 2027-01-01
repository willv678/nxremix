"""`nxremix.py draft-light --game X`: a first passes.json for `soft_light`, worked out from a dump (core/scanner/draft_light.py).

Without --write nothing in the recipe changes: the draft and the check pictures' settings go to <work>/light-draft.
"""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import added_passes
from core.scanner import draft_light as dl


def log_of(g, name: str) -> Path:
    """A dump by its name in <work>/dumps, or the path of a log"""
    d = g.work / 'dumps' / name / 'log.txt'; f = Path(name).expanduser()
    if d.is_file(): return d
    if f.is_file(): return f
    raise dl.NoDraft(f'no dump `{name}`: neither {d} nor a log file of that name')


def beside(log: Path, given: str | None, name: str) -> Path | None:
    d = Path(given).expanduser() if given else log.parent / name
    if given and not d.is_dir(): raise dl.NoDraft(f'no folder {d}')
    return d if d.is_dir() else None


def write(g, doc: dict, force: bool) -> list[str]:
    """Put the draft in the recipe. One that is there is kept in the work folder"""
    to, gf = g.dir / 'passes.json', g.dir / 'game.json'; said = []
    used = {i for ids in json.loads(gf.read_text())['shaders'].get('set_passes', {}).values() for i in ids} - {p['id'] for p in doc['passes']}
    if used: raise dl.NoDraft(f'looks of this recipe also use {", ".join(sorted(used))}, which a draft does not have: written over, the recipe would not load. Take what you need from {g.work}/light-draft/passes.json by hand')
    if to.exists():
        if not force: raise dl.NoDraft(f'{to} is there already. --force replaces it and keeps the old one in {g.work}/light-draft')
        d = g.work / 'light-draft'; n = next(i for i in range(1, 10000) if not (d / f'passes.old{i}.json').exists()); keep = g.guard(d / f'passes.old{n}.json')
        shutil.copyfile(to, keep); said.append(f'the one before is now {keep}')
    to.write_text(json.dumps(doc, indent=1) + '\n'); text = gf.read_text(); cfg = json.loads(text)
    if cfg['shaders'].get('passes') != 'passes.json': cfg['shaders']['passes'] = 'passes.json'; gf.write_text(json.dumps(cfg, indent=1, ensure_ascii=text.isascii()) + '\n')
    return [f'written: {to}. No look uses it yet: compare takes it by name', *said]


def cmd(g, a) -> int:
    try:
        log = log_of(g, a.log or a.name); m = g.shader_map(); picks = dl.read_picks(a.pick)
        d = dl.draft(log, beside(log, a.blocks, 'cb'), beside(log, a.pictures, 'tex'), picks, m)
        dl.join(d, [(n, dl.draft(x := log_of(g, n), beside(x, None, 'cb'), beside(x, None, 'tex'), picks, m)) for n in a.also])
        if 'camera' in d.doc['watch']: added_passes.steps_file(d.doc, ['soft_light'], (), m or None)               # what `apply` will ask of it
        out = g.guard(g.work / 'light-draft'); out.mkdir(parents=True, exist_ok=True)
        (out / 'passes.json').write_text(json.dumps(d.doc, indent=1) + '\n')
        (out / 'checks.json').write_text(json.dumps([{**c, 'compare': [x for k, v in c['define'].items() for x in ('--define-b', f'soft_light:{k}={v}')]} for c in d.checks], indent=1) + '\n')
        said = dl.tell(d, g.name)
        if a.write:
            if 'camera' not in d.doc['watch']: raise dl.NoDraft('a draft without a camera cannot run: it is not put in the recipe. Give the number blocks with --blocks')
            said += ['', *write(g, d.doc, a.force)]
        else: said += ['', f'draft       {out}/passes.json', f'checks      {out}/checks.json', 'Put it in the recipe with --write; another choice with --pick <part>=<number>']
        print('\n'.join(said)); return 0
    except (dl.NoDraft, added_passes.PassError) as e: print(f'nxremix draft-light: {e}', file=sys.stderr); return 1


def add_args(s) -> None:
    s.description = 'A first passes.json for soft_light from a dump of a 3D scene: what it chose, how sure it is, why, and what else it could be. The game is not started'
    s.add_argument('--name', default='scene', help='the dump to read, as `dump --name` called it'); s.add_argument('--log', help='a log with a pass dump in it, in place of --name')
    s.add_argument('--blocks', metavar='FOLDER', help='the number blocks of that run (DM_NVN_CBDUMP). Default: cb beside the log'); s.add_argument('--pictures', metavar='FOLDER', help='its pictures (texdump). Default: tex beside the log')
    s.add_argument('--also', action='append', default=[], metavar='NAME', help='a dump of another place, by name or log: its shaders are watched too, and what differs is said')
    s.add_argument('--pick', action='append', default=[], metavar='PART=N', help='take alternative N of a part, such as normals=2')
    s.add_argument('--write', action='store_true', help='put it in the recipe'); s.add_argument('--force', action='store_true', help='with --write: replace a passes.json that is there; the old one is kept in the work folder')
