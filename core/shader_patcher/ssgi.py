"""Patcher for core/shaders/ssgi_bounce.metal: one bounce of coloured indirect light in the pre-UI composite.

    ssgi_bounce   composite pass, already patched by `sun_post` in its post_light mode: the HDR value takes the bounce
                  ahead of sun_post's haze and post_light's bloom, shafts, reflections and contact shadows (light on
                  surfaces first, light in the air after). It reuses that patch's scene texture, exposure, scene depth
                  (slot 1), G-buffer (slot 4, when that patch declared it) and sky fraction.

Not registered in patchers.PATCHERS yet (docs/fx_lab_handoff.md has the two lines that do it). Until then:

    from core.shader_patcher import ssgi
    text, report = ssgi.apply(text_patched_by_sun_post, defines={'NXR_SSGI_STRENGTH': '1.0'})

camera_buffer: the fragment buffer slot of struct nxr_camera (core/shaders/nxr_camera.metal), once a host fills it
(docs/temporal_pipeline_spec.md, hook H1). With it the receiver's normal is the G-buffer's, turned into view space, and
a source seen from behind is skipped; without it (today) normals are rebuilt from the depth.
"""
import re

from .msl import Msl, PatchError, split_args

MODULE = 'ssgi_bounce.metal'
SKY = re.compile(r'^    float nxr_pl_sky = nxr_pl_sky_frac\(nxr_scene_depth, ')
SUN = re.compile(r'^    float3 nxr_sun_hdr = nxr_sun_post\((.*)\);$')
HDR = re.compile(r'^float3\((_\d+), (_\d+), (_\d+)\)$')


def ssgi_bounce(msl, camera_buffer=None, half_gi_slot=None, defines=None, **_):
    """half_gi_slot: the fragment texture slot of the host's half-size bounce (nxnative DM_HALF_RES_SSGI on the
    nxremix-p6-host branch, slot 7). The gather then is one bilinear read of it (core/shaders/half_gi_read.metal) in
    place of the rays, and the receiver's side (nxr_ssgi_apply) is as before. While the slot holds the host's 1x1
    stand-in there is no bounce: the composite does not fall back to its own rays, which cost a tier (docs/fx_lab_handoff.md)."""
    from .patchers import module_text
    body = msl.body()
    sky = next((i for i, l in body if SKY.match(l)), None)
    if sky is None: raise PatchError('no post_light hook: ssgi_bounce follows `sun_post` with post_light (it shares its depth, G-buffer and sky fraction)')
    m = SUN.match(msl.lines[sky + 1]) if sky + 1 < len(msl.lines) else None
    if not m: raise PatchError('the line after the sky fraction is not sun_post\'s call')
    args = split_args(m[1])
    h = HDR.match(args[0]) if len(args) >= 8 else None
    if not h: raise PatchError('sun_post\'s call does not take the HDR value as three floats')
    r, g, b = h.groups()
    coord, exposure, scene = args[1], args[2], args[3]
    has_gbuf = any(p.split()[-1] == 'nxr_scene_gbuf' for p in msl.body_params)
    d = dict(defines or {})
    if half_gi_slot is not None:
        if camera_buffer is not None: raise PatchError('half_gi_slot and camera_buffer: the host gathers with its own camera, the composite needs none')
        msl.add_module('ssgi_bounce', module_text(MODULE, d))
        msl.add_module('half_gi_read', module_text('half_gi_read.metal'))
        msl.add_entry_param('texture2d<float> nxr_half_gi', f'[[texture({int(half_gi_slot)})]]')
        if not msl.has_fragcoord:
            msl.add_entry_param('float4 gl_FragCoord', '[[position]]'); msl.has_fragcoord = True
        msl.insert_after(sky, [
            f'    float3 nxr_gi_hdr = float3({r}, {g}, {b});',
            f'    if (nxr_half_gi_has(nxr_half_gi)) nxr_gi_hdr = nxr_ssgi_bounce_from(nxr_gi_hdr, nxr_half_gi_read(nxr_half_gi, gl_FragCoord.xy) * {exposure}, '
            f'{coord}, nxr_scene_depth, nxr_pl_sky);',
            f'    {r} = nxr_gi_hdr.x;', f'    {g} = nxr_gi_hdr.y;', f'    {b} = nxr_gi_hdr.z;'])
        return {'bounce': True, 'gbuf': has_gbuf, 'view': False, 'half_gi': True}
    if not has_gbuf: d['NXR_SSGI_GBUF'] = '0'                                     # the scene texture stands in: never read as normals
    view, has_view = 'float3x3(1.0)', '0.0'
    if camera_buffer is not None:
        if not has_gbuf: raise PatchError('camera_buffer is of no use without the G-buffer slot (the view matrix turns its normals)')
        msl.add_module('nxr_camera', module_text('nxr_camera.metal'))
        msl.add_entry_param('constant nxr_camera& nxr_cam', f'[[buffer({int(camera_buffer)})]]')
        view, has_view = 'nxr_ssgi_view(nxr_cam.wv[0], nxr_cam.wv[1], nxr_cam.wv[2])', 'nxr_cam.flags.x'
    msl.add_module('ssgi_bounce', module_text(MODULE, d))
    msl.insert_after(sky, [
        f'    float3 nxr_gi_hdr = nxr_ssgi_bounce(float3({r}, {g}, {b}), {coord}, {exposure}, {scene}, nxr_scene_depth, '
        f'{"nxr_scene_gbuf" if has_gbuf else scene}, nxr_pl_sky, {view}, {has_view});',
        f'    {r} = nxr_gi_hdr.x;', f'    {g} = nxr_gi_hdr.y;', f'    {b} = nxr_gi_hdr.z;'])
    return {'bounce': True, 'gbuf': has_gbuf, 'view': camera_buffer is not None}


def apply(text, patch_id='ssgi_bounce', **params):
    """As patchers.apply, for this patcher alone → (new text, report)."""
    msl = Msl(text)
    if patch_id in msl.patched: raise PatchError(f'already patched with `{patch_id}`')
    report = ssgi_bounce(msl, **params)
    msl.mark(patch_id)
    return msl.text(), report
