"""Patchers for core/shaders/char_nextgen.metal: skin scatter at the cel edge, a Kajiya-Kay hair band, a metal glint.

    char_tag        character G-buffer shaders: a material id (skin 1, hair 2, metal 3, over TAG_SCALE) goes into a
                    channel of the normal target that every one of them writes as constant 0 and the character
                    lighting pass never fetches. The recipe picks the shaders of one material by what the engine
                    names in them (a hair-highlight sampler, a colour-controller map, a lighting mask).
    char_nextgen    the shader that resolves character lighting (the deferred ramp pass, or a forward ramp material):
                    the ramp sample goes through nxr_ng_ramp with the world normal, the eye vector and the key light
                    found by structure, and the colour output through nxr_ng_finish. The material comes from the
                    G-buffer tag (deferred) or from the shader's own samplers (forward).

How the hooks are found, in every permutation:
* ramp: the one rgb sample of the ramp texture; its sampler and coordinate are taken from the same statement;
* normal: the sun's N.L chain, as the translator writes it (N.x * -litDir[0].x, fma(N.y, -litDir[0].y, ..),
  fma(N.z, ..)); when a shader has two chains, the one whose result is clamped to 0..1;
* eye vector: the three `<-P> + vEye` statements (pixel to camera, before the shader normalises it);
* key light: -litDir[0], read from the uniform block.

Importing this module adds both to patchers.PATCHERS.
"""
import re

from .msl import PatchError, SET, _DECL, call_args, split_args

MODULE = 'char_nextgen.metal'
TAG_SCALE = 8
TAGS = {'skin': 1, 'hair': 2, 'metal': 3}
WEIGHTS = {'skin': 'float3(1.0, 0.0, 0.0)', 'hair': 'float3(0.0, 1.0, 0.0)', 'metal': 'float3(0.0, 0.0, 1.0)', 'cloth': 'float3(0.0)'}
_TOP = '    '


def _row(uniforms, name, default=None):
    u = (uniforms or {}).get(name)
    return u[1] // 16 if u else default


def _decls(msl):
    """var → (line, indent, expr) of every declaration statement of the body, in order."""
    out = {}
    for i, l in msl.body():
        m = _DECL.match(l)
        if m and m['var'] not in out: out[m['var']] = (i, m['ind'], m['expr'])
    return out


def _c3(row, comp='([xyz])'):
    return r'\(\*' + re.escape(SET) + r'\.fp_c3\)\._m0\[' + str(row) + r'\]\.' + comp


def find_normal(msl, dir_row, before):
    """The three top-level locals of the world normal the sun term uses, all declared ahead of line `before`."""
    d = _decls(msl)
    neg = {v: m[1] for v, (_, _, e) in d.items() if (m := re.fullmatch('-' + _c3(dir_row), e))}
    chains = {}
    for v, (_, _, e) in d.items():
        m = re.fullmatch(r'(_\d+) \* (_\d+)', e)
        if m and m[2] in neg: chains[v] = {neg[m[2]]: m[1]}; continue
        m = re.fullmatch(r'fma\((_\d+), (_\d+), (_\d+)\)', e)
        if m and m[2] in neg and m[3] in chains: chains[v] = {**chains[m[3]], neg[m[2]]: m[1]}
    full = {v: n for v, n in chains.items() if set(n) == set('xyz')}
    if not full: raise PatchError('no sun N.L chain (N * -litDir[0])')
    clamped = {m[1] for _, (_, _, e) in d.items() if (m := re.fullmatch(r'precise::clamp\((_\d+), 0\.0, 1\.0\)', e))}

    def usable(n): return all(d[x][1] == _TOP and d[x][0] < before for x in n.values())
    for want_clamp in (True, False):
        for v, n in full.items():
            if usable(n) and (v in clamped or not want_clamp): return [n[c] for c in 'xyz']
    raise PatchError('the sun term\'s normal is not at the body\'s top level ahead of the ramp sample')


def find_eye(msl, eye_row, before):
    """The three top-level locals of (camera - pixel), world, declared ahead of line `before`."""
    eye = {}
    for v, (line, ind, e) in _decls(msl).items():
        m = re.fullmatch(r'_\d+ \+ ' + _c3(eye_row), e)
        if m and m[1] not in eye and ind == _TOP and line < before: eye[m[1]] = v
    if set(eye) != set('xyz'): raise PatchError('no eye vector (`-P + vEye`) ahead of the ramp sample')
    return [eye[c] for c in 'xyz']


def _tag_read(msl, member):
    """(line, expression of the whole texel) of the first top-level fetch of G-buffer target `member`."""
    needle = f'{SET}.{member}.read('
    for i, l in msl.body():
        m = _DECL.match(l)
        if not m or m['ind'] != _TOP or not m['expr'].startswith(needle): continue
        return i, re.sub(r'\.[xyzw]{1,4}$', '', m['expr'])
    raise PatchError(f'no top-level fetch of the G-buffer target `{member}`')


def _mask_expr(msl, mask):
    """Component expression of a (member, channel) mask sampled at the body's top level, or None."""
    from .patchers import comps
    member, ch = mask
    if member not in msl.members: return None
    for s in msl.samples(member):
        if s.ind == _TOP and (c := comps(s.type, s.swizzle, s.var, ch)): return s.line, c
    return None


def _apply_mip_bias(msl, members, mip_bias):
    """Append `bias(<mip_bias>)` to plain `.sample(sampler, coord)` calls on 2D character surface textures."""
    bias_arg = f'bias({float(mip_bias):.4g})'
    targets = {f'{SET}.{mem}' for mem in members if mem and mem in msl.members and msl.members[mem][0].startswith('texture2d<')}
    if not targets:
        raise PatchError('no 2d character surface texture to mip-bias')
    hooks = 0
    for i, l in msl.body():
        if '.sample(' not in l:
            continue
        pos, out_parts, changed = 0, [], False
        while pos < len(l):
            best = None
            for tex in targets:
                needle = tex + '.sample('
                idx = l.find(needle, pos)
                if idx != -1 and (best is None or idx < best[0]):
                    best = (idx, needle)
            if best is None:
                out_parts.append(l[pos:])
                break
            idx, needle = best
            open_p = idx + len(needle) - 1
            args, end_p = call_args(l, open_p)
            if len(split_args(args)) == 2:
                out_parts.append(l[pos:end_p - 1] + f', {bias_arg})')
                hooks += 1
                changed = True
            else:
                out_parts.append(l[pos:end_p])
            pos = end_p
        if changed:
            msl.lines[i] = ''.join(out_parts)
    if not hooks:
        raise PatchError('no plain 2d sample call on character surface textures')
    return hooks


def char_tag(msl, material=None, mask=None, target=1, channel='z', mip_bias=None,
             albedo=None, occ=None, nmap=None, retouch=None, emi=None, **_):
    """material: 'skin' | 'hair' | 'metal' (optional with mip_bias). mask: (member, channel) limiting the tag."""
    if material is None:
        if mip_bias is None:
            raise PatchError('char_tag needs `material` or `mip_bias`')
        return {'mip_hooks': _apply_mip_bias(msl, (albedo, occ, nmap, retouch, emi), mip_bias)}
    if material not in TAGS: raise PatchError(f'unknown material `{material}`')
    if target not in msl.outputs: raise PatchError(f'no colour target {target}')
    if msl.output_constant(target, channel) != 0.0:
        raise PatchError(f'target {target} {channel} is not a constant 0 here: the channel is in use')
    value = f'{TAGS[material] / TAG_SCALE!r}'
    report = {'material': material, 'masked': False}
    if mask:
        got = _mask_expr(msl, mask)
        if not got: raise PatchError(f'no top-level sample of the mask `{mask[0]}`')
        value = f'(({got[1]} > 0.5) ? {value} : 0.0)'; report['masked'] = True
    msl.insert_before_return([f'    out.{msl.outputs[target][1]}.{channel} = {value};'])
    if mip_bias is not None:
        report['mip_hooks'] = _apply_mip_bias(msl, (albedo, occ, nmap, retouch, emi), mip_bias)
    return report


def char_nextgen(msl, ramp, gbuf1=None, hair=None, skin=None, mask=None, material='auto', tag_channel='z', passthrough=False,
                 uniforms=None, defines=None, **_):
    """ramp / gbuf1 / hair / skin: argument-buffer members (the ramp, the G-buffer's normal target, the hair-highlight
    texture, the skin colour map); mask: (member, channel) of the highlight mask. With material='auto' the first of
    gbuf1 (tag read per pixel), hair, skin, mask that the shader has decides; passthrough=True also takes a shader with
    none of them (cloth: the hooks go in and change nothing)."""
    from .patchers import comps, module_text
    if 0 not in msl.outputs: raise PatchError('no colour output 0')
    ramps = [(s, c) for s in msl.samples(ramp) if (c := comps(s.type, s.swizzle, s.var, 'xyz'))]
    if len(ramps) != 1: raise PatchError(f'{len(ramps)} rgb samples of the ramp texture `{ramp}` (need one)')
    s, c = ramps[0]
    dir_row, eye_row = _row(uniforms, 'litDir', 0), _row(uniforms, 'vEye')
    if eye_row is None: raise PatchError('no vEye uniform')
    n, eye = find_normal(msl, dir_row, s.line), find_eye(msl, eye_row, s.line)

    report = {'ramp_hooks': 1, 'tag_read': False}
    has = lambda m: bool(m) and m in msl.members                                                    # noqa: E731
    if material == 'auto':
        material = 'tag' if has(gbuf1) else 'hair' if has(hair) else 'skin' if has(skin) else 'mask' if mask and has(mask[0]) else 'cloth'
    if material == 'tag':
        if not has(gbuf1): raise PatchError('no G-buffer normal target to read the material tag from')
        line, texel = _tag_read(msl, gbuf1)
        if line >= s.line: raise PatchError('the G-buffer fetch comes after the ramp sample')
        msl.insert_after(line, [f'{_TOP}float3 nxr_ng_w = nxr_ng_classify({texel}.{tag_channel});'])
        weights = 'nxr_ng_w'; report['tag_read'] = True
    elif material == 'mask':
        got = _mask_expr(msl, mask) if mask else None
        if not got or got[0] >= s.line: raise PatchError('no top-level sample of the highlight mask ahead of the ramp sample')
        weights = f'float3(0.0, 0.0, {got[1]})'
    elif material == 'cloth':
        if not passthrough: raise PatchError('no hair, skin or metal channel in this shader')
        weights = WEIGHTS['cloth']
    elif material in WEIGHTS: weights = WEIGHTS[material]
    else: raise PatchError(f'unknown material `{material}`')
    report['material'] = material

    msl.add_module('char_nextgen', module_text(MODULE, defines))
    msl.insert_after(msl.body_first, [f'{_TOP}float nxr_ng_gain = 0.0;'])
    tex, smp, _ = msl.texture(ramp)
    light = f'-(*{SET}.fp_c3)._m0[{dir_row}].xyz'
    msl.insert_after(s.line, [f'{s.ind}{c} = nxr_ng_ramp({c}, {tex}, {s.sampler}, {s.coord}, float3({", ".join(n)}), '
                              f'float3({", ".join(eye)}), {light}, {weights}, nxr_ng_gain);'])
    o = f'out.{msl.outputs[0][1]}'
    msl.insert_before_return([f'{_TOP}{o}.xyz = nxr_ng_finish({o}.xyz, nxr_ng_gain);'])
    return report


def register():
    from . import patchers
    patchers.PATCHERS.update(char_tag=char_tag, char_nextgen=char_nextgen)


register()
