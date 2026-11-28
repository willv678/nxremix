#!/usr/bin/env python3
"""Build the texture override cache: upscaled albedo plus, for world surfaces, normal and roughness
maps, each a full-mip KTX2 named for the source texture's hash.

  build_pbr_cache.py <dump dir> <rules yaml> <out dir> [--profile astc|bc7|rgba8] [--scale 4]
                     [--upscaler auto|esrgan|lanczos] [--pbr-mode sobel|learned] [--download]
                     [--no-height] [--only CLASS] [--force]

Output, flat in <out dir> (point nvn_mtl's DM_TEX_OVERRIDE_DIR at it):
  {hash}_albedo.ktx2   every classified texture
  {hash}_normal.ktx2   ENV_PBR only (tangent space, OpenGL +Y; height in alpha), fragment texture slot 2
  {hash}_rough.ktx2    ENV_PBR only (roughness in R), fragment texture slot 3
  cache_manifest.json  what was built from what, with which settings

Per class (see upscale.py for the fidelity locks):
  UI_FONT     sharp alpha-preserving upscale, no network
  ANIME_CHAR  Real-ESRGAN anime upscale locked to the source (faces, crests stay put)
  ENV_PBR     Real-ESRGAN upscale, palette histogram lock, source lock, normal + roughness synthesis
  SKYBOX      smooth upscale locked to the source

--pbr-mode learned takes relief from Depth Anything V2 Small on MPS (pbr_learned.py); sobel (the
default) from brightness gradients. If the learned model cannot load (no transformers, or weights
not cached and no --download), the build says so once and uses sobel.

Height: the same height field the normals come from is stored in the normal map's alpha, 1 = top of
the surface, scaled into 0..0.97 (pbr.height_unorm). env_pbr_sample.metal uses it for parallax
occlusion mapping. Alpha 1.0 means "no height": a texture with no relief, a build with --no-height,
a rule with `height: false`, and every normal map from before this channel. The shader leaves
those exactly as they were.

The dump's manifest.tsv, when present, is used: a texture whose source is not sRGB gets a UNORM
albedo filtered in stored values, and one- or two-channel, signed and float formats (BC4, BC5,
RG8, R16F, BC6H, ...) are left alone, since their PNG is not the texture (rule `force: true`
overrides).

Incremental: a texture is rebuilt only when its source PNG, its rule, or the build settings change
(or with --force). Files are written atomically. The out dir must be outside this repo.

Rules may set per-texture keys next to class/source: `skip: true`, `force: true`, `scale: N`,
`normal_strength: F`, `rough_base: F`, `height: false`, `hero: crafted` (build this ENV_PBR texture
through hero.py's crafted pipeline, honouring its keys chroma, micro, ao, rough_lo, rough_hi,
height_hp, flat_tops, grain_dir, grain_len, normal_strength, relief), `relief: F` (scales the stored height range
towards flat: 0.3 gives a third of the parallax depth; 1 = as built).

Data-map guard: before an ENV_PBR texture is built, pbr_qa.data_map_guard reads its pixels. A texture it blocks (a
normal map, a grey or packed mask, a flat colour, a soft-alpha atlas: not a surface colour) is left alone and
counted as `data_map`, as if its rule said `skip: true`; files an earlier build made for it stay where they are and
are named in the log. `force: true` in the rule builds it anyway; --no-data-guard turns the guard off.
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
from common import (CLASS_ROLES, CLASSES, atomic_write, data_format_name, guard_outside_repo,  # noqa: E402
                    list_dumps, load_rgba, log, read_dump_manifest, to_f32)
from upscale import Upscaler  # noqa: E402

BUILD_VERSION = 4   # 3: height in the normal map's alpha; 4: learned height without the tile-border ridge, hero: crafted
MANIFEST = 'cache_manifest.json'
PBR_MODES = ('sobel', 'learned')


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


class PbrSynth:
    """Normal + roughness + height by the chosen mode, loading the learned model on first use only,
    and falling back to sobel (once, with a note) if it cannot load. The normal comes back as
    HxWx4 with the height in alpha (1.0 everywhere when there is none)."""

    def __init__(self, mode: str, device: str = 'auto', allow_download: bool = False, depth_fn=None):
        self.mode, self.device, self.allow_download = mode, device, allow_download
        self.depth_fn = depth_fn
        self.failed = False

    def _depth(self):
        if self.depth_fn is None and not self.failed:
            try:
                import pbr_learned
                self.depth_fn = pbr_learned.DepthAnything(pbr_learned.MODEL_ID, self.device, self.allow_download)
                log(f'learned PBR: {pbr_learned.MODEL_ID} on {self.depth_fn.device}')
            except Exception as e:  # missing package, weights not cached, no network
                self.failed = True
                log(f'learned PBR unavailable ({type(e).__name__}: {str(e).splitlines()[0][:160]}); using sobel. '
                    f'Run once with --download to fetch the model.')
        return self.depth_fn

    def __call__(self, albedo, strength, px_scale, rough_base, height=True):
        """-> (normal HxWx4, roughness HxW, mode used, height stored: bool)"""
        kw = dict(strength=strength, px_scale=px_scale, rough_base=rough_base, height=True)
        if self.mode == 'learned' and (fn := self._depth()) is not None:
            import pbr_learned
            n, r, h = pbr_learned.synthesize(albedo, fn, **kw)
            how = 'learned'
        else:
            n, r, h = pbr.synthesize(albedo, **kw)
            how = 'sobel'
        has = bool(height) and float(h.max()) < pbr.HEIGHT_FLAT
        return pbr.with_height(n, h if has else None), r, how, has

    def hero_crafted(self, h, src, albedo, scale, rule):
        """hero.py's crafted maps for a rule with `hero: crafted`. Uses the depth model whatever the
        pbr mode (the rule asks for it), falling back to luminance height if it cannot load.
        -> (albedo HxWx4, normal HxWx4 with height, roughness HxW, how)"""
        import hero
        fn = self._depth()
        fn_hi = hero.DepthNative(fn) if fn is not None and hasattr(fn, 'processor') else None
        a, n, r, info = hero.make_crafted(src, albedo, scale, rule, fn, fn_hi, seed=int(h[:8], 16))
        return a, n, r, 'hero-crafted' + ('+learned' if info['learned'] else '')


def build(dump_dir: Path, rules_path: Path, out_dir: Path, profile: str = 'astc', scale: int = 4,
          max_size: int = 4096, upscaler: str = 'auto', device: str = 'auto', download: bool = False,
          only: str | None = None, force: bool = False, astc_block: str = '4x4', quality: str = 'medium',
          threads: int = 8, allow_repo: bool = False, pbr_mode: str = 'sobel', depth_fn=None,
          height: bool = True, data_guard: bool = True) -> dict:
    guard_outside_repo(out_dir, 'the texture cache', allow_repo)
    if data_guard:
        from pbr_qa import data_map_guard
    if pbr_mode not in PBR_MODES:
        raise ValueError(f'pbr_mode {pbr_mode!r}; one of {PBR_MODES}')
    out_dir.mkdir(parents=True, exist_ok=True)
    rules = load_rules(rules_path)
    dumps = dict(list_dumps(dump_dir))
    dman = read_dump_manifest(dump_dir)
    mpath = out_dir / MANIFEST
    old = json.loads(mpath.read_text()).get('textures', {}) if mpath.exists() else {}
    settings = {'build': BUILD_VERSION, 'profile': profile, 'scale': scale, 'max_size': max_size,
                'upscaler': upscaler, 'astc_block': astc_block, 'quality': quality, 'pbr_mode': pbr_mode,
                'height': bool(height)}
    up = Upscaler(upscaler, device, download)
    synth = PbrSynth(pbr_mode, device, download, depth_fn)
    entries = dict(old)
    counts = {'built': 0, 'up_to_date': 0, 'skipped': 0, 'data_format': 0, 'data_map': 0, 'missing_dump': 0, 'unclassified': 0}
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
        row = dman.get(h)
        if (fmt := data_format_name(row)) and not rule.get('force'):
            counts['data_format'] += 1
            log(f'{h} left alone: source format {fmt} (set force: true in its rule to process it anyway)')
            continue
        srgb = row['srgb'] if row else True    # no manifest: assume color, the common case
        src_path = dumps[h]
        if data_guard and cls == 'ENV_PBR' and not rule.get('force'):
            verdict = data_map_guard(load_rgba(src_path), row)
            if verdict['verdict'] == 'block':
                counts['data_map'] += 1
                stale = [f'{h}_{role}.ktx2' for role in CLASS_ROLES[cls] if (out_dir / f'{h}_{role}.ktx2').is_file()]
                log(f'{h} left alone: data-map guard, {verdict["kind"]} ({verdict["reason"]}); set skip: true in its rule, '
                    f'or force: true to build it anyway' + (f'; an earlier build left {", ".join(stale)} in the cache' if stale else ''))
                continue
        src_sha = file_sha(src_path)
        rule_key = {k: rule[k] for k in sorted(rule) if k != 'source'}
        digest = hashlib.sha256(json.dumps([settings, rule_key, srgb], sort_keys=True).encode()).hexdigest()[:16]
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
        how_pbr, has_height = '', False
        want_height = height and rule.get('height', True) is not False
        if cls == 'ENV_PBR' and rule.get('hero') == 'crafted':
            # hero.py's crafted pipeline: it reworks the albedo too (colour speckle, AO, grain), and
            # applies the rule's relief itself.
            albedo, normal, rough, how_pbr = synth.hero_crafted(h, src, albedo, s, rule)
            has_height = want_height and float(normal[..., 3].max()) < pbr.HEIGHT_FLAT
            if not has_height:
                normal[..., 3] = pbr.HEIGHT_FLAT
        elif cls == 'ENV_PBR':
            if rule.get('hero') not in (None, 'crafted'):
                log(f'{h}: unknown hero {rule.get("hero")!r} (only crafted is built here); default path')
            normal, rough, how_pbr, has_height = synth(
                albedo, float(rule.get('normal_strength', 2.0)), float(s), float(rule.get('rough_base', 0.78)),
                want_height)
            if has_height and (relief := float(rule.get('relief', 1.0))) != 1.0:
                # parallax depth is one number for the whole shader; a shallower stored range is the per-texture lever
                normal[..., 3] = 1.0 - max(relief, 0.0) * (1.0 - normal[..., 3])
                normal[..., 3] = normal[..., 3].clip(0.0, pbr.HEIGHT_MAX)
        ktx2.pack_texture(out_dir / files[0], albedo, 'albedo', profile, astc_block, quality, threads,
                          {**kv, 'NXRemix.role': 'albedo'}, srgb=srgb)
        if cls == 'ENV_PBR':
            ktx2.pack_texture(out_dir / files[1], normal, 'normal', profile, astc_block, quality, threads,
                              {**kv, 'NXRemix.role': 'normal', 'NXRemix.normal': 'tangent,opengl+y',
                               'NXRemix.pbr': how_pbr, 'NXRemix.height': 'alpha' if has_height else 'none'})
            ktx2.pack_texture(out_dir / files[2], rough, 'rough', profile, astc_block, quality, threads,
                              {**kv, 'NXRemix.role': 'rough', 'NXRemix.pbr': how_pbr})
        # Drop stale role files if a texture changed class (an old normal map must not linger).
        for role in ('normal', 'rough'):
            f = out_dir / f'{h}_{role}.ktx2'
            if role not in CLASS_ROLES[cls] and f.exists():
                f.unlink()
        entries[h] = {'class': cls, 'src': src_path.name, 'src_sha256': src_sha, 'src_size': [sw, sh],
                      'out_size': [sw * s, sh * s], 'scale': s, 'files': files, 'digest': digest,
                      'upscaler': up.used.get(cls, ''), 'pbr': how_pbr, 'height': has_height, 'srgb': srgb,
                      'profile': profile}
        counts['built'] += 1
        log(f'{h} {cls:10s} {sw}x{sh} -> {sw * s}x{sh * s} {up.used.get(cls, "")}'
            f'{" pbr:" + how_pbr if how_pbr else ""}{"+height" if has_height else ""}{"" if srgb else " (linear)"} ({time.time() - t0:.1f}s)')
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
    ap.add_argument('--pbr-mode', choices=PBR_MODES, default='sobel',
                    help='learned: Depth Anything V2 Small relief (falls back to sobel if unavailable)')
    ap.add_argument('--no-height', action='store_true',
                    help="leave the normal map's alpha at 1.0 (no parallax occlusion mapping)")
    ap.add_argument('--device', default='auto', help='torch device: auto, mps, cpu')
    ap.add_argument('--download', action='store_true', help='fetch missing ESRGAN / depth model weights')
    ap.add_argument('--only', choices=CLASSES)
    ap.add_argument('--force', action='store_true')
    ap.add_argument('--threads', type=int, default=8)
    ap.add_argument('--no-data-guard', action='store_true',
                    help='build ENV_PBR textures the data-map guard (pbr_qa.py) would block')
    ap.add_argument('--allow-repo', action='store_true', help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    build(a.dump_dir, a.rules, a.out_dir, a.profile, a.scale, a.max_size, a.upscaler, a.device, a.download,
          a.only, a.force, a.astc_block, a.quality, a.threads, a.allow_repo, a.pbr_mode, height=not a.no_height,
          data_guard=not a.no_data_guard)


if __name__ == '__main__':
    main()
