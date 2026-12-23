#!/usr/bin/env python3
"""Universal auto-remaster composite discovery for any NXRemaster game.

Scans a game's classified shaders (or a directory of `*_b.metal` sources) to find real pre-UI
composite shaders without hardcoded game knowledge:
  - Must have `dm_body_main0` + `dm_blend0` (or `return out;`) + a `float4 [[color(0)]]` output.
  - Must sample at least one `texture2d<float>` member as RGB (`float3` / `float4` with `xyz`).
  - Scores higher when it also samples a `texture3d<float>` color-grading LUT or contains the
    exponential tonemap constant `-1.442695` (Nintendo EPD / Monolith Soft HDR compose).

Structure alone does not identify the composite in a big game: Super Mario Odyssey has 5,027 shaders that pass
these tests (material shaders use color LUTs too) and its real composites rank below 1,000. `live_composites` keeps
the ones a pass dump shows being drawn, which leaves exactly the right one. `nxremix.py auto` uses that.

Emits ready-to-build universal shader patch entries (`cas_sharpen` + `epd_agx` + `universal_post`)
so any new Switch 1 or Switch 2 title can get an instant, zero-host-extension remaster preset.
"""
import argparse
import json
import sys
from pathlib import Path

if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.shader_patcher.msl import Msl, PatchError  # noqa: E402
from core.shader_patcher import patchers  # noqa: E402


def inspect_composite(text: str, key: str = '') -> dict | None:
    """Return candidate metadata for a single MSL shader, or None if not a composite."""
    if 'dm_body_main0' not in text:
        return None
    has_blend = 'dm_blend0(out, dm_blend)' in text
    has_lut3d = 'texture3d<float>' in text
    has_exp_tm = '-1.442695' in text
    if not has_blend:
        return None
    try:
        msl = Msl(text)
    except PatchError:
        return None
    has_hable = patchers.find_filmic(msl) is not None
    if not (has_lut3d or has_exp_tm or has_hable):
        return None
    if 0 not in msl.outputs or msl.outputs[0][0] != 'float4':
        return None
    rgb_members = []
    for name, info in msl.members.items():
        if info[0] != 'texture2d<float>':
            continue
        samples = [s for s in msl.samples(name) if patchers.comps(s.type, s.swizzle, s.var, 'xyz')]
        if samples:
            rgb_members.append(name)
    if not rgb_members:
        return None
    score = 1
    if has_exp_tm:
        score += 3
    if has_lut3d:
        score += 2
    if has_hable:
        score += 3
    return {
        'key': key,
        'score': score,
        'scene': rgb_members[0],
        'rgb_members': rgb_members,
        'has_lut3d': has_lut3d,
        'has_exp_tm': has_exp_tm,
        'has_hable': has_hable,
        'color0': msl.outputs[0][1],
    }


def build_universal_patches(candidates: list[dict], prefix: str = 'auto') -> list[dict]:
    """Turn discovered composite candidates into ready-to-compile patch entries."""
    if not candidates:
        return []
    keys = [c['key'] for c in candidates]
    # Group by scene binding when games differ (e.g. SMO fp_t_tcb_10 vs XCDE fp_t_tcb_8).
    by_scene: dict[str, list[str]] = {}
    for c in candidates:
        by_scene.setdefault(c['scene'], []).append(c['key'])
    patches = []
    for idx, (scene, skeys) in enumerate(sorted(by_scene.items())):
        suffix = '' if len(by_scene) == 1 else f'_{idx}'
        patches.append({
            'id': f'{prefix}_aa_cas{suffix}',
            'patcher': 'aa_cas',
            'select': {'keys': skeys},
            'params': {'scene': scene},
            'defines': {
                'NXR_CAS_SHARPNESS': '0.32', 'NXR_CAS_MAX_BOOST': '0.14', 'NXR_CAS_MIN_DIM': '256u',
                'NXR_AA_EDGE_THRESH': '0.055', 'NXR_AA_EDGE_MIN': '0.022', 'NXR_AA_SUBPIX': '0.45',
                'NXR_AA_SEARCH_STEPS': '6', 'NXR_AA_STRENGTH': '1.0',
            },
            'note': f'Auto-discovered CAS interior sharpening + FXAA 3.11 edge AA on scene texture {scene}.',
        })
    uses_epd = any(c['has_exp_tm'] or c['has_lut3d'] for c in candidates)
    uses_hable = any(c['has_hable'] for c in candidates)
    if uses_hable:
        hkeys = [c['key'] for c in candidates if c['has_hable']]
        patches.append({
            'id': f'{prefix}_agx',
            'patcher': 'filmic_to_agx',
            'select': {'keys': hkeys},
            'params': {},
            'note': 'Auto-discovered Hable -> AgX HDR tonemap replacement.',
        })
    if uses_epd:
        ekeys = [c['key'] for c in candidates if (c['has_exp_tm'] or c['has_lut3d']) and not c['has_hable']]
        if ekeys:
            patches.append({
                'id': f'{prefix}_grade',
                'patcher': 'epd_agx',
                'select': {'keys': ekeys},
                'params': {},
                'defines': {
                    'NXR_EPD_EXPOSURE': '1.14',
                    'NXR_EPD_TOE': '0.008',
                    'NXR_EPD_CONTRAST': '1.16',
                    'NXR_EPD_SAT': '1.22',
                    'NXR_EPD_VIBRANCE': '0.36',
                    'NXR_EPD_WARM': '0.055',
                    'NXR_EPD_COOL': '0.05',
                    'NXR_EPD_LIFT': '0.0',
                },
                'note': 'Auto-discovered AgX HDR / filmic LUT grade on pre-UI composite.',
            })
    patches.append({
        'id': f'{prefix}_deband_vig',
        'patcher': 'universal_post',
        'select': {'keys': keys},
        'params': {},
        'defines': {
            'NXR_POST_EXPOSURE': '1.0', 'NXR_POST_TOE': '0.0', 'NXR_POST_LIFT': '0.0',
            'NXR_POST_CONTRAST': '1.0', 'NXR_POST_SAT': '1.0', 'NXR_POST_VIBRANCE': '0.0',
            'NXR_POST_WARM': '0.0', 'NXR_POST_COOL': '0.0', 'NXR_POST_SHOULDER': '0.0',
            'NXR_POST_VIGNETTE': '0.10', 'NXR_POST_DITHER': '0.004',
        },
        'note': 'Auto-discovered IGN gradient de-banding + subtle radial vignette.',
    })
    return patches


def live_composites(msl_of, roles: dict, passes: list) -> list[dict]:
    """Composites that were really drawn. `msl_of(key)` → source or None, `roles` = shader_roles.json `shaders`,
    `passes` = core.shader_classify.passdump.parse results, one per dump."""
    drawn = {ps for dump in passes for p in dump.values() for _, ps in p.draws}
    found = []
    for key in sorted(drawn):
        if roles.get(key, {}).get('role') not in ('COMPOSITE_TONEMAP', 'POST_FX', 'POST_PRE_UI'):
            continue
        info = inspect_composite(msl_of(key) or '', key=key)
        if info:
            found.append(info)
    found.sort(key=lambda x: (-x['score'], x['key']))
    return found


def scan_dir(shader_dir: Path, limit: int = 16) -> list[dict]:
    found = []
    for p in sorted(shader_dir.glob('*_b.metal')):
        key = p.name[:-len('_b.metal')]
        info = inspect_composite(p.read_text(errors='replace'), key=key)
        if info:
            found.append(info)
    found.sort(key=lambda x: (-x['score'], x['key']))
    return found[:limit]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('shader_dir', help='directory containing <key>_b.metal sources')
    ap.add_argument('--prefix', default='auto')
    ap.add_argument('--limit', type=int, default=16)
    ap.add_argument('--json', action='store_true')
    a = ap.parse_args(argv)
    found = scan_dir(Path(a.shader_dir).expanduser(), limit=a.limit)
    patches = build_universal_patches(found, prefix=a.prefix)
    if a.json:
        print(json.dumps({'candidates': found, 'patches': patches}, indent=2))
    else:
        print(f'found {len(found)} composite candidate(s):')
        for c in found:
            flags = [k for k in ('has_exp_tm', 'has_lut3d', 'has_hable') if c[k]]
            print(f"  {c['key']}  score={c['score']}  scene={c['scene']}  color0={c['color0']}  {','.join(flags)}")
        print(f'generated {len(patches)} universal patch entry/entries: {[p["id"] for p in patches]}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
