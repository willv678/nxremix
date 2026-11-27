"""Read an nxnative pass dump (`DM_CTL passdump <n>`, the `[pass]` lines of the host log).

Only what classification needs: for each render pass its colour / depth targets, and which
vertex + pixel shader pairs drew into it. Offline: the dump is a text file a live run left behind.
"""
import re
from collections import Counter, OrderedDict

_TARGET = re.compile(r'\[pass\] F(\d+) P (\d+) (c\d|d) ser=(\d+) fmt=(\d+) (\d+)x(\d+)')
_DRAW = re.compile(r'\[pass\] F(\d+) j (\d+) draw-entry vs=(\w+?)_b fs=(\w+?)_b ')


class Pass:
    def __init__(self, pid):
        self.id, self.colors, self.depth, self.draws = pid, [], None, Counter()

    @property
    def size(self):
        t = self.colors[0] if self.colors else self.depth
        return (t['w'], t['h']) if t else None

    def kind(self, final_serial=None):
        if len(self.colors) >= 3: return 'gbuffer'
        if not self.colors: return 'depth_only'
        if final_serial is not None and self.colors[0]['serial'] == final_serial: return 'final'
        return 'color'


def parse(path):
    """→ ordered {pass id: Pass} for every pass of the dump that has targets or draws."""
    passes = OrderedDict()
    with open(path, errors='replace') as f: lines = f.readlines()
    for line in lines:
        m = _TARGET.match(line)
        if m:
            p = passes.setdefault(int(m[2]), Pass(int(m[2])))
            t = {'serial': int(m[4]), 'format': int(m[5]), 'w': int(m[6]), 'h': int(m[7])}
            if m[3] == 'd': p.depth = t
            else: p.colors.append(t)
            continue
        m = _DRAW.match(line)
        if m: passes.setdefault(int(m[2]), Pass(int(m[2]))).draws[(m[3], m[4])] += 1
    return passes


def final_serial(passes):
    """The colour target of the last pass that drew anything: the frame's output."""
    for p in reversed(list(passes.values())):
        if p.draws and p.colors and p.depth is not None: return p.colors[0]['serial']
    return None


def shader_passes(passes):
    """{shader key: Counter of pass kinds it drew in} and {shader key: 'pre' / 'post' / 'both' relative to the first draw into the final target}."""
    fs = final_serial(passes)
    kinds, phase, seen_final = {}, {}, False
    for p in passes.values():
        k = p.kind(fs)
        if k == 'final' and p.draws: seen_final = True
        for (vs, ps), n in p.draws.items():
            for key in (vs, ps):
                kinds.setdefault(key, Counter())[k] += n
                now = 'post' if seen_final else 'pre'
                phase[key] = now if phase.get(key, now) == now else 'both'
    return kinds, phase


def first_final_pass(passes):
    """The pass that first draws into the frame's output target: the composite / tonemap candidate → (Pass, [(vs, ps)])."""
    fs = final_serial(passes)
    for p in passes.values():
        if p.draws and p.kind(fs) == 'final': return p, list(p.draws)
    return None, []
