"""Python reference of core/shaders/adaptive_grade.metal: the same steps in the same order, on plain floats, with the
tunables read from the module's own #defines. For the offline tests (the bounds the module promises are proven here,
and core/shaders/preview/grade_cal.m's probe holds this file against the shader itself)."""
import math, re, struct
from pathlib import Path

MODULE = Path(__file__).resolve().parent / 'adaptive_grade.metal'
LUMA = (0.2126, 0.7152, 0.0722)


def defines(overrides=None, path=MODULE):
    out = {}
    for name, v in re.findall(r'^#define (NXR_AG_\w+) ([^/\n]+?)\s*(?://.*)?$', path.read_text(), re.M):
        m = re.fullmatch(r'float\d\(([^)]*)\)', v.strip())
        try: out.setdefault(name, tuple(float(x) for x in m[1].split(',')) if m else float(v))
        except ValueError: out.setdefault(name, v.strip())
    out.update(overrides or {})
    return out


D = defines()


def f32(x): return struct.unpack('f', struct.pack('f', x))[0]
def clamp(x, a, b): return min(max(x, a), b)
def smoothstep(a, b, x): t = clamp((x - a) / (b - a), 0.0, 1.0); return t * t * (3.0 - 2.0 * t)
def luma(c): return sum(k * v for k, v in zip(LUMA, c))
def unit(t): l = luma(t); return tuple(v / l for v in t)


def relay_pack(exposure, lum, d=D):
    q = d['NXR_AG_RELAY_Q']; n = math.floor(exposure * q + 0.5)
    if not 0.0 <= n <= 65535.0: return exposure
    lo, hi = d['NXR_AG_RELAY_RANGE']
    k = clamp((math.log2(max(lum, 1e-6)) - lo) / (hi - lo), 0.0, 1.0)
    return f32((n + 0.5 * (1.0 / 64.0 + (62.0 / 64.0) * k)) / q)


def relay_smooth(last_packed, lum, d=D):
    lo, hi = d['NXR_AG_RELAY_RANGE']; now = clamp(math.log2(max(lum, 1e-6)), lo, hi)
    last, have = relay_key(last_packed, d)
    return 2.0 ** (last + (now - last) * d['NXR_AG_KEY_RATE'] if have else now)


def relay_exposure(packed, d=D): return math.floor(packed * d['NXR_AG_RELAY_Q']) / d['NXR_AG_RELAY_Q']


def relay_key(packed, d=D):
    s = packed * d['NXR_AG_RELAY_Q']; f = 2.0 * (s - math.floor(s))
    if not f >= 1.0 / 128.0: return d['NXR_AG_KEY_DEFAULT'], False
    lo, hi = d['NXR_AG_RELAY_RANGE']
    return lo + (hi - lo) * clamp((f - 1.0 / 64.0) * (64.0 / 62.0), 0.0, 1.0), True


def classify(key, sky, exposure=1.0, d=D):
    """→ {'ext', 'int', 'shd', 'dark', 'key'} (nxr_ag_classify)."""
    lit = smoothstep(*d['NXR_AG_KEY_LIT'], key); op = smoothstep(*d['NXR_AG_SKY'], sky)
    outdoor = lit + op - lit * op
    sunny = smoothstep(*d['NXR_AG_KEY_SUN'], key)
    key_c = key if exposure == 1.0 else key + math.log2(max(exposure, 1e-4))
    return {'ext': outdoor * sunny, 'shd': outdoor * (1.0 - sunny), 'int': 1.0 - outdoor,
            'dark': 1.0 - smoothstep(*d['NXR_AG_DARK'], key_c), 'key': key_c - math.log2(d['NXR_AG_PIVOT'])}


def env(adapted, sky, d=D):
    k, have = relay_key(adapted, d)
    return classify(k, sky, relay_exposure(adapted, d) if have else adapted, d)


def curve(x, e, d=D):
    """→ (graded stops, exterior tint weight, interior tint weight) (nxr_ag_curve)."""
    x = clamp(x, -16.0, 16.0); y = x
    y += d['NXR_AG_TOE'] * e['dark'] * (1.0 - smoothstep(*d['NXR_AG_TOE_RANGE'], x))
    s = (x - d['NXR_AG_SHADOW_RANGE'][0]) / d['NXR_AG_SHADOW_RANGE'][1]; s = max(1.0 - s * s, 0.0)
    y -= d['NXR_AG_SHADOW'] * e['ext'] * s * s
    w = d['NXR_AG_CLARITY_WIDTH']; u = (x - clamp(e['key'], *d['NXR_AG_CLARITY_KEY'])) / w; u2 = 1.0 + u * u
    y += d['NXR_AG_CLARITY'] * e['shd'] * w * u / (u2 * u2)
    he, hi = max(x - d['NXR_AG_ROLL_START'][0], 0.0), max(x - d['NXR_AG_ROLL_START'][1], 0.0)
    y -= d['NXR_AG_ROLL_EXT'] * e['ext'] * he * he / (he + d['NXR_AG_ROLL_SOFT'])
    y -= d['NXR_AG_ROLL_INT'] * e['int'] * hi * hi / (hi + d['NXR_AG_ROLL_SOFT'])
    return y, e['ext'] * min(he / d['NXR_AG_TINT_RANGE'], 1.0), e['int'] * min(hi / d['NXR_AG_TINT_RANGE'], 1.0)


def exp2(dv): dv = clamp(dv, -1.6, 1.0); return 1.0 + dv * (0.693147 + dv * (0.240227 + dv * 0.0555041))


def tone(c, e, d=D):
    c = tuple(max(v, 0.0) for v in c)
    x = clamp(math.log2(max(luma(c), 1e-7) / d['NXR_AG_PIVOT']), -16.0, 16.0)
    y, te, ti = curve(x, e, d)
    g, w, k = unit(d['NXR_AG_GOLD']), unit(d['NXR_AG_WARM']), exp2(y - x)
    return tuple(v * k * (1.0 + d['NXR_AG_GOLD_STRENGTH'] * te * (g[i] - 1.0) + d['NXR_AG_WARM_STRENGTH'] * ti * (w[i] - 1.0)) for i, v in enumerate(c))


def guard_display(c, d=D):
    p, knee, ceil = d['NXR_AG_PEAK'], d['NXR_AG_KNEE'], d['NXR_AG_CEIL']
    c = tuple(clamp(v / p, 0.0, 1.0) for v in c); m = max(c)
    t = max(m - knee, 0.0) / (1.0 - knee)
    k = 1.0 - (1.0 - ceil) * t * t * (1.0 + (1.0 - m) / knee)
    lift = clamp(1.0 - m * 64.0, 0.0, 1.0)
    return tuple((v * k + d['NXR_AG_FLOOR'] * lift * lift) * p for v in c)


def srgb_code(v):
    v = clamp(v, 0.0, 1.0)
    return int((12.92 * v if v <= 0.0031308 else 1.055 * v ** (1.0 / 2.4) - 0.055) * 255.0 + 0.5)
