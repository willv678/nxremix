#!/usr/bin/env python3
"""Repaint textures on this Mac, without an account or a quota: Stable Diffusion 1.5 with its tile control, which holds every shape in place.

  paint_local.py --get-model                 once: 2.7 GB (open licences, CreativeML OpenRAIL-M and OpenRAIL)
  paint_local.py <originals> <materials.json> <out> [--only KEY ..] [--strength .4] [--control 1] [--size 2] [--seed 1]

<originals> holds <key>.png (textogo.py export), materials.json {key: {"material": "what it really is", and if needed "strength", "control", "size", "seed"}}.
The result goes to <out>/<key>.png, ready for a pack: colours in the large and the see-through part are the original's.
Edges that repeat are found and go on repeating, so there is no seam. Strength: wood and plaster .35 to .4,
stone, rock and bark .45 to .5; from .55 cracks are added, at .75 planks turn to bark. Say what it is, not what it looks like ("rope border" became
a rope). Leave writing and fine patterns out.
Pictures already there are skipped, so a long run can be stopped and started again; --only paints them again.
Needs a Python with torch and diffusers (setup_venv.sh)."""
from __future__ import annotations
import argparse, hashlib, json, os, sys, time, urllib.request
from pathlib import Path

import numpy as np
from PIL import Image

MODEL = Path(os.environ.get('NXREMIX_MODELS', Path.home() / '.cache/nxremix/models')) / 'sd15-tile'
SD = 'https://huggingface.co/stable-diffusion-v1-5/stable-diffusion-v1-5/resolve/451f4fe16113bff5a5d2269ed5ad43b0592e9a14/'
FILES = {**{f: (SD + f, None) for f in ('unet/config.json', 'vae/config.json', 'text_encoder/config.json', 'tokenizer/vocab.json', 'tokenizer/merges.txt',
                                       'tokenizer/special_tokens_map.json', 'tokenizer/tokenizer_config.json', 'scheduler/scheduler_config.json')},
         'unet/diffusion_pytorch_model.fp16.safetensors': (SD + 'unet/diffusion_pytorch_model.fp16.safetensors', 'c83908253f9a64d08c25fc90874c9c8aef9a329ce1ca5fb909d73b0c83d1ea21'),
         'vae/diffusion_pytorch_model.fp16.safetensors': (SD + 'vae/diffusion_pytorch_model.fp16.safetensors', '4fbcf0ebe55a0984f5a5e00d8c4521d52359af7229bb4d81890039d2aa16dd7c'),
         'text_encoder/model.fp16.safetensors': (SD + 'text_encoder/model.fp16.safetensors', '77795e2023adcf39bc29a884661950380bd093cf0750a966d473d1718dc9ef4e'),
         'controlnet/config.json': ('https://huggingface.co/lllyasviel/control_v11f1e_sd15_tile/resolve/3f877705c37010b7221c3d10743307d6b5b6efac/config.json', None),
         'controlnet/tile.safetensors': ('https://huggingface.co/comfyanonymous/ControlNet-v1-1_fp16_safetensors/resolve/ab830a51c5c573a5b85bfdbaa3ae0ab7e1baf5f7/control_v11f1e_sd15_tile_fp16.safetensors',
                                         '2f31868eedb243a77932e3c63907a6ba0a2058b6d65b5c27b89ee1b7f618ea33')}
AVOID = 'cracked mud, blurry, smooth, plastic, cartoon, drawing, outlines, bevel, text, watermark, people, objects, frame, shadow, vignette'


def repeats(a: np.ndarray) -> tuple[bool, bool]:
    """Does the picture go on over its edges (down, across)? It does when the step from the last row to the first is one that
    also happens inside, where a plank ends or a compression block does."""
    a = a[..., :3].astype(np.float32)
    return tuple(bool(np.abs(b[0] - b[-1]).mean() < 1.5 * np.percentile(np.abs(np.diff(b, axis=0)).mean((1, 2)), 95) + .5) for b in (a, a.swapaxes(0, 1)))


def low(a: np.ndarray, r: int, wrap=(False, False)) -> np.ndarray:
    """A wide blur: box of 2r+1, twice"""
    for _ in range(2):
        for ax in (0, 1):
            mode = 'wrap' if wrap[ax] and r < a.shape[ax] else 'edge'
            p = [(0, 0)] * a.ndim
            p[ax] = (r + 1, r)
            c = np.cumsum(np.pad(a, p, mode=mode), ax, dtype=np.float64)
            n = a.shape[ax]
            a = (np.take(c, range(2 * r + 1, 2 * r + 1 + n), ax) - np.take(c, range(n), ax)) / (2 * r + 1)
    return a.astype(np.float32)


def fill(rgb: np.ndarray, alpha: np.ndarray) -> np.ndarray:
    """Colour for the see-through part, grown from its edge: a model that sees black there paints black rims."""
    a = rgb.astype(np.float32)
    have = (alpha > 127).astype(np.float32)[..., None]
    out, done = a * have, have > 0
    r = 2
    while not done.all() and r < max(a.shape[:2]):
        w = low(have, r)
        c = low(a * have, r) / np.maximum(w, 1e-6)
        new = ~done & (w > 1e-3)
        out = np.where(new, c, out)
        done = done | new
        r *= 2
    return out


def finish(new: np.ndarray, src: np.ndarray, k: int, wrap) -> np.ndarray:
    """The painted picture with the original's colours in the large"""
    up = np.asarray(Image.fromarray(src.clip(0, 255).astype(np.uint8)).resize((new.shape[1], new.shape[0]), Image.BICUBIC), np.float32)
    return (new + low(up - new, 6 * k, wrap)).clip(0, 255)


def get_model():
    """Fetch what is missing of the model. Every large file is checked against the one this was written with."""
    for name, (url, want) in FILES.items():
        p = MODEL / name
        if p.exists():
            continue
        p.parent.mkdir(parents=True, exist_ok=True)
        part, h = p.with_suffix('.part'), hashlib.sha256()
        print('fetching', name, flush=True)
        with urllib.request.urlopen(url) as r, open(part, 'wb') as f:
            while b := r.read(1 << 20):
                f.write(b)
                h.update(b)
        if want and h.hexdigest() != want:
            part.unlink()
            raise SystemExit(f'{name}: not the file expected')
        part.replace(p)


def same_colours(new: np.ndarray, old: np.ndarray) -> np.ndarray:
    """Light and dark from the painting, colour from the old picture (both 0 to 255): the model leaves small blue and purple specks."""
    w = np.array((.299, .587, .114), np.float32)
    return (old + ((new - old) @ w)[..., None]).clip(0, 255)


def places(n: int, win: int) -> list[int]:
    """Where windows start so that they cover n: side by side where that fits, else evenly overlapping. No thin strip is left over."""
    m = -(-n // win)
    return [0] if m == 1 else [round(i * (n - win) / (m - 1)) for i in range(m)]


def round_up(im: np.ndarray, wrap: bool, step: int = 64) -> np.ndarray:
    """Filled up to sizes the model can halve three times"""
    h, w = im.shape[:2]
    return np.pad(im, ((0, -h % step), (0, -w % step), (0, 0)), mode='wrap' if wrap else 'edge')


class Painter:
    """Works in windows of 512 x 512, the size the model learned. They lie side by side and move together at every step, over the
    edges too: no window's border stays in one place, and a picture that repeats goes on repeating. All at once, 1024 x 1024 needs
    some 16 times the memory, and a 32 GB Mac swapped for ten minutes without one step."""
    WIN = 64                                                                    # in the model's own units, 8 pixels each

    def __init__(self):
        import torch
        from diffusers import AutoencoderKL, ControlNetModel, UNet2DConditionModel
        from transformers import CLIPTextModel, CLIPTokenizer
        if not (MODEL / 'unet').exists():
            raise SystemExit(f'the painting model is not in {MODEL}: run paint_local.py --get-model')
        self.torch = torch
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import esrgan
        self.esrgan, self.net = esrgan, esrgan.load_model('x4plus', 'mps')[0]
        half = dict(torch_dtype=torch.float16, variant='fp16', use_safetensors=True)
        self.vae = AutoencoderKL.from_pretrained(MODEL / 'vae', torch_dtype=torch.float32, variant='fp16', use_safetensors=True).to('mps')
        self.text = CLIPTextModel.from_pretrained(MODEL / 'text_encoder', **half).to('mps')
        self.tok = CLIPTokenizer.from_pretrained(MODEL / 'tokenizer')
        self.unet = UNet2DConditionModel.from_pretrained(MODEL / 'unet', **half).to('mps')
        self.control = ControlNetModel.from_single_file(str(MODEL / 'controlnet/tile.safetensors'), config=str(MODEL / 'controlnet'), torch_dtype=torch.float16).to('mps')
        self.convs = [m for m in self.vae.modules() if isinstance(m, torch.nn.Conv2d)]

    def start(self, rgb: np.ndarray, k: int) -> np.ndarray:
        """What the painting begins with: the picture enlarged by Real-ESRGAN, 0 to 1. Enlarged plainly, the game's 4 x 4 compression
        blocks came out as tiny bricks; blurred against that, everything came out soft, because the tile control keeps blur too."""
        import texpack
        a = np.dstack([rgb / 255, np.ones(rgb.shape[:2])]).astype(np.float32)
        return texpack.upscale2(lambda x: self.esrgan.run_tiled(self.net, x, device='mps', tile=256), a, False, k)[..., :3].astype(np.float32)

    def words(self, texts):
        t = self.tok(texts, padding='max_length', max_length=77, truncation=True, return_tensors='pt').input_ids.to('mps')
        return self.text(t)[0]

    def noise(self, z, t, im, emb, control, guide, shift):
        """What the model takes for noise in z, window by window"""
        torch, W = self.torch, self.WIN
        dy, dx = shift
        z = torch.roll(z, (dy, dx), (2, 3))
        im = torch.roll(im, (dy * 8, dx * 8), (2, 3))
        out, count = torch.zeros_like(z), torch.zeros_like(z[:, :1])
        for y in places(z.shape[2], W):
            for x in places(z.shape[3], W):
                a, c = z[:, :, y:y + W, x:x + W].repeat(2, 1, 1, 1), im[:, :, y * 8:(y + W) * 8, x * 8:(x + W) * 8].repeat(2, 1, 1, 1)
                down, mid = self.control(a, t, encoder_hidden_states=emb, controlnet_cond=c, conditioning_scale=control, return_dict=False)
                e0, e1 = self.unet(a, t, encoder_hidden_states=emb, down_block_additional_residuals=down, mid_block_additional_residual=mid).sample.chunk(2)
                out[:, :, y:y + W, x:x + W] += e0 + guide * (e1 - e0)
                count[:, :, y:y + W, x:x + W] += 1
        return torch.roll(out / count, (-dy, -dx), (2, 3))

    def paint(self, rgb: np.ndarray, material: str, wrap: bool, k: int, strength: float, control: float, seed: int, steps: int = 30, guide: float = 6) -> np.ndarray:
        from diffusers import UniPCMultistepScheduler
        torch = self.torch
        for m in self.convs:                                                    # the picture's own converter sees the other side of a repeating one
            m.padding_mode = 'circular' if wrap else 'zeros'
            m._reversed_padding_repeated_twice = [p for p in reversed(m.padding) for _ in (0, 1)]
        h, w = rgb.shape[:2]
        im = self.start(rgb, k)
        H, W = im.shape[:2]
        im = round_up(im, wrap)
        rng, g = np.random.default_rng(seed), torch.Generator('cpu').manual_seed(seed)
        big = w * h * k * k > 1024 * 1024 * 1.1                                 # its memory grows with the square of the area: in overlapping parts
        self.vae.enable_tiling() if big else self.vae.disable_tiling()
        around = lambda v, n: torch.nn.functional.pad(v, (n,) * 4, mode='circular' if wrap else 'replicate') if big else v
        inside = lambda v, n: v[:, :, n:-n, n:-n] if big else v
        with torch.no_grad():
            x = torch.from_numpy(im).permute(2, 0, 1)[None].to('mps')
            emb = self.words([AVOID, f'photograph of {material}, seen straight on, flat even light, highly detailed surface, sharp focus'])
            z = inside(self.vae.encode(around(x * 2 - 1, 64)).latent_dist.mean, 8) * self.vae.config.scaling_factor
            sch = UniPCMultistepScheduler.from_pretrained(MODEL / 'scheduler')
            sch.set_timesteps(steps, device='mps')
            first = steps - max(1, round(steps * strength))
            sch.set_begin_index(first)
            z = sch.add_noise(z, torch.randn(z.shape, generator=g).to('mps'), sch.timesteps[first:first + 1])
            for t in sch.timesteps[first:]:
                shift = [int(v) for v in rng.integers(0, self.WIN, 2)]
                z = sch.step(self.noise(z.half(), t, x.half(), emb, control, guide, shift).float(), t, z).prev_sample
            x = inside(self.vae.decode(around(z, 8) / self.vae.config.scaling_factor).sample, 64)[0].permute(1, 2, 0).cpu().numpy()
        torch.mps.empty_cache()
        return same_colours(((x + 1) * 127.5).astype(np.float32), im * 255)[:H, :W]


def main() -> int:
    if sys.argv[1:] == ['--get-model']:
        get_model()
        return 0
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('originals', type=Path); ap.add_argument('materials', type=Path); ap.add_argument('out', type=Path)
    ap.add_argument('--only', nargs='+'); ap.add_argument('--strength', type=float, default=.4); ap.add_argument('--control', type=float, default=1.)
    ap.add_argument('--size', type=int, default=2); ap.add_argument('--seed', type=int, default=1)
    a = ap.parse_args()
    mats = json.loads(a.materials.read_text())
    a.out.mkdir(parents=True, exist_ok=True)
    p = Painter()
    for key, m in mats.items():
        if a.only and key not in a.only or not a.only and (a.out / f'{key}.png').exists():
            continue
        t, im = time.time(), Image.open(a.originals / f'{key}.png').convert('RGBA')
        px = np.asarray(im)
        src, k = fill(px[..., :3], px[..., 3]), m.get('size', a.size)
        wrap = repeats(src)
        new = finish(p.paint(src, m['material'], any(wrap), k, m.get('strength', a.strength), m.get('control', a.control), m.get('seed', a.seed)), src, k, wrap)
        alpha = np.asarray(im.getchannel('A').resize((im.width * k, im.height * k), Image.BICUBIC))
        Image.fromarray(np.dstack([new.astype(np.uint8), alpha])).save(a.out / f'{key}.part', 'PNG')
        (a.out / f'{key}.part').replace(a.out / f'{key}.png')
        print(f'{key}: {im.width * k}x{im.height * k}, repeats {wrap}, {time.time() - t:.0f} s', flush=True)
    return 0


if __name__ == '__main__': sys.exit(main())
