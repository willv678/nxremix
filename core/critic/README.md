# core/critic: visual regression and admission gate

Offline tools that judge a candidate frame against a stock frame after a shader or texture
change. They never launch a game; they read two PNGs that Track 1 captured with
`tools/nxr.py shot` under `DM_DETCLOCK`, so the two frames show the same moment.

There are two layers:

1. `compare.py`: the gate. Deterministic pixel metrics and a pass/fail verdict. The same
   inputs always give the same JSON bytes and the same sheet PNG.
2. `rubric_mlx.py`: advice. An optional local vision model scores the pair against a
   plain-text art-direction rubric. It is not deterministic across model versions, so
   it never overrides the gate.

Both need numpy and Pillow (the work folder's venv). Run them with `-I`. Write their outputs to
the work folder, never to this repo: the sheet contains game pixels.

## compare.py

```
V=~/games/FE3H-nxnative/010055D009F78000-work/nxremix/venv/bin/python
$V -I core/critic/compare.py stock.png candidate.png \
    --mask recipes/fire-emblem-three-houses/ui_masks.json --scene classroom_dialogue \
    --strict-ui --json metrics.json --sheet compare.png
```

Exit status: 0 pass, 1 fail, 2 bad input. The verdict and its reasons also go to stderr.

### Regions

The mask file lists UI boxes. Pixels inside a box are the UI region; everything else is the
3D region. Tone and detail metrics use only the 3D region, so black text and white dialogue
panels do not count as crushed shadows or clipped highlights.

Boxes are in normalized units (fractions of width and height) so one file serves 1080p and 4K.
Pixel units work too (`"units": "px"` with `"ref_size": [w, h]`). Boxes round outward, so they
never shrink. A file holds several scenes, because the HUD differs between dialogue,
the battle map and menus. Pick one with `--scene`, or rely on `default_scene`.

The FE3H boxes in `recipes/fire-emblem-three-houses/ui_masks.json` were estimated from the
README classroom frame and are marked `"verified": false`. Check them against a real capture
before you rely on the strict gate: run compare on two identical captures with `--sheet`, then
look at the cyan outlines.

### Metrics (JSON)

| Key | Meaning |
| --- | --- |
| `identical` | every pixel equal |
| `ui.max_diff`, `ui.mean_diff`, `ui.changed_pixels`, `ui.changed_bbox` | largest channel difference in any UI pixel, its mean, how many pixels changed and where; per box in `ui.boxes` |
| `scene_3d.mean_diff`, `rms`, `psnr_db`, `changed_pct`, `mean_luma_delta` | how much the 3D region moved. `psnr_db` is null when the frames are identical |
| `tone.{stock,candidate}.crush_pct` | % of 3D pixels that are pure black (all channels 0) |
| `tone.{stock,candidate}.clip_pct` | % of 3D pixels that are pure white (all channels 255) |
| `tone.{stock,candidate}.channel_clip_pct` | % with any channel at 255 (saturated highlights that shift hue) |
| `tone.{stock,candidate}.p01..p99`, `mean_luma` | luma percentiles (Rec.709 weights on 8-bit sRGB values) |
| `tone.delta` | candidate minus stock for each of the above |
| `tone.hist_emd_levels` | histogram shift: earth mover's distance between the two luma histograms, in luma levels |
| `tone.hist16_pct` | both histograms in 16 bins, as % |
| `detail.hf_ratio` | candidate / stock high-frequency energy (mean squared Laplacian of luma, UI box edges excluded). Below 1 means softer, above 1 sharper or noisier |
| `gate.verdict`, `gate.reasons` | PASS or FAIL and why |
| `crops` | the windows shown on the sheet (only with `--sheet`) |

Inputs are recorded by file name and SHA-256, never by full path.

### Gates

- `--strict-ui`: FAIL if any UI pixel differs by more than `--ui-tol` (default 0) in any channel.
  A one-level tint on one pixel fails. Use it for every shader change that should sit before
  the UI (tonemap, AO, lighting).
- `--max-crush-increase PP`, `--max-clip-increase PP`: FAIL if pure-black or pure-white 3D pixels
  rise by more than PP percentage points.
- `--min-hf-ratio R`: FAIL if the candidate loses fine detail below R times stock.

- `--max-black-lift N` (always on, default 12): FAIL as washed out if the darkest tones (1st luma percentile of the 3D
  region) rise by more than N levels. Raise it only for a scene that is meant to be foggier. A pass says the frame has no
  veil, not that it looks good.

The crush, clip and detail gates are off by default. A grade is supposed to change contrast, so
pick limits per recipe.

### Different resolutions

With a 1080p stock and a 4K candidate, metrics are computed at 1080p after an area-average
downscale of the 4K frame. The JSON records `compared_at` and `resampled`. UI text resampled
from 4K is never byte-identical to 1080p, so for resolution changes, gate the UI with a
tolerance (`--ui-tol 8` or so) or compare 4K stock against 4K candidate. With `--strict-ui` at
tolerance 0, the JSON adds a note to that effect.

### The sheet

- Top: both frames side by side. UI boxes are outlined in cyan, or in red if they changed.
  Crop windows are numbered in yellow.
- Middle: 1:1 crops, stock on the left and candidate on the right of each pair, at the larger
  frame's pixel size. A smaller frame is pixel-replicated, not smoothed. The crops are chosen
  in this order: `--crop X,Y` or the scene's `crops`, then the largest UI change, then the
  biggest 3D differences (squared, so a small hard glitch beats a broad gentle grade), then
  the most detailed areas. A tiny UI change gets a red ring.
- Bottom: a heatmap over the dimmed stock frame. It is downscaled by block maximum, so a
  single changed pixel still shows. Next to it are the verdict and the key numbers. Full heat
  is the 99th percentile of changed pixels by default (`--heat-scale` fixes it), so a
  frame-wide grade reads as a mid tone and a glitch reads as hot.

## rubric_mlx.py

```
$V -I core/critic/rubric_mlx.py stock.png candidate.png \
    --rubric recipes/fire-emblem-three-houses/critic_rubric.txt --metrics metrics.json --json critic.json
```

It runs a local mlx-vlm model (default `mlx-community/Qwen2.5-VL-7B-Instruct-4bit`, the same one
`core/assets/classify_mlx.py` uses) at temperature 0. It sends one labeled side-by-side
image by default, which works with any VLM; `--images two` sends two separate images. With
`--metrics`, the compare.py numbers go into the prompt as facts.

It never downloads weights. It loads only a local folder or a model that is already in the
Hugging Face cache, and it sets `HF_HUB_OFFLINE=1` before loading. If mlx-vlm or the weights
are missing, it prints how to get them, writes `"status": "unavailable"`, and exits 3. A
pipeline should treat 3 as "critic skipped". To set it up once:

```
$V -m pip install mlx-vlm
huggingface-cli download mlx-community/Qwen2.5-VL-7B-Instruct-4bit   # about 5 GB
```

Rubric format: lines starting with `-` are criteria, scored 0 to 10. Lines starting with `#`
are comments. Any other line is context for the model. The result is PASS when the overall
score is at least `--pass-score` (7) and no criterion falls below `--min-criterion` (4).

Exit status: 0 pass, 1 fail, 2 bad input, 3 unavailable, 4 unreadable model answer.

## Tests

```
$V -I -m unittest discover -s core/critic/tests -v
```

All frames are drawn procedurally in the tests. The tests cover:

- a one-level tint on a single UI pixel, a corner pixel of a box and a whole-UI tint all fail
  `--strict-ui`;
- 3D-only contrast and warm-lighting changes pass it;
- crush, clip, histogram shift and detail ratio move the right way;
- byte-identical JSON and sheet across runs;
- 4K vs 1080p handling, mask units and the FE3H mask file;
- the rubric critic with a fake model, plus its clean skip when mlx-vlm or the weights are
  missing.

No weights, network or game files are needed.

## How Track 1 uses it

After each shader or texture change:

1. Capture stock and candidate at the same bookmark and `DM_DETCLOCK` step.
2. Run `compare.py --strict-ui` with the scene's mask and keep the JSON next to the shots.
   On FAIL, stop: the change leaked into the UI or broke a tone limit.
3. Optionally run `rubric_mlx.py` on a PASS for an art-direction score.
4. Open the sheet when a human look is needed.
