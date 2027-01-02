#!/usr/bin/env python3
"""What each recipe knows, in one page, and which recipe helps with a new game.

  report.py [--game SLUG] [--check]     write recipes/<slug>/REPORT.md (every recipe without --game);
                                        --check writes nothing and fails when a report is out of date
  nxremix.py lookup <title ID | build ID | name | engine>

REPORT.md is generated from files that cannot go stale on their own: `game.json`, the resolution profile's sites,
the shadow module's groups, and `findings.json`. Do not edit it by hand.

findings.json holds only what the recipe's code does not already say:
  ladder    {row id of playbooks/remaster_ladder.md: {"state": done|partial|possible|blocked|untried, "note": "..."}}
  findings  [{"id", "area", "status": confirmed|candidate|dead_end, "title", "offsets": ["0x..."], "how", "evidence"}]
Dead ends count as much as successes: they are what the next person would otherwise try again.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path: sys.path.insert(0, str(REPO))

LADDER = REPO / 'playbooks/remaster_ladder.md'
AREAS = ('resolution', 'shadows', 'culling', 'fps', 'memory', 'shaders', 'textures', 'crash', 'host', 'input')
STATUSES = ('confirmed', 'candidate', 'dead_end')
STATES = ('done', 'partial', 'possible', 'blocked', 'untried')
# game.json `features` → the ladder row that must say `done` or `partial` for the claim to hold
FEATURE_ROWS = {'res_unlock': 'native_res', 'ultrawide': 'ultrawide', 'fps_unlock': 'fps120', 'shadows': 'shadow_res',
                'draw_dist': 'draw_dist', 'lighting': 'tonemap', 'ao': 'ao', 'ssgi': 'bounce', 'pbr_textures': 'textures',
                'shell_grass': 'grass', 'clouds': 'water_sky'}
# words in an engine name that say nothing about which engine it is
ENGINE_NOISE = frozenset('the a an of in and own engine engines game games nintendo soft software form middleware vulkan nvn opengl wii switch '
                         'unknown house studio studios inc s'.split())


def ladder_rows(path: Path = LADDER) -> list[tuple[str, str, str]]:
    """[(section, row id, what the player notices)] in the playbook's order."""
    rows, section = [], ''
    for line in path.read_text().splitlines():
        if line.startswith('## '): section = line[3:].strip()
        m = re.match(r'\|\s*`([a-z0-9_]+)`\s*\|\s*([^|]+?)\s*\|', line)
        if m and re.match(r'[A-Z]\. ', section): rows.append((section, m[1], m[2]))
    return rows


def _module(path: Path):
    spec = importlib.util.spec_from_file_location(f'nxr_report_{re.sub("[^a-zA-Z0-9]", "_", path.parent.name)}_{path.stem}', path)
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    return mod


def load(recipe: Path) -> tuple[dict, dict]:
    """(game.json, findings.json or an empty one)."""
    cfg = json.loads((recipe / 'game.json').read_text())
    f = recipe / 'findings.json'
    return cfg, json.loads(f.read_text()) if f.is_file() else {}


def check_findings(doc, cfg: dict) -> list[str]:
    """Problems in one findings.json."""
    if not isinstance(doc, dict): return ['findings.json: root must be an object']
    errors = []
    known = {r[1] for r in ladder_rows()}
    ladder = doc.get('ladder', {})
    if not isinstance(ladder, dict): errors.append('findings.json: `ladder` must be an object'); ladder = {}
    for row, v in ladder.items():
        if row not in known: errors.append(f'findings.json: ladder row `{row}` is not in playbooks/remaster_ladder.md')
        if not isinstance(v, dict) or v.get('state') not in STATES: errors.append(f'findings.json: ladder.{row}.state must be one of {STATES}'); continue
        if v['state'] in ('partial', 'blocked') and not v.get('note'): errors.append(f'findings.json: ladder.{row} is `{v["state"]}`: say why in `note`')
    for feat in cfg.get('features') or []:
        row = FEATURE_ROWS.get(feat)
        if not row: continue
        entry = ladder.get(row)
        if not isinstance(entry, dict) or entry.get('state') not in ('done', 'partial'):
            errors.append(f'game.json claims `{feat}` but findings.json ladder.{row} is not done or partial')
    seen = set()
    rows = doc.get('findings', [])
    if not isinstance(rows, list): return errors + ['findings.json: `findings` must be a list']
    for i, f in enumerate(rows):
        where = f'findings.json: findings[{i}]'
        if not isinstance(f, dict): errors.append(f'{where} must be an object'); continue
        for k in ('id', 'area', 'status', 'title', 'evidence'):
            if not isinstance(f.get(k), str) or not f[k].strip(): errors.append(f'{where}: missing `{k}`')
        if f.get('id') in seen: errors.append(f'{where}: id `{f.get("id")}` is used twice')
        seen.add(f.get('id'))
        if f.get('area') not in AREAS: errors.append(f'{where}: area must be one of {AREAS}')
        if f.get('status') not in STATUSES: errors.append(f'{where}: status must be one of {STATUSES}')
        offsets = f.get('offsets', [])
        bad = [o for o in offsets if not re.fullmatch(r'0x[0-9a-f]+', str(o))] if isinstance(offsets, list) else ['not a list']
        if bad: errors.append(f'{where}: offsets must be lowercase 0x hex strings ({", ".join(map(str, bad))})')
    return errors


def _site_lines(recipe: Path, cfg: dict) -> list[str]:
    """Every confirmed binary site the recipe's own code patches."""
    out = []
    prof = _module(recipe / cfg['res_profile']).PROFILE
    for group, what in (prof.groups or {}).items():
        sites = [s for s in prof.sites if s.group == group]
        if not sites: continue
        out += [f'**{group}**: {what}', '', '| offset | what |', '|---|---|']
        out += [f'| `{s.offset:#x}` | {s.note} |' for s in sites] + ['']
    smod = _module(recipe / cfg['shadows']['module'])
    # `res4k` and `pools` in FE3H's module repeat the profile's rows; list a group only for offsets not shown yet
    shown = {s.offset for s in prof.sites}
    for group, table in smod.GROUPS.items():
        rows = {o: r for o, r in table.items() if o not in shown} if isinstance(table, dict) else {}
        if not rows: continue
        shown |= set(rows)
        if len(rows) > 60:                                          # a patch of hundreds of words: what it does, not each word
            kinds = {}
            for o, r in sorted(rows.items()): kinds.setdefault((r[0], ', '.join(r[2])), []).append(o)
            out += [f'**{group}** (`{cfg["shadows"]["module"]}`): {len(rows)} words', '', '| what | words | first at | choices |', '|---|---|---|---|']
            out += [f'| {w} | {len(v)} | `{v[0]:#x}` | {c} |' for (w, c), v in kinds.items()] + ['']
            continue
        out += [f'**{group}** (`{cfg["shadows"]["module"]}`)', '', '| offset | what | choices |', '|---|---|---|']
        out += [f'| `{o:#x}` | {r[0]} | {", ".join(r[2])} |' for o, r in sorted(rows.items())] + ['']
    return out or ['None yet. `res_candidates.tsv` lists places to look.', '']


def host_lines(cfg: dict) -> list[str]:
    """Which nxnative code the recipe needs, one line per host."""
    out = []
    refs = [('', cfg.get('host_ref'))] + [(f' for sets {", ".join(f"`{s}`" for s in r.get("sets", []))}', r) for r in (cfg.get('shaders') or {}).get('host_refs', [])]
    for where, r in refs:
        if not r: continue
        at = f'`{r["branch"]}` at `{r["commit"]}` in {r["repo"]}' if r.get('commit') else f'the newest `{r["branch"]}` in https://github.com/willv678/nxnative' if r.get('branch') else 'not named'
        out.append(f'Host{where}: {at}' + (f'. {r["note"]}' if r.get('note') else ''))
    return out


def apply_command(slug: str, cfg: dict) -> str | None:
    """The `apply` line for game.json `recommended` ({'res', 'shadows', 'shaders'}, each optional)."""
    args = ' '.join(f'--{k} {cfg["recommended"][k]}' for k in ('res', 'shadows', 'shaders') if k in (cfg.get('recommended') or {}))
    return f'python3 tools/nxremix.py apply --game {slug} {args}' if args else None


def render(recipe: Path) -> str:
    cfg, doc = load(recipe)
    out = [f'# {cfg["name"]}: what we know', '',
           '<!-- Generated by tools/report.py from game.json, findings.json and the recipe\'s own tables. Do not edit. -->', '',
           '| | |', '|---|---|', f'| Title ID | `{cfg["title_id"]}` |', f'| Version | {cfg.get("game_version") or "not recorded"} |',
           f'| Build ID (`main`) | `{cfg.get("build_id") or "not recorded"}` |', f'| Engine | {cfg.get("engine") or "unknown"} |',
           f'| Graphics | {(cfg.get("backend") or "nvn").upper() if (cfg.get("backend") or "nvn") == "nvn" else (cfg["backend"]).capitalize()} |',
           f'| Status | `{cfg.get("status") or "draft"}` |', f'| Shader sets | {", ".join(f"`{s}`" for s in cfg["shaders"]["sets"])} |', '']
    if doc.get('summary'): out += [doc['summary'], '']
    if apply_command(recipe.name, cfg): out += [f'Recommended: `{apply_command(recipe.name, cfg)}`', '']
    out += [f'- {l}' for l in host_lines(cfg)] + ([''] if host_lines(cfg) else [])
    out += ['Offsets hold only for the build ID above. On any other build, check the stock bytes first.', '', '## The ladder', '',
            'Rows are explained in [remaster_ladder.md](../../playbooks/remaster_ladder.md).', '', '| row | state | note |', '|---|---|---|']
    ladder = doc.get('ladder', {})
    untried = []
    for _, row, what in ladder_rows():
        v = ladder.get(row, {'state': 'untried'})
        if v['state'] == 'untried' and not v.get('note'): untried.append(f'`{row}`'); continue
        out.append(f'| `{row}` | **{v["state"]}** | {v.get("note") or what} |')
    out += ['', f'Not tried: {", ".join(untried)}.' if untried else 'Every row has been looked at.', '']
    findings = doc.get('findings', [])
    for status, head in (('dead_end', 'Dead ends (do not repeat these)'), ('confirmed', 'Confirmed'), ('candidate', 'Candidates (not proven)')):
        rows = [f for f in findings if f['status'] == status]
        if not rows: continue
        out += [f'## {head}', '']
        for f in rows:
            off = f' {", ".join(f"`{o}`" for o in f["offsets"])}.' if f.get('offsets') else ''
            how = f' Found by: {f["how"]}' if f.get('how') else ''
            out.append(f'- **{f["title"]}** ({f["area"]}).{off} {f["evidence"]}{how}')
        out.append('')
    out += ['## Binary sites this recipe patches', ''] + _site_lines(recipe, cfg)
    return '\n'.join(out).rstrip() + '\n'


# ---- lookup --------------------------------------------------------------------------------------
def engine_words(text: str) -> set[str]:
    return {w for w in re.findall(r'[a-z][a-z0-9]+', (text or '').lower()) if w not in ENGINE_NOISE}


def nxnative_game(title: str, nxnative) -> dict | None:
    """The row nxnative's games table has for a title ID → {'name', 'engine', 'graphics'}, or None."""
    f = Path(nxnative).expanduser() / 'dm/games/README.md'
    if not f.is_file(): return None
    for line in f.read_text(errors='replace').splitlines():
        c = [x.strip() for x in line.strip().strip('|').split('|')]
        if line.startswith('|') and len(c) >= 6 and c[1].strip('`').upper() == title.upper():
            return {'name': re.sub(r'\[([^\]]+)\]\([^)]*\)', r'\1', c[0]), 'engine': c[4], 'graphics': c[5], 'rate': re.sub(r'\[([^\]]+)\]\([^)]*\)', r'\1', re.sub(r'<!--.*?-->\s*', '', c[6])) if len(c) > 6 else ''}
    return None


def lookup(query: str, recipes: Path | None = None, nxnative='~/dev/nxnative') -> dict:
    """→ {'exact': [slug], 'engine': [slug], 'known_as': nxnative's row or None, 'words': the engine words that were compared}."""
    root = Path(recipes or REPO / 'recipes')
    q = query.strip().lower()
    cfgs = {p.parent.name: json.loads(p.read_text()) for p in sorted(root.glob('*/game.json'))}
    is_hex = bool(re.fullmatch(r'[0-9a-f]{8,64}', q))
    exact = [s for s, c in cfgs.items() if c['title_id'].lower() == q or s == q
             or (is_hex and (c.get('build_id') or '').lower() and (c['build_id'].lower().startswith(q) or q.startswith(c['build_id'].lower())))
             or (not is_hex and len(q) >= 4 and q in c['name'].lower())]
    known = nxnative_game(q, nxnative) if re.fullmatch(r'[0-9a-f]{16}', q) and not exact else None
    words = engine_words(known['engine']) if known else set() if is_hex else engine_words(query)
    same = [s for s, c in cfgs.items() if s not in exact and words & engine_words(c.get('engine'))]
    return {'exact': exact, 'engine': same, 'known_as': known, 'words': sorted(words)}


def brief(recipe: Path, engine_only: bool = False) -> list[str]:
    """A recipe in a few lines for a terminal: what is done, what failed, where the rest is."""
    cfg, doc = load(recipe)
    ladder = doc.get('ladder', {})
    def at(*states): return [r for _, r, _ in ladder_rows() if ladder.get(r, {}).get('state') in states]
    out = [f'{cfg["name"]} ({cfg["title_id"]}), engine {cfg.get("engine") or "unknown"}, status {cfg.get("status")}',
           f'  report    recipes/{recipe.name}/REPORT.md', f'  working   {", ".join(at("done")) or "nothing yet"}']
    if at('partial'): out.append(f'  partly    {", ".join(at("partial"))}')
    if at('blocked'): out.append(f'  blocked   {", ".join(at("blocked"))}')
    dead = [f['title'] for f in doc.get('findings', []) if f['status'] == 'dead_end']
    out += [f'  dead end  {t}' for t in dead]
    if not engine_only:
        out += [f'  {l}' for l in host_lines(cfg)]
        out.append(f'  next      {apply_command(recipe.name, cfg) or f"python3 tools/nxremix.py status --game {recipe.name}"}')
    return out


def print_lookup(query: str, recipes: Path | None = None, nxnative='~/dev/nxnative') -> dict:
    root = Path(recipes or REPO / 'recipes')
    r = lookup(query, root, nxnative)
    for s in r['exact']: print('RECIPE  ' + '\n'.join(brief(root / s)))
    if r['known_as']: print(f'No recipe yet. nxnative knows this title: {r["known_as"]["name"]}, engine {r["known_as"]["engine"]}, {r["known_as"]["graphics"]}.'
                           + (f' It already does: {r["known_as"]["rate"]}.' if r['known_as'].get('rate') else '') + f' Read first: dm/games/{query.strip().upper()}/README.md in nxnative.')
    elif not r['exact']: print(f'No recipe matches `{query}`.')
    if r['engine']:
        print(f'\nSame engine ({", ".join(r["words"])}). Offsets do not carry over; the methods and shader hooks may:')
        for s in r['engine']: print('\n' + '\n'.join(brief(root / s, engine_only=True)))
    if not r['exact']: print('\nWhat to try, in order: playbooks/remaster_ladder.md')
    return r


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--game'); ap.add_argument('--recipes', type=Path, default=REPO / 'recipes'); ap.add_argument('--check', action='store_true')
    a = ap.parse_args(argv)
    dirs = [a.recipes / a.game] if a.game else sorted(p.parent for p in a.recipes.glob('*/game.json'))
    rc = 0
    for d in dirs:
        cfg, doc = load(d)
        errors = check_findings(doc, cfg) if (d / 'findings.json').is_file() else ['no findings.json']
        if errors: print(f'{d.name}: ' + '\n  '.join(errors), file=sys.stderr); rc = 1; continue
        text, f = render(d), d / 'REPORT.md'
        same = f.is_file() and f.read_text() == text
        if a.check:
            if not same: print(f'{d.name}: REPORT.md is out of date (run python3 tools/report.py)', file=sys.stderr); rc = 1
        elif not same: f.write_text(text); print(f'wrote {f}')
        else: print(f'{d.name}: up to date')
    return rc


if __name__ == '__main__':
    sys.exit(main())
