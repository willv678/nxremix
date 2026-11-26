#!/usr/bin/env python3
"""Build the texture override cache: upscaled albedo plus, for world surfaces, normal and roughness
maps, each a full-mip KTX2 named for the source texture's hash.

  build_pbr_cache.py <dump dir> <rules yaml> <out dir> [--profile astc|bc7|rgba8] [--scale 4]
                     [--upscaler auto|esrgan|lanczos] [--download] [--only CLASS] [--force]

Output, flat in <out dir> (point nvn_mtl's DM_TEX_OVERRIDE_DIR at it):
  {hash}_albedo.ktx2   every classified texture
  {hash}_normal.ktx2   ENV_PBR only (tangent space, OpenGL +Y)
  {hash}_rough.ktx2    ENV_PBR only (roughness in R)
  cache_manifest.json  what was built from what, with which settings

Per class (see upscale.py for the fidelity locks):
  UI_FONT     sharp alpha-preserving upscale, no network
  ANIME_CHAR  Real-ESRGAN anime upscale locked to the source (faces, crests stay put)
  ENV_PBR     Real-ESRGAN upscale, palette histogram lock, source lock, normal + roughness synthesis
  SKYBOX      smooth upscale locked to the source

Incremental: a texture is rebuilt only when its source PNG, its rule, or the build settings change
(or with --force). Files are written atomically. The out dir must be outside this repo.

Rules may set per-texture keys next to class/source: `skip: true`, `scale: N`,
`normal_strength: F`, `rough_base: F`.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))


import ktx2  # noqa: E402
import pbr  # noqa: E402
from common import CLASS_ROLES, CLASSES, atomic_write, guard_outside_repo, list_dumps, load_rgba, log, to_f32  # noqa: E402
from upscale import Upscaler  # noqa: E402

BUILD_VERSION = 1
MANIFEST = 'cache_manifest.json'


def load_rules(path: Path) -> dict[str, dict]:
    from classify_mlx import load_rules as _lr
    rules = _lr(path)
    if not rules and not Path(path).exists():
        raise SystemExit(f'no rules file at {path}; run classify_mlx.py first')
    return rules


def pick_scale(w: int, h: int, want: int, max_size: int) -> int:
    """Largest integer scale <= want that keeps both sides within max_size (at least 1)."""
    s = max(1, int(want))
    while s > 1 and max(w, h) * s > max_size:
        s -= 1
    return s


def file_sha(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def build(dump_dir: Path, rules_path: Path, out_dir: Path, profile: str = 'astc', scale: int = 4,
          max_size: int = 4096, upscaler: str = 'auto', device: str = 'auto', download: bool = False,
          only: str | None = None, force: bool = False, astc_block: str = '4x4', quality: str = 'medium',
          threads: int = 8, allow_repo: bool = False) -> dict:
    guard_outside_repo(out_dir, 'the texture cache', allow_repo)
    out_dir.mkdir(parents=True, exist_ok=True)
    rules = load_rules(rules_path)
    dumps = dict(list_dumps(dump_dir))
    mpath = out_dir / MANIFEST
    old = json.loads(mpath.read_text()).get('textures', {}) if mpath.exists() else {}
    settings = {'build': BUILD_VERSION, 'profile': profile, 'scale': scale, 'max_size': max_size,
                'upscaler': upscaler, 'astc_block': astc_block, 'quality': quality}
    up = Upscaler(upscaler, device, download)
    entries = dict(old)
    counts = {'built': 0, 'up_to_date': 0, 'skipped': 0, 'missing_dump': 0, 'unclassified': 0}
    t_start = time.time()
    for h in sorted(rules):
        rule = rules[h]
        cls = rule.get('class')
        if cls not in CLASSES or rule.get('skip'):
            counts['skipped'] += 1
            continue
        if only and cls != only:
            continue
        if h not in dumps:
            counts['missing_dump'] += 1
            continue
        src_path = dumps[h]
        src_sha = file_sha(src_path)
        rule_key = {k: rule[k] for k in sorted(rule) if k != 'source'}
        digest = hashlib.sha256(json.dumps([settings, rule_key], sort_keys=True).encode()).hexdigest()[:16]
        files = [f'{h}_{role}.ktx2' for role in CLASS_ROLES[cls]]
        prev = old.get(h)
        if (not force and prev and prev.get('src_sha256') == src_sha and prev.get('digest') == digest
                and all((out_dir / f).is_file() for f in files)):
            counts['up_to_date'] += 1
            continue
        t0 = time.time()
        src = to_f32(load_rgba(src_path))
        sh, sw = src.shape[:2]
        s = pick_scale(sw, sh, int(rule.get('scale', scale)), max_size)
        albedo = up.run(cls, src, s)
        kv = {'NXRemix.source': h, 'NXRemix.class': cls}
        ktx2.pack_texture(out_dir / files[0], albedo, 'albedo', profile, astc_block, quality, threads,
                          {**kv, 'NXRemix.role': 'albedo'})
        if cls == 'ENV_PBR':
            normal, rough = pbr.synthesize(albedo, strength=float(rule.get('normal_strength', 2.0)),
                                           px_scale=float(s), rough_base=float(rule.get('rough_base', 0.78)))
            ktx2.pack_texture(out_dir / files[1], normal, 'normal', profile, astc_block, quality, threads,
                              {**kv, 'NXRemix.role': 'normal', 'NXRemix.normal': 'tangent,opengl+y'})
            ktx2.pack_texture(out_dir / files[2], rough, 'rough', profile, astc_block, quality, threads,
                              {**kv, 'NXRemix.role': 'rough'})
        # Drop stale role files if a texture changed class (an old normal map must not linger).
        for role in ('normal', 'rough'):
            f = out_dir / f'{h}_{role}.ktx2'
            if role not in CLASS_ROLES[cls] and f.exists():
                f.unlink()
        entries[h] = {'class': cls, 'src': src_path.name, 'src_sha256': src_sha, 'src_size': [sw, sh],
                      'out_size': [sw * s, sh * s], 'scale': s, 'files': files, 'digest': digest,
                      'upscaler': up.used.get(cls, ''), 'profile': profile}
        counts['built'] += 1
        log(f'{h} {cls:10s} {sw}x{sh} -> {sw * s}x{sh * s} {up.used.get(cls, "")} ({time.time() - t0:.1f}s)')
    counts['unclassified'] = sum(1 for h in dumps if h not in rules)
    man = {'version': 1, 'settings': settings, 'counts': counts, 'textures': dict(sorted(entries.items()))}
    atomic_write(mpath, (json.dumps(man, indent=1) + '\n').encode())
    log(f'done in {time.time() - t_start:.1f}s: ' + ', '.join(f'{k} {v}' for k, v in counts.items()))
    return man


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('dump_dir', type=Path)
    ap.add_argument('rules', type=Path)
    ap.add_argument('out_dir', type=Path)
    ap.add_argument('--profile', choices=ktx2.PROFILES, default='astc')
    ap.add_argument('--astc-block', default='4x4', choices=('4x4', '5x5', '6x6', '8x8'),
                    help='albedo block size for the astc profile (normal/rough stay 4x4)')
    ap.add_argument('--quality', default='medium', choices=('fastest', 'fast', 'medium', 'thorough', 'exhaustive'))
    ap.add_argument('--scale', type=int, default=4)
    ap.add_argument('--max-size', type=int, default=4096)
    ap.add_argument('--upscaler', choices=('auto', 'esrgan', 'lanczos'), default='auto',
                    help='auto: ESRGAN where weights are cached, else Lanczos')
    ap.add_argument('--device', default='auto', help='torch device: auto, mps, cpu')
    ap.add_argument('--download', action='store_true', help='fetch missing ESRGAN weights')
    ap.add_argument('--only', choices=CLASSES)
    ap.add_argument('--force', action='store_true')
    ap.add_argument('--threads', type=int, default=8)
    ap.add_argument('--allow-repo', action='store_true', help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    build(a.dump_dir, a.rules, a.out_dir, a.profile, a.scale, a.max_size, a.upscaler, a.device, a.download,
          a.only, a.force, a.astc_block, a.quality, a.threads, a.allow_repo)


if __name__ == '__main__':
    main()
