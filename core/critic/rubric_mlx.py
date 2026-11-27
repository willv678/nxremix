#!/usr/bin/env python3
"""Optional local VLM critic: score [stock, candidate] against a plain-text art-direction rubric.

  rubric_mlx.py <stock.png> <candidate.png> [--rubric FILE] [--model ID_OR_DIR]
                [--metrics compare.json] [--json out.json] [--pass-score 7] [--min-criterion 4]
                [--images sidebyside|two] [--max-side 1792]

This is advisory. compare.py is the deterministic gate; this script adds a judgment the numbers
cannot make (warped faces, neon skin, wrong mood). It runs a local mlx-vlm model at temperature 0
on Apple Silicon. No API calls.

It never downloads weights. If mlx-vlm is not installed, or the model is not already in the Hugging
Face cache (or a local folder), it prints what is missing and how to get it, writes a JSON with
status "unavailable", and exits 3, so a pipeline can treat the critic as skipped rather than failed.

Rubric format: lines starting with "-" are criteria scored 0..10; "#" lines are comments; other
lines are context passed to the model. See rubric_default.txt and
recipes/fire-emblem-three-houses/critic_rubric.txt.

Exit status: 0 PASS, 1 FAIL, 2 bad input, 3 critic unavailable (skipped), 4 model answer unreadable.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
from pathlib import Path
from typing import Callable

from PIL import Image, ImageDraw, ImageFont

TOOL = 'nxremix-critic-rubric'
VERSION = 1
HERE = Path(__file__).resolve().parent
DEFAULT_MODEL = 'mlx-community/Qwen2.5-VL-7B-Instruct-4bit'
DEFAULT_RUBRIC = HERE / 'rubric_default.txt'

# responder(images, prompt) -> model text
Responder = Callable[[list[Path], str], str]


class Unavailable(Exception):
    pass


# ---------------------------------------------------------------- rubric

def parse_rubric(text: str) -> tuple[str, list[str]]:
    """(context, criteria)."""
    ctx, crit = [], []
    for line in text.splitlines():
        s = line.strip()
        if s.startswith('#'):
            continue
        m = re.match(r'^(?:[-*]|\d+[.)])\s+(.*)$', s)
        if m:
            crit.append(m.group(1).strip())
        else:
            ctx.append(line.rstrip())
    return '\n'.join(ctx).strip(), crit


def build_prompt(context: str, criteria: list[str], layout: str, metrics: dict | None) -> str:
    where = ('The image shows two frames side by side: LEFT is STOCK (the original), RIGHT is CANDIDATE '
             '(the remaster).' if layout == 'sidebyside' else
             'The first image is STOCK (the original), the second is CANDIDATE (the remaster).')
    lines = [where, '', context, '', 'Score the CANDIDATE against STOCK on each criterion from 0 (bad) to 10 '
             '(excellent; for "unchanged" criteria, 10 means no visible problem):']
    lines += [f'{i}. {c}' for i, c in enumerate(criteria, 1)]
    if metrics:
        lines += ['', 'Measured facts from a pixel comparison (trust these numbers):', metrics_brief(metrics)]
    lines += ['', 'Answer with JSON only, no other text, in exactly this form:',
              '{"scores": [{"id": 1, "score": 7, "note": "short reason"}, ...], "overall": 7, '
              '"summary": "one sentence"}']
    return '\n'.join(lines)


def metrics_brief(m: dict) -> str:
    t, w3, ui = m['tone'], m['scene_3d'], m['ui']
    out = [f"- 3D region mean luma change {w3['mean_luma_delta']:+.1f} levels; pure black "
           f"{t['stock']['crush_pct']:.2f}% -> {t['candidate']['crush_pct']:.2f}%; pure white "
           f"{t['stock']['clip_pct']:.2f}% -> {t['candidate']['clip_pct']:.2f}%."]
    if ui['pixels']:
        out.append(f"- UI pixels changed: {ui['changed_pixels']} (max channel diff {ui['max_diff']}).")
    if m['detail'].get('hf_ratio') is not None:
        out.append(f"- Fine-detail energy ratio candidate/stock: {m['detail']['hf_ratio']:.2f}.")
    return '\n'.join(out)


# ---------------------------------------------------------------- answer

def parse_answer(text: str, n: int) -> dict | None:
    """{'scores': {id: (score, note)}, 'overall': float|None, 'summary': str} or None."""
    t = text.strip()
    t = re.sub(r'^```(?:json)?\s*|\s*```$', '', t)
    scores: dict[int, tuple[float, str]] = {}
    overall, summary = None, ''
    i, j = t.find('{'), t.rfind('}')
    doc = None
    if i >= 0 and j > i:
        try:
            doc = json.loads(t[i:j + 1])
        except json.JSONDecodeError:
            doc = None
    if isinstance(doc, dict):
        for e in doc.get('scores') or []:
            try:
                k, s = int(e['id']), float(e['score'])
            except (KeyError, TypeError, ValueError):
                continue
            if 1 <= k <= n:
                scores.setdefault(k, (min(10.0, max(0.0, s)), str(e.get('note', ''))))
        try:
            overall = min(10.0, max(0.0, float(doc['overall'])))
        except (KeyError, TypeError, ValueError):
            overall = None
        summary = str(doc.get('summary', ''))
    if not scores:  # loose "1: 7" / "1. score 7/10" lines
        for m in re.finditer(r'(?m)^[ \t]*(\d{1,2})[ \t]*[:.)-][ \t]*(?:score[ \t]*[:=]?[ \t]*)?(\d{1,2}(?:\.\d+)?)[ \t]*(?:/[ \t]*10)?(.*)$', t):
            k = int(m.group(1))
            if 1 <= k <= n:
                scores.setdefault(k, (min(10.0, float(m.group(2))), m.group(3).strip(' -:')))
    if not scores:
        return None
    return {'scores': scores, 'overall': overall, 'summary': summary}


# ---------------------------------------------------------------- images

def side_by_side(stock: Path, cand: Path, max_side: int) -> Image.Image:
    with Image.open(stock) as x, Image.open(cand) as y:
        a, b = x.convert('RGB'), y.convert('RGB')
    h = min(a.height, b.height, max_side * 9 // 32)
    a = a.resize((round(a.width * h / a.height), h), Image.LANCZOS)
    b = b.resize((round(b.width * h / b.height), h), Image.LANCZOS)
    bar = 28
    im = Image.new('RGB', (a.width + b.width + 8, h + bar), (0, 0, 0))
    im.paste(a, (0, bar)); im.paste(b, (a.width + 8, bar))
    d = ImageDraw.Draw(im)
    try:
        f = ImageFont.load_default(size=20)
    except TypeError:
        f = ImageFont.load_default()
    d.text((8, 4), 'STOCK', fill=(255, 255, 255), font=f)
    d.text((a.width + 16, 4), 'CANDIDATE', fill=(255, 255, 255), font=f)
    return im


# ---------------------------------------------------------------- model

def resolve_weights(model: str) -> Path:
    """Local folder for `model` without touching the network, or raise Unavailable."""
    p = Path(model).expanduser()
    if p.is_dir():
        return p
    try:
        from huggingface_hub import snapshot_download
    except ImportError as e:
        raise Unavailable('huggingface_hub is not installed (it comes with mlx-vlm)') from e
    try:
        return Path(snapshot_download(model, local_files_only=True))
    except Exception as e:  # LocalEntryNotFoundError and friends
        raise Unavailable(
            f'model {model} is not in the local Hugging Face cache. This script never downloads '
            f'weights. To fetch them once (several GB), run:\n    huggingface-cli download {model}\n'
            f'or pass --model <local folder>') from e


def mlx_responder(model: str, max_tokens: int) -> Responder:
    try:
        import mlx_vlm  # noqa: F401
    except ImportError as e:
        raise Unavailable('mlx-vlm is not installed. Install it into the venv with:\n'
                          '    pip install mlx-vlm\n(Apple Silicon only)') from e
    path = resolve_weights(model)
    os.environ['HF_HUB_OFFLINE'] = '1'  # belt and braces: no network from here on
    from mlx_vlm import generate, load
    from mlx_vlm.prompt_utils import apply_chat_template
    print(f'rubric: loading {path}', file=sys.stderr)
    mdl, proc = load(str(path))

    def respond(images: list[Path], prompt: str) -> str:
        formatted = apply_chat_template(proc, mdl.config, prompt, num_images=len(images))
        r = generate(mdl, proc, formatted, image=[str(i) for i in images], max_tokens=max_tokens,
                     temperature=0.0, verbose=False)
        return r if isinstance(r, str) else getattr(r, 'text', str(r))
    return respond


# ---------------------------------------------------------------- driver

def score(stock: Path, cand: Path, rubric_text: str, respond: Responder, *, layout: str = 'sidebyside',
          max_side: int = 1792, metrics: dict | None = None, pass_score: float = 7.0,
          min_criterion: float = 4.0) -> dict:
    context, criteria = parse_rubric(rubric_text)
    if not criteria:
        raise ValueError('rubric has no "-" criteria lines')
    prompt = build_prompt(context, criteria, layout, metrics)
    if layout == 'sidebyside':
        with tempfile.TemporaryDirectory(prefix='nxr_critic_') as tmp:
            img = Path(tmp) / 'critic_pair.png'
            side_by_side(stock, cand, max_side).save(img)
            raw = respond([img], prompt)
    else:
        raw = respond([stock, cand], prompt)
    parsed = parse_answer(raw, len(criteria))
    out = {'status': 'unparsed', 'raw': raw, 'pass_score': pass_score, 'min_criterion': min_criterion,
           'criteria': [{'id': i, 'text': c, 'score': None, 'note': ''} for i, c in enumerate(criteria, 1)],
           'overall': None, 'summary': '', 'verdict': None, 'reasons': []}
    if parsed is None:
        return out
    for c in out['criteria']:
        if c['id'] in parsed['scores']:
            c['score'], c['note'] = parsed['scores'][c['id']]
    got = [c['score'] for c in out['criteria'] if c['score'] is not None]
    overall = parsed['overall'] if parsed['overall'] is not None else sum(got) / len(got)
    reasons = []
    if overall < pass_score:
        reasons.append(f'overall {overall:.1f} < {pass_score}')
    for c in out['criteria']:
        if c['score'] is not None and c['score'] < min_criterion:
            reasons.append(f"criterion {c['id']} scored {c['score']:.0f} < {min_criterion}: {c['text']}")
    missing = [c['id'] for c in out['criteria'] if c['score'] is None]
    if missing:
        reasons.append(f'model skipped criteria {missing}')
    out.update(status='scored', overall=round(overall, 3), summary=parsed['summary'],
               verdict='FAIL' if reasons else 'PASS', reasons=reasons)
    return out


def main(argv: list[str] | None = None, responder: Responder | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('stock'); ap.add_argument('candidate')
    ap.add_argument('--rubric', default=str(DEFAULT_RUBRIC))
    ap.add_argument('--model', default=DEFAULT_MODEL, help='Hugging Face id (must be cached) or local folder')
    ap.add_argument('--metrics', help="compare.py JSON; its numbers are given to the model as facts")
    ap.add_argument('--json', help='write the result here instead of stdout')
    ap.add_argument('--pass-score', type=float, default=7.0)
    ap.add_argument('--min-criterion', type=float, default=4.0)
    ap.add_argument('--images', choices=('sidebyside', 'two'), default='sidebyside',
                    help='one labeled composite (works with any VLM) or two separate images')
    ap.add_argument('--max-side', type=int, default=1792, help='composite width cap, to bound tokens')
    ap.add_argument('--max-tokens', type=int, default=600)
    a = ap.parse_args(argv)

    base = {'tool': TOOL, 'version': VERSION, 'model': a.model, 'rubric': Path(a.rubric).name,
            'stock': Path(a.stock).name, 'candidate': Path(a.candidate).name}

    def emit(d: dict) -> None:
        text = json.dumps({**base, **d}, indent=2, sort_keys=True) + '\n'
        Path(a.json).write_text(text) if a.json else sys.stdout.write(text)

    try:
        rubric_text = Path(a.rubric).read_text()
        metrics = json.loads(Path(a.metrics).read_text()) if a.metrics else None
        for p in (a.stock, a.candidate):
            if not Path(p).is_file():
                raise OSError(f'no such image: {p}')
    except (OSError, json.JSONDecodeError) as e:
        print(f'rubric: {e}', file=sys.stderr)
        return 2
    try:
        respond = responder or mlx_responder(a.model, a.max_tokens)
    except Unavailable as e:
        print(f'rubric: critic unavailable, skipping.\n{e}', file=sys.stderr)
        emit({'status': 'unavailable', 'reason': str(e), 'verdict': None})
        return 3
    try:
        r = score(Path(a.stock), Path(a.candidate), rubric_text, respond, layout=a.images,
                  max_side=a.max_side, metrics=metrics, pass_score=a.pass_score,
                  min_criterion=a.min_criterion)
    except ValueError as e:
        print(f'rubric: {e}', file=sys.stderr)
        return 2
    emit(r)
    if r['status'] != 'scored':
        print('rubric: could not read scores from the model answer (see "raw")', file=sys.stderr)
        return 4
    print(f"rubric: {r['verdict']} overall {r['overall']}" + ''.join(f'\n  {x}' for x in r['reasons']),
          file=sys.stderr)
    return 0 if r['verdict'] == 'PASS' else 1


if __name__ == '__main__':
    sys.exit(main())
