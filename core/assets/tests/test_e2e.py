"""The whole factory on a synthetic dump: contact sheets -> classification (fake VLM) -> PBR cache,
then every output file checked against the override contract."""
import json
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

import build_pbr_cache
import classify_mlx
import contact_sheet
import ktx2
from common import CLASS_ROLES, HASH_RE, load_rgba, to_f32

HERE = Path(__file__).resolve().parents[1]


def fake_vlm(truth, manifest):
    by_sheet = {s['file']: s['cells'] for s in manifest['sheets']}

    def respond(image, prompt):
        return '\n'.join(f'{c["cell"]:02d}: {truth[c["hash"]]}' for c in by_sheet[image.name])
    return respond


@pytest.mark.parametrize('profile', ktx2.PROFILES)
def test_full_pipeline(tmp_path, dump, profile):
    d, truth = dump
    man = contact_sheet.build_sheets(d, tmp_path / 'sheets', allow_repo=True)
    rules = tmp_path / 'texture_rules.yaml'
    classify_mlx.classify(tmp_path / 'sheets', rules, fake_vlm(truth, man), {'backend': 'fake'})
    out = tmp_path / 'cache'
    res = build_pbr_cache.build(d, rules, out, profile=profile, scale=4, upscaler='lanczos', allow_repo=True)
    assert res['counts']['built'] == len(truth)

    expected = {f'{h}_{r}.ktx2' for h, c in truth.items() for r in CLASS_ROLES[c]}
    got = {p.name for p in out.glob('*.ktx2')}
    assert got == expected
    for name in got:
        h, role = name[:-5].split('_')
        assert HASH_RE.match(h) and role in ('albedo', 'normal', 'rough')
        k = ktx2.read_ktx2(out / name)
        src = load_rgba(d / f'{h}.png')
        assert (k.width, k.height) == (src.shape[1] * 4, src.shape[0] * 4)
        assert len(k.levels) == len(ktx2.mip_dims(k.width, k.height))
        assert k.fmt == ktx2.format_for(profile, role)
        assert k.kv['NXRemix.source'] == h and k.kv['NXRemix.role'] == role
        assert k.kv['NXRemix.class'] == truth[h]
        if role == 'albedo':
            # Decoded level 2 (one quarter size, i.e. source size) still matches the source.
            lv = ktx2.decode_level(k, 2)
            assert lv.shape[:2] == src.shape[:2]
            opaque = src[..., 3] > 250
            diff = np.abs(lv[..., :3].astype(int) - src[..., :3].astype(int))[opaque]
            assert diff.size == 0 or diff.mean() < 8
        if role == 'normal':
            n = ktx2.decode_level(k, 0)[..., :3].astype(np.float32) / 255 * 2 - 1
            assert (n[..., 2] > 0).all()
    m = json.loads((out / 'cache_manifest.json').read_text())
    assert set(m['textures']) == set(truth)


def test_incremental_and_class_change(tmp_path, dump):
    d, truth = dump
    man = contact_sheet.build_sheets(d, tmp_path / 's', allow_repo=True)
    rules = tmp_path / 'r.yaml'
    classify_mlx.classify(tmp_path / 's', rules, fake_vlm(truth, man), {'backend': 'fake'})
    out = tmp_path / 'c'
    kw = dict(profile='rgba8', scale=2, upscaler='lanczos', allow_repo=True)
    build_pbr_cache.build(d, rules, out, **kw)
    again = build_pbr_cache.build(d, rules, out, **kw)
    assert again['counts']['built'] == 0 and again['counts']['up_to_date'] == len(truth)
    # Reclassify one ENV_PBR texture as SKYBOX by hand: it rebuilds and its PBR maps go away.
    env = next(h for h, c in truth.items() if c == 'ENV_PBR')
    entries = classify_mlx.load_rules(rules)
    entries[env] = {'class': 'SKYBOX', 'source': 'manual'}
    rules.write_text(classify_mlx.dump_rules(entries, {}))
    third = build_pbr_cache.build(d, rules, out, **kw)
    assert third['counts']['built'] == 1
    assert (out / f'{env}_albedo.ktx2').exists()
    assert not (out / f'{env}_normal.ktx2').exists() and not (out / f'{env}_rough.ktx2').exists()


def test_scale_capped_by_max_size():
    assert build_pbr_cache.pick_scale(1024, 512, 4, 4096) == 4
    assert build_pbr_cache.pick_scale(2048, 512, 4, 4096) == 2
    assert build_pbr_cache.pick_scale(4096, 64, 4, 4096) == 1


def test_clis_run_isolated(tmp_path, dump):
    """The scripts as a user runs them: `python -I`, so nothing leaks in from the working dir."""
    d, truth = dump
    py = [sys.executable, '-I']
    subprocess.run(py + [str(HERE / 'contact_sheet.py'), str(d), str(tmp_path / 's'), '--allow-repo'], check=True)
    subprocess.run(py + [str(HERE / 'classify_mlx.py'), str(tmp_path / 's'), '--backend', 'heuristic',
                         '--out', str(tmp_path / 'r.yaml')], check=True)
    subprocess.run(py + [str(HERE / 'build_pbr_cache.py'), str(d), str(tmp_path / 'r.yaml'), str(tmp_path / 'c'),
                         '--profile', 'astc', '--scale', '2', '--upscaler', 'lanczos', '--allow-repo'], check=True)
    assert len(list((tmp_path / 'c').glob('*_albedo.ktx2'))) == len(truth)
