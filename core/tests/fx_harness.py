"""Runs a module of core/shaders on the GPU over made-up inputs, for tests (core/shaders/preview/fx_run.m).

The program is built once per test run into a temporary folder (clang, a second or two) and removed at exit. Nothing
is written inside the repository. `available()` is False where there is no clang, no Metal device, or the build fails;
tests skip then.
"""
import atexit, shutil, struct, subprocess, tempfile
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[1] / 'shaders/preview/fx_run.m'
_state = {}


def _build():
    if 'bin' in _state: return _state['bin']
    _state['bin'] = None
    if not shutil.which('clang'): return None
    d = Path(tempfile.mkdtemp(prefix='nxr_fx_')); atexit.register(shutil.rmtree, d, True)
    _state['dir'] = d
    r = subprocess.run(['clang', '-O1', '-fobjc-arc', '-o', str(d / 'fx_run'), str(SOURCE), '-framework', 'Metal', '-framework', 'Foundation'], capture_output=True, text=True)
    if r.returncode: return None
    (d / 'probe.metal').write_text('fragment float4 fx_main(fx_v in [[stage_in]]) { return float4(in.uv, 0.0, 1.0); }\n')
    if subprocess.run([str(d / 'fx_run'), str(d / 'probe.metal'), '2', '2', str(d / 'probe.f32')], capture_output=True).returncode: return None
    _state['bin'] = d / 'fx_run'
    return _state['bin']


def available(): return _build() is not None


def rgba(rows, alpha=1.0):
    """Rows of (r, g, b) or (r, g, b, a) or (x, y) → ('rgba32f', w, h, bytes)."""
    flat = []
    for row in rows:
        for c in row: flat += list(c) + [0.0] * (3 - len(c)) + ([alpha] if len(c) < 4 else [])
    return 'rgba32f', len(rows[0]), len(rows), struct.pack(f'<{len(flat)}f', *flat)


def depth(rows):
    """Rows of raw depths → ('depth32f', w, h, bytes)."""
    return 'depth32f', len(rows[0]), len(rows), struct.pack(f'<{len(rows) * len(rows[0])}f', *[v for row in rows for v in row])


def run(source, w, h, textures=None, buffers=None):
    """source: Metal text with `fragment float4 fx_main(fx_v in [[stage_in]], ...)`; textures: {slot: rgba(...) or depth(...)};
    buffers: {slot: bytes} → h rows of w (r, g, b, a) as the shader returned them. Raises RuntimeError with the compiler's text."""
    exe = _build()
    if exe is None: raise RuntimeError('fx_run is not available')
    d = _state['dir']
    _state['n'] = _state.get('n', 0) + 1
    tag = f'r{_state["n"]}'
    (d / f'{tag}.metal').write_text(source)
    args = [str(exe), str(d / f'{tag}.metal'), str(w), str(h), str(d / f'{tag}.f32')]
    for slot, (fmt, tw, th, data) in (textures or {}).items():
        (d / f'{tag}_t{slot}').write_bytes(data); args.append(f'tex{slot}={fmt}:{tw}x{th}:{d / f"{tag}_t{slot}"}')
    for slot, data in (buffers or {}).items():
        (d / f'{tag}_b{slot}').write_bytes(data); args.append(f'buf{slot}={d / f"{tag}_b{slot}"}')
    r = subprocess.run(args, capture_output=True, text=True)
    if r.returncode: raise RuntimeError(r.stderr.strip()[:2000])
    f = struct.unpack(f'<{w * h * 4}f', (d / f'{tag}.f32').read_bytes())
    for p in d.glob(f'{tag}*'): p.unlink()
    return [[f[(y * w + x) * 4:(y * w + x) * 4 + 4] for x in range(w)] for y in range(h)]
