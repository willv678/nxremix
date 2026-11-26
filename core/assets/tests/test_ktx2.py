import struct

import numpy as np
import pytest

import ktx2


def gradient(w, h, alpha=True):
    img = np.zeros((h, w, 4), np.float32)
    img[..., 0] = np.linspace(0, 1, w)[None]
    img[..., 1] = np.linspace(0, 1, h)[:, None]
    img[..., 2] = 0.3
    img[..., 3] = np.linspace(0.2, 1, w)[None] if alpha else 1
    return img


def test_mip_dims_full_chain():
    assert ktx2.mip_dims(1, 1) == [(1, 1)]
    assert ktx2.mip_dims(256, 64)[-3:] == [(4, 1), (2, 1), (1, 1)]
    assert len(ktx2.mip_dims(1024, 1024)) == 11
    assert ktx2.mip_dims(37, 19) == [(37, 19), (18, 9), (9, 4), (4, 2), (2, 1), (1, 1)]


@pytest.mark.parametrize('profile', ktx2.PROFILES)
@pytest.mark.parametrize('role', ['albedo', 'normal', 'rough'])
@pytest.mark.parametrize('size', [(64, 64), (37, 19), (1, 1), (128, 8)])
def test_roundtrip(profile, role, size):
    w, h = size
    img = gradient(w, h)
    x = img if role == 'albedo' else img[..., :3] if role == 'normal' else img[..., 0]
    data = ktx2.pack_texture(None, x, role, profile)
    k = ktx2.read_ktx2(data)          # strict: raises on any layout error
    f = ktx2.format_for(profile, role)
    assert k.fmt == f and (k.width, k.height) == (w, h)
    assert len(k.levels) == len(ktx2.mip_dims(w, h))
    assert k.kv['KTXorientation'] == 'rd' and k.kv['KTXwriter'].startswith('NXRemix')
    align = np.lcm(f.block_bytes, 4)
    assert all(o % align == 0 for o in k.offsets)
    assert k.offsets == sorted(k.offsets, reverse=True)      # smallest level stored first
    ref = (np.clip(x if x.ndim == 3 else x[..., None], 0, 1) * 255 + 0.5).astype(int)
    dec = ktx2.decode_level(k, 0)[..., :ref.shape[2]].astype(int)
    tol = {'rgba8': 0, 'astc': 6, 'bc7': 16}[profile]
    assert np.abs(dec - ref).max() <= tol
    for i in range(len(k.levels)):
        lw, lh = ktx2.mip_dims(w, h)[i]
        assert ktx2.decode_level(k, i).shape == (lh, lw, 4)


def test_header_fields_match_spec():
    data = ktx2.pack_texture(None, gradient(16, 8), 'albedo', 'astc')
    assert data[:12] == bytes.fromhex('AB4B5458203230BB0D0A1A0A')
    vk, ts, w, h, d, layers, faces, n, sc = struct.unpack_from('<9I', data, 12)
    assert (vk, ts, w, h, d, layers, faces, n, sc) == (158, 1, 16, 8, 0, 0, 1, 5, 0)
    dfd_off, dfd_len = struct.unpack_from('<2I', data, 48)
    assert dfd_off == 80 + 24 * n
    dfd = ktx2.parse_dfd(data[dfd_off:dfd_off + dfd_len])
    assert dfd['total'] == dfd_len == 44
    assert (dfd['model'], dfd['transfer'], dfd['primaries'], dfd['block_dims'], dfd['bytes_plane0']) == \
        (ktx2.MODEL_ASTC, ktx2.TRANSFER_SRGB, 1, (4, 4), 16)
    assert dfd['version'] == 2 and dfd['samples'][0]['bit_length'] == 128


def test_rgba8_srgb_dfd_alpha_is_linear():
    dfd = ktx2.parse_dfd(ktx2.build_dfd(ktx2.FORMATS['rgba8_srgb']))
    types = [s['channel_type'] for s in dfd['samples']]
    assert types == [0, 1, 2, 15 | ktx2.QUAL_LINEAR]
    assert [s['bit_offset'] for s in dfd['samples']] == [0, 8, 16, 24]


def test_reader_rejects_corruption():
    data = bytearray(ktx2.pack_texture(None, gradient(16, 16), 'albedo', 'rgba8'))
    bad = bytearray(data)
    bad[0] = 0
    with pytest.raises(ValueError):
        ktx2.read_ktx2(bytes(bad))
    bad = bytearray(data)
    struct.pack_into('<Q', bad, 80 + 8, 3)          # wrong length for level 0
    with pytest.raises(ValueError):
        ktx2.read_ktx2(bytes(bad))
    with pytest.raises(ValueError):
        ktx2.write_ktx2(None, ktx2.FORMATS['rgba8'], 4, 4, [b'\0' * 64])   # missing levels


def test_color_mips_do_not_bleed_transparent_black():
    img = np.zeros((8, 8, 4), np.float32)
    img[:, :4] = (1, 0, 0, 1)       # left half opaque red, right half clear (rgb 0)
    chain = ktx2.mip_chain(img, 'color')
    assert np.allclose(chain[-1][0, 0, :3], (1, 0, 0), atol=1e-4)   # still pure red, not dark red
    assert abs(chain[-1][0, 0, 3] - 0.5) < 1e-4


def test_normal_mips_stay_unit_length():
    rng = np.random.default_rng(0)
    n = rng.normal(size=(16, 16, 3)).astype(np.float32)
    n[..., 2] = np.abs(n[..., 2]) + 0.5
    n /= np.linalg.norm(n, axis=-1, keepdims=True)
    for lv in ktx2.mip_chain(n * 0.5 + 0.5, 'normal'):
        assert np.allclose(np.linalg.norm(lv * 2 - 1, axis=-1), 1, atol=1e-4)
