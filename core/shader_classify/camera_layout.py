#!/usr/bin/env python3
"""Where a KTGL game keeps its camera: which uniform block and byte offset hold the camera matrices, by shader role.

  python3 -m core.shader_classify.camera_layout --title <id> --extract <build>/extract/<version> \\
      --roles recipes/<game>/shader_roles.json [--main-bin <main.bin>] [--dumps <dir> --tag <name>] [--keys] [--tsv <file>]

Two sources, both read in place, nothing written:

* the engine reflection of every shader the recipe has a role for (core/shader_classify/ktgl_reflect.py): the GLSL names
  of the uniforms with their block and byte offset. KTGL names its matrices by the spaces they join (mW2P: world to
  projection, mP2W, mV2W, mWV, mL2W, ...) and the camera position vEye;
* optionally a constant-buffer dump of one frame (nxnative DM_NVN_PASSDUMP + DM_NVN_CBDUMP: `<dir>/<tag>_passdump.txt`
  and `<dir>/<tag>_cb/F<frame>_p<pass>_st<stage>_cb<slot>_<address>.bin`), where the bytes at those offsets are read and
  cross-checked: mW2P * mP2W is the identity, vEye is the translation of mV2W, mWV is the inverse of mV2W, and the
  projection's field of view, near and far planes are solved from mW2P.

The output is text about uniform names and offsets plus the numbers of one camera pose. It has no game content, but a
pose belongs to a dump, so paste numbers into a document only as far as the document needs them.

Matrix convention found in FE3H (checked by the cross-checks above, `check()`): a `mat4` is 64 bytes, column-major
(bytes 0..15 are column 0), used as clip = M * float4(world, 1). A `vec4[3]` matrix (mWV, mL2W) is three ROWS of a 3x4.
"""
import argparse, collections, json, math, re, struct, sys
from pathlib import Path

if __package__ in (None, ''): sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

MAT4, VEC4 = 0x32, 0x27
CAMERA = ('mW2P', 'mP2W', 'mV2W', 'mW2V', 'mWV', 'mP2V', 'vEye')
PREVIOUS = re.compile(r'(?i:prev|veloc|motion|reproj|histor|jitter|temporal)|Last|Old|TAA')     # KTGL names are camel case: fThreshold is not `old`


# ---- 4x4 math on tuples of rows (pure Python: the tests run without numpy) ---------------------------------------
def mat_from_columns(f):
    """16 floats as stored (column-major) → rows."""
    return tuple(tuple(f[4 * c + r] for c in range(4)) for r in range(4))


def mat_from_rows3(f):
    """12 floats (three rows of a 3x4) → 4x4 rows with (0, 0, 0, 1) below."""
    return tuple(tuple(f[4 * r:4 * r + 4]) for r in range(3)) + ((0.0, 0.0, 0.0, 1.0),)


def mul(a, b): return tuple(tuple(sum(a[r][k] * b[k][c] for k in range(4)) for c in range(4)) for r in range(4))
def apply(m, v): return tuple(sum(m[r][c] * v[c] for c in range(4)) for r in range(4))


def inverse(m):
    """Gauss-Jordan with partial pivoting, in double precision."""
    a = [list(map(float, m[r])) + [1.0 if r == c else 0.0 for c in range(4)] for r in range(4)]
    for c in range(4):
        p = max(range(c, 4), key=lambda r: abs(a[r][c]))
        if abs(a[p][c]) < 1e-300: raise ValueError('singular matrix')
        a[c], a[p] = a[p], a[c]
        d = a[c][c]; a[c] = [x / d for x in a[c]]
        for r in range(4):
            if r != c and a[r][c]:
                k = a[r][c]; a[r] = [x - k * y for x, y in zip(a[r], a[c])]
    return tuple(tuple(a[r][4:]) for r in range(4))


def identity_error(m):
    """Largest |m - I| entry."""
    return max(abs(m[r][c] - (1.0 if r == c else 0.0)) for r in range(4) for c in range(4))


def projection_params(w2p, w2v):
    """mW2P and the world-to-view matrix (rows) → {'tan_half_fov_y', 'aspect', 'near', 'far', 'depth_near', 'depth_offset'}.

    P = mW2P * inverse(W2V). FE3H's P is OpenGL-shaped (view looks down -z, clip w = -z_view = the view depth d, y up)
    with the depth range turned round: ndc z = A + B / d runs from +1 at the near plane to -1 at the far plane. The
    depth buffer holds raw = (ndc z + 1) / 2, so d = depth_near / (raw + depth_offset) with depth_near = B / 2 and
    depth_offset = -(A + 1) / 2: the two constants the NXRemix modules carry (NXR_PL_DEPTH_NEAR, NXR_PL_DEPTH_OFFSET)."""
    p = mul(w2p, inverse(w2v))
    a, b = -p[2][2], p[2][3]                      # clip z = p22 * z_view + p23 = -p22 * d + p23, so ndc z = -p22 + p23 / d
    return {'tan_half_fov_y': 1.0 / p[1][1], 'aspect': p[1][1] / p[0][0], 'near': b / (1.0 - a), 'far': b / (-1.0 - a),
            'depth_near': b / 2.0, 'depth_offset': -(a + 1.0) / 2.0, 'w_is_view_depth': abs(p[3][2] + 1.0) < 1e-4 and abs(p[3][3]) < 1e-2}


# ---- reflection survey --------------------------------------------------------------------------------------------
def reflect_all(title, extract, roles, main_bin=None):
    """→ {key: {'role', 'sub', 'stage', 'technique', 'uniforms', 'samplers'}} for every shader with a role."""
    from core import nxn
    from core.shader_classify import ktgl_reflect
    src = ktgl_reflect.Sources(extract, main_bin)
    smap = nxn.read_shader_map(title)
    out = {}
    for key, r in roles['shaders'].items():
        if key not in smap: continue
        d = src.describe(smap[key]['source'])
        out[key] = {'role': r['role'], 'sub': r.get('sub'), 'stage': r['stage'], 'technique': d['technique'], 'uniforms': d['uniforms'], 'samplers': d['samplers']}
    return out


def survey(refl, names=CAMERA):
    """→ {name: {(role, sub, stage): Counter({(block, offset): shaders})}}."""
    out = {n: collections.defaultdict(collections.Counter) for n in names}
    for v in refl.values():
        for n in names:
            u = v['uniforms'].get(n)
            if u: out[n][(v['role'], v['sub'], v['stage'])][(u[0], u[1])] += 1
    return out


def previous_frame_names(refl):
    """Uniform and sampler names that could be a previous-frame matrix, a velocity target or a history buffer."""
    hit = collections.Counter()
    for v in refl.values():
        for n in list(v['uniforms']) + list(v['samplers']):
            if PREVIOUS.search(n): hit[n] += 1
    return hit


def offsets_by_key(refl, role, sub, stage, names=CAMERA):
    """→ {key: {name: (block, offset)}} for one kind of shader: the table a host hook would be given."""
    return {k: {n: v['uniforms'][n][:2] for n in names if n in v['uniforms']} for k, v in sorted(refl.items())
            if (v['role'], v['sub'], v['stage']) == (role, sub, stage) and any(n in v['uniforms'] for n in names)}


def capture_table(refl, name='mW2P', kinds=(('ENV_WORLD', 'gbuffer', 'vs'), ('CHAR_CEL', 'gbuffer', 'vs'))):
    """The rows a host hook is given to find the camera (docs/temporal_pipeline_spec.md, hook H1): one per shader of
    `kinds` that has uniform `name` → [(key, stage, block, byte offset, name)], sorted by key."""
    return [(k, v['stage'], *v['uniforms'][name][:2], name) for k, v in sorted(refl.items())
            if (v['role'], v['sub'], v['stage']) in kinds and name in v['uniforms']]


def capture_tsv(rows):
    head = '# shader key\tstage\tuniform block\tbyte offset\tuniform (64 bytes, a column-major float4x4)\n'
    return head + ''.join('\t'.join(map(str, r)) + '\n' for r in rows)


# ---- constant-buffer dumps ----------------------------------------------------------------------------------------
def pass_keys(passdump):
    """A pass dump's text → {(pass, stage): shader key} (the first key bound for each)."""
    out = {}
    for m in re.finditer(r' K (\d+) st(\d) key=([0-9a-f]{16})_b', passdump): out.setdefault((int(m[1]), int(m[2])), m[3])
    return out


def read_uniform(data, uniform):
    """One block's bytes + a reflection entry (block, offset, type, count) → 4x4 rows (mat4, or vec4[>=3] as a 3x4), a
    4-tuple (one vec4), or None when the block is too short."""
    _, off, typ, count = uniform
    if typ == MAT4:
        if off + 64 > len(data): return None
        return mat_from_columns(struct.unpack_from('<16f', data, off))
    if typ == VEC4 and count >= 3:
        if off + 48 > len(data): return None
        return mat_from_rows3(struct.unpack_from('<12f', data, off))
    if off + 16 > len(data): return None
    return struct.unpack_from('<4f', data, off)


def decode(dump_dir, tag, refl, names=CAMERA):
    """→ [{'pass', 'stage', 'block', 'key', 'kind', 'values': {name: value}}] for each dumped block holding a camera uniform."""
    dump_dir = Path(dump_dir)
    keys = pass_keys((dump_dir / f'{tag}_passdump.txt').read_text())
    out = []
    for f in sorted((dump_dir / f'{tag}_cb').iterdir()):
        m = re.match(r'F(\d+)_p(\d+)_st(\d)_cb(\d+)_', f.name)
        if not m: continue
        p, st, cb = int(m[2]), int(m[3]), int(m[4])
        r = refl.get(keys.get((p, st)))
        if not r: continue
        data = f.read_bytes()
        vals = {n: read_uniform(data, r['uniforms'][n]) for n in names if n in r['uniforms'] and r['uniforms'][n][0] == cb}
        vals = {n: v for n, v in vals.items() if v is not None}
        if vals: out.append({'frame': int(m[1]), 'pass': p, 'stage': st, 'block': cb, 'key': keys[(p, st)], 'kind': (r['role'], r['sub'], r['stage']), 'values': vals})
    return out


def check(blocks):
    """Cross-checks over one frame's decoded blocks → {'frame', 'w2p', 'p2w', 'v2w', 'wv', 'eye', 'errors': {...}, 'projection'}
    (the first of each matrix; a value is None when the frame has none)."""
    def first(name, pred=lambda v: True):
        return next((b['values'][name] for b in blocks if name in b['values'] and pred(b['values'][name])), None)
    scene = lambda m: abs(m[3][3]) > 1.0 and abs(m[3][2]) > 1e-3                 # a perspective camera in the world, not a light's or a 2D matrix
    w2p, p2w, v2w, wv = first('mW2P', scene), first('mP2W'), first('mV2W'), first('mWV')
    eye = first('vEye', lambda v: any(v[:3]))
    err, proj = {}, None
    if w2p and p2w: err['mW2P * mP2W - I'] = identity_error(mul(w2p, p2w))        # clip to clip: no world units in the error
    if v2w and eye: err['vEye - mV2W translation'] = max(abs(v2w[r][3] - eye[r]) for r in range(3)) / max(1.0, max(map(abs, eye[:3])))
    if v2w and wv: err['mWV * mV2W - I'] = identity_error(mul(wv, v2w))
    w2v = wv or (inverse(v2w) if v2w else None)
    if w2p and w2v: proj = projection_params(w2p, w2v)
    return {'frame': blocks[0]['frame'] if blocks else None, 'w2p': w2p, 'p2w': p2w, 'v2w': v2w, 'wv': wv, 'eye': eye, 'errors': err, 'projection': proj}


# ---- CLI ----------------------------------------------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for a in ('--title', '--extract', '--roles'): ap.add_argument(a, required=True)
    ap.add_argument('--main-bin'); ap.add_argument('--dumps'); ap.add_argument('--tag', action='append')
    ap.add_argument('--keys', action='store_true', help='also list every shader key with its camera offsets')
    ap.add_argument('--tsv', help='write the capture table of the G-buffer vertex shaders (key, stage, block, offset of mW2P) to this file')
    a = ap.parse_args()
    refl = reflect_all(a.title, Path(a.extract).expanduser(), json.loads(Path(a.roles).read_text()), a.main_bin)
    print(f'{len(refl)} shaders with a role\n')
    for name, kinds in survey(refl).items():
        print(name)
        for kind, c in sorted(kinds.items(), key=lambda x: -sum(x[1].values())):
            print(f'    {kind[0]:13} {str(kind[1]):15} {kind[2]}  ' + ', '.join(f'block {b} +{o} x{n}' for (b, o), n in c.most_common()))
    prev = previous_frame_names(refl)
    print('\nprevious-frame / velocity / history names: ' + (', '.join(f'{n} x{c}' for n, c in prev.most_common()) or 'none'))
    if a.keys:
        for k, v in sorted(refl.items()):
            cam = {n: v['uniforms'][n][:2] for n in CAMERA if n in v['uniforms']}
            if cam: print(k, v['role'], v['sub'], v['stage'], ' '.join(f'{n}={b}:{o}' for n, (b, o) in cam.items()))
    if a.tsv:
        rows = capture_table(refl); Path(a.tsv).write_text(capture_tsv(rows)); print(f'\n{len(rows)} rows written to {a.tsv}')
    for tag in a.tag or []:
        blocks = decode(a.dumps, tag, refl)
        c = check(blocks)
        print(f'\ndump {tag}: frame {c["frame"]}, {len(blocks)} blocks with a camera uniform')
        for k, e in c['errors'].items(): print(f'    {k}: {e:.3g}')
        if c['projection']: print('    projection: ' + ', '.join(f'{k} {v:.6g}' if isinstance(v, float) else f'{k} {v}' for k, v in c['projection'].items()))
        if c['eye']: print('    vEye: ' + ', '.join(f'{x:.3f}' for x in c['eye']))
    return 0


if __name__ == '__main__':
    sys.exit(main())
