#!/usr/bin/env python3
"""Classify every dumped texture hash into UI_FONT, ANIME_CHAR, ENV_PBR or SKYBOX with a local MLX
vision-language model, and write the result as texture rules.

  classify_mlx.py <sheets dir> [--out recipes/fire-emblem-three-houses/texture_rules.yaml]
                  [--backend mlx|heuristic] [--model mlx-community/Qwen2.5-VL-7B-Instruct-4bit]

<sheets dir> is contact_sheet.py's output (sheets.json + sheet_NNNN.png). The model sees one sheet
per call and answers one `NN: CLASS` line per cell; the manifest turns cell numbers back into
hashes. Any cell the model skips or garbles falls back to a statistics heuristic, and the rules file
records which source decided each entry (vlm, heuristic, manual).

Rerunning keeps every entry marked `source: manual`, so hand fixes survive. Other per-texture keys
in an entry (scale, normal_strength, skip, ...) are kept as well; only class and source are updated.

Runs fully on the Mac: mlx-vlm downloads the model once into the Hugging Face cache
(~/.cache/huggingface), then works offline. No API calls.

The rules file holds hashes and class names only, never pixels.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path
from typing import Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))

from common import CLASSES, REPO, atomic_write, log, norm_hash  # noqa: E402

DEFAULT_MODEL = 'mlx-community/Qwen2.5-VL-7B-Instruct-4bit'
DEFAULT_OUT = REPO / 'recipes/fire-emblem-three-houses/texture_rules.yaml'
GAME = '010055D009F78000'
RULES_VERSION = 1

PROMPT = """This image is a contact sheet of up to {n} textures from a 3D anime-style video game, laid out in a {g}x{g} grid. Under each texture is a black label strip: the cell number (01 to {n}), then a hash, then the texture size. A grey checkerboard means transparent pixels.

Put every cell in exactly one class:
UI_FONT: interface art drawn flat on screen: text, font glyph atlases, icons, buttons, menu frames, gauges, map markers.
ANIME_CHAR: character textures: skin, faces, eyes, hair, clothing, armour, weapons, crests and emblems worn by characters.
ENV_PBR: world surfaces: stone, brick, wood, plaster, grass, dirt, roof tiles, metal, fabric on furniture, foliage, props.
SKYBOX: sky, clouds, distant panoramas, horizon and fog gradients.

Answer with one line per cell, in cell order, exactly as `NN: CLASS`, and nothing else. Cells: {cells}."""

LINE_RE = re.compile(r'(?<!\d)(\d{1,3})\**\s*[:.)\-=]\s*\**\s*(' + '|'.join(CLASSES) + r')\b', re.I)

Responder = Callable[[Path, str], str]


# ---------------------------------------------------------------- heuristic fallback

def heuristic_class(s: dict) -> str:
    """A rough class from contact_sheet.texture_stats. Only a fallback for cells the VLM missed; the
    thresholds are conservative and anything unsure becomes ENV_PBR, the class whose processing is
    the most forgiving of a wrong guess (it never touches alpha)."""
    w, h = s['width'], s['height']
    cutout = s['alpha_transparent'] > 0.15 and s['alpha_binary'] > 0.6
    if cutout and (max(w, h) <= 128 or s['sat_mean'] < 0.25):
        return 'UI_FONT'
    edges = s['edge_x'] + s['edge_y']
    if s['alpha_mean'] > 0.98 and (s['aspect'] >= 1.9 or (s['blue_bias'] > 0.06 and edges < 0.012)):
        return 'SKYBOX'
    flat = s['colors_5bit'] < 0.02 * w * h + 64
    if s['sat_mean'] > 0.3 and flat and s['seam_ratio'] > 1.5:
        return 'ANIME_CHAR'
    if cutout:
        return 'UI_FONT'
    return 'ENV_PBR'


# ---------------------------------------------------------------- VLM

def parse_answer(text: str, n_cells: int) -> dict[int, str]:
    """Cell number -> class from a model answer. Accepts `NN: CLASS` lines (and loose variants such
    as `NN. class` or `**NN**: CLASS`) or a JSON object / list. First answer per cell wins."""
    out: dict[int, str] = {}
    t = text.strip()
    if t.startswith('```'):
        t = t.strip('`').split('\n', 1)[-1]
    try:
        j = json.loads(t)
        items = j.items() if isinstance(j, dict) else (
            ((e.get('cell'), e.get('class')) for e in j if isinstance(e, dict)) if isinstance(j, list) else ())
        for k, v in items:
            try:
                c, v = int(k), str(v).upper()
            except (TypeError, ValueError):
                continue
            if 1 <= c <= n_cells and v in CLASSES:
                out.setdefault(c, v)
        if out:
            return out
    except (json.JSONDecodeError, AttributeError, TypeError):
        pass
    for m in LINE_RE.finditer(text):
        c = int(m.group(1))
        if 1 <= c <= n_cells:
            out.setdefault(c, m.group(2).upper())
    return out


def mlx_responder(model_id: str, max_tokens: int) -> Responder:
    """Load an mlx-vlm model once; return a function (sheet path, prompt) -> answer text."""
    from mlx_vlm import generate, load
    from mlx_vlm.prompt_utils import apply_chat_template
    log(f'loading {model_id} (first run downloads it into the Hugging Face cache)')
    model, processor = load(model_id)
    config = model.config

    def respond(image: Path, prompt: str) -> str:
        formatted = apply_chat_template(processor, config, prompt, num_images=1)
        r = generate(model, processor, formatted, image=[str(image)], max_tokens=max_tokens,
                     temperature=0.0, verbose=False)
        return r if isinstance(r, str) else getattr(r, 'text', str(r))
    return respond


# ---------------------------------------------------------------- rules file

def load_rules(path: Path) -> dict:
    if not Path(path).exists():
        return {}
    import yaml
    data = yaml.safe_load(Path(path).read_text()) or {}
    tex = data.get('textures') or {}
    out = {}
    for k, v in tex.items():
        h = norm_hash(k if isinstance(k, str) else f'{k:016x}' if isinstance(k, int) else k)
        if h and isinstance(v, dict):
            out[h] = v
    return out


def _yaml_scalar(v) -> str:
    if isinstance(v, bool):
        return 'true' if v else 'false'
    if isinstance(v, (int, float)):
        return repr(v)
    s = str(v)
    return s if re.fullmatch(r'[A-Za-z_][A-Za-z0-9_.\-/]*', s) and s.lower() not in ('true', 'false', 'null', 'yes', 'no', 'on', 'off') else json.dumps(s)


def dump_rules(entries: dict[str, dict], meta: dict) -> str:
    """Deterministic YAML: hashes quoted (an all-digit hash would otherwise load as a number), sorted,
    one flow mapping per line so diffs stay one line per texture."""
    lines = [
        '# NXRemix texture rules: texture hash -> class, for core/assets/build_pbr_cache.py.',
        '# Hash = xxHash64 of the texture\'s deswizzled RGBA8 pixels, as nvn_mtl\'s DM_TEX_DUMP_DIR names it.',
        '# Holds hashes and labels only, never pixels. Set `source: manual` on an entry to keep it on rerun.',
        f'# Classes: {", ".join(CLASSES)}.',
        f'version: {RULES_VERSION}',
        f'game: "{meta.get("game", GAME)}"',
        'classifier: {' + ', '.join(f'{k}: {_yaml_scalar(v)}' for k, v in meta.get('classifier', {}).items()) + '}',
        'counts: {' + ', '.join(f'{c}: {sum(1 for e in entries.values() if e.get("class") == c)}' for c in CLASSES) + '}',
        'textures:',
    ]
    for h in sorted(entries):
        e = entries[h]
        keys = ['class', 'source'] + sorted(k for k in e if k not in ('class', 'source'))
        lines.append(f'  "{h}": {{' + ', '.join(f'{k}: {_yaml_scalar(e[k])}' for k in keys if k in e) + '}')
    return '\n'.join(lines) + '\n'


# ---------------------------------------------------------------- driver

def classify(sheets_dir: Path, out: Path, responder: Responder | None, backend_meta: dict) -> dict:
    manifest = json.loads((Path(sheets_dir) / 'sheets.json').read_text())
    grid = manifest['grid']
    old = load_rules(out)
    entries: dict[str, dict] = {}
    tally = {'vlm': 0, 'heuristic': 0, 'manual': 0}
    for si, sheet in enumerate(manifest['sheets']):
        cells = sheet['cells']
        answer: dict[int, str] = {}
        if responder is not None:
            prompt = PROMPT.format(n=grid * grid, g=grid, cells=f'01 to {len(cells):02d}')
            t0 = time.time()
            text = responder(Path(sheets_dir) / sheet['file'], prompt)
            answer = parse_answer(text, len(cells))
            log(f'{sheet["file"]}: {len(answer)}/{len(cells)} cells answered ({time.time() - t0:.1f}s)')
        for c in cells:
            h = c['hash']
            prev = dict(old.get(h, {}))
            if prev.get('source') == 'manual' and prev.get('class') in CLASSES:
                entries[h] = prev
                tally['manual'] += 1
                continue
            if c['cell'] in answer:
                cls, src = answer[c['cell']], 'vlm'
            else:
                cls, src = heuristic_class(c['stats']), 'heuristic'
            tally[src] += 1
            prev.update({'class': cls, 'source': src})
            entries[h] = prev
    # Keep manual entries for hashes not in this dump (rules accumulate across dumps of other scenes),
    # and keep earlier automatic ones too: a scene not dumped this time is not evidence against them.
    for h, e in old.items():
        entries.setdefault(h, e)
    text = dump_rules(entries, {'game': GAME, 'classifier': backend_meta})
    atomic_write(out, text.encode())
    log(f'wrote {out}: {len(entries)} textures ({tally["vlm"]} vlm, {tally["heuristic"]} heuristic, '
        f'{tally["manual"]} manual kept)')
    return entries


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('sheets_dir', type=Path)
    ap.add_argument('--out', type=Path, default=DEFAULT_OUT)
    ap.add_argument('--backend', choices=('mlx', 'heuristic'), default='mlx')
    ap.add_argument('--model', default=DEFAULT_MODEL)
    ap.add_argument('--max-tokens', type=int, default=400)
    a = ap.parse_args(argv)
    if a.backend == 'mlx':
        responder = mlx_responder(a.model, a.max_tokens)
        meta = {'backend': 'mlx', 'model': a.model}
    else:
        responder, meta = None, {'backend': 'heuristic'}
    classify(a.sheets_dir, a.out, responder, meta)


if __name__ == '__main__':
    main()
