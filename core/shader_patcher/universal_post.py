"""Universal engine-agnostic shader patchers for NXRemaster.

Works on Switch 1 & Switch 2 composite shaders across Nintendo EPD, Monolith Soft, KTGL, and
generic NVN/Metal pipelines without requiring game-specific reflection names:
  - `cas_sharpen`: Contrast-Adaptive Sharpening (core/shaders/cas.metal) hooked directly on
    2D RGB scene texture fetches. Runtime `get_width() > NXR_CAS_MIN_DIM` guard skips LUTs/mips.
  - `universal_post`: Filmic look grade + subtle radial vignette + IGN gradient de-banding
    (core/shaders/universal_post.metal) injected right before `dm_blend0(out, dm_blend);` (or
    `return out;` when `dm_blend0` is absent).
  - `god_rays_fx`: Radial screen-space volumetric god rays (core/shaders/god_rays.metal) using
    the scene texture and exposed scene depth buffer (`[[texture(depth_slot)]]`).
  - `ssr_fx`: Screen-space reflections helper module injection (core/shaders/ssr.metal) for
    reflective composite or material shaders.
"""
import re

from . import patchers

_OUT_COLOR_RE = re.compile(r'struct main0_out\s*\{([^}]*)\}', re.S)
_COLOR0_FIELD_RE = re.compile(r'\bfloat4\s+(m_\d+)\s*\[\[color\(0\)\]\]')
_BLEND_CALL_RE = re.compile(r'^([ \t]*)dm_blend0\s*\(\s*out\s*,\s*dm_blend\s*\)\s*;', re.M)
_RETURN_OUT_RE = re.compile(r'^([ \t]*)return\s+out\s*;', re.M)


def _color0_field(text: str) -> str:
    m_out = _OUT_COLOR_RE.search(text)
    if not m_out:
        raise patchers.PatchError('no struct main0_out found')
    m_c0 = _COLOR0_FIELD_RE.search(m_out.group(1))
    if not m_c0:
        raise patchers.PatchError('no float4 color(0) output field in main0_out')
    return m_c0.group(1)


def _insert_before_output(msl, text: str, line: str) -> str:
    m_blend = _BLEND_CALL_RE.search(text)
    if m_blend:
        line_idx = text[:m_blend.start()].count('\n')
        msl.insert_after(line_idx - 1, [f'{m_blend.group(1)}{line}'])
        return 'dm_blend0'
    m_ret = _RETURN_OUT_RE.search(text)
    if m_ret:
        line_idx = text[:m_ret.start()].count('\n')
        msl.insert_after(line_idx - 1, [f'{m_ret.group(1)}{line}'])
        return 'return'
    raise patchers.PatchError('no dm_blend0(out, dm_blend) or return out; found')


def _ensure_fragcoord(msl):
    if not msl.has_fragcoord:
        msl.add_entry_param('float4 gl_FragCoord', '[[position]]')
        msl.has_fragcoord = True


def _pick_uv_expr(msl, scene_member: str | None = None) -> str:
    """Best-effort top-level normalized UV expression for vignette / god rays."""
    if scene_member and scene_member in msl.members:
        samples = [s for s in msl.samples(scene_member) if s.ind == '    ']
        if samples:
            return samples[0].coord
    for name, (ty, *_) in msl.members.items():
        if ty == 'texture2d<float>':
            samples = [s for s in msl.samples(name) if s.ind == '    ' and patchers.comps(s.type, s.swizzle, s.var, 'xyz')]
            if samples:
                return samples[0].coord
    return 'clamp(gl_FragCoord.xy / float2(1920.0, 1080.0), float2(0.0), float2(1.0))'


def _pick_rgb_hooks(msl, scene=None, max_hooks=2, purpose='filtering'):
    candidates = [scene] if scene else [m for m, info in msl.members.items() if info[0] == 'texture2d<float>']
    for m in candidates:
        if not m or m not in msl.members or msl.members[m][0] != 'texture2d<float>':
            continue
        found = [(s, patchers.comps(s.type, s.swizzle, s.var, 'xyz')) for s in msl.samples(m)]
        found = [(s, c) for s, c in found if c]
        if found:
            return m, found[:max_hooks]
    target = f' `{scene}`' if scene else ''
    raise patchers.PatchError(f'no 2D RGB texture sample found{target} for {purpose}')


def cas_sharpen(msl, scene=None, defines=None, max_hooks=2, **_):
    """Hook Contrast-Adaptive Sharpening onto 2D RGB scene texture samples.

    If `scene` is omitted, automatically picks the first `texture2d<float>` member sampled for RGB
    (with runtime `get_width() > NXR_CAS_MIN_DIM` guard inside `nxr_cas_filter`).
    """
    chosen, hooks = _pick_rgb_hooks(msl, scene=scene, max_hooks=max_hooks, purpose='CAS sharpening')
    tex, smp, _ = msl.texture(chosen)
    msl.add_module('cas', patchers.module_text('cas.metal', defines))
    for s, c in hooks:
        msl.insert_after(s.line, [f'{s.ind}{c} = nxr_cas_filter({tex}, {smp}, {s.coord}, {c});'])
    return {'member': chosen, 'hooks': len(hooks)}


def edge_aa(msl, scene=None, defines=None, max_hooks=2, own_sampler=False, **_):
    """Hook HDR- & SDR-safe morphological edge anti-aliasing (FXAA 3.11-inspired). own_sampler: as in aa_cas."""
    chosen, hooks = _pick_rgb_hooks(msl, scene=scene, max_hooks=max_hooks, purpose='edge AA')
    tex, smp, _ = msl.texture(chosen)
    msl.add_module('edge_aa', patchers.module_text('edge_aa.metal', defines))
    if own_sampler: smp = 'nxr_aa_linear'
    for s, c in hooks:
        msl.insert_after(s.line, [f'{s.ind}{c} = nxr_edge_aa({tex}, {smp}, {s.coord}, {c});'])
    if own_sampler: msl.insert_after(msl.body_first, ['    constexpr sampler nxr_aa_linear(coord::normalized, address::clamp_to_edge, filter::linear);'])
    return {'member': chosen, 'hooks': len(hooks)}


def aa_cas(msl, scene=None, defines=None, max_hooks=2, own_sampler=False, replace_at=None, **_):
    """Hook CAS interior sharpening followed by FXAA 3.11 edge AA (crisp textures + smooth silhouettes).

    Because `nxr_edge_aa` returns `center_rgb` unchanged on low-contrast interior detail and isolated
    1-pixel stars, while returning a smooth tangent-marched sample from `tex` on jagged silhouettes,
    running `cas -> edge_aa` keeps textures sharp AND completely prevents amplified stair-steps.

    own_sampler: for a game that reads its scene with a nearest-pixel sampler (Bayonetta); the edge filter works by
    reading between pixels and does nothing through one.
    replace_at: for a pass that is the game's own edge filter (Breath of the Wild). It takes several samples a pixel, so
    filtering each of them is wrong: this is the expression of the pixel's own coordinate, and the filtered picture there
    takes the place of the pass's colour. Alpha stays the game's.
    """
    chosen, hooks = _pick_rgb_hooks(msl, scene=scene, max_hooks=max_hooks, purpose='AA + CAS')
    tex, smp, _ = msl.texture(chosen)
    defs = dict(defines or {})
    aa_defs = {k: v for k, v in defs.items() if k.startswith('NXR_AA_')}
    cas_defs = {k: v for k, v in defs.items() if k.startswith('NXR_CAS_')}
    cas_defs.setdefault('NXR_CAS_SHARPNESS', '0.32')
    cas_defs.setdefault('NXR_CAS_MAX_BOOST', '0.14')
    msl.add_module('cas', patchers.module_text('cas.metal', cas_defs))
    msl.add_module('edge_aa', patchers.module_text('edge_aa.metal', aa_defs))
    if own_sampler:
        smp = 'nxr_linear'
        msl.insert_after(msl.body_first, ['    constexpr sampler nxr_linear(coord::normalized, address::clamp_to_edge, filter::linear);'])
    if replace_at:
        c0 = _color0_field(msl.text())
        center = f'{tex}.sample({smp}, {replace_at}).xyz'
        msl.insert_before_return([f'    out.{c0}.xyz = nxr_edge_aa({tex}, {smp}, {replace_at}, nxr_cas_filter({tex}, {smp}, {replace_at}, {center}));'])
        return {'member': chosen, 'hooks': 1, 'order': 'cas->edge_aa', 'site': 'output'}
    for s, c in hooks:
        msl.insert_after(s.line, [
            f'{s.ind}{c} = nxr_cas_filter({tex}, {smp}, {s.coord}, {c});',
            f'{s.ind}{c} = nxr_edge_aa({tex}, {smp}, {s.coord}, {c});',
        ])
    return {'member': chosen, 'hooks': len(hooks), 'order': 'cas->edge_aa'}


def universal_post(msl, scene=None, defines=None, **_):
    """Inject universal cinematic grade + radial vignette + IGN de-banding before output."""
    text = msl.text()
    c0 = _color0_field(text)
    _ensure_fragcoord(msl)
    uv_expr = _pick_uv_expr(msl, scene)
    msl.add_module('universal_post', patchers.module_text('universal_post.metal', defines))
    # Derive UV from fragCoord / output dims via scene texture when available so vignette is resolution-independent.
    site = _insert_before_output(
        msl,
        text,
        f'out.{c0}.xyz = nxr_universal_post(out.{c0}.xyz, {uv_expr}, gl_FragCoord.xy);',
    )
    return {'color0': c0, 'site': site}


def god_rays_fx(msl, scene=None, depth_slot=1, sun_uv=(0.5, 0.25), sun_facing=1.0, intensity=1.0, defines=None, **_):
    """Add screen-space radial volumetric god rays gated by the host scene depth texture."""
    candidates = [scene] if scene else [m for m, info in msl.members.items() if info[0] == 'texture2d<float>']
    chosen = None
    hooks = []
    for m in candidates:
        if not m or m not in msl.members or msl.members[m][0] != 'texture2d<float>':
            continue
        found = [(s, patchers.comps(s.type, s.swizzle, s.var, 'xyz')) for s in msl.samples(m)]
        found = [(s, c) for s, c in found if c]
        if found:
            chosen = m
            hooks = found[:1]
            break
    if not hooks:
        raise patchers.PatchError('no 2D RGB scene texture sample found for god rays')
    tex, _, _ = msl.texture(chosen)
    _ensure_fragcoord(msl)
    msl.add_module('god_rays', patchers.module_text('god_rays.metal', defines))
    msl.add_entry_param('depth2d<float> nxr_gr_depth', f'[[texture({int(depth_slot)})]]')
    su, sv = float(sun_uv[0]), float(sun_uv[1])
    s, c = hooks[0]
    msl.insert_after(s.line, [
        f'{s.ind}{c} += nxr_god_rays({tex}, nxr_gr_depth, {s.coord}, gl_FragCoord.xy, '
        f'float2({su}, {sv}), {float(sun_facing)}, {float(intensity)});'
    ])
    return {'member': chosen, 'depth_slot': int(depth_slot)}


def ssr_fx(msl, scene=None, depth_slot=1, roughness=0.18, proj_xy=(1.5, 2.66), z_near=0.1, z_far=1000.0,
           f0=0.04, intensity=0.65, defines=None, **_):
    """Inject screen-space reflection module & depth binding into a composite/surface shader.

    Uses a conservative fronto-parallel default view normal `(0, 0, 1)` when a shader lacks an
    explicit G-buffer normal, so callers can invoke `nxr_ssr(...)` with real surface vectors or
    enable subtle wet-ground/mirror sheen safely.
    """
    candidates = [scene] if scene else [m for m, info in msl.members.items() if info[0] == 'texture2d<float>']
    chosen = None
    hooks = []
    for m in candidates:
        if not m or m not in msl.members or msl.members[m][0] != 'texture2d<float>':
            continue
        found = [(s, patchers.comps(s.type, s.swizzle, s.var, 'xyz')) for s in msl.samples(m)]
        found = [(s, c) for s, c in found if c]
        if found:
            chosen = m
            hooks = found[:1]
            break
    if not hooks:
        raise patchers.PatchError('no 2D RGB scene texture sample found for SSR')
    tex, _, _ = msl.texture(chosen)
    msl.add_module('ssr', patchers.module_text('ssr.metal', defines))
    msl.add_entry_param('depth2d<float> nxr_ssr_depth', f'[[texture({int(depth_slot)})]]')
    s, c = hooks[0]
    px, py = float(proj_xy[0]), float(proj_xy[1])
    msl.insert_after(s.line, [
        f'{s.ind}float4 nxr_r = nxr_ssr({tex}, nxr_ssr_depth, float3(0.0, 0.0, -5.0), float3(0.0, 0.0, 1.0), '
        f'{float(roughness)}, float2({px}, {py}), {float(z_near)}, {float(z_far)}, {float(f0)}, {float(intensity)});',
        f'{s.ind}{c} = mix({c}, nxr_r.rgb, nxr_r.a);',
    ])
    return {'member': chosen, 'depth_slot': int(depth_slot)}


patchers.PATCHERS.update(
    cas_sharpen=cas_sharpen,
    edge_aa=edge_aa,
    aa_cas=aa_cas,
    universal_post=universal_post,
    god_rays_fx=god_rays_fx,
    ssr_fx=ssr_fx,
)
