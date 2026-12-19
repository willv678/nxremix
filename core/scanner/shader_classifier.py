#!/usr/bin/env python3
"""Classify any nxnative game's translated shaders into remaster roles, from structure alone.

  python3 -m core.scanner.shader_classifier --library <build>/shader/cache/b-<chain>[.img] \\
      [--title <id>] [--passdump <file>]... [--no-source-hints] \\
      [--out-roles <draft shader_roles.json>] [--out-patches <draft shader_patches.json>] \\
      [--truth core/scanner/truth/<id>.json] [--report <file.json>] [--jobs 4]

Why. The first game's roles came from its engine's own technique names (core/shader_classify), which
took binary reverse engineering and only works for that engine. The translated MSL of every
nxnative game has the same shape, so the roles a remaster needs can be drafted from what a shader
does: how many colour targets it writes, what it samples and from where, whether it loops over
lights, whether it holds a tone curve.

Roles
  GBUF_WORLD         pixel shader writing a G-buffer (3+ colour targets) for world materials
  GBUF_CHAR          the same for stylised character materials (extra role: kept apart from GBUF_WORLD
                     so a PBR texture patch does not land on characters)
  DEFERRED_LIGHT     full-screen lighting pass: reads the G-buffer, loops over lights, samples cube maps
  CHAR_NPR           ramp / cel lighting (deferred or forward): an indexed material table and a ramp lookup
  FORWARD_LIT        (extra) forward-lit material: the lighting loop inside a geometry shader
  COMPOSITE_TONEMAP  the composite that holds the tone curve (and usually the exposure read)
  BLOOM_CHAIN        bright pass, downsample and blur filters of the bloom chain
  POST_FX            (extra) other full-screen filters: AO, fog, luminance, FXAA, shafts
  SKYBOX             sky gradient and cloud layers
  SHADOW_CAST        shadow-map casters (depth-only output)
  UI_2D              2D layer: layout, text, primitives, movie
  OTHER              everything else (effects, compute, utilities); `sub` says which

Evidence, in three layers. Each can be left out; every score line names the layer it came from.
  msl      core/scanner/msl_features.py: structure of the shader's own MSL. Always used.
  source   where nxnative found the shader (the reflection's `pc_paired` / `source`, or
           shader_map.tsv): container kind, path tokens (layout, effect, shadow, ...), and which
           shaders share a package with the tone-curve composite. Off with --no-source-hints.
  pass     a pass dump of one frame (DM_CTL `passdump`): target count and size of the passes a
           shader drew in, the first pass into the frame's output, and which vertex shader a pixel
           shader was drawn with. Optional, and the strongest.

Output. A role, a confidence in 0..1, and the reasons, per shader. --out-roles writes a draft
shader_roles.json in the form tools/nxremix.py and core/shader_patcher read; --out-patches writes a
draft shader_patches.json whose patches select shaders by explicit key lists (only keys at or above
--min-confidence), each marked `draft` with the patcher it would use. Both hold shader keys
(hashes), labels and numbers only, never shader code.

--truth compares against a hand-checked role map (core/scanner/truth/) and prints precision and
recall per role; the exit code is 1 when a role falls under the map's own thresholds.
"""
import argparse, json, re, sys
from collections import Counter, defaultdict
from pathlib import Path

if __package__ in (None, ''): sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from core.scanner import msl_features                               # noqa: E402

ROLES = ('GBUF_WORLD', 'GBUF_CHAR', 'DEFERRED_LIGHT', 'CHAR_NPR', 'FORWARD_LIT', 'COMPOSITE_TONEMAP', 'BLOOM_CHAIN',
         'POST_FX', 'SKYBOX', 'SHADOW_CAST', 'UI_2D', 'OTHER')
MISSION_ROLES = ('GBUF_WORLD', 'DEFERRED_LIGHT', 'COMPOSITE_TONEMAP', 'CHAR_NPR', 'SKYBOX', 'BLOOM_CHAIN', 'SHADOW_CAST', 'UI_2D')
OTHER_FLOOR = 2.0            # a role must beat this to be assigned
FULL_SCORE = 8.0             # the score at which the strength half of the confidence saturates

# path tokens → (role, weight). Matched on the lower-cased source string, at token boundaries.
SOURCE_TOKENS = (
    (r'layoutdata|layout|lyt|bgsh|ui2d|/ui/|font|bflyt|bfres/ui', 'UI_2D', 3.0),
    (r'glslc_capture', 'UI_2D', 2.0),
    (r'effect|particle|ptcl|vfx|/eft', 'OTHER', 4.0),
    (r'shadowmask|depthshadow|technique_shdw|shadow', 'SHADOW_CAST', 2.5),
    (r'rendersky|cloudlayer|cloudshader|sky|cloud', 'SKYBOX', 2.5),
    (r'bloom|glare', 'BLOOM_CHAIN', 3.0),
    (r'hdrcompose|hdr_compose|tonemap|tone_map|colorgrad|composite', 'COMPOSITE_TONEMAP', 3.5),
    (r'prepasslight|prepass_light|deferredshading|deferred_shading|deferredlight|deferred_light|lght_lpp', 'DEFERRED_LIGHT', 3.5),
    (r'postprocess|posteffect|vignett|technique_pfx', 'POST_FX', 2.5),
    (r'renderfog|volfog', 'POST_FX', 4.0),
    (r'chara|character|skin|hair|face|dress', 'CHAR_NPR', 1.0),
)


def load_shader_map(path) -> dict[str, str]:
    """Read nxnative's shader_map.tsv -> {shader_key: romfs_source_path}."""
    out: dict[str, str] = {}
    p = Path(path)
    if not p.is_file():
        return out
    for line in p.read_text(errors='replace').splitlines():
        if not line or line.startswith('#'):
            continue
        cols = line.split('\t')
        if len(cols) >= 5 and len(cols[3]) == 16 and cols[4]:
            out.setdefault(cols[3], cols[4])
    return out


def package_of(source):
    """The container a shader came from: its source string up to the record inside it."""
    return re.sub(r'(?:#(?:GLSLC|BNSH|BAHS))?@.*$', '', source or '')


def source_of(reflection, shader_map_source=None):
    r = reflection or {}
    return shader_map_source or r.get('pc_paired') or r.get('source') or ''


# ---- pass-dump evidence ------------------------------------------------------------------------
def pass_evidence(passes):
    """Passes of one frame (core.shader_classify.passdump.parse) → {key: evidence dict} and the vs/ps pairs.

    Evidence per shader: `kinds` (gbuffer / depth_only / color / final → draw count), `composite`
    (it drew in the first pass into the frame's output), `small` (it drew into a colour target of
    at most a third of the main target's area), `square_depth` (a depth-only pass with a square
    target: a shadow map), `phase` (pre / post / both, relative to that first output pass).
    """
    from core.shader_classify import passdump
    final = passdump.final_serial(passes)
    kinds, phase = passdump.shader_passes(passes)
    _, comp = passdump.first_final_pass(passes)
    main_area = max((p.size[0] * p.size[1] for p in passes.values() if p.size and len(p.colors) >= 1), default=0)
    ev = {k: {'kinds': dict(c), 'phase': phase.get(k), 'composite': False, 'small': False, 'square_depth': False} for k, c in kinds.items()}
    pairs = Counter()
    for vs, ps in comp:
        if ps in ev: ev[ps]['composite'] = True
    for p in passes.values():
        size = p.size
        for (vs, ps), n in p.draws.items():
            pairs[(vs, ps)] += n
            if not size: continue
            k = p.kind(final)
            if k == 'color' and main_area and size[0] * size[1] * 3 <= main_area:
                for key in (vs, ps): ev[key]['small'] = True
            if k == 'depth_only' and size[0] == size[1]:
                for key in (vs, ps): ev[key]['square_depth'] = True
    return ev, pairs


# ---- scoring -----------------------------------------------------------------------------------
class Scores:
    def __init__(self):
        self.s = defaultdict(float); self.why = defaultdict(list)

    def add(self, role, w, layer, reason):
        self.s[role] += w; self.why[role].append(f'{layer}: {reason} ({w:+.1f})')


def _score_pixel(f, sc):
    m, kinds = f['math'], f['texture_kinds']
    colors, inputs, tex, taps = f['colors'], f['inputs'], f['textures'], f['taps']
    coords = f['tap_coords']
    cube = any(k.startswith('texturecube') for k in kinds)
    powf = 'exp2' in m and 'log2' in m                       # the decompiler leaves pow(x, y) as exp2(log2(x) * y)
    transcendental = any(k in m for k in ('exp2', 'log2', 'exp', 'log', 'pow', 'sqrt', 'rsqrt', 'sin', 'cos'))
    lit = f['loops'] > 0 and tex >= 8 and cube               # a light loop over cube maps and many textures
    dyn = f['uniform_dynamic_index']
    stmts = f['statements']

    # G-buffer writers
    if colors >= 3 and f['loops'] == 0:
        aux_lit = len(f['literal_channels'].get('2', ''))
        base = 5.0
        char = 0.0
        if aux_lit <= 1: char += 2.0
        if dyn: char += 1.5
        if 'texturecube_array' in kinds: char += 1.5
        sc.add('GBUF_WORLD', base, 'msl', f'{colors} colour targets, no light loop')
        sc.add('GBUF_CHAR', base, 'msl', f'{colors} colour targets, no light loop')
        if aux_lit >= 2: sc.add('GBUF_WORLD', 2.0, 'msl', f'third target leaves {aux_lit} channels literal (no per-pixel material id)')
        else: sc.add('GBUF_WORLD', 0.5, 'msl', 'default G-buffer class')
        if char: sc.add('GBUF_CHAR', char, 'msl', 'third target fully computed' + (', indexed material table' if dyn else '') + (', cube array' if 'texturecube_array' in kinds else ''))
        if not dyn and 'texturecube_array' not in kinds: sc.add('GBUF_WORLD', 0.6, 'msl', 'no indexed table, no cube array')
    elif colors == 2 and f['loops'] == 0 and tex >= 2 and coords.get('varying', 0) >= 2:
        sc.add('GBUF_WORLD', 2.5, 'msl', '2 colour targets from varying-coordinate samples')

    # lighting
    if lit:
        if inputs <= 1 and colors in (1, 2):
            sc.add('DEFERRED_LIGHT', 4.0, 'msl', 'full-screen, light loop, cube maps, many textures')
            if coords.get('screen', 0) + f['tap_ops'].get('read', 0) >= 2: sc.add('DEFERRED_LIGHT', 1.5, 'msl', 'fetches by pixel position (G-buffer reads)')
        elif colors == 1:
            sc.add('FORWARD_LIT', 5.0, 'msl', f'light loop inside a geometry shader ({inputs} interpolants)')
        if dyn:
            sc.add('CHAR_NPR', 3.5, 'msl', 'lit shader indexing a uniform table per pixel (indexed material / ramp row)')
            if f['dependent_2d_taps'] >= 1:
                sc.add('CHAR_NPR', 2.5, 'msl', f'{f["dependent_2d_taps"]} 2D lookups at computed coordinates (ramp)')
                for r in ('DEFERRED_LIGHT', 'FORWARD_LIT'):                 # the same shader is one of these too; ramp lighting is the narrower role
                    if sc.s.get(r): sc.add(r, -2.0, 'msl', 'ramp-lit: counted as character lighting')
            if 'texturecube_array' in kinds: sc.add('CHAR_NPR', 0.3, 'msl', 'cube array')
    elif colors == 1 and inputs >= 3 and powf and (f['loops'] > 0 or (stmts >= 700 and tex >= 6)):
        sc.add('FORWARD_LIT', 4.6, 'msl', f'lit geometry: {inputs} interpolants, pow shading' + (', light loop' if f['loops'] else f', {stmts} statements over {tex} textures'))

    # composite with the tone curve
    if f['tone']:
        sc.add('COMPOSITE_TONEMAP', 6.0, 'msl', 'tone curve constants: ' + ', '.join(f['tone']))
    if colors == 1 and f['loops'] == 0 and not lit:
        if f['const_taps'] and tex >= 2: sc.add('COMPOSITE_TONEMAP', 1.5, 'msl', 'samples a texture at a fixed coordinate (exposure)')
        if f['srgb']: sc.add('COMPOSITE_TONEMAP', 1.0, 'msl', 'sRGB encode constants')
        if f['reinhard'] >= 3: sc.add('COMPOSITE_TONEMAP', 3.0, 'msl', 'x / (1 + x) on three channels')
        if 'texture3d' in kinds and ('exp2' in m or 'log2' in m or f['srgb']) and inputs <= 5:
            sc.add('COMPOSITE_TONEMAP', 3.0, 'msl', '3D color LUT with gamma/log/exp curve')

    # full-screen filters
    filt = colors == 1 and not lit and taps >= 1 and tex <= 4 and stmts <= 1500 and (stmts > 20 or taps >= 2)
    same = f['max_taps_one_texture']
    if filt and f['loops'] == 0 and not f['tone'] and tex == 1 and 4 <= same <= 16 and not coords.get('dependent') and not f['const_taps'] \
            and not coords.get('screen') and stmts <= 400 and f['computed_channels_total'] >= 3 and not powf and 'sin' not in m:
        sc.add('BLOOM_CHAIN', 3.5, 'msl', f'{same} taps of one texture at interpolated offsets, colour out, no curve')
    if filt and (inputs <= 1 or (inputs <= 3 and (same >= 2 or f['loops'])) or (same >= 4 and not transcendental)):
        sc.add('POST_FX', 3.0, 'msl', 'screen filter: few textures' + (f', {same} taps of one' if same >= 2 else '') + (', loop' if f['loops'] else ''))
        if f['loops'] or coords.get('dependent') or coords.get('screen'): sc.add('POST_FX', 1.0, 'msl', 'loop or computed tap coordinates')
        if inputs <= 1 and transcendental: sc.add('POST_FX', 0.8, 'msl', 'one interpolant and exp / pow math')

    # sky
    if colors == 1 and f['loops'] == 0 and not dyn:
        if tex == 0 and powf and 'rsqrt' in m and inputs <= 3 and stmts >= 40:
            sc.add('SKYBOX', 4.0, 'msl', 'no textures, normalise and pow: a procedural gradient')
        elif tex == 1 and same >= 8 and powf and inputs >= 3 and not coords.get('dependent'):
            sc.add('SKYBOX', 3.5, 'msl', 'one texture tapped many times with pow shaping: a cloud layer')

    # shadow casters and other depth-only pixel shaders
    if colors <= 1 and not f['depth_out'] and stmts <= 20 and taps <= 1 and not transcendental and not f['fragcoord']:
        sc.add('SHADOW_CAST', 3.0 if colors == 0 or stmts <= 14 else 2.2, 'msl', f'{stmts} statements, at most an alpha test: depth-only')
    if f['depth_out']: sc.add('OTHER', 4.0, 'msl', 'writes depth from the pixel shader (depth copy)')

    # 2D
    if colors == 1 and f['loops'] == 0 and not transcendental and tex <= 3 and taps <= 4 and same <= 1 and 20 < stmts <= 130 and f['uniform_buffers'] <= 3:
        sc.add('UI_2D', 2.4, 'msl', 'short, no exp / pow / sqrt, at most one tap per texture')
        if inputs >= 2: sc.add('UI_2D', 0.9, 'msl', 'two or more interpolants (uv and vertex colour)')

    # unlit textured geometry (effects)
    if colors == 1 and f['loops'] == 0 and inputs >= 4 and 1 <= taps <= 12 and not lit and stmts > 60 and transcendental:
        sc.add('OTHER', 3.4, 'msl', 'unlit textured geometry with many interpolants (effect)')
    if colors == 1 and tex == 0 and stmts < 40: sc.add('OTHER', 2.5, 'msl', 'tiny shader with no texture')


def _score_vertex(f, sc):
    w, stmts = f.get('position_w'), f['statements']
    if w in ('literal', 'input'):
        sc.add('OTHER', 3.0, 'msl', f'clip w is {"a literal" if w == "literal" else "a copied attribute"}: screen-space quad')
        return
    if f['varyings_out'] <= 2 and (f['inputs'] >= 3 or f['int_inputs'] or f['uniform_dynamic_index']) and f['textures'] == 0:
        sc.add('SHADOW_CAST', 3.0, 'msl', f'projected geometry passing {f["varyings_out"]} varyings: depth-only caster')
    if f['inputs'] <= 2 and not f['int_inputs'] and f['varyings_out'] <= 4 and stmts >= 150:
        sc.add('UI_2D', 3.0, 'msl', 'one or two attributes expanded by a long transform: 2D layout quad')
    sc.add('OTHER', 2.2, 'msl', 'projected geometry')


def _score_source(source, sc, in_tone_package):
    s = source.lower()
    for pat, role, w in SOURCE_TOKENS:
        if re.search(pat, s): sc.add(role, w, 'source', f'path token /{pat.split("|")[0]}.../')
    if s.startswith('main#'): sc.add('UI_2D', 1.0, 'source', 'stored inside the executable (built-in 2D and utility shaders)')
    if in_tone_package:
        sc.add('BLOOM_CHAIN', 2.0, 'source', 'same package as the tone-curve composite')
        sc.add('POST_FX', 1.2, 'source', 'same package as the tone-curve composite')
        sc.add('UI_2D', -2.0, 'source', 'same package as the tone-curve composite')
        sc.add('SHADOW_CAST', -1.5, 'source', 'same package as the tone-curve composite')


def _score_pass(e, f, sc):
    k = e['kinds']
    if k.get('gbuffer') and f.get('stage') == 'ps':
        for r in ('GBUF_WORLD', 'GBUF_CHAR'): sc.add(r, 3.0, 'pass', 'drew into a pass with 3+ colour targets')
        for r in ('UI_2D', 'POST_FX', 'BLOOM_CHAIN', 'SKYBOX', 'SHADOW_CAST'): sc.add(r, -3.0, 'pass', 'drew into a G-buffer pass')
    if e['square_depth']: sc.add('SHADOW_CAST', 4.0, 'pass', 'drew into a square depth-only target (shadow map)')
    elif k.get('depth_only') and not k.get('gbuffer'): sc.add('SHADOW_CAST', 1.5, 'pass', 'drew into a depth-only pass')
    if e['composite']: sc.add('COMPOSITE_TONEMAP', 4.0, 'pass', 'drew in the first pass into the frame output')
    if e['small'] and f.get('stage') == 'ps':
        sc.add('BLOOM_CHAIN', 2.0, 'pass', 'drew into a reduced-size colour target')
        sc.add('UI_2D', -2.0, 'pass', 'drew into a reduced-size colour target')
    if e['phase'] == 'post' and not e['composite']:
        sc.add('UI_2D', 2.0, 'pass', 'only drew after the composite')
        for r in ('BLOOM_CHAIN', 'POST_FX', 'SKYBOX', 'DEFERRED_LIGHT', 'SHADOW_CAST'): sc.add(r, -2.0, 'pass', 'only drew after the composite')
    elif e['phase'] == 'pre': sc.add('UI_2D', -2.0, 'pass', 'drew before the composite')


def decide(sc):
    """Scores → (role, confidence, reasons, runner-up)."""
    ranked = sorted(((v, r) for r, v in sc.s.items() if r != 'OTHER'), reverse=True)
    other = max(sc.s.get('OTHER', 0.0), OTHER_FLOOR)
    top, role = ranked[0] if ranked else (0.0, 'OTHER')
    second = max([v for v, r in ranked[1:]] + [other]) if role != 'OTHER' else 0.0
    if top <= other:
        second, top, role = (top if ranked else 0.0), other, 'OTHER'
    strength = min(1.0, top / FULL_SCORE)
    margin = (top - max(second, 0.0)) / top if top > 0 else 0.0
    conf = round(0.5 * strength + 0.5 * min(1.0, margin * 2), 3)
    runner = next((r for v, r in ranked if r != role), None) if ranked else None
    return role, conf, sc.why.get(role, []), runner


def other_sub(f):
    if f.get('stage') == 'cs': return 'compute'
    if f.get('stage') == 'gs': return 'geometry_stage'
    if f.get('stage') == 'vs': return 'screen_quad_vs' if f.get('position_w') in ('literal', 'input') else 'geometry_vs'
    if f.get('depth_out'): return 'depth_copy'
    return 'unlit_or_utility'


def classify(features, sources=None, passes=None, use_source=True):
    """features: {key: msl_features.extract(...)}; sources: {key: source string}; passes: a parsed pass dump or a list of them.

    → {key: {'stage', 'role', 'confidence', 'why': [...], 'runner_up', 'sub'?}}
    """
    sources = sources or {}
    ev, pairs = {}, Counter()
    for p in ([passes] if passes is not None and not isinstance(passes, (list, tuple)) else passes or []):
        e, pr = pass_evidence(p)
        for k, v in e.items():
            if k not in ev: ev[k] = v; continue
            for kind, n in v['kinds'].items(): ev[k]['kinds'][kind] = ev[k]['kinds'].get(kind, 0) + n
            for flag in ('composite', 'small', 'square_depth'): ev[k][flag] = ev[k][flag] or v[flag]
            if v['phase'] != ev[k]['phase']: ev[k]['phase'] = 'both'
        pairs.update(pr)
    tone_packages = {package_of(sources.get(k, '')) for k, f in features.items() if f.get('tone')} - {''} if use_source else set()
    out = {}
    for key, f in features.items():
        sc = Scores()
        stage = f.get('stage')
        if stage == 'ps': _score_pixel(f, sc)
        elif stage == 'vs': _score_vertex(f, sc)
        else: sc.add('OTHER', 6.0, 'msl', f'{stage or "unknown"} stage')
        if stage in ('ps', 'vs'):
            src = sources.get(key, '')
            if use_source and src: _score_source(src, sc, package_of(src) in tone_packages and not f.get('tone'))
            if key in ev: _score_pass(ev[key], f, sc)
        role, conf, why, runner = decide(sc)
        out[key] = {'stage': stage, 'role': role, 'confidence': conf, 'why': why, 'runner_up': runner}
        if role == 'OTHER': out[key]['sub'] = other_sub(f)
    # A pass dump pairs vertex with pixel shaders. The pixel role is recorded on the vertex shader as `paired_role`;
    # it replaces the vertex shader's own role only for the two roles a vertex shader can hold (shadow caster, 2D).
    votes = defaultdict(Counter)
    for (vs, ps), n in pairs.items():
        if ps in out and vs in out and out[ps]['role'] != 'OTHER': votes[vs][out[ps]['role']] += n
    for vs, c in votes.items():
        role, n = c.most_common(1)[0]
        share = n / sum(c.values())
        if share < 0.6 or out[vs].get('stage') != 'vs': continue
        out[vs]['paired_role'] = role
        if role in ('SHADOW_CAST', 'UI_2D'):
            out[vs].update(role=role, confidence=round(0.5 + 0.4 * share, 3), why=[f'pass: drawn with {role} pixel shaders in {n} of {sum(c.values())} draws'])
            out[vs].pop('sub', None)
    return out


# ---- drafts ------------------------------------------------------------------------------------
# role → the patches a recipe would start from: (patch id, core.shader_patcher patcher, what it needs before it can run)
PATCH_TEMPLATES = (
    ('COMPOSITE_TONEMAP', 'agx_hdr', 'filmic_to_agx', 'Finds a Hable curve by structure. Another curve needs its own finder in core/shader_patcher/patchers.py.'),
    ('COMPOSITE_TONEMAP', 'gtao', 'scene_ao', 'Needs `members.scene`: the argument-buffer texture that holds the HDR scene. Host: DM_EXPOSE_SCENE_DEPTH=1.'),
    ('GBUF_WORLD', 'env_pbr', 'env_pbr', 'Needs `members.normal` / `spec` / `albedo` per shader, and the G-buffer channel that holds gloss. Host: DM_TEX_OVERRIDE_DIR.'),
    ('DEFERRED_LIGHT', 'env_light', 'env_light', 'Needs the G-buffer and ambient texture members of the lighting pass.'),
    ('CHAR_NPR', 'char_npr', 'char_npr', 'Needs `members.ramp`: the ramp lookup texture.'),
    ('BLOOM_CHAIN', 'bloom_bright', 'bloom_bright', 'Applies to the bright pass only: pick it from this list with a pass dump (the first reduced-size pass after the scene).'),
)


def draft_roles(results, title_id='', library=''):
    """A shader_roles.json draft in the form core.shader_patcher.apply and tools/nxremix.py read."""
    counts = Counter(r['role'] for r in results.values())
    return {
        'title_id': title_id, 'generated_by': 'core/scanner/shader_classifier.py', 'draft': True, 'library': str(library),
        'note': 'Draft roles from shader structure. Shader keys are nxnative dm_ctl hashes; confidence is 0..1; no shader code is stored here. Check low-confidence rows against a pass dump before patching.',
        'roles': {r: {'count': counts.get(r, 0)} for r in ROLES},
        'shaders': {k: {kk: v for kk, v in (('stage', r['stage']), ('role', r['role']), ('sub', r.get('sub')), ('confidence', r['confidence']),
                                              ('runner_up', r.get('runner_up'))) if v is not None}
                    for k, r in sorted(results.items())},
    }


def draft_patches(results, game='', min_confidence=0.6):
    """A shader_patches.json draft: one entry per patch template, selecting pixel shaders by explicit key list."""
    patches = []
    for role, pid, patcher, needs in PATCH_TEMPLATES:
        rows = [(k, r['confidence']) for k, r in results.items() if r['role'] == role and r['stage'] == 'ps']
        keys = sorted(k for k, c in rows if c >= min_confidence)
        held = sorted(k for k, c in rows if c < min_confidence)
        confs = [c for _, c in rows if c >= min_confidence]
        patches.append({
            'id': pid, 'patcher': patcher, 'status': 'draft: selected by the scanner, not compiled, not seen live',
            'select': {'role': role, 'stage': 'ps', 'keys': keys},
            'scanner': {'role': role, 'selected': len(keys), 'held_back_low_confidence': held, 'min_confidence': min_confidence,
                        'mean_confidence': round(sum(confs) / len(confs), 3) if confs else None},
            'todo': needs,
        })
    return {'game': game, 'draft': True, 'generated_by': 'core/scanner/shader_classifier.py',
            'how_to_read': 'Draft. Each patch names a core/shader_patcher patcher and the shaders the scanner picked for it, by key. `todo` says what a person '
                           'still has to fill in (texture members, parameters) before core.shader_patcher.apply can run it. `members`, `params` and `defines` '
                           'are left out on purpose: copy them from a finished recipe and adjust.',
            'patches': patches}


# ---- validation --------------------------------------------------------------------------------
def load_truth(path):
    """A truth map (core/scanner/truth/<id>.json) → ({key: role}, the file's dict)."""
    t = json.loads(Path(path).read_text())
    return {k: role for role, keys in t['roles'].items() for k in keys}, t


def score_against(results, truth, stage='ps'):
    """→ {role: {'tp', 'fp', 'fn', 'precision', 'recall'}} over shaders of one stage present in both, plus 'accuracy'."""
    keys = [k for k in truth if k in results and (stage is None or results[k]['stage'] == stage)]
    out = {}
    for role in ROLES:
        tp = sum(1 for k in keys if truth[k] == role and results[k]['role'] == role)
        fp = sum(1 for k in keys if truth[k] != role and results[k]['role'] == role)
        fn = sum(1 for k in keys if truth[k] == role and results[k]['role'] != role)
        if tp + fp + fn: out[role] = {'tp': tp, 'fp': fp, 'fn': fn, 'precision': round(tp / (tp + fp), 3) if tp + fp else None,
                                      'recall': round(tp / (tp + fn), 3) if tp + fn else None}
    out['accuracy'] = {'n': len(keys), 'correct': sum(1 for k in keys if truth[k] == results[k]['role'])}
    out['accuracy']['value'] = round(out['accuracy']['correct'] / len(keys), 3) if keys else None
    return out


def print_scores(title, s):
    print(title)
    print(f'  {"role":18s} {"tp":>4s} {"fp":>4s} {"fn":>4s} {"precision":>9s} {"recall":>7s}')
    for role in ROLES:
        if role in s:
            r = s[role]
            print(f'  {role:18s} {r["tp"]:4d} {r["fp"]:4d} {r["fn"]:4d} {str(r["precision"]):>9s} {str(r["recall"]):>7s}')
    a = s['accuracy']
    print(f'  accuracy {a["correct"]}/{a["n"]} = {a["value"]}')


_LIB = None


def _open(library):
    global _LIB
    from core import nxn
    _LIB = nxn.Library(library)


def _extract_one(key):
    refl = _LIB.reflection(key)
    return key, msl_features.extract(_LIB.msl(key), refl), source_of(refl)


def extract_library(library, progress=None, jobs=1, shader_map=None):
    """Read every shader of a built library in place → ({key: features}, {key: source string}). jobs > 1 uses that many processes."""
    _open(library)
    keys = [k for k in _LIB.keys() if _LIB.has_msl(k)]
    smap = load_shader_map(shader_map) if isinstance(shader_map, (str, Path)) else (shader_map or {})
    feats, sources = {}, {}
    if jobs > 1:
        import multiprocessing
        with multiprocessing.get_context('spawn').Pool(jobs, initializer=_open, initargs=(library,)) as pool:
            rows = pool.imap_unordered(_extract_one, keys, chunksize=16)
            for i, (k, f, src) in enumerate(rows):
                feats[k], sources[k] = f, smap.get(k) or src
                if progress and i % 200 == 0: progress(i, len(keys))
    else:
        for i, k in enumerate(keys):
            _, feats[k], src = _extract_one(k)
            sources[k] = smap.get(k) or src
            if progress and i % 200 == 0: progress(i, len(keys))
    return feats, sources


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--library', required=True, help='a built shader library with MSL sources: <build>/shader/cache/b-<chain> or its .img')
    ap.add_argument('--title', default=''); ap.add_argument('--passdump', action='append', default=[])
    ap.add_argument('--no-source-hints', action='store_true'); ap.add_argument('--min-confidence', type=float, default=0.6)
    ap.add_argument('--out-roles'); ap.add_argument('--out-patches'); ap.add_argument('--truth'); ap.add_argument('--report')
    ap.add_argument('--jobs', type=int, default=4, help='processes for reading the library (default 4)')
    a = ap.parse_args(argv)
    feats, sources = extract_library(a.library, lambda i, n: print(f'  read {i}/{n}', file=sys.stderr), a.jobs)
    passes = []
    if a.passdump:
        from core.shader_classify import passdump
        passes = [passdump.parse(f) for f in a.passdump]
    results = classify(feats, sources, passes, use_source=not a.no_source_hints)
    counts = Counter((r['stage'], r['role']) for r in results.values())
    for role in ROLES:
        row = {st: counts[(st, role)] for st in ('ps', 'vs', 'cs', 'gs') if counts[(st, role)]}
        if row: print(f'{role:18s} {sum(row.values()):5d}  {row}')
    if a.out_roles: Path(a.out_roles).write_text(json.dumps(draft_roles(results, a.title, a.library), indent=1) + '\n')
    if a.out_patches: Path(a.out_patches).write_text(json.dumps(draft_patches(results, a.title, a.min_confidence), indent=1) + '\n')
    rc, report = 0, {'library': str(a.library), 'shaders': len(results), 'layers': ['msl'] + ([] if a.no_source_hints else ['source']) + (['pass'] if passes else [])}
    if a.truth:
        truth, t = load_truth(a.truth)
        for stage in ('ps', 'vs'):
            s = score_against(results, truth, stage); report[stage] = s
            print_scores(f'against {a.truth}, {stage}:', s)
        for role, need in t.get('thresholds', {}).items():
            got = report['ps'].get(role, {})
            for metric in ('precision', 'recall'):
                if got.get(metric) is None or got[metric] < need[metric]:
                    print(f'UNDER THRESHOLD {role} {metric}: {got.get(metric)} < {need[metric]}'); rc = 1
    if a.report: Path(a.report).write_text(json.dumps(report, indent=1) + '\n')
    return rc


if __name__ == '__main__':
    sys.exit(main())
