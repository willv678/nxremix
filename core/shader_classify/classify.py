#!/usr/bin/env python3
"""Classify a game's shaders into roles from a recipe's rules.

  python3 -m core.shader_classify.classify --title <id> --extract <build>/extract/<version> \\
      --rules recipes/<game>/classify_rules.json --out recipes/<game>/shader_roles.json \\
      [--main-bin <decompressed main>] [--library <build>/shader/cache/b-<chain>] [--passdump <file>]...

Evidence, strongest first:
1. Engine names (core.shader_classify.ktgl_reflect): the technique a shader was generated from
   and its feature list. A rule matches on those.
2. Where the shader comes from (the `source` column of nxnative's shader_map.tsv).
3. Sampler / uniform names of the shader's own reflection.
A pass dump, when given, is not used to assign roles; it is a cross-check: the kinds of pass each
role was seen drawing in are tallied, and the rules' `expect` lists flag contradictions.
With --library, pixel shaders that write a G-buffer get their layout traced (which sampler feeds
which output channel) through core.shader_patcher.msl.

The output holds shader keys (hashes), role labels, and the engine's technique / feature
identifiers that justify them. No shader code.
"""
import argparse, json, re, sys
from collections import Counter, defaultdict
from pathlib import Path

if __package__ in (None, ''): sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from core import nxn                                              # noqa: E402
from core.shader_classify import ktgl_reflect, passdump           # noqa: E402

STAGES = {'vertex': 'vs', 'pixel': 'ps', 'compute': 'cs', 'geometry': 'gs'}


def family(technique):
    return technique.split('-')[0] if technique else None


def matches(when, s):
    """One rule's `when` against one shader's facts. Every key given must hold."""
    feats, names = set(s['features']), set(s['samplers']) | set(s['uniforms'])
    for k, v in when.items():
        if k == 'keys' and s['key'] not in v: return False
        elif k == 'family' and family(s['technique']) not in v: return False
        elif k == 'technique_regex' and not (s['technique'] and re.search(v, s['technique'])): return False
        elif k == 'features_any' and not feats & set(v): return False
        elif k == 'features_all' and not set(v) <= feats: return False
        elif k == 'features_none' and feats & set(v): return False
        elif k == 'source_regex' and not re.search(v, s['source']): return False
        elif k == 'stage' and s['stage'] not in v: return False
        elif k == 'names_any' and not names & set(v): return False
        elif k == 'names_regex' and not any(re.search(v, n) for n in names): return False
    return True


def classify(shaders, rules):
    """shaders: {key: facts}; rules: the recipe's ordered list. → {key: (role, sub, rule index)}; no match → the recipe's default."""
    out = {}
    for key, s in shaders.items():
        for i, r in enumerate(rules['rules']):
            if matches(r['when'], s):
                out[key] = (r['role'], r.get('sub'), i); break
        else: out[key] = (rules.get('default', 'UNCLASSIFIED'), None, None)
    return out


def gbuffer_layout(lib, shaders, roles):
    """Per role: {'color<i>.<channel>': {'<sampler>.<channel>': shader count}} over pixel shaders with the GBuffer feature."""
    from core.shader_patcher.msl import Msl, PatchError
    out = defaultdict(lambda: defaultdict(Counter))
    counted = Counter()
    for key, s in shaders.items():
        if s['stage'] != 'ps' or 'GBuffer' not in s['features'] or not lib.has_msl(key): continue
        try: m = Msl(lib.msl(key))
        except PatchError: continue
        by_member = {ktgl_reflect.texture_member(reg): name for name, reg in s['samplers'].items()}
        idx = {name: i for i, (_, name) in m.outputs.items()}
        role = roles[key][0]; counted[role] += 1
        for (member, ch), srcs in m.output_sources().items():
            for src in srcs:
                tex, _, c = src.partition('.')
                if tex in by_member: out[role][f'color{idx[member]}.{ch}'][by_member[tex] + ('.' + c if c else '')] += 1
    return {role: {'shaders': counted[role], 'channels': {k: dict(sorted(v.items(), key=lambda kv: -kv[1])) for k, v in sorted(chans.items())}}
            for role, chans in sorted(out.items())}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--title', required=True); ap.add_argument('--extract', required=True); ap.add_argument('--rules', required=True)
    ap.add_argument('--out', required=True); ap.add_argument('--main-bin'); ap.add_argument('--library'); ap.add_argument('--passdump', action='append', default=[])
    a = ap.parse_args()
    rules = json.loads(Path(a.rules).read_text())
    src = ktgl_reflect.Sources(a.extract, a.main_bin)
    shaders = {}
    for key, row in nxn.read_shader_map(a.title).items():
        d = src.describe(row['source'])
        shaders[key] = {'key': key, 'stage': STAGES.get(row['stage'], row['stage']), 'source': row['source'], **d}
    roles = classify(shaders, rules)

    # cross-check against pass dumps
    seen = defaultdict(Counter); phase = {}
    composite = set()
    for f in a.passdump:
        passes = passdump.parse(f)
        kinds, ph = passdump.shader_passes(passes)
        for k, c in kinds.items(): seen[k].update(c)
        for k, v in ph.items(): phase[k] = v if phase.get(k, v) == v else 'both'
        composite.update(ps for _, ps in passdump.first_final_pass(passes)[1])
    conflicts = []
    for key, c in seen.items():
        if key not in roles: continue
        role, sub, i = roles[key]
        expect = rules['roles'].get(role, {}).get('expect_pass_kinds')
        if expect and not set(c) <= set(expect): conflicts.append({'key': key, 'role': role, 'seen': dict(c), 'expected': expect})

    out = {
        'title_id': a.title,
        'generated_by': 'core/shader_classify/classify.py',
        'rules': a.rules,
        'note': 'Shader keys are nxnative dm_ctl hashes. technique / features are the engine\'s own identifiers for the shader generator options; no shader code is stored here.',
        'roles': {r: {**{k: v for k, v in info.items() if k != 'expect_pass_kinds'}, 'count': sum(1 for x in roles.values() if x[0] == r)} for r, info in rules['roles'].items()},
        'counts_by_stage': {r: dict(sorted(Counter(shaders[k]['stage'] for k, x in roles.items() if x[0] == r).items())) for r in rules['roles']},
        'pass_dump_check': {'dumps': len(a.passdump), 'shaders_seen': len(seen), 'conflicts': conflicts,
                            'composite_candidates': sorted(composite),
                            'kinds_by_role': {r: dict(sorted(sum((seen[k] for k, x in roles.items() if x[0] == r and k in seen), Counter()).items())) for r in rules['roles']}},
    }
    if a.library:
        lib = nxn.Library(a.library)
        out['chain'] = lib.chain
        out['gbuffer_layout'] = gbuffer_layout(lib, shaders, roles)
    techniques = {}
    for key, s in shaders.items():
        if s['technique']: techniques.setdefault(s['technique'], {'features': s['features'], 'role': roles[key][0], 'sub': roles[key][1]})
    out['techniques'] = dict(sorted(techniques.items()))
    out['shaders'] = {}
    for key in sorted(shaders):
        s, (role, sub, i) = shaders[key], roles[key]
        e = {'stage': s['stage'], 'role': role}
        if sub: e['sub'] = sub
        if s['technique']: e['technique'] = s['technique']
        e['rule'] = i
        if key in seen: e['seen'] = dict(sorted(seen[key].items()))
        out['shaders'][key] = e
    Path(a.out).write_text(json.dumps(out, indent=1, ensure_ascii=False) + '\n')
    total = len(shaders)
    for r, info in out['roles'].items(): print(f'{r:16s} {info["count"]:5d}  {out["counts_by_stage"][r]}')
    print(f'{total} shaders, {sum(1 for x in roles.values() if x[2] is None)} unmatched, {len(conflicts)} pass-dump conflicts → {a.out}')
    return 1 if conflicts else 0


if __name__ == '__main__':
    sys.exit(main())
