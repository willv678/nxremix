"""Hand-written MSL in the shape nxnative's chain emits, one small shader per scanner role.

Nothing here comes from a game. The pixel shaders reuse the frame of core/tests/fixtures.py (argument
buffer, single-assignment locals, shared body + thin entry point); the bodies are a few lines written
to carry the structural marks the scanner reads.
"""
from core.tests.fixtures import HEAD

SET = 'spvDescriptorSet0'


def tex(name, kind='texture2d<float>', i=2):
    return f'    {kind} {name} [[id({i})]];\n    sampler {name}Smplr [[id({i + 1})]];'


def pixel(body, textures=('fp_t_tcb_8',), colors=1, kinds=None, fragcoord=False, inputs=1):
    kinds = kinds or {}
    members = '\n'.join(tex(n, kinds.get(n, 'texture2d<float>'), 2 + 2 * i) for i, n in enumerate(textures))
    outs = '\n'.join(f'    float4 m_{40 + i} [[color({i})]];' for i in range(colors))
    text = HEAD % {'members': members, 'outs': outs, 'body': body,
                   'body_extra': ', float4 gl_FragCoord' if fragcoord else '', 'entry_extra': '', 'call_extra': ''}
    if inputs != 1:
        ins = '\n'.join(f'    float4 m_{60 + i} [[user(locn{i})]];' for i in range(inputs))
        text = text.replace('    float4 m_39 [[user(locn1)]];', ins)
    return text


def sample(var, t, coord, sw='xyzw', ty='float4'):
    return f'    {ty} {var} = {SET}.{t}.sample({SET}.{t}Smplr, {coord}).{sw};'


def uv(var, src='in.m_39'): return f'    float2 {var} = float2({src}.x, {src}.y);'


def write(i, expr): return f'    out.m_{40 + i} = {expr};'


def lines(*ls): return '\n'.join(ls)


# three colour targets, plain varying-coordinate samples, third target mostly literal
GBUF_WORLD = pixel(lines(
    uv('_10'), sample('_11', 'fp_t_tcb_8', '_10'), sample('_12', 'fp_t_tcb_A', '_10'),
    '    float _13 = rsqrt(_12.x * _12.x + 1.0);',
    write(0, '_11'), write(1, 'float4(_12.x * _13, _12.y * _13, 0.0, 0.0)'),
    '    out.m_42.x = _11.w;', '    out.m_42.y = 1.0;', '    out.m_42.z = 0.0;', '    out.m_42.w = 0.0;'),
    textures=('fp_t_tcb_8', 'fp_t_tcb_A'), colors=3, inputs=4).replace('in.m_39', 'in.m_60')

# the same, with every channel of the third target computed and a per-pixel index into a uniform table
GBUF_CHAR = pixel(lines(
    uv('_10'), sample('_11', 'fp_t_tcb_8', '_10'),
    '    int _12 = int(_11.w * 255.0);',
    f'    float4 _13 = (*{SET}.fp_c3)._m0[_12 + 4];',
    write(0, 'float4(_11.x, _11.y, _11.z, 0.0)'), write(1, 'float4(_13.x, _13.y, 0.0, 0.0)'), write(2, '_13')),
    textures=('fp_t_tcb_8',), colors=3, inputs=4).replace('in.m_39', 'in.m_60')

_LIGHT_TEX = tuple(f'fp_t_tcb_{n}' for n in ('8', 'A', 'C', 'E', '10', '12', '14', '16', '18'))
_LIGHT_KINDS = {'fp_t_tcb_16': 'texturecube<float>', 'fp_t_tcb_18': 'texture2d_array<float>'}


def _lighting(extra='', coord_src='gl_FragCoord'):
    return lines(
        f'    float2 _10 = float2({coord_src}.x, {coord_src}.y);',
        f'    float4 _11 = {SET}.fp_t_tcb_8.read(uint2(_10), 0).xyzw;',
        f'    float4 _12 = {SET}.fp_t_tcb_A.read(uint2(_10), 0).xyzw;',
        '    float3 _13 = float3(0.0);',
        '    for (int _i = 0; _i < 4; _i++)', '    {',
        f'        float4 _14 = {SET}.fp_t_tcb_C.sample({SET}.fp_t_tcb_CSmplr, float2(_12.x, _12.y)).xyzw;',
        '        float _15 = exp2(log2(_14.x) * 2.0);',
        '        _13 = _13 + float3(_15 * sqrt(_11.x));', '    }',
        f'    float4 _16 = {SET}.fp_t_tcb_16.sample({SET}.fp_t_tcb_16Smplr, float3(_12.x, _12.y, _12.z)).xyzw;',
        extra,
        write(0, 'float4(_13.x + _16.x, _13.y, _13.z, 1.0)'))


DEFERRED_LIGHT = pixel(_lighting(), textures=_LIGHT_TEX, kinds=_LIGHT_KINDS, fragcoord=True)

_RAMP = lines('    int _20 = int(_11.w * 255.0);', f'    float4 _21 = (*{SET}.fp_c3)._m0[_20];',
              sample('_22', 'fp_t_tcb_E', 'float2(_13.x, _21.x)'))
CHAR_NPR = pixel(_lighting(_RAMP), textures=_LIGHT_TEX, kinds=_LIGHT_KINDS, fragcoord=True)
FORWARD_LIT = pixel(_lighting(coord_src='in.m_60'), textures=_LIGHT_TEX, kinds=_LIGHT_KINDS, inputs=8)

# Hable's curve after constant folding, on three channels, and a sample at a fixed coordinate
COMPOSITE = pixel(lines(
    uv('_10'), sample('_11', 'fp_t_tcb_8', '_10', 'xyz', 'float3'),
    '    float2 _12 = float2(0.25, 0.5);', sample('_13', 'fp_t_tcb_A', '_12', 'x', 'float'),
    *[l for ch, n in zip('xyz', (20, 30, 40)) for l in (
        f'    float _{n} = _11.{ch} * _13;',
        f'    float _{n + 1} = fma(_{n}, 0.15, 0.300000011920928955078125);',
        f'    float _{n + 2} = fma(_{n}, 0.15, 0.02999999932944774627685546875);',
        f'    float _{n + 3} = fma(_{n}, _{n + 1}, 0.06);',
        f'    float _{n + 4} = 1.0 / _{n + 3};',
        f'    float _{n + 5} = fma(_{n}, _{n + 2}, 0.004);',
        f'    float _{n + 6} = fma(_{n + 5}, _{n + 4}, -0.066);')],
    write(0, 'float4(_26, _36, _46, 1.0)')), textures=('fp_t_tcb_8', 'fp_t_tcb_A'))

# four taps of one texture at interpolated offsets, averaged
BLOOM = pixel(lines(
    *[l for i in range(4) for l in (f'    float2 _{10 + i} = float2(in.m_39.x + {i}.0 * 0.001, in.m_39.y);',
                                     sample(f'_{20 + i}', 'fp_t_tcb_8', f'_{10 + i}'))],
    '    float4 _30 = (_20 + _21 + _22 + _23) * 0.25;', write(0, '_30')))

# one interpolant, depth and noise, a loop of computed taps
POST_FX = pixel(lines(
    uv('_10'), sample('_11', 'fp_t_tcb_8', '_10', 'x', 'float'), '    float _12 = 0.0;',
    '    for (int _i = 0; _i < 8; _i++)', '    {',
    sample('_13', 'fp_t_tcb_8', 'float2(_10.x + _11 * 0.01, _10.y)', 'x', 'float'),
    '        _12 = _12 + exp2(_13 * -4.0);', '    }',
    write(0, 'float4(_12, _12, _12, 1.0)')), textures=('fp_t_tcb_8', 'fp_t_tcb_A'))

# no texture: a view-direction gradient
SKY = pixel(lines(
    *[f'    float _{10 + i} = in.m_60.x * {i + 1}.0;' for i in range(40)],
    '    float _60 = rsqrt(in.m_60.x * in.m_60.x + in.m_60.y * in.m_60.y);',
    '    float _61 = exp2(log2(in.m_60.y * _60) * 0.5);',
    '    float _62 = sqrt(_61);',
    write(0, 'float4(_61, _62, _49, 1.0)')), textures=(), inputs=2)

SHADOW_PS = pixel(lines(uv('_10'), sample('_11', 'fp_t_tcb_8', '_10', 'w', 'float'),
                        '    if (_11 < 0.5) discard_fragment();', write(0, 'float4(0.0, 0.0, 0.0, 1.0)')))

# short, texture times vertex colour
UI = pixel(lines(
    uv('_10', 'in.m_60'), sample('_11', 'fp_t_tcb_8', '_10'),
    *[f'    float _{20 + i} = fma(_11.x, in.m_61.x, {i}.0);' for i in range(24)],
    write(0, 'float4(_11.x * in.m_61.x, _11.y * in.m_61.y, _11.z * in.m_61.z, _11.w * in.m_61.w)')), inputs=2)

VS_HEAD = '''#include <metal_stdlib>
using namespace metal;
struct _16
{
    float4 _m0[4096];
};

struct spvDescriptorSetBuffer0
{
    constant _16* vp_c3 [[id(0)]];
};

struct main0_out
{
%(outs)s
    float4 gl_Position [[position]];
};

struct main0_in
{
%(ins)s
};

vertex main0_out main0(main0_in in [[stage_in]], constant spvDescriptorSetBuffer0& spvDescriptorSet0 [[buffer(0)]])
{
    main0_out out = {};
    out.gl_Position.w = 1.0;
%(body)s
    return out;
}
'''


def vertex(body, attrs=('float4',), varyings=1):
    outs = '\n'.join([f'    float4 dm_pad{i} [[user(locn{i + 8})]];' for i in range(2)] + [f'    float4 m_{30 + i} [[user(locn{i})]];' for i in range(varyings)])
    ins = '\n'.join(f'    {t} m_{20 + i} [[attribute({i})]];' for i, t in enumerate(attrs))
    return VS_HEAD % {'outs': outs, 'ins': ins, 'body': body}


_M = '(*spvDescriptorSet0.vp_c3)._m0'
_PROJECT = lines(*[f'    float _{40 + i} = fma(in.m_20.x, {_M}[{i}].x, in.m_20.y * {_M}[{i}].y);' for i in range(4)],
                 '    out.gl_Position.x = _40;', '    out.gl_Position.y = _41;', '    out.gl_Position.z = _42;', '    out.gl_Position.w = _43;')
VS_QUAD = vertex(lines('    float _40 = fma(in.m_20.x, 2.0, -1.0);', '    out.gl_Position.x = _40;', '    out.gl_Position.y = in.m_20.y;',
                       '    out.gl_Position.w = in.m_20.w;', '    out.m_30 = in.m_21;'), attrs=('float4', 'float4'))
VS_SHADOW = vertex(lines('    int _30 = int(in.m_23.x);', f'    float4 _31 = {_M}[_30 + 8];', _PROJECT, '    out.m_30 = in.m_21;'),
                   attrs=('float4', 'float4', 'float4', 'uint4'), varyings=1)
VS_WORLD = vertex(lines(_PROJECT, *[f'    out.m_{30 + i} = in.m_21;' for i in range(6)]), attrs=('float4', 'float4', 'float4', 'uint4'), varyings=6)
VS_UI = vertex(lines(*[f'    float _{100 + i} = fma(in.m_20.x, {_M}[{i % 30}].x, {i}.0);' for i in range(160)], _PROJECT, '    out.m_30 = in.m_20;'),
               attrs=('float4',), varyings=2)

COMPUTE = '''#include <metal_stdlib>
using namespace metal;
kernel void main0(uint3 gl_GlobalInvocationID [[thread_position_in_grid]])
{
    uint _10 = gl_GlobalInvocationID.x;
}
'''

# a pass dump in the form core/shader_classify/passdump.py reads: G-buffer, shadow map, a quarter-size filter, composite, UI
PASSDUMP = '''[pass] F1 P 1 c0 ser=10 fmt=1 1920x1080
[pass] F1 P 1 c1 ser=11 fmt=1 1920x1080
[pass] F1 P 1 c2 ser=12 fmt=1 1920x1080
[pass] F1 P 1 d ser=13 fmt=2 1920x1080
[pass] F1 j 1 draw-entry vs=aaaaaaaaaaaaaaa1_b fs=bbbbbbbbbbbbbbb1_b n=3
[pass] F1 P 2 d ser=20 fmt=2 1024x1024
[pass] F1 j 2 draw-entry vs=aaaaaaaaaaaaaaa2_b fs=bbbbbbbbbbbbbbb2_b n=3
[pass] F1 P 3 c0 ser=30 fmt=1 480x270
[pass] F1 j 3 draw-entry vs=aaaaaaaaaaaaaaa3_b fs=bbbbbbbbbbbbbbb3_b n=3
[pass] F1 P 4 c0 ser=40 fmt=1 1920x1080
[pass] F1 P 4 d ser=13 fmt=2 1920x1080
[pass] F1 j 4 draw-entry vs=aaaaaaaaaaaaaaa3_b fs=bbbbbbbbbbbbbbb4_b n=3
[pass] F1 P 5 c0 ser=40 fmt=1 1920x1080
[pass] F1 P 5 d ser=13 fmt=2 1920x1080
[pass] F1 j 5 draw-entry vs=aaaaaaaaaaaaaaa5_b fs=bbbbbbbbbbbbbbb5_b n=3
'''
