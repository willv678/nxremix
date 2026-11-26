"""Names for KTGL shaders: technique, feature list, sampler slots and uniform offsets.

Koei Tecmo's KTGL engine (Fire Emblem: Three Houses, Age of Calamity, ...) ships its shaders as
GLSLC compiler outputs inside G2S containers, grouped in SPKG packages. Two things in there name
what a shader is for, and neither is game content:

* The G2S container header: a technique name (`PBB-ArGbIra6lnIriaNOfPt`, `SM-Psm`, `HeightFog`)
  and the full names of the features it was generated with (`GBuffer`, `IndexedRamp`,
  `ClusterLightList`, `NormalMap`, ...).
* Each GLSLC output's reflection: the GLSL names of its samplers with their binding slots, and of
  its uniforms with their byte offset in the uniform block.

This module reads both, in place, from the game's extracted files, keyed by the `source` column of
nxnative's `shader_map.tsv` (`/DATA1.bin#507#GLSLC@0x1a44`). Nothing is written to disk.

Reflection entry layout (GLSLC output version 0x1d, checked against FE3H's composite shader, whose
sampler slots were known from a pass dump): a table of 0xa4-byte records ends where a pool of
NUL-terminated names begins. Record words (u32/i32): [0] name offset in the pool, [1] name length
with its NUL, [10] GLSL type code, [11] uniform block index or -1, [12] byte offset in the block
or -1, [13] array length, [19] binding slot or -1.
"""
import re, struct, zlib
from pathlib import Path

GLSLC = b'\x91\x68\x86\x19'
G2S = b'_S2G3000'
_IDENT = re.compile(rb'[A-Za-z_][A-Za-z0-9_\[\]\.]*')
_POOL = re.compile(rb'\x00{8}([A-Za-z_][A-Za-z0-9_]{2,})\x00')
_FEATURE = re.compile(rb'[A-Z][A-Za-z0-9]{2,}(?=\x00)')


def kt_gz(d):
    """Koei Tecmo's chunked zlib → the inflated bytes, or None when d is not in that form.
    Header: u32 chunk size (a power of two, 0x10000 or more), u32 chunk count, u32 inflated length,
    u32 stored length per chunk; chunks start at 0x80 alignment, each a u32 length + a zlib stream,
    or plain bytes when its stored length equals its inflated length."""
    if len(d) < 16: return None
    cs, n, tot = struct.unpack_from('<III', d)
    if cs < 0x10000 or cs & (cs - 1) or not n or n != (tot + cs - 1) // cs or 12 + 4 * n > len(d): return None
    sizes = struct.unpack_from(f'<{n}I', d, 12)
    o = (12 + 4 * n + 0x7f) & ~0x7f
    out = []
    for i, s in enumerate(sizes):
        if o + s > len(d): return None
        if s == min(cs, tot - i * cs): out.append(bytes(d[o:o + s]))
        else:
            ln = struct.unpack_from('<I', d, o)[0]
            try: out.append(zlib.decompress(d[o + 4:o + 4 + ln]))
            except zlib.error: return None
        o = (o + s + 0x7f) & ~0x7f
    return b''.join(out)


def reflection(blob):
    """One GLSLC output → ({sampler name: slot}, {uniform name: (block, byte offset, type, count)})."""
    for m in _POOL.finditer(blob):
        pool = m.start(1)
        samplers, uniforms = {}, {}
        for o in range(max(0, pool - 0x10000) & ~3, pool - 0x5c + 1, 4):
            no, nl = struct.unpack_from('<II', blob, o)
            if not (2 < nl < 64 and no < 0x4000 and pool + no + nl <= len(blob)): continue
            s = blob[pool + no:pool + no + nl]
            if s[-1:] != b'\0' or not _IDENT.fullmatch(s[:-1]) or (no and blob[pool + no - 1]): continue
            w = struct.unpack_from('<23i', blob, o)
            name = s[:-1].decode()
            if w[11] == -1 and w[19] >= 0 and w[10] > 0: samplers[name] = w[19]
            elif w[11] >= 0 and w[12] >= 0 and 0 < w[10] < 0x100 and w[13] >= 1 and not any(w[2:10]):
                uniforms[name.split('[')[0]] = (w[11], w[12], w[10], w[13])
        if samplers or uniforms: return samplers, uniforms
    return {}, {}


def g2s_header(d, at):
    """The G2S container that holds offset `at` → (technique name, [feature names]) or (None, [])."""
    g = d.rfind(G2S, 0, at)
    if g < 0: return None, []
    end = d.find(GLSLC, g)
    head = d[g + 16:end if end > 0 else g + 0x4000]
    name = head[:32].split(b'\0')[0].decode('latin1')
    words = [w.decode() for w in _FEATURE.findall(head[32:])]
    # the full technique name follows when the 32-byte field cut it short
    full = next((w.decode() for w in re.findall(rb'[A-Za-z0-9_]+-[A-Za-z0-9]+(?=\x00)', head[32:]) if w.decode().startswith(name)), name)
    feats = sorted({w for w in words if not re.match(r's[A-Z]', w) and '-' not in w and len(w) > 3})
    return full, feats


class Sources:
    """Resolves `shader_map.tsv` source strings against a game's extracted files.

    extract: nxnative's `<id>_build/extract/<version>/` (holds RomFS.img, glslc_capture/).
    main_bin: the decompressed `main` (nxnative `dm/tools/nso.py`), optional; without it the
    shaders built into main get no names.
    """

    def __init__(self, extract, main_bin=None):
        from core.nxn import nxn_import
        self.extract = Path(extract)
        self.romfs = nxn_import('romfs')
        self.root = self.romfs.Path(str(self.extract / 'RomFS.img')) if (self.extract / 'RomFS.img').exists() else self.extract / 'RomFS'
        self.main_bin = Path(main_bin) if main_bin else None
        self._blobs, self._index, self._data = {}, None, None

    def _linkdata(self, i):
        if self._index is None:
            self._index = (self.root / 'DATA0.bin').read_bytes()
            self._data = (self.root / 'DATA1.bin').open('rb')
        off, n, stored, comp = struct.unpack_from('<QQQQ', self._index, i * 32)
        self._data.seek(off)
        return self._data.read(stored if comp else n)

    def blob(self, base):
        if base not in self._blobs:
            if base.startswith('/DATA1.bin#'): d = self._linkdata(int(base.split('#')[1]))
            elif base == 'main': d = self.main_bin.read_bytes() if self.main_bin and self.main_bin.exists() else b''
            elif base.startswith('/glslc_capture/'): d = (self.extract / base[1:]).read_bytes()
            else: d = (self.root / base[1:]).read_bytes()
            self._blobs[base] = kt_gz(d) or d
        return self._blobs[base]

    def describe(self, source):
        """One shader_map source → {'technique', 'features', 'samplers', 'uniforms'} (empty when it has no GLSLC names)."""
        out = {'technique': None, 'features': [], 'samplers': {}, 'uniforms': {}}
        m = re.fullmatch(r'(.*)#GLSLC@0x([0-9a-f]+)', source)
        if not m or '/bgsh/' in m[1]: return out
        d, off = self.blob(m[1]), int(m[2], 16)
        if d[off:off + 4] != GLSLC: return out
        ends = [x for x in (d.find(GLSLC, off + 4), d.find(G2S, off + 4)) if x > 0]
        out['samplers'], out['uniforms'] = reflection(d[off:min(ends) if ends else len(d)])
        if m[1] != 'main': out['technique'], out['features'] = g2s_header(d, off)
        return out


def texture_member(reg):
    """The translator's argument-buffer member for the combined texture in NVN slot `reg`."""
    return f'fp_t_tcb_{8 + 2 * reg:X}'
