#!/usr/bin/env python3
"""Reproducible ANIME_CHAR diffuse texture-upscaling pipeline using realesrgan-ncnn-vulkan.

Inspects dumped ANIME_CHAR textures indexed by NXRemix Studio, filters strictly for
color diffuse sheets (skipping stark B&W cel-shading/alpha masks, purple tangent-space
normal maps, and high-saturation red/green packed material masks), splits RGB and Alpha
channels cleanly, upscales RGB via realesrgan-ncnn-vulkan, resizes Alpha separately with
Lanczos/bilinear, recombines, and writes KTX2 albedo entries into the game's PBR cache
(e.g. pbr-cache-p5).

Usage:
  upscale_anime_char.py --game fire-emblem-three-houses [--dry-run] [--max-size 2048]
                        [--model realesr-animevideov3|realesrgan-x4plus-anime]
                        [--alpha-filter lanczos|bilinear] [--limit N] [--force] [--setup-only]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
TOOLS_DIR = Path(__file__).resolve().parent
CACHE_DIR = TOOLS_DIR / 'cache'
REALESRGAN_DIR = CACHE_DIR / 'realesrgan-ncnn-vulkan'
REALESRGAN_BIN = REALESRGAN_DIR / 'realesrgan-ncnn-vulkan'
VENV_PYTHON = CACHE_DIR / 'venv' / 'bin' / 'python'

REALESRGAN_MACOS_URL = (
    'https://github.com/xinntao/Real-ESRGAN/releases/download/'
    'v0.2.5.0/realesrgan-ncnn-vulkan-20220424-macos.zip'
)

MODELS = {
    'realesr-animevideov3': 2,
    'realesrgan-x4plus-anime': 4,
}


def _maybe_reexec_venv() -> None:
    """Re-exec with tools/cache/venv/bin/python if core deps are missing in current interpreter."""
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


def ensure_realesrgan(bin_path: Path | None = None, url: str = REALESRGAN_MACOS_URL) -> Path:
    """Ensure the standalone macOS realesrgan-ncnn-vulkan binary exists and is executable."""
    target = Path(bin_path) if bin_path else Path(os.environ.get('NXREMIX_REALESRGAN', REALESRGAN_BIN))
    if target.is_file():
        mode = target.stat().st_mode
        if not (mode & stat.S_IXUSR):
            target.chmod(mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        return target

    dest_dir = target.parent
    dest_dir.mkdir(parents=True, exist_ok=True)
    zip_path = dest_dir.parent / 'realesrgan-ncnn-vulkan.zip'
    tmp_zip = zip_path.with_suffix('.zip.part')
    print(f'downloading realesrgan-ncnn-vulkan from {url}', flush=True)
    with urllib.request.urlopen(url) as resp, open(tmp_zip, 'wb') as out:
        while chunk := resp.read(1 << 20):
            out.write(chunk)
    os.replace(tmp_zip, zip_path)
    try:
        with zipfile.ZipFile(zip_path, 'r') as zf:
            zf.extractall(dest_dir)
    finally:
        zip_path.unlink(missing_ok=True)

    if not target.is_file():
        raise FileNotFoundError(f'expected binary at {target} after extracting {url}')
    mode = target.stat().st_mode
    target.chmod(mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return target


def classify_anime_char_texture(
    rgba,
    rule: dict | None = None,
    manifest_row: dict | None = None,
) -> dict:
    """Filter an ANIME_CHAR texture strictly for color diffuse sheets.

    Automatically skips:
      - rules with ``skip: true``
      - non-color source formats from ``manifest.tsv`` (BC4, BC5, R8, RG8, float)
      - stark B&W cel-shading / alpha masks (high grey_share or near-zero saturation)
      - purple tangent-space normal maps (unit-vector RGB with dominant blue)
      - high-saturation red/green packed material masks (constant channels, neon primaries,
        or R/G-dominated pixels with negligible blue)
      - flat colors, font atlases, and soft-alpha UI/effect atlases
    """
    _ensure_paths()
    import numpy as np
    import pbr_qa
    from common import data_format_name

    if rule and rule.get('skip'):
        return {'keep': False, 'kind': 'rule_skip', 'reason': 'rule has skip: true', 'features': {}}

    fmt = data_format_name(manifest_row) if (manifest_row and 'metal_format' in manifest_row) else None
    if fmt:
        return {'keep': False, 'kind': 'data_format', 'reason': f'source format {fmt}', 'features': {}}

    arr = np.asarray(rgba)
    if arr.ndim == 2:
        arr = np.stack([arr, arr, arr, np.full_like(arr, 255)], axis=-1)
    elif arr.shape[2] == 3:
        alpha = np.full(arr.shape[:2] + (1,), 255, dtype=arr.dtype)
        arr = np.concatenate([arr, alpha], axis=-1)

    guard = pbr_qa.data_map_guard(arr, manifest_row=manifest_row)
    f = dict(guard['features'])
    kind = guard['kind']

    # Additional ANIME_CHAR-specific checks on sampled visible texels:
    # 1. High-saturation red/green packed material mask (e.g., R=metallic/spec, G=ao/shadow, B~0)
    rgb = arr[..., :3].astype(np.float32) / 255.0
    al = arr[..., 3].astype(np.float32) / 255.0
    vis = al >= 0.5
    px = rgb[vis] if float(vis.mean()) > 0.02 else rgb.reshape(-1, 3)
    mx = px.max(axis=1)
    mn = px.min(axis=1)
    sat = (mx - mn) / np.maximum(mx, 1e-3)
    rg_packed = (
        (sat > 0.65)
        & (mx > 0.25)
        & (px[:, 2] < 0.15 * mx)
        & ((px[:, 0] > 0.25) | (px[:, 1] > 0.25))
    )
    rg_mask_share = float(rg_packed.mean())
    f['rg_mask_share'] = round(rg_mask_share, 4)

    # 2. Stark B&W cel-shading / alpha mask with anti-aliased edges (grey_share < 0.85 but
    #    near-zero mean saturation and significant luminance contrast)
    bw_mask = f['sat_mean'] < 0.025 and f['rgb_std'] > 0.05

    if kind in ('normal_map', 'grey_mask', 'packed_mask', 'flat', 'font_atlas', 'data_format'):
        return {'keep': False, 'kind': kind, 'reason': guard['reason'], 'features': f}
    if kind == 'alpha_atlas':
        return {'keep': False, 'kind': kind, 'reason': guard['reason'], 'features': f}
    if rg_mask_share >= 0.55 and not (rule and rule.get('force')):
        return {
            'keep': False,
            'kind': 'rg_packed_mask',
            'reason': f'{rg_mask_share:.0%} high-saturation red/green packed mask texels',
            'features': f,
        }
    if bw_mask and not (rule and rule.get('force')):
        return {
            'keep': False,
            'kind': 'bw_mask',
            'reason': f"stark B&W mask (sat_mean={f['sat_mean']:.3f}, rgb_std={f['rgb_std']:.3f})",
            'features': f,
        }

    return {'keep': True, 'kind': kind, 'reason': guard['reason'], 'features': f}


def target_dimensions(src_w: int, src_h: int, scale: int, max_size: int) -> tuple[int, int]:
    """Compute target (width, height) scaled by `scale` and capped at `max_size`."""
    if max(src_w, src_h) >= max_size:
        ratio = max_size / max(src_w, src_h)
        w = max(4, int(round(src_w * ratio)))
        h = max(4, int(round(src_h * ratio)))
        return w, h
    up_w, up_h = src_w * scale, src_h * scale
    if max(up_w, up_h) > max_size:
        ratio = max_size / max(up_w, up_h)
        up_w = max(4, int(round(up_w * ratio)))
        up_h = max(4, int(round(up_h * ratio)))
    return up_w, up_h


def split_rgb_alpha(rgba_img):
    """Split an image into (RGB Image, Alpha L Image or None if fully opaque)."""
    rgba = rgba_img.convert('RGBA')
    r, g, b, a = rgba.split()
    rgb = rgba_img.__class__.merge('RGB', (r, g, b)) if hasattr(rgba_img.__class__, 'merge') else None
    if rgb is None:
        from PIL import Image
        rgb = Image.merge('RGB', (r, g, b))
    extrema = a.getextrema()
    has_alpha = extrema[0] < 255
    return rgb, (a if has_alpha else None)


def recombine_rgb_alpha(rgb_img, alpha_img, target_size: tuple[int, int], alpha_filter: str = 'lanczos'):
    """Resize RGB (if needed) and Alpha separately, then recombine into RGBA."""
    from PIL import Image

    resample_rgb = Image.Resampling.LANCZOS
    resample_alpha = Image.Resampling.LANCZOS if alpha_filter == 'lanczos' else Image.Resampling.BILINEAR

    rgb = rgb_img.convert('RGB')
    if rgb.size != target_size:
        rgb = rgb.resize(target_size, resample_rgb)

    if alpha_img is None:
        a = Image.new('L', target_size, 255)
    else:
        a = alpha_img.convert('L')
        if a.size != target_size:
            a = a.resize(target_size, resample_alpha)

    return Image.merge('RGBA', (*rgb.split(), a))


def run_realesrgan_rgb(
    rgb_img,
    bin_path: Path,
    model_name: str = 'realesr-animevideov3',
    scale: int | None = None,
):
    """Upscale an RGB PIL Image using realesrgan-ncnn-vulkan in a temporary directory."""
    from PIL import Image

    if model_name not in MODELS:
        raise ValueError(f'unknown model {model_name!r}; expected one of {tuple(MODELS)}')
    net_scale = scale or MODELS[model_name]
    models_dir = bin_path.parent / 'models'

    with tempfile.TemporaryDirectory(prefix='nxr_esrgan_') as tmp:
        tmp_dir = Path(tmp)
        in_png = tmp_dir / 'in.png'
        out_png = tmp_dir / 'out.png'
        rgb_img.convert('RGB').save(in_png, format='PNG')
        cmd = [
            str(bin_path),
            '-i', str(in_png),
            '-o', str(out_png),
            '-s', str(net_scale),
            '-n', model_name,
            '-m', str(models_dir),
            '-f', 'png',
        ]
        res = subprocess.run(cmd, capture_output=True, text=True)
        if res.returncode != 0 or not out_png.is_file():
            raise RuntimeError(
                f'realesrgan-ncnn-vulkan failed (rc={res.returncode}): {res.stderr.strip() or res.stdout.strip()}'
            )
        with Image.open(out_png) as out_im:
            return out_im.convert('RGB')


def _file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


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
            'upscaler': 'realesrgan-ncnn-vulkan',
            'astc_block': '4x4',
            'quality': 'medium',
        },
        'counts': {},
        'textures': {},
    }


def _write_json_atomic(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + '.tmp')
    tmp.write_text(json.dumps(data, indent=1) + '\n')
    os.replace(tmp, path)


def upscale_anime_char(
    game_name: str = 'fire-emblem-three-houses',
    recipes_dir: Path | None = None,
    work_dir: Path | None = None,
    cache_dir: Path | None = None,
    max_size: int = 2048,
    model_name: str = 'realesr-animevideov3',
    alpha_filter: str = 'lanczos',
    dry_run: bool = False,
    force: bool = False,
    limit: int | None = None,
    realesrgan_bin: Path | None = None,
    upscale_fn=None,
) -> dict:
    """Inspect ANIME_CHAR textures for `game_name`, filter for color diffuse sheets, and upscale into pbr-cache."""
    _ensure_paths()
    import numpy as np
    from PIL import Image
    import ktx2
    from studio.model import Studio

    studio = Studio(recipes=recipes_dir or (REPO / 'recipes'), work=work_dir)
    game = studio.game(game_name)
    out_cache = Path(cache_dir) if cache_dir else (game.work / game.cfg.get('pbr_cache', 'pbr-cache-p5'))
    if not dry_run:
        out_cache.mkdir(parents=True, exist_ok=True)

    dumps = game.dumps()
    rules = game.staged_rules().entries
    anime_entries = game.textures(cls='ANIME_CHAR')['textures']

    from common import read_dump_manifest
    manifest_rows: dict[str, dict] = {}
    for d in game.dump_dirs():
        for h, row in read_dump_manifest(d).items():
            manifest_rows.setdefault(h, row)

    bin_path = None
    if not dry_run and upscale_fn is None:
        bin_path = ensure_realesrgan(realesrgan_bin)

    manifest = _load_cache_manifest(out_cache)
    settings = manifest.get('settings', {})
    profile = settings.get('profile', 'astc')
    astc_block = settings.get('astc_block', '4x4')
    quality = settings.get('quality', 'medium')
    net_scale = MODELS[model_name]

    report = {
        'game': game_name,
        'cache_dir': str(out_cache),
        'model': model_name,
        'max_size': max_size,
        'alpha_filter': alpha_filter,
        'dry_run': dry_run,
        'total_anime_char': len(anime_entries),
        'kept': [],
        'skipped': [],
        'up_to_date': [],
        'built': [],
    }

    processed = 0
    for entry in anime_entries:
        h = entry['hash']
        d = dumps.get(h)
        if not d:
            report['skipped'].append({'hash': h, 'kind': 'missing_dump', 'reason': 'no dumped PNG'})
            continue

        src_path = Path(d['path'])
        rule = rules.get(h, {})
        mrow = manifest_rows.get(h)
        with Image.open(src_path) as im:
            rgba = im.convert('RGBA')
            src_w, src_h = rgba.size
            verdict = classify_anime_char_texture(np.asarray(rgba), rule=rule, manifest_row=mrow)

        if not verdict['keep']:
            report['skipped'].append({'hash': h, 'kind': verdict['kind'], 'reason': verdict['reason']})
            continue

        dst_w, dst_h = target_dimensions(src_w, src_h, net_scale, max_size)
        out_ktx2 = out_cache / f'{h}_albedo.ktx2'
        src_sha = _file_sha256(src_path)
        prev = manifest.get('textures', {}).get(h, {})
        is_current = (
            not force
            and out_ktx2.is_file()
            and prev.get('src_sha256') == src_sha
            and prev.get('upscaler') == f'realesrgan-ncnn-vulkan:{model_name}'
            and prev.get('out_size') == [dst_w, dst_h]
            and prev.get('pack_version') == 2
        )

        item_info = {
            'hash': h,
            'kind': verdict['kind'],
            'src_size': [src_w, src_h],
            'out_size': [dst_w, dst_h],
            'has_alpha': verdict['kind'] == 'alpha_cutout',
            'file': out_ktx2.name,
        }
        report['kept'].append(item_info)

        if is_current:
            report['up_to_date'].append(item_info)
            continue

        if limit is not None and processed >= limit:
            continue

        if dry_run:
            processed += 1
            continue

        with Image.open(src_path) as im:
            rgb_src, alpha_src = split_rgb_alpha(im)

        if upscale_fn is not None:
            rgb_up = upscale_fn(rgb_src, net_scale)
        else:
            rgb_up = run_realesrgan_rgb(rgb_src, bin_path=bin_path, model_name=model_name, scale=net_scale)

        from common import to_f32
        rgba_out = recombine_rgb_alpha(rgb_up, alpha_src, (dst_w, dst_h), alpha_filter=alpha_filter)
        is_srgb = d.get('srgb') != '0'
        ktx2.pack_texture(
            out_ktx2,
            to_f32(np.asarray(rgba_out)),
            role='albedo',
            profile=profile,
            astc_block=astc_block,
            quality=quality,
            srgb=is_srgb,
        )

        manifest.setdefault('textures', {})[h] = {
            'class': 'ANIME_CHAR',
            'src': src_path.name,
            'src_sha256': src_sha,
            'src_size': [src_w, src_h],
            'out_size': [dst_w, dst_h],
            'scale': round(dst_w / max(1, src_w), 2),
            'upscaler': f'realesrgan-ncnn-vulkan:{model_name}',
            'alpha_filter': alpha_filter,
            'srgb': is_srgb,
            'pack_version': 2,
            'files': [out_ktx2.name],
        }
        item_info['bytes'] = out_ktx2.stat().st_size
        report['built'].append(item_info)
        processed += 1

    if not dry_run and report['built']:
        _write_json_atomic(out_cache / 'cache_manifest.json', manifest)

    return report


def add_args(ap: argparse.ArgumentParser) -> None:
    ap.add_argument('--max-size', type=int, default=2048, help='cap output width/height (default: 2048)')
    ap.add_argument(
        '--model',
        choices=tuple(MODELS),
        default='realesr-animevideov3',
        help='Real-ESRGAN ncnn model (default: realesr-animevideov3)',
    )
    ap.add_argument(
        '--alpha-filter',
        choices=('lanczos', 'bilinear'),
        default='lanczos',
        help='resampling filter for alpha channel (default: lanczos)',
    )
    ap.add_argument('--limit', type=int, help='process at most N valid textures')
    ap.add_argument('--force', action='store_true', help='rebuild even if already up to date in cache')
    ap.add_argument('--dry-run', action='store_true', help='classify and plan without writing KTX2 files')
    ap.add_argument('--setup-only', action='store_true', help='only ensure realesrgan-ncnn-vulkan is installed')
    ap.add_argument('--json', action='store_true', help='emit JSON report')


def main(argv=None) -> int:
    _maybe_reexec_venv()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--game', default='fire-emblem-three-houses', help='recipe folder name under recipes/')
    ap.add_argument('--work', type=Path, help='override work folder')
    ap.add_argument('--cache', type=Path, help='override target PBR cache folder')
    add_args(ap)
    a = ap.parse_args(argv)

    if a.setup_only:
        bin_path = ensure_realesrgan()
        if a.json:
            print(json.dumps({'realesrgan': str(bin_path)}, indent=1))
        else:
            print(f'realesrgan-ncnn-vulkan ready: {bin_path}')
        return 0

    rep = upscale_anime_char(
        game_name=a.game,
        work_dir=a.work,
        cache_dir=a.cache,
        max_size=a.max_size,
        model_name=a.model,
        alpha_filter=a.alpha_filter,
        dry_run=a.dry_run,
        force=a.force,
        limit=a.limit,
    )
    if a.json:
        print(json.dumps(rep, indent=1))
    else:
        print(
            f"ANIME_CHAR ({rep['game']}): total={rep['total_anime_char']} "
            f"kept={len(rep['kept'])} skipped={len(rep['skipped'])} "
            f"built={len(rep['built'])} up_to_date={len(rep['up_to_date'])} "
            f"cache={rep['cache_dir']}"
        )
        for s in rep['skipped']:
            print(f"  skip {s['hash']} [{s['kind']}]: {s['reason']}")
    return 0


if __name__ == '__main__':
    sys.exit(main())
