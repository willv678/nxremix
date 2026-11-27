import json

import numpy as np
import pytest
import yaml
from PIL import Image

import classify_mlx
import contact_sheet
from conftest import write_dump


def test_contact_sheets_cover_every_hash_once(tmp_path):
    truth = write_dump(tmp_path / 'dump', extra=24)       # 7 fixtures + 24 = 31 -> 2 sheets
    man = contact_sheet.build_sheets(tmp_path / 'dump', tmp_path / 'sheets', allow_repo=True)
    assert man['count'] == len(truth) == 31
    assert [len(s['cells']) for s in man['sheets']] == [25, 6]
    hashes = [c['hash'] for s in man['sheets'] for c in s['cells']]
    assert sorted(hashes) == hashes == sorted(truth)
    cell = man['cell']
    for s in man['sheets']:
        im = Image.open(tmp_path / 'sheets' / s['file'])
        assert im.size == (1024, 1024)
        for c in s['cells']:
            x, y, w, h = c['box']
            gx, gy = ((c['cell'] - 1) % 5) * cell, ((c['cell'] - 1) // 5) * cell
            assert gx <= x and x + w <= gx + cell and gy <= y and y + h <= gy + cell - contact_sheet.LABEL_H
    on_disk = json.loads((tmp_path / 'sheets' / 'sheets.json').read_text())
    assert on_disk == man


def test_contact_sheets_are_deterministic(tmp_path, dump):
    d, _ = dump
    contact_sheet.build_sheets(d, tmp_path / 'a', allow_repo=True)
    contact_sheet.build_sheets(d, tmp_path / 'b', allow_repo=True)
    assert (tmp_path / 'a/sheet_0000.png').read_bytes() == (tmp_path / 'b/sheet_0000.png').read_bytes()


def test_refuses_output_inside_repo(dump):
    d, _ = dump
    from common import REPO
    with pytest.raises(SystemExit, match='inside the repo'):
        contact_sheet.build_sheets(d, REPO / 'out' / 'sheets')


@pytest.mark.parametrize('text,expect', [
    ('01: UI_FONT\n02: ENV_PBR\n03: skybox', {1: 'UI_FONT', 2: 'ENV_PBR', 3: 'SKYBOX'}),
    ('**1**. ANIME_CHAR\n2) ENV_PBR\n2: UI_FONT', {1: 'ANIME_CHAR', 2: 'ENV_PBR'}),
    ('{"1": "UI_FONT", "3": "SKYBOX"}', {1: 'UI_FONT', 3: 'SKYBOX'}),
    ('[{"cell": 2, "class": "ENV_PBR"}]', {2: 'ENV_PBR'}),
    ('26: UI_FONT\n01: NOT_A_CLASS', {}),
])
def test_parse_answer(text, expect):
    assert classify_mlx.parse_answer(text, 25) == expect


def test_heuristic_on_synthetic_set(tmp_path, dump):
    d, truth = dump
    man = contact_sheet.build_sheets(d, tmp_path / 's', allow_repo=True)
    got = {c['hash']: classify_mlx.heuristic_class(c['stats']) for s in man['sheets'] for c in s['cells']}
    assert got == truth


def test_classify_with_fake_vlm_merges_manual_and_falls_back(tmp_path, dump):
    d, truth = dump
    man = contact_sheet.build_sheets(d, tmp_path / 's', allow_repo=True)
    cells = man['sheets'][0]['cells']
    # The fake model answers every cell but the last, and calls cell 1 SKYBOX (wrong on purpose).
    def fake(image, prompt):
        assert image.exists() and 'NN: CLASS' in prompt
        lines = [f'{c["cell"]:02d}: {truth[c["hash"]]}' for c in cells[1:-1]]
        return 'Sure!\n01: SKYBOX\n' + '\n'.join(lines)
    out = tmp_path / 'rules.yaml'
    first = cells[0]['hash']
    # A manual entry from an earlier run, with an extra per-texture key, and one for a hash not dumped.
    out.write_text('version: 1\ntextures:\n'
                   f'  "{first}": {{class: {truth[first]}, source: manual, scale: 2}}\n'
                   '  "0000000000000001": {class: UI_FONT, source: manual}\n')
    entries = classify_mlx.classify(tmp_path / 's', out, fake, {'backend': 'fake'})
    assert entries[first] == {'class': truth[first], 'source': 'manual', 'scale': 2}
    assert entries['0000000000000001']['source'] == 'manual'
    assert entries[cells[-1]['hash']]['source'] == 'heuristic'
    for c in cells[1:-1]:
        assert entries[c['hash']] == {'class': truth[c['hash']], 'source': 'vlm'}
    loaded = yaml.safe_load(out.read_text())
    assert all(isinstance(k, str) and len(k) == 16 for k in loaded['textures'])   # quoted, not ints
    assert classify_mlx.load_rules(out) == entries
    assert sum(loaded['counts'].values()) == len(entries)


def test_all_digit_hash_stays_a_string(tmp_path):
    out = tmp_path / 'r.yaml'
    out.write_text(classify_mlx.dump_rules({'1234567890123456': {'class': 'ENV_PBR', 'source': 'vlm'}}, {}))
    assert '1234567890123456' in classify_mlx.load_rules(out)


def test_mlx_vlm_importable():
    pytest.importorskip('mlx_vlm')
    from mlx_vlm import generate, load  # noqa: F401
    from mlx_vlm.prompt_utils import apply_chat_template  # noqa: F401
