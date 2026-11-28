"""Hand-written MSL in the shape nxnative's chain emits, for tests that must run without any game.

Nothing here comes from a game: the bodies are a few lines written for the tests, with the same
declarations, naming and statement forms the translator uses (argument buffer, single-assignment
locals, dm_bs border wrapper, shared body + thin entry points).
"""

HEAD = '''#include <metal_stdlib>
#include <simd/simd.h>

using namespace metal;
struct dm_border_t { uint mask; float4 k[32]; };
static inline __attribute__((always_inline)) float4 dm_bmix(float4 r, float4 w, float4 k) { return r + (w - r) * k; }
template<typename V, typename T, typename... A> static inline __attribute__((always_inline)) V dm_bs(V r, constant dm_border_t* b, uint i, T t, sampler w, A... a)
{
    if (b->mask >> i & 1u) r = dm_bmix(r, t.sample(w, a...), b->k[i]);
    return r;
}

struct _16
{
    float4 _m0[4096];
};

struct spvDescriptorSetBuffer0
{
    constant _16* fp_c3 [[id(0)]];
    constant _16* fp_c1 [[id(1)]];
%(members)s
    constant dm_border_t* dm_border [[id(40)]];
};

struct main0_out
{
%(outs)s
};

struct main0_in
{
    float4 m_39 [[user(locn1)]];
};

struct dm_blend_state { uint zero; uint round; };
static inline __attribute__((always_inline)) void dm_blend0(thread main0_out& dm_o, constant dm_blend_state& dm_s)
{
}

static __attribute__((always_inline)) main0_out dm_body_main0(main0_in in, constant spvDescriptorSetBuffer0& spvDescriptorSet0%(body_extra)s, constant dm_blend_state& dm_blend)
{
    main0_out out = {};
%(body)s
    dm_blend0(out, dm_blend);
    return out;
}
fragment main0_out main0(main0_in in [[stage_in]], constant spvDescriptorSetBuffer0& spvDescriptorSet0 [[buffer(0)]]%(entry_extra)s, constant dm_blend_state& dm_blend [[buffer(28)]])
{
    main0_out out = dm_body_main0(in, spvDescriptorSet0%(call_extra)s, dm_blend);
    return out;
}
'''


def tex(reg, kind='texture2d<float>', first_id=2):
    name = f'fp_t_tcb_{8 + 2 * reg:X}'
    return (f'    {kind} {name} [[id({first_id + 3 * reg})]];\n    sampler {name}Smplr [[id({first_id + 3 * reg + 1})]];\n'
            f'    sampler {name}Smplr_w [[id({first_id + 3 * reg + 2})]];')


def sample(var, reg, uv, swizzle, type_):
    n = f'spvDescriptorSet0.fp_t_tcb_{8 + 2 * reg:X}'
    c = f'select({uv}, float2(0.0), isnan({uv}))'
    return f'    {type_} {var} = dm_bs({n}.sample({n}Smplr, {c}), spvDescriptorSet0.dm_border, {reg}u, {n}, {n}Smplr_w, {c}).{swizzle};'


def shader(members, outs, body, fragcoord=False):
    return HEAD % {
        'members': '\n'.join(members), 'outs': '\n'.join(f'    float4 m_{40 + 2 * i} [[color({i})]];' for i in range(outs)), 'body': '\n'.join(body),
        'body_extra': ', float4 gl_FragCoord' if fragcoord else '', 'entry_extra': ', float4 gl_FragCoord [[position]]' if fragcoord else '',
        'call_extra': ', gl_FragCoord' if fragcoord else ''}


C1 = '(*spvDescriptorSet0.fp_c1)._m0[0]'
C3 = '(*spvDescriptorSet0.fp_c3)._m0[0]'


def composite():
    """Scene (slot 2) + bloom (slot 4) through a Hable curve with a white scale. Results are defined in g, b, r order on purpose."""
    b = ['    float _49 = in.m_39.x;', '    float _51 = in.m_39.y;', '    float2 _1322 = float2(_49, _51);',
         sample('_64', 2, '_1322', 'xyzw', 'float4'), sample('_55', 4, '_1322', 'xyz', 'float3'),
         '    float _66 = _64.x;', '    float _68 = _64.y;', '    float _70 = _64.z;',
         '    float _139 = fma(_55.x, 0.5, _66);', '    float _141 = fma(_55.y, 0.5, _68);', '    float _143 = fma(_55.z, 0.5, _70);']
    for x, s in (('_139', '_145'), ('_141', '_147'), ('_143', '_149')):
        b.append(f'    float {s} = fma({x}, {C1}.x, 0.300000011920928955078125);')
    for x, s, t, den, inv, num in (('_141', '_147', '_151', '_155', '_161', '_169'), ('_143', '_149', '_163', '_159', '_165', '_171'), ('_139', '_145', '_167', '_153', '_157', '_173')):
        b += [f'    float {t} = fma({x}, {C1}.x, 0.02999999932944774627685546875);', f'    float {den} = fma({x}, {s}, {C1}.y);',
              f'    float {inv} = 1.0 / {den};', f'    float {num} = fma({x}, {t}, {C1}.z);']
    b += [f'    float _175 = fma(_169, _161, {C1}.w);', f'    float _177 = fma(_171, _165, {C1}.w);', f'    float _179 = fma(_173, _157, {C1}.w);',
          f'    float _189 = _175 * {C3}.x;', f'    float _191 = _177 * {C3}.x;', f'    float _193 = _179 * {C3}.x;',
          '    out.m_40.x = _193;', '    out.m_40.y = _189;', '    out.m_40.z = _191;', '    out.m_40.w = _64.w;']
    return shader([tex(2), tex(4)], 1, b)


def char_light():
    """G-buffer fetch (slot 4), depth fetch (slot 3), ramp sample (slot 1) inside a branch."""
    n = 'spvDescriptorSet0.fp_t_tcb_'
    b = ['    float _93 = gl_FragCoord.x;', '    float _95 = gl_FragCoord.y;',
         f'    float4 _162 = {n}10.read(uint2(int2(int(_93), int(_95))), 0).xyzw;',
         f'    float _336 = {n}E.read(uint2(int2(int(_93), int(_95))), 0).x;',
         '    float _400 = _162.x * _336;', '    float3 _2400 = float3(_400);', '    if (_400 > 0.0)', '    {',
         '        float2 _6215 = float2(_400, 0.5);', '    ' + sample('_2378', 1, '_6215', 'xyz', 'float3'),
         '        _2400 = _2378 * _162.xyz;', '    }',
         '    out.m_40.x = _2400.x;', '    out.m_40.y = _2400.y;', '    out.m_40.z = _2400.z;', '    out.m_40.w = 1.0;']
    return shader([tex(1), tex(3), tex(4)], 1, b, fragcoord=True)


def env_gbuffer(normal_first=False, warped=False):
    """Albedo (slot 0), spec map (slot 1), normal map (slot 2, fetched as .xyw, on its own uv set) into three targets.
    normal_first: the normal map is sampled ahead of the albedo. warped: the albedo's uv is offset by a texture fetch."""
    albedo, normal = sample('_60', 0, '_421', 'xyzw', 'float4'), sample('_88', 2, '_423', 'xyw', 'float3')
    b = ['    float _55 = in.m_39.x;', '    float _57 = in.m_39.y;', '    float2 _423 = float2(_57, _55);']
    if warped: b += [sample('_58', 1, '_423', 'xy', 'float2'), '    float2 _421 = float2(_55 + _58.x, _57 + _58.y);']
    else: b += ['    float2 _421 = float2(_55, _57);']
    b += [normal, albedo] if normal_first else [albedo, normal]
    b += [sample('_106', 1, '_421', 'xyz', 'float3'),
          '    float _110 = _88.x;', '    float _112 = _88.y;', '    float _114 = _106.x;', '    float _116 = _106.y;',
          '    out.m_40.x = _60.x;', '    out.m_40.y = _60.y;', '    out.m_40.z = _60.z;', '    out.m_40.w = _116;',
          '    out.m_42.x = _110;', '    out.m_42.y = _112;', '    out.m_42.z = _114;', '    out.m_42.w = 0.0;',
          '    out.m_44.x = 0.0;', '    out.m_44.y = 0.0;', '    out.m_44.z = 0.0;', '    out.m_44.w = 0.0;']
    return shader([tex(0), tex(1), tex(2)], 3, b)


def terrain_gbuffer(far=False, lands=2, branch=False, mixed=False):
    """A terrain material: normal map (slot 0), two land layers (slots 1 and 2, each on its own uv) under two channels of a
    blend map (slot 3), no albedo of its own. The colour is land0 * w0 + land1 * w1, the weights the blend map's channels over
    their sum, as sums and products of scalars.
    far: a third texture (slot 4) is faded in by an input, and takes its share from both weights.
    lands=1: one land layer times a blend map channel (a layer drawn on its own).
    branch: a weight is set again inside a branch. mixed: the layers are blended by mix()."""
    b = ['    float _51 = in.m_39.x;', '    float _53 = in.m_39.y;', '    float _55 = in.m_39.z;', '    float _57 = in.m_39.w;',
         '    float2 _401 = float2(_51, _53);', sample('_61', 3, '_401', 'yz', 'float2'), '    float _63 = _61.x;', '    float _65 = _61.y;',
         '    float2 _403 = float2(_55, _57);', sample('_70', 0, '_403', 'xyw', 'float3'), sample('_80', 1, '_403', 'xyzw', 'float4'),
         '    float _82 = _80.x;', '    float _84 = _80.y;', '    float _86 = _80.z;']
    if lands == 1:
        b += ['    float _122 = _82 * _65;', '    float _124 = _84 * _65;', '    float _126 = _86 * _65;']
    else:
        b += ['    float2 _405 = float2(_57, _55);', sample('_90', 2, '_405', 'xyzw', 'float4'),
              '    float _92 = _90.x;', '    float _94 = _90.y;', '    float _96 = _90.z;',
              '    float _100 = _63 + _65;', '    float _102 = _100 + 0.0009765625;', '    float _104 = 1.0 / _102;',
              '    float _106 = _65 * _104;', '    float _108 = _63 * _104;']
        w0, w1 = '_108', '_106'
        if branch: b += ['    if (_63 > 0.5)', '    {', '        _108 = 1.0;', '    }']
        if far:
            b += [sample('_110', 4, '_401', 'xyz', 'float3'), '    float _112 = -_108;', '    float _114 = -_106;',
                  '    float _116 = fma(_51, _112, _108);', '    float _118 = fma(_51, _114, _106);']
            w0, w1 = '_116', '_118'
        for k, (a, c) in enumerate((('_82', '_92'), ('_84', '_94'), ('_86', '_96'))):
            if mixed: b.append(f'    float _{122 + 2 * k} = mix({a}, {c}, {w1});')
            else: b += [f'    float _{140 + 2 * k} = {w1} * {c};', f'    float _{122 + 2 * k} = fma({a}, {w0}, _{140 + 2 * k});']
            if far: b += [f'    float _{150 + 2 * k} = fma(_110.{"xyz"[k]}, _51, _{122 + 2 * k});']
    o = (150, 152, 154) if far and lands == 2 else (122, 124, 126)
    b += [f'    out.m_40.x = _{o[0]};', f'    out.m_40.y = _{o[1]};', f'    out.m_40.z = _{o[2]};', '    out.m_40.w = 0.0;',
          '    out.m_42.x = _70.x;', '    out.m_42.y = _70.y;', '    out.m_42.z = 0.0;', '    out.m_42.w = 0.0;',
          '    out.m_44.x = 0.0;', '    out.m_44.y = _70.z;', '    out.m_44.z = 0.0;', '    out.m_44.w = 0.0;']
    return shader([tex(0), tex(1), tex(2), tex(3), tex(4)], 3, b)
