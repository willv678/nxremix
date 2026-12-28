#!/usr/bin/env python3
"""Validate community game recipes under recipes/ for safety, schema, and loadability.

  validate_recipes.py [--recipes DIR] [--recipe SLUG] [--strict] [--json]

Checks every recipe folder (each folder containing game.json):
  - Required fields and types (name, title_id 16-hex, chain, binary, res_profile, shadows, shaders)
  - Optional community metadata (status, engine, game_version, features)
  - Referenced files exist inside the recipe folder
  - Every patch ID named in shaders.sets.* exists in shader_patches.json
  - texture_rules.yaml (when present) has valid 16-hex hashes and known classes
  - res_profile imports cleanly and exposes PROFILE
  - shadows.module imports cleanly and exposes GROUPS, state, plan
  - findings.json exists (required unless the recipe is a draft), is well formed and agrees with `features`
  - REPORT.md matches what tools/report.py generates
  - Safety gate: refuses game binaries, extracted assets, images, keys, or compiled shaders
  - Portability gate: rejects machine-specific /Users/<name> or /home/<name> paths in game.json
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / 'tools'))
from core import added_passes  # noqa: E402
import report  # noqa: E402

HASH16 = re.compile(r'^[0-9a-f]{16}$')
VALID_STATUSES = ('draft', 'experimental', 'playable', 'verified')
VALID_TEXTURE_CLASSES = ('UI_FONT', 'ANIME_CHAR', 'ENV_PBR', 'SKYBOX')
FORBIDDEN_SUFFIXES = frozenset({
    '.nsp', '.xci', '.nup', '.nca', '.nso', '.nro',
    '.keys', '.key', '.bin', '.img', '.gputrace', '.raw',
    '.png', '.jpg', '.jpeg', '.webp', '.dds', '.ktx2', '.astc',
    '.metallib', '.air',
})
FORBIDDEN_PATH_RE = re.compile(r'(?:/Users/|/home/|[A-Za-z]:\\Users\\)[^/\s\\]+')
REQUIRED_KEYS = ('name', 'title_id', 'chain', 'binary', 'res_profile', 'shadows', 'shaders')
KNOWN_FEATURES = frozenset({
    'res_unlock', 'ultrawide', 'fps_unlock', 'shadows', 'draw_dist',
    'lighting', 'ao', 'ssgi', 'pbr_textures', 'shell_grass', 'clouds',
})


def _load_py_module(path: Path, mod_name: str):
    spec = importlib.util.spec_from_file_location(mod_name, path)
    if not spec or not spec.loader:
        raise RuntimeError(f'cannot load module spec from {path}')
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _check_strings_portable(obj, prefix: str, errors: list[str]) -> None:
    if isinstance(obj, str):
        if FORBIDDEN_PATH_RE.search(obj):
            errors.append(f'{prefix}: contains machine-specific user path `{obj}` (use `~/` instead)')
    elif isinstance(obj, dict):
        for k, v in obj.items():
            _check_strings_portable(v, f'{prefix}.{k}', errors)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            _check_strings_portable(v, f'{prefix}[{i}]', errors)


def validate_recipe(recipe_dir: Path, strict: bool = False) -> dict:
    """Validate one recipe folder -> {'recipe', 'title_id', 'status', 'errors', 'warnings'}."""
    errors: list[str] = []
    warnings: list[str] = []
    gj = recipe_dir / 'game.json'
    if not gj.is_file():
        return {
            'recipe': recipe_dir.name,
            'title_id': None,
            'status': None,
            'errors': [f'missing {gj.name}'],
            'warnings': warnings,
        }

    try:
        cfg = json.loads(gj.read_text())
    except ValueError as e:
        return {
            'recipe': recipe_dir.name,
            'title_id': None,
            'status': None,
            'errors': [f'invalid JSON in game.json: {e}'],
            'warnings': warnings,
        }

    if not isinstance(cfg, dict):
        errors.append('game.json root must be an object')
        return {'recipe': recipe_dir.name, 'title_id': None, 'status': None, 'errors': errors, 'warnings': warnings}

    for key in REQUIRED_KEYS:
        if key not in cfg or not cfg[key]:
            errors.append(f'game.json missing required key `{key}`')

    title_id = cfg.get('title_id')
    if isinstance(title_id, str):
        if not re.fullmatch(r'[0-9A-Fa-f]{16}', title_id):
            errors.append(f'title_id `{title_id}` must be 16 hex digits')
    elif title_id is not None:
        errors.append('title_id must be a string')

    status = cfg.get('status')
    if status is not None and status not in VALID_STATUSES:
        errors.append(f'status `{status}` must be one of {VALID_STATUSES}')
    elif status is None and strict:
        warnings.append(f'missing recommended `status` field ({", ".join(VALID_STATUSES)})')

    features = cfg.get('features')
    if features is not None:
        if isinstance(features, dict):
            unknown = sorted(set(features) - KNOWN_FEATURES)
            if unknown:
                warnings.append(f'unknown feature keys: {", ".join(unknown)}')
        elif isinstance(features, list):
            unknown = sorted(set(features) - KNOWN_FEATURES)
            if unknown:
                warnings.append(f'unknown feature entries: {", ".join(unknown)}')
        else:
            errors.append('features must be a list or object')

    _check_strings_portable(cfg, 'game.json', errors)

    # Check referenced recipe files
    res_profile = cfg.get('res_profile')
    if isinstance(res_profile, str):
        rp = recipe_dir / res_profile
        if not rp.is_file():
            errors.append(f'res_profile file not found: {res_profile}')
        else:
            try:
                mod = _load_py_module(rp, f'nxr_val_rp_{re.sub(r"[^a-zA-Z0-9_]", "_", recipe_dir.name)}')
                if not hasattr(mod, 'PROFILE'):
                    errors.append(f'{res_profile} does not define PROFILE')
            except Exception as e:
                errors.append(f'failed to import {res_profile}: {e}')

    shadows = cfg.get('shadows')
    if isinstance(shadows, dict):
        smod_name = shadows.get('module')
        sgroup = shadows.get('group')
        if not isinstance(smod_name, str) or not smod_name:
            errors.append('shadows.module missing')
        else:
            sp = recipe_dir / smod_name
            if not sp.is_file():
                errors.append(f'shadows.module file not found: {smod_name}')
            else:
                try:
                    mod = _load_py_module(sp, f'nxr_val_sh_{re.sub(r"[^a-zA-Z0-9_]", "_", recipe_dir.name)}')
                    for attr in ('GROUPS', 'state', 'plan'):
                        if not hasattr(mod, attr):
                            errors.append(f'{smod_name} missing `{attr}`')
                    if hasattr(mod, 'GROUPS') and sgroup and sgroup not in mod.GROUPS:
                        errors.append(f'shadows.group `{sgroup}` not in {smod_name}.GROUPS')
                except Exception as e:
                    errors.append(f'failed to import {smod_name}: {e}')
    elif shadows is not None:
        errors.append('shadows must be an object')

    shaders = cfg.get('shaders')
    if isinstance(shaders, dict):
        roles_name = shaders.get('roles')
        patches_name = shaders.get('patches')
        sets = shaders.get('sets')
        if isinstance(roles_name, str) and not (recipe_dir / roles_name).is_file():
            errors.append(f'shaders.roles file not found: {roles_name}')
        patch_ids: set[str] = set()
        if isinstance(patches_name, str):
            pp = recipe_dir / patches_name
            if not pp.is_file():
                errors.append(f'shaders.patches file not found: {patches_name}')
            else:
                try:
                    pdoc = json.loads(pp.read_text())
                    plist = pdoc.get('patches', []) if isinstance(pdoc, dict) else []
                    patch_ids = {p['id'] for p in plist if isinstance(p, dict) and isinstance(p.get('id'), str)}
                except ValueError as e:
                    errors.append(f'invalid JSON in {patches_name}: {e}')
        if isinstance(sets, dict):
            if 'stock' not in sets:
                warnings.append('shaders.sets has no `stock` baseline entry')
            for sname, ids in sets.items():
                if not isinstance(ids, list):
                    errors.append(f'shaders.sets.{sname} must be a list')
                    continue
                missing = [i for i in ids if i not in patch_ids]
                if missing:
                    errors.append(f'shaders.sets.{sname} references unknown patch id(s): {", ".join(missing)}')
        else:
            errors.append('shaders.sets must be an object')
        if shaders.get('passes') or shaders.get('set_passes'):                        # effects with passes of their own
            try:
                doc = added_passes.load(recipe_dir / str(shaders.get('passes')))
                patch_file = recipe_dir / str(shaders.get('patches'))
                patches = json.loads(patch_file.read_text()).get('patches', []) if patch_file.is_file() else []
                for sname, ids in (shaders.get('set_passes') or {}).items():
                    if sname not in (sets or {}): errors.append(f'shaders.set_passes names the look `{sname}`, which is not in shaders.sets')
                    added_passes.steps_file(doc, ids, patches)
            except (OSError, ValueError, KeyError, TypeError) as e:
                errors.append(f'added passes: {e}')
    elif shaders is not None:
        errors.append('shaders must be an object')

    # Validate texture_rules.yaml syntax if present
    grass_rules_name = (cfg.get('grass') or {}).get('rules', 'texture_rules.yaml') if isinstance(cfg.get('grass'), dict) else 'texture_rules.yaml'
    tr_path = recipe_dir / grass_rules_name
    if tr_path.is_file():
        in_textures = False
        for lineno, raw in enumerate(tr_path.read_text(errors='replace').splitlines(), 1):
            stripped = raw.strip()
            if not stripped or stripped.startswith('#'):
                continue
            if stripped == 'textures:':
                in_textures = True
                continue
            if in_textures and not raw.startswith(' '):
                in_textures = False
            if in_textures:
                m = re.match(r'^\s*"([0-9a-fA-F]+)":\s*\{([^}]*)\}', raw)
                if m:
                    h, body = m[1].lower(), m[2]
                    if not HASH16.fullmatch(h):
                        errors.append(f'{tr_path.name}:{lineno}: invalid texture hash `{h}`')
                    cm = re.search(r'\bclass:\s*([A-Z_]+)', body)
                    if cm and cm[1] not in VALID_TEXTURE_CLASSES:
                        errors.append(f'{tr_path.name}:{lineno}: unknown texture class `{cm[1]}`')

    build_id = cfg.get('build_id')
    if build_id and not re.fullmatch(r'[0-9a-f]{16,64}', str(build_id)):
        errors.append(f'build_id `{build_id}` must be 16 to 64 lowercase hex digits')

    rec = cfg.get('recommended') or {}
    if rec.get('shaders') and rec['shaders'] not in ((shaders or {}).get('sets') or {}):
        errors.append(f'recommended.shaders `{rec["shaders"]}` is not in shaders.sets')

    # What was learned (tools/report.py)
    ff = recipe_dir / 'findings.json'
    if not ff.is_file():
        if status in ('playable', 'verified'):
            errors.append('missing findings.json: write down what works and what failed (CONTRIBUTING.md)')
        else:
            warnings.append('no findings.json yet')
    else:
        try:
            fdoc = json.loads(ff.read_text())
            problems = report.check_findings(fdoc, cfg)
            errors += problems
            _check_strings_portable(fdoc, 'findings.json', errors)
            if not problems and not errors:
                rep = recipe_dir / 'REPORT.md'
                if not rep.is_file() or rep.read_text() != report.render(recipe_dir):
                    (warnings if status in (None, 'draft') and not rep.is_file() else errors).append('REPORT.md is missing or out of date: run python3 tools/report.py')
        except ValueError as e:
            errors.append(f'invalid JSON in findings.json: {e}')

    # Safety gate: zero game binaries, extracted assets, keys, images, or compiled shaders
    for f in sorted(recipe_dir.rglob('*')):
        if not f.is_file():
            continue
        if '__pycache__' in f.parts:
            continue
        rel = f.relative_to(recipe_dir)
        suf = f.suffix.lower()
        if suf in FORBIDDEN_SUFFIXES:
            errors.append(f'forbidden game/binary/asset file inside recipe: {rel}')
        if f.name in ('prod.keys', 'title.keys'):
            errors.append(f'forbidden key file inside recipe: {rel}')

    return {
        'recipe': recipe_dir.name,
        'title_id': title_id,
        'status': status or ('playable' if not cfg.get('draft') else 'draft'),
        'engine': cfg.get('engine'),
        'errors': errors,
        'warnings': warnings,
    }


def validate_all(recipes_dir: Path | None = None, only: str | None = None, strict: bool = False) -> list[dict]:
    root = Path(recipes_dir or REPO / 'recipes')
    if not root.is_dir():
        raise FileNotFoundError(f'no recipes directory at {root}')
    dirs = [root / only] if only else sorted(p for p in root.iterdir() if p.is_dir())
    return [validate_recipe(d, strict=strict) for d in dirs]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--recipes', type=Path, default=REPO / 'recipes')
    ap.add_argument('--recipe', help='validate a single recipe folder name')
    ap.add_argument('--strict', action='store_true', help='treat warnings as informational/strict checks')
    ap.add_argument('--json', action='store_true')
    a = ap.parse_args(argv)

    results = validate_all(a.recipes, only=a.recipe, strict=a.strict)
    failed = [r for r in results if r['errors']]
    if a.json:
        print(json.dumps({'recipes': results, 'ok': not failed}, indent=1))
    else:
        for r in results:
            tag = 'OK' if not r['errors'] else 'FAIL'
            print(f"[{tag}] {r['recipe']} ({r['title_id'] or '?'}, status={r['status'] or '?'})")
            for w in r['warnings']:
                print(f"  WARN  {w}")
            for e in r['errors']:
                print(f"  ERROR {e}")
        print(f"validated {len(results)} recipe(s): {len(results) - len(failed)} ok, {len(failed)} failed")
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
