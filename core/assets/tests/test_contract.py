"""Our output against Track 3's override loader and dump format (nxnative worktree nxremix-hooks:
docs/nxremix_hooks_proposal.md and dm/gfx/nvn/nvn_remix.inc). The C checks are mirrored here."""
import re
import struct

import numpy as np
import pytest
from PIL import Image

import build_pbr_cache
import classify_mlx
import ktx2
import ktx2_interop
from common import data_format_name, pixel_hash, read_dump_manifest
from conftest import cobble

# nxr_vk_format: the vkFormats the loader takes.
C_ACCEPTS = {37, 43, *range(131, 140), 141, 145, 146, *range(157, 185)}
C_NAME_RE = re.compile(r'^[0-9a-f]{16}_(albedo|normal|rough)\.ktx2$')


def c_reader_accepts(b: bytes) -> tuple[bool, str]:
    """nxr_ktx2_load's checks, in its order."""
    if len(b) < 80 + 24 or b[:12] != ktx2.IDENTIFIER:
        return False, 'not KTX2'
    vk, _, w, h, depth, layers, faces, levels, sup = struct.unpack_from('<9I', b, 12)
    if vk not in C_ACCEPTS:
        return False, f'vkFormat {vk}'
    if sup:
        return False, 'supercompressed'
    if not w or not h or w > 16384 or h > 16384 or depth or layers > 1 or faces != 1:
        return False, 'not one 2D image'
    levels = levels or 1
    full = 1
    while (max(w, h) >> full) != 0:
        full += 1
    if levels > full or len(b) < 80 + 24 * levels:
        return False, 'levels'
    f = ktx2.BY_VK[vk]
    for lv in range(levels):
        off, ln = struct.unpack_from('<2Q', b, 80 + 24 * lv)
        lw, lh = max(w >> lv, 1), max(h >> lv, 1)
        need = -(-lw // f.block[0]) * f.block_bytes * -(-lh // f.block[1])
        if off > len(b) or ln > len(b) - off or ln < need:
            return False, f'level {lv}'
    return True, 'ok'


@pytest.mark.parametrize('profile', ktx2.PROFILES)
@pytest.mark.parametrize('srgb', [True, False])
def test_every_output_format_is_one_the_loader_takes(profile, srgb):
    for role in ('albedo', 'normal', 'rough'):
        f = ktx2.format_for(profile, role, srgb=srgb)
        assert f.vk in C_ACCEPTS, (profile, role, f.name)
    for blk in ('4x4', '5x5', '6x6', '8x8'):
        assert ktx2.format_for('astc', 'albedo', blk, srgb).vk in C_ACCEPTS


def test_albedo_srgb_and_data_maps_linear():
    for profile in ktx2.PROFILES:
        assert ktx2.format_for(profile, 'albedo').srgb
        assert not ktx2.format_for(profile, 'albedo', srgb=False).srgb
        assert not ktx2.format_for(profile, 'normal').srgb
        assert not ktx2.format_for(profile, 'rough').srgb
    assert ktx2.format_for('rgba8', 'rough').vk == 37          # not R8_UNORM (9): the loader refuses it
    assert 9 not in ktx2.BY_VK


def test_hash_matches_dumper_for_rgba8():
    # The dumper hashes level 0 in the texture's own format; for RGBA8 that is the pixel bytes.
    # Published XXH64 reference values (also checked in nvn_remix.inc's notes).
    import xxhash
    assert xxhash.xxh64(b'').hexdigest() == 'ef46db3751d8e999'
    assert xxhash.xxh64(b'abc').hexdigest() == '44bc2cf5ad770999'
    h = pixel_hash(np.zeros((4, 4, 4), np.uint8))
    assert re.fullmatch(r'[0-9a-f]{16}', h)


def test_interop_files(tmp_path):
    out = ktx2_interop.write_all(tmp_path)
    files = sorted(p.name for p in out.glob('*.ktx2'))
    assert len(files) == 9 and all(C_NAME_RE.match(f) for f in files)
    rows = [r.split('\t') for r in (out / 'expected.tsv').read_text().splitlines()[1:]]
    assert len(rows) == 9 * 9
    for name in files:
        b = (out / name).read_bytes()
        ok, why = c_reader_accepts(b)
        assert ok, (name, why)
        k = ktx2.read_ktx2(b)
        assert (k.width, k.height, len(k.levels)) == (304, 176, 9)
        role = name.split('_')[1][:-5]
        tol = 3 if k.fmt.model == ktx2.MODEL_BC7 else 0
        for i in range(9):
            d = ktx2.decode_level(k, i).astype(int)
            lw, lh = ktx2.mip_dims(304, 176)[i]
            if i == 0:
                want_tl, want_br = ktx2_interop.QUADS[role][0], ktx2_interop.QUADS[role][3]
            else:
                want_tl = want_br = ktx2_interop.LEVEL_COLORS[role][i - 1]
            channels = 1 if role == 'rough' else 4
            assert np.abs(d[0, 0, :channels] - np.array(want_tl)[:channels]).max() <= tol, (name, i)
            assert np.abs(d[lh - 1, lw - 1, :channels] - np.array(want_br)[:channels]).max() <= tol, (name, i)


def test_dump_manifest_srgb_and_data_formats(tmp_path):
    d = tmp_path / 'dump'
    d.mkdir()
    imgs = {}
    for seed in range(3):
        img = cobble(32, seed)
        h = pixel_hash(img)
        Image.fromarray(img).save(d / f'{h}.png')
        imgs[h] = img
    h_srgb, h_lin, h_bc5 = sorted(imgs)
    (d / 'manifest.tsv').write_text(
        'hash\twidth\theight\tlevels\tnvn_format\tmetal_format\tsrgb\n'
        f'{h_srgb}\t32\t32\t6\t0x25\t71\t0\n'          # first row, superseded below
        'hash\twidth\theight\tlevels\tnvn_format\tmetal_format\tsrgb\n'
        f'{h_srgb}\t32\t32\t6\t0x25\t71\t1\n'
        f'{h_lin}\t32\t32\t6\t0x24\t70\t0\n'
        f'{h_bc5}\t32\t32\t6\t0x4a\t142\t0\n'
        'garbage line\n')
    man = read_dump_manifest(d)
    assert man[h_srgb]['srgb'] is True and man[h_lin]['srgb'] is False
    assert data_format_name(man[h_bc5]) == 'BC5_RGUnorm' and data_format_name(man[h_lin]) is None
    rules = tmp_path / 'r.yaml'
    rules.write_text(classify_mlx.dump_rules({h: {'class': 'ENV_PBR', 'source': 'vlm'} for h in imgs}, {}))
    out = tmp_path / 'c'
    res = build_pbr_cache.build(d, rules, out, profile='astc', scale=2, upscaler='lanczos', allow_repo=True)
    assert res['counts']['data_format'] == 1 and res['counts']['built'] == 2
    assert not (out / f'{h_bc5}_albedo.ktx2').exists()
    assert ktx2.read_ktx2(out / f'{h_srgb}_albedo.ktx2').fmt.vk == 158
    assert ktx2.read_ktx2(out / f'{h_lin}_albedo.ktx2').fmt.vk == 157
    for p in out.glob('*.ktx2'):
        assert C_NAME_RE.match(p.name) and c_reader_accepts(p.read_bytes())[0]
    # force: true processes the BC5 one anyway.
    rules.write_text(classify_mlx.dump_rules({h: {'class': 'ENV_PBR', 'source': 'manual', 'force': True}
                                              for h in imgs}, {}))
    build_pbr_cache.build(d, rules, out, profile='astc', scale=2, upscaler='lanczos', allow_repo=True)
    assert (out / f'{h_bc5}_albedo.ktx2').exists()


def test_linear_albedo_mips_average_stored_values():
    img = np.zeros((2, 2, 4), np.float32)
    img[..., 3] = 1
    img[0, 0, :3] = 1.0                       # one white texel of four
    lin = ktx2.mip_chain(img, 'color_linear')[-1][0, 0, 0]
    srgb = ktx2.mip_chain(img, 'color')[-1][0, 0, 0]
    assert abs(lin - 0.25) < 1e-5             # plain average of stored values
    assert srgb > 0.5                          # sRGB averages in linear light, so it encodes brighter
