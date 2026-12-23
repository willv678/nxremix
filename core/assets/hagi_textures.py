"""GameCube textures inside Pikmin 1's .mod models, and the PNG pairs its emulator replaces them with.

A model's textures sit in chunk 0x20: a count, then per texture a 32 byte big-endian header (u16 width,
height, u32 format, u32 mips, ..., u32 size at +0x1c) and the tiled GameCube bytes.
A replacement pair is <name>.hix (IDs) and <name>.har (PNGs back to back).
"""
from __future__ import annotations
import struct
import numpy as np

BPP = {0: 4, 1: 8, 2: 8, 3: 16, 4: 16, 5: 16, 6: 32, 14: 4}


def mip_chain(data: bytes, fmt: int, w: int, h: int, mips: int) -> list[bytes]:
    out, p = [], 0
    for l in range(mips):
        n = ((w >> l) * (h >> l) * BPP[fmt] // 8 + 31) & ~31
        out.append(data[p:p + n]); p += n
    return out


def read_pair(hix: bytes, har: bytes) -> list[tuple[int, int, bytes]]:
    if hix[:4] != b'HIDX' or har[:4] != b'HARC': raise ValueError('not a HIDX / HARC pair')
    out = []
    for i in range(struct.unpack_from('<I', hix, 4)[0]):
        h, lod, at, n = struct.unpack_from('<QBII', hix, 8 + 17 * i)
        out.append((h, lod, har[12 + at:12 + at + n]))
    return out


def write_pair(entries) -> tuple[bytes, bytes]:
    idx, body = bytearray(), bytearray()
    for h, lod, d in entries:
        idx += struct.pack('<QBII', h, lod, len(body), len(d)); body += d
    n = len(entries)
    return b'HIDX' + struct.pack('<I', n) + idx, b'HARC' + struct.pack('<II', n, len(body)) + body


# The game reads a PNG through 8 blocks of 512 KB and needs all of them at once. One that touches a ninth block hangs the
# game for good, with nothing in the log. At any offset, 7 blocks always fit. The index file may be 32 KB at most.
MAX_PNG = 7 * 2 ** 19
MAX_ENTRIES = (0x8000 - 8) // 17


def fit_png(im) -> bytes | None:
    """The image as a PNG the game can read: true colour if that fits, else 256 chosen colours. None if neither does."""
    import io
    from PIL import Image
    def save(i):
        o = io.BytesIO(); i.save(o, 'PNG', compress_level=9); return o.getvalue()
    d = save(im)
    if len(d) <= MAX_PNG: return d
    if im.mode != 'RGB': return None                    # 256 colours would spoil a cut-out's soft edge
    for dither in (Image.Dither.FLOYDSTEINBERG, Image.Dither.NONE):
        d = save(im.quantize(256, method=Image.Quantize.MEDIANCUT, kmeans=2, dither=dither))
        if len(d) <= MAX_PNG: return d
    return None


def merge(shipped, new: dict[int, bytes]):
    """Shipped entries (HUD, text) stay; an ID in `new` replaces or adds one."""
    return [e for e in shipped if e[0] not in new] + [(h, 0, d) for h, d in new.items()]


# Pikmin .mod texture format numbers -> GX: 0 RGB565,1 CMPR,2 RGB5A3,3 I4,4 I8,5 IA4,6 IA8,7 RGBA8
MODF={0:4,1:14,2:5,3:0,4:1,5:2,6:3,7:6}
def mods(b):
    p=0
    while p+8<=len(b):
        op,n=struct.unpack_from('>II',b,p)
        if op==0x20:
            c=struct.unpack_from('>I',b,p+8)[0]; q=(p+12+31)&~31; out=[]
            for i in range(c):
                w,h,f,m=struct.unpack_from('>HHII',b,q); s=struct.unpack_from('>I',b,q+0x1c)[0]
                out.append((i,w,h,MODF[f],m,b[q+32:q+32+s])); q+=32+s
            return out
        p+=8+n
        if op==0xffff: return []
    return []
def c565(v):
    r,g,b=v>>11&31,v>>5&63,v&31; return np.stack([r<<3|r>>2,g<<2|g>>4,b<<3|b>>2,np.full_like(r,255)],-1)
def decode(d,f,w,h):
    a=np.frombuffer(d,np.uint8); T={0:(8,8),1:(8,4),2:(8,4),3:(4,4),4:(4,4),5:(4,4),6:(4,4),14:(8,8)}[f]; tw,th=T; bw,bh=(w+tw-1)//tw,(h+th-1)//th; n=bw*bh
    if f==14:
        a=a[:n*32].reshape(-1,8); c=a[:,:4].astype(int); c0=c[:,0]<<8|c[:,1]; c1=c[:,2]<<8|c[:,3]; p0,p1=c565(c0),c565(c1); g=(c0>c1)[:,None]
        p2=np.where(g,(2*p0+p1)//3,(p0+p1)//2); p3=np.where(g,(p0+2*p1)//3,(p0+p1)//2); p2[:,3]=255; p3[:,3]=np.where(g[:,0],255,0)
        P=np.stack([p0,p1,p2,p3],1); ix=np.stack([(a[:,4+y]>>(6-2*x))&3 for y in range(4) for x in range(4)],1)
        px=P[np.arange(len(a))[:,None],ix].reshape(n,2,2,4,4,4).transpose(0,1,3,2,4,5).reshape(n,8,8,4)
    else:
        if f==0: a=a[:n*32]; v=np.stack([a>>4,a&15],1).reshape(n,8,8)*17; px=np.stack([v,v,v,v],-1)
        elif f==1: v=a[:n*32].reshape(n,4,8); px=np.stack([v]*4,-1)
        elif f==2: v=a[:n*32].reshape(n,4,8); i=(v&15)*17; px=np.stack([i,i,i,(v>>4)*17],-1)
        elif f==6: v=a[:n*64].reshape(n,2,16,2); px=np.stack([v[:,0,:,1],v[:,1,:,0],v[:,1,:,1],v[:,0,:,0]],-1).reshape(n,4,4,4)
        else:
            v=a[:n*32].reshape(n,4,4,2).astype(int); 
            if f==3: px=np.stack([v[...,1]]*3+[v[...,0]],-1)
            else:
                v=v[...,0]<<8|v[...,1]
                if f==4: px=c565(v)
                else:
                    o=np.stack([(v>>10&31)*255//31,(v>>5&31)*255//31,(v&31)*255//31,np.full_like(v,255)],-1); t=np.stack([(v>>8&15)*17,(v>>4&15)*17,(v&15)*17,(v>>12&7)*255//7],-1); px=np.where((v>>15)[...,None]==1,o,t)
    return px.reshape(bh,bw,th,tw,4).transpose(0,2,1,3,4).reshape(bh*th,bw*tw,4)[:h,:w].astype(np.uint8)
