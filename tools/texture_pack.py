#!/usr/bin/env python3
"""Optional texture-pack export/import workflow with prompts.md and QA gates.

Export filtered diffuse textures + art-direction prompts.md (never into this repo):
  texture_pack.py export --game <recipe> --out <pack dir> [--classes ENV_PBR,ANIME_CHAR] [--limit N]

Import human- or AI-authored replacements from <pack dir>/replacements/{hash}.png into pbr-cache:
  texture_pack.py import --game <recipe> --pack <pack dir> [--cache DIR] [--max-size 2048]
                         [--pbr-mode sobel|learned] [--no-qa] [--dry-run]

Only diffuse source sheets pass export filtering (normal maps, B&W masks, packed material masks,
font atlases, and `skip: true` entries are excluded). On import, each replacement is validated
against pbr_qa checks (data-map guard, aspect ratio, alpha integrity for cutouts) before packing
ASTC/BC7/RGBA8 KTX2 files with normalized [0, 1] float inputs and updating cache_manifest.json.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
TOOLS_DIR = Path(__file__).resolve().parent
VENV_PYTHON = TOOLS_DIR / 'cache' / 'venv' / 'bin' / 'python'

CLASS_PROMPTS = {
    'ENV_PBR': (
        'Enhance surface micro-detail (stone grain, mortar relief, wood fibers, moss, fabric weave) '
        'while preserving the exact UV layout, tileable edges, silhouettes, and overall color palette. '
        'Keep lighting neutral and flat (albedo only — no baked directional shadows or specular highlights).'
    ),
    'ANIME_CHAR': (
        'Cleanly sharpen cel-shaded linework, embroidery, armor trim, and fabric creases at higher resolution. '
        'Preserve exact facial features, skin tone, eye colors, UV positions, and hard alpha cutout borders. '
        'Do not repaint faces, add photographic skin pores, or introduce lighting gradients.'
    ),
    'SKYBOX': (
        'Upscale clouds and atmospheric gradients cleanly without introducing banding, hard edges, or new landmarks. '
        'Preserve the exact horizon height, color temperature, and seamless wrap.'
    ),
}


def _maybe_reexec_venv() -> None:
    if os.environ.get('NXREMIX_NO_REEXEC') == '1':
        return
    try:
        import PIL  # noqa: F401
        import numpy  # noqa: F401
        import astc_encoder  # noqa: F401
        return
    except ImportError:
        if VENV_PYTHON.is_file() and Path(sys.executable).resolve() != VENV_PYTHON.resolve():
            env = dict(os.environ, NXREMIX_NO_REEXEC='1')
            os.execve(str(VENV_PYTHON), [str(VENV_PYTHON), *sys.argv], env)


def _ensure_paths() -> None:
    for p in (str(REPO), str(TOOLS_DIR), str(REPO / 'core' / 'assets')):
        if p not in sys.path:
            sys.path.insert(0, p)


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def _render_prompts_md(game_name: str, items: list[dict]) -> str:
    lines = [
        f'# {game_name} — Optional Texture Pack Prompts',
        '',
        'Place replacement PNGs with the exact same filename (`<hash>.png`) inside `replacements/`.',
        'Then run:',
        '',
        '```zsh',
        f'python3 tools/nxremix.py import-pack --game {game_name} --pack <this-folder>',
        '```',
        '',
        '## Global Rules',
        '- Keep exact UV layout, aspect ratio, and framing.',
        '- Output flat albedo color only (no baked sunlight, cast shadows, or vignette).',
        '- Preserve alpha transparency for cutout textures (eyelashes, foliage, decals).',
        '- Do not commit `source/` or `replacements/` images to git; only share recipes/prompts.',
        '',
        '## Class Prompts',
    ]
    seen_classes = sorted({it['class'] for it in items})
    for cls in seen_classes:
        prompt = CLASS_PROMPTS.get(cls, 'Upscale cleanly while preserving UVs, silhouette, and palette.')
        lines.extend([f'### `{cls}`', f'> {prompt}', ''])

    lines.extend([
        '## Textures',
        '',
        '| Hash | Class | Size | Alpha | sRGB | File |',
        '|---|---|---|---|---|---|',
    ])
    for it in items:
        w, h = it['src_size']
        alpha_txt = 'cutout' if it['has_alpha'] else 'opaque'
        srgb_txt = 'yes' if it['srgb'] else 'no'
        lines.append(
            f"| `{it['hash']}` | `{it['class']}` | {w}x{h} | {alpha_txt} | {srgb_txt} | `source/{it['hash']}.png` |"
        )
    lines.append('')
    return '\n'.join(lines)


def export_prompts(
    game_name: str,
    out_dir: Path,
    classes: tuple[str, ...] = ('ENV_PBR', 'ANIME_CHAR'),
    limit: int | None = None,
    recipes_dir: Path | None = None,
    work_dir: Path | None = None,
    allow_repo: bool = False,
) -> dict:
    """Export safe color diffuse sheets + manifest.json + prompts.md to `out_dir`."""
    _ensure_paths()
    import numpy as np
    from PIL import Image
    import pbr_qa
    from common import guard_outside_repo, read_dump_manifest
    from studio.model import Studio
    import upscale_anime_char as uac

    out_dir = Path(out_dir).expanduser().resolve()
    guard_outside_repo(out_dir, 'texture pack export', allow_repo)
    src_dir = out_dir / 'source'
    rep_dir = out_dir / 'replacements'
    src_dir.mkdir(parents=True, exist_ok=True)
    rep_dir.mkdir(parents=True, exist_ok=True)

    studio = Studio(recipes=recipes_dir or (REPO / 'recipes'), work=work_dir)
    game = studio.game(game_name)
    dumps = game.dumps()
    rules = game.staged_rules().entries

    manifest_rows: dict[str, dict] = {}
    for d in game.dump_dirs():
        for h, row in read_dump_manifest(d).items():
            manifest_rows.setdefault(h, row)

    exported: list[dict] = []
    skipped: list[dict] = []
    for cls in classes:
        entries = game.textures(cls=cls)['textures']
        for entry in entries:
            if limit is not None and len(exported) >= limit:
                break
            h = entry['hash']
            d = dumps.get(h)
            if not d:
                skipped.append({'hash': h, 'class': cls, 'reason': 'missing_dump'})
                continue
            rule = rules.get(h, {})
            if rule.get('skip'):
                skipped.append({'hash': h, 'class': cls, 'reason': 'rule_skip'})
                continue
            src_path = Path(d['path'])
            mrow = manifest_rows.get(h)
            with Image.open(src_path) as im:
                rgba = im.convert('RGBA')
                arr = np.asarray(rgba)
                w, hh = rgba.size
            if cls == 'ANIME_CHAR':
                verdict = uac.classify_anime_char_texture(arr, rule=rule, manifest_row=mrow)
                if not verdict['keep']:
                    skipped.append({'hash': h, 'class': cls, 'reason': verdict['kind']})
                    continue
                has_alpha = verdict['kind'] == 'alpha_cutout'
            else:
                verdict = pbr_qa.data_map_guard(arr, manifest_row=mrow)
                if verdict['verdict'] == 'block':
                    skipped.append({'hash': h, 'class': cls, 'reason': verdict['kind']})
                    continue
                has_alpha = int(arr[..., 3].min()) < 255

            dst_png = src_dir / f'{h}.png'
            shutil.copyfile(src_path, dst_png)
            exported.append({
                'hash': h,
                'class': cls,
                'src_size': [w, hh],
                'src_sha256': _sha256(src_path),
                'has_alpha': has_alpha,
                'srgb': d.get('srgb') != '0',
                'prompt': CLASS_PROMPTS.get(cls, ''),
            })

    manifest = {
        'version': 1,
        'game': game_name,
        'title_id': game.cfg.get('title_id'),
        'classes': list(classes),
        'textures': exported,
    }
    (out_dir / 'manifest.json').write_text(json.dumps(manifest, indent=1) + '\n')
    (out_dir / 'prompts.md').write_text(_render_prompts_md(game_name, exported))
    return {
        'game': game_name,
        'out_dir': str(out_dir),
        'exported': len(exported),
        'skipped': len(skipped),
        'prompts_md': str(out_dir / 'prompts.md'),
    }


def _load_cache_manifest(cache_dir: Path) -> dict:
    p = cache_dir / 'cache_manifest.json'
    if p.is_file():
        try:
            data = json.loads(p.read_text())
            if isinstance(data, dict) and 'textures' in data:
                return data
        except ValueError:
            pass
    return {
        'version': 1,
        'settings': {
            'build': 4,
            'profile': 'astc',
            'scale': 2,
            'max_size': 2048,
            'upscaler': 'texture_pack',
            'astc_block': '4x4',
            'quality': 'medium',
            'pbr_mode': 'sobel',
            'height': True,
        },
        'counts': {},
        'textures': {},
    }


def _write_json_atomic(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + '.tmp')
    tmp.write_text(json.dumps(data, indent=1) + '\n')
    os.replace(tmp, path)


def import_pack(
    game_name: str,
    pack_dir: Path,
    cache_dir: Path | None = None,
    max_size: int = 2048,
    pbr_mode: str = 'sobel',
    qa: bool = True,
    dry_run: bool = False,
    recipes_dir: Path | None = None,
    work_dir: Path | None = None,
    allow_repo: bool = False,
) -> dict:
    """Validate replacements in <pack_dir>/replacements/ and pack them into pbr-cache."""
    _ensure_paths()
    import numpy as np
    from PIL import Image
    import ktx2
    import pbr
    import pbr_qa
    from common import guard_outside_repo, to_f32
    from studio.model import Studio
    import upscale_anime_char as uac

    pack_dir = Path(pack_dir).expanduser().resolve()
    rep_dir = pack_dir / 'replacements'
    man_path = pack_dir / 'manifest.json'
    if not man_path.is_file():
        raise FileNotFoundError(f'missing {man_path}')
    if not rep_dir.is_dir():
        raise FileNotFoundError(f'missing {rep_dir}')

    pack_man = json.loads(man_path.read_text())
    by_hash = {it['hash']: it for it in pack_man.get('textures', [])}

    studio = Studio(recipes=recipes_dir or (REPO / 'recipes'), work=work_dir)
    game = studio.game(game_name)
    out_cache = Path(cache_dir).expanduser().resolve() if cache_dir else (game.work / game.cfg.get('pbr_cache', 'pbr-cache'))
    guard_outside_repo(out_cache, 'texture cache', allow_repo)
    if not dry_run:
        out_cache.mkdir(parents=True, exist_ok=True)

    cman = _load_cache_manifest(out_cache)
    settings = cman.get('settings', {})
    profile = settings.get('profile', 'astc')
    astc_block = settings.get('astc_block', '4x4')
    quality = settings.get('quality', 'medium')

    imported = []
    rejected = []
    for png in sorted(rep_dir.glob('*.png')):
        h = png.stem.lower()
        meta = by_hash.get(h)
        if not meta:
            rejected.append({'hash': h, 'reason': 'not listed in pack manifest.json'})
            continue
        cls = meta['class']
        sw, sh = meta['src_size']
        is_srgb = bool(meta.get('srgb', True))
        src_png = pack_dir / 'source' / f'{h}.png'

        with Image.open(png) as im:
            rgba = im.convert('RGBA')
            w, hh = rgba.size
            if max(w, hh) > max_size:
                ratio = max_size / max(w, hh)
                w = max(4, int(round(w * ratio)))
                hh = max(4, int(round(hh * ratio)))
                rgba = rgba.resize((w, hh), Image.Resampling.LANCZOS)
            arr_u8 = np.asarray(rgba)

        if qa:
            src_ratio = sw / max(1, sh)
            dst_ratio = w / max(1, hh)
            if abs(src_ratio - dst_ratio) / max(src_ratio, 1e-6) > 0.05:
                rejected.append({'hash': h, 'reason': f'aspect ratio mismatch ({sw}x{sh} vs {w}x{hh})'})
                continue
            if cls == 'ANIME_CHAR':
                verdict = uac.classify_anime_char_texture(arr_u8)
                if not verdict['keep']:
                    rejected.append({'hash': h, 'reason': f"QA rejected ({verdict['kind']}): {verdict['reason']}"})
                    continue
                if meta.get('has_alpha') and int(arr_u8[..., 3].min()) > 32:
                    rejected.append({'hash': h, 'reason': 'cutout alpha channel was lost'})
                    continue
            else:
                verdict = pbr_qa.data_map_guard(arr_u8)
                if verdict['verdict'] == 'block':
                    rejected.append({'hash': h, 'reason': f"QA rejected ({verdict['kind']}): {verdict['reason']}"})
                    continue
            if src_png.is_file():
                with Image.open(src_png) as sim:
                    src_f32 = to_f32(np.asarray(sim.convert('RGBA')))
                drift = pbr_qa.palette_drift(to_f32(arr_u8), src_f32)
                if drift.get('verdict') == 'fail':
                    rejected.append({'hash': h, 'reason': f"palette drift QA failed: {drift.get('reasons', [])}"})
                    continue

        if dry_run:
            imported.append({'hash': h, 'class': cls, 'out_size': [w, hh], 'files': [f'{h}_albedo.ktx2']})
            continue

        arr_f32 = to_f32(arr_u8)
        albedo_out = out_cache / f'{h}_albedo.ktx2'
        kv = {'NXRemix.source': h, 'NXRemix.class': cls}
        files = [albedo_out.name]
        ktx2.pack_texture(albedo_out, arr_f32, 'albedo', profile, astc_block, quality, kv={**kv, 'NXRemix.role': 'albedo'}, srgb=is_srgb)

        how_pbr = ''
        if cls == 'ENV_PBR':
            normal, rough, height = pbr.synthesize(arr_f32, strength=2.0, px_scale=max(1.0, w / max(1, sw)), rough_base=0.78, height=True)
            has_h = float(height.max()) < pbr.HEIGHT_FLAT
            normal_rgba = pbr.with_height(normal, height if has_h else None)
            ktx2.pack_texture(out_cache / f'{h}_normal.ktx2', normal_rgba, 'normal', profile, astc_block, quality,
                              kv={**kv, 'NXRemix.role': 'normal', 'NXRemix.pbr': pbr_mode}, srgb=False)
            ktx2.pack_texture(out_cache / f'{h}_rough.ktx2', rough, 'rough', profile, astc_block, quality,
                              kv={**kv, 'NXRemix.role': 'rough', 'NXRemix.pbr': pbr_mode}, srgb=False)
            files.extend([f'{h}_normal.ktx2', f'{h}_rough.ktx2'])
            how_pbr = 'sobel'

        cman.setdefault('textures', {})[h] = {
            'class': cls,
            'src': png.name,
            'src_sha256': meta.get('src_sha256', ''),
            'src_size': [sw, sh],
            'out_size': [w, hh],
            'scale': round(w / max(1, sw), 2),
            'upscaler': 'texture_pack',
            'pbr': how_pbr,
            'srgb': is_srgb,
            'pack_version': 2,
            'files': files,
        }
        imported.append({'hash': h, 'class': cls, 'out_size': [w, hh], 'files': files})

    if not dry_run and imported:
        _write_json_atomic(out_cache / 'cache_manifest.json', cman)

    return {
        'game': game_name,
        'pack_dir': str(pack_dir),
        'cache_dir': str(out_cache),
        'dry_run': dry_run,
        'imported': imported,
        'rejected': rejected,
    }


def main(argv=None) -> int:
    _maybe_reexec_venv()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest='cmd', required=True)

    ex = sp.add_parser('export', help='export filtered diffuse textures and prompts.md')
    ex.add_argument('--game', required=True)
    ex.add_argument('--out', type=Path, required=True)
    ex.add_argument('--classes', default='ENV_PBR,ANIME_CHAR')
    ex.add_argument('--limit', type=int)
    ex.add_argument('--work', type=Path)
    ex.add_argument('--json', action='store_true')

    im = sp.add_parser('import', help='QA-check and pack replacement PNGs into pbr-cache')
    im.add_argument('--game', required=True)
    im.add_argument('--pack', type=Path, required=True)
    im.add_argument('--cache', type=Path)
    im.add_argument('--work', type=Path)
    im.add_argument('--max-size', type=int, default=2048)
    im.add_argument('--pbr-mode', choices=('sobel', 'learned'), default='sobel')
    im.add_argument('--no-qa', action='store_true')
    im.add_argument('--dry-run', action='store_true')
    im.add_argument('--json', action='store_true')

    a = ap.parse_args(argv)
    if a.cmd == 'export':
        cls_list = tuple(c.strip() for c in a.classes.split(',') if c.strip())
        rep = export_prompts(a.game, a.out, classes=cls_list, limit=a.limit, work_dir=a.work)
        if a.json:
            print(json.dumps(rep, indent=1))
        else:
            print(f"exported {rep['exported']} diffuse texture(s) ({rep['skipped']} skipped) -> {rep['prompts_md']}")
        return 0
    rep = import_pack(
        a.game, a.pack, cache_dir=a.cache, max_size=a.max_size,
        pbr_mode=a.pbr_mode, qa=not a.no_qa, dry_run=a.dry_run, work_dir=a.work,
    )
    if a.json:
        print(json.dumps(rep, indent=1))
    else:
        print(f"imported {len(rep['imported'])}, rejected {len(rep['rejected'])} -> {rep['cache_dir']}")
        for r in rep['rejected']:
            print(f"  reject {r['hash']}: {r['reason']}")
    return 0


if __name__ == '__main__':
    sys.exit(main())
