# Project site: builder, page and handoff (2026-11-28)

Offline work on branch `worktree-showcase-site`. The game was never started. Nothing under `recipes/` and not
`MORNING_BRIEF.md` was edited. No game-derived file is in the repository; the built site is in `/tmp/nxremix_site_dist`.

## What there is

| file | what |
|---|---|
| `tools/build_site.py` | Reads the page in `site/` and the artifacts named in `site/inputs.json`, writes one deployable folder. Standard library only at its core. |
| `site/index.html`, `site.css`, `site.js` | The page. No framework, no CDN, no web font. CSS, JS and data are inlined into one `index.html` at build time. |
| `site/content.json` | The words behind the interactive parts: what each pass does, the phases, the pipeline stages. |
| `site/inputs.json` | Which artifacts to read: paths with `{work}` and `{repo}`, hashes and labels. No game data. |
| `tools/tests/test_build_site.py` | 18 tests on synthetic inputs. No game file, no network. |

## Build it

```
~/dev/nx-remix/core/assets/.venv/bin/python -I tools/build_site.py --out /tmp/nxremix_site_dist
python3 -m http.server -d /tmp/nxremix_site_dist 8765      # then http://127.0.0.1:8765
```

The assets venv of the main checkout has Pillow, numpy and `texture2ddecoder`, so every section is built (about 20 s).
With plain `python3` the builder still runs: it copies the showcase, parses the benchmarks and profiles, and lists the
sections it had to skip (HUD crops, texture tiles) in `<out>/build.json`. `--no-images` forces that. `--full` also
copies the 4K frames. `--showcase DIR` and `--video DIR` override the inputs file. The builder refuses an output
folder inside this repository.

Output: `index.html` (112 KB), `img/` (33 MB), `video/` (17 MB), `build.json` (inputs used, files with sizes, what
was skipped and why). Two builds from the same inputs give the same `index.html` byte for byte.

## What the page shows and where each number comes from

| section | source | how |
|---|---|---|
| Hero wipe, stills | `<work>/report/morning_showcase` (written by `tools/showcase.py`) | Its `index.html` is parsed for scenes, labels, notes, crops and the metric strip; the 2560-wide JPEGs are copied as they are, crop PNGs become JPEGs. Five scenes, each against stock 1080p and against Phase 4. |
| Hero wipe, motion | a `video_showcase.py` output folder (`manifest.json`) | Clip pairs are attached to the scene of the same name. Two `<video>` elements on one clock: the remastered side leads, the other is re-seeked when it is more than half a frame off. Play / pause, 0.5x. |
| Frame budget chart | `MORNING_BRIEF.md`, `docs/phase4.md`, `docs/phase3.md` | The Markdown benchmark tables are parsed (`scene | Phase N, SIZE` and the Phase 3 tier table). 32 points read, 25 after duplicates are merged; the first file listed wins. |
| Pass split of a bar, flame chart | host logs with `DM_NVN_GPUPROF` lines in `<work>/runs/*/log.txt` | Each encoder of a profiled frame is tagged by structure (most colour targets = G-buffer, the long run of small passes = exposure and bloom chain, the full-size pass after it = composite, everything after = UI). |
| Composite split (Phase 4) | the same scene run without bloom and without GTAO | Cost of an effect = composite of the base run minus composite of the run without it. |
| HUD proof strip | stock and Phase 5 capture bursts, `recipes/.../ui_masks.json` (`explore_hud`) | Recounted at build time, not copied from a report: see below. |
| Material tiles | `<work>/texdump_*/<hash>.png` and `<work>/pbr-cache-p5/<hash>_*.ktx2` | Decoded with `core/assets/ktx2.py`; the height tile is the normal map's alpha. |
| Pipeline, Switch 2 | `docs/phase5.md`, the platform worktree's `docs/architecture.md`, `docs/switch2_fortunes_weave_blueprint.md` | Written by hand into the page and `content.json`. |

Checks against the documents, from the real build:

- The classifier reproduces `docs/phase5.md` section 1 from the raw log of `p5_prof_cathedral`: composite 17.6 ms,
  G-buffer 4.6 ms; composite without bloom 9.3 ms and without GTAO 10.6 ms, so bloom 8.3 and GTAO 7.0.
- The HUD recount gives **0 of 368,401 pixels, maximum difference 0, on all five scenes** (Stable, Marketplace,
  Greenhouse, Officers Academy, Cathedral), the same total and the same result as the morning brief. The builder
  searches each pair of bursts for the frames at the same minimap phase and stops at the first pair at zero.
- Served over HTTP, the page recounts the lossless crops again in the browser (canvas) and reported 0 of 368,401.

## What is estimated or missing, and how the page says so

- **Per-pass profiles exist only at 4K**: Phase 4 in the Cathedral, Phase 5 in all five scenes. A bar with no profile
  of its own (every 1440p and 1800p bar, Phase 4 outside the Cathedral) borrows the shares of the nearest profile of
  the same phase, is drawn hatched, and its detail panel says "Estimated split" and names the run. Passes do not all
  scale alike with size, so those splits are a guide. The bar heights are always the measured medians.
- **Phase 3 has no profile at all** (the profiler came in Phase 5). Its bars are plain grey totals.
- **Phase 6 has no frame time.** Nothing of it has run in the game. The chart shows a dashed "staged" box; selecting
  it explains the half-size temporal GTAO and bounce-light plan and says it is a plan.
- The Phase 5 profiles of the Cathedral, Marketplace and Stable are from shader set `p5d` (runs `p5v5_*`), one step
  before the final set; the Academy and Greenhouse are from `p5e`, the final one. The final runs (`p5F_*`) were not
  profiled. The page states the set under each.
- Each profile is the median over the profiled frames at the arrival camera, which is 1 or 2 frames a run (one frame
  in 300 is profiled and the scene is reached late).
- The pass called "Lighting" sums the full-size passes of at most 2 draws between the G-buffer and the bloom chain
  (6.2 ms in the Cathedral); `docs/phase5.md` quotes 5.5 ms for the world lighting draw alone.

## The motion clip

There was no video showcase in the work folder, so one was encoded for the build with the sky worktree's tool, from
existing capture bursts (ffmpeg only, no game):

```
python3 -I ~/dev/nx-remix-sky/tools/video_showcase.py --before "<work>/runs/w2_A_stable/shots/stable_b*.png" \
    --after "<work>/runs/p5F_stable/shots/stable_b*.png" --out <work>/report/site_video --name Stable \
    --fps 6 --height 1440 --before-label "stock 1080p" --after-label "Phase 5, 4K"
```

It is 12 frames at 6 fps, 16 MB for the pair. It proves the motion path end to end, and it is not a good clip: the two
bursts were not captured with the same frame step as far as I could tell, so do not read motion differences into it.
A real capture pair at 30 or 60 fps, encoded with `--crf 23` or so, should replace it; the builder picks up any
folder listed under `videos` in `site/inputs.json`.

## Checked in a browser

Headless Chrome, desktop (1440 wide) and a true 390-wide viewport (through an iframe: Chrome's own window will not go
narrower than about 500). Screenshots of both were read section by section.

- No horizontal overflow at 390: the document's scroll width is 390 and no element outside a scroll container passes
  the right edge. The flame chart, the HUD strip and the benchmark table scroll inside their own boxes.
- Fixed after looking: transport buttons showing in still mode, headings wrapping too early, frame-budget labels
  hidden behind bars, the Phase 6 box not drawn, pipeline arrowheads, truncated pipeline captions.
- Driven by script: wipe by arrow keys, Home and End; still to motion; play, 0.5x and pause; scene and pair
  switches; a chart segment by Enter; the staged box; a flame-chart box; a pipeline stage; material tabs.
- Video sync in real time: both sides play, 0 to 30 ms apart (half a frame at 6 fps is 83 ms), and pause puts both
  on the same frame centre. Video seeking needs a server with HTTP Range support; `python3 -m http.server` has none
  and the clip stutters there. Any real static host is fine.
- Light and dark themes both render (the page follows the system setting).
- Not checked: Safari and Firefox, a real phone, a screen reader. The sliders, chart segments and pipeline stages are
  focusable and labelled, and the chart has a table view, but nobody has listened to it.

## Tests

```
python3 -m unittest discover -s tools/tests -p "test_build_site.py"     # 18 tests; 3 skipped without Pillow
```

They cover the profile parser and classifier on a synthetic log, the composite split, both table shapes, the showcase
parser, mask boxes in both units, the HUD pair search (with Pillow), a whole build (balanced tags, every `src` and
`href` local and present, data round trip, `build.json`), byte-identical rebuilds, the refusal to write in the repo,
the CLI, and that the page sources hold no URL. `test_showcase.py` in the same folder still needs numpy, as before.

## Before this goes public

- **The built site contains game frames, HUD crops and game textures.** The repository does not. Publishing the
  output is Will's decision; the stock texture tiles in particular are the game's own art and could be dropped by
  removing `textures` from `site/inputs.json`.
- Size: 52 MB, 17 of it the placeholder clip. Only the selected scene's pair loads at first; the rest load on demand.
- The page names nxnative but does not link anywhere; add the repository links once they are meant to be public.
- Nothing was pushed.

## The page on willvarner.me (added 2026-11-28)

The showcase now also lives in the portfolio, as a sub-page of the NXRemix project.

- Portfolio repo: `~/dev/calicocactus.github.io` (remote `willv678/portfolio`, Astro, deploys `main` from git).
- Branch: `feat/nxremix-fe3h`, in its own worktree `~/dev/portfolio-nxremix-fe3h` so the shared checkout on `main`
  was never switched or edited. One commit, `982b4e8`. Not pushed, not merged.
- **Route: `/nxremix/fe3h/`** (`src/pages/nxremix/fe3h.astro`). The project page `/nxremix/` links to it with a card
  after its status paragraph; `←` on the new page goes back to `/nxremix/`. It is not on the home shelf.

**The one command** that refreshes everything on that page, to run after a new capture session:

```
~/dev/nx-remix/core/assets/.venv/bin/python -I tools/build_site.py \
    --astro-assets ~/dev/portfolio-nxremix-fe3h/public/projects/nxremix/fe3h
cd ~/dev/portfolio-nxremix-fe3h && npm run build
```

It writes two things: web-sized media in that folder, and `src/data/nxremix-fe3h.json` beside it (found from the
`public/` in the path; `--astro-data` names another place). The page imports the JSON, so the frame times, the flame
chart, the HUD counts and the slider list all follow the sync. The folder is owned by the tool: files a previous
sync wrote and this one did not are deleted, anything else in it is left alone.

What a sync writes (5.6 MB today, 28 files):

| file | what | size rule |
|---|---|---|
| `<scene>.mp4` | one H.264 file with the two versions stacked, stock on top, 1440x810 each: the form the site's `CompareVideo` plays, so the sides cannot drift. A still is two frames. | a warning is printed over 1 MB |
| `<scene>.jpg` | the poster: stock left of the divider, remaster right of it | a warning over 300 KB |
| `hud-<scene>-<box>-{stock,after}.png` | lossless HUD crops for the scenes in `astro.gate_images` (the Stable) | small |

Before pointing it at Phase 6 captures, edit `site/inputs.json`:

- `showcase`: the new `tools/showcase.py` report. Scene names give the file names (`Stable: ...` becomes
  `stable.mp4`), so the same five names overwrite in place and the page needs no change. A new scene name needs a
  `<CompareVideo>` added to the page by hand.
- `gate.pairs`: the new candidate run folders. `profiles`: new `DM_NVN_GPUPROF` logs. The page's flame chart looks up
  the profile ids `p4-cathedral-4k` and `p5-cathedral-4k`; a Phase 6 profile gets the id `p6-cathedral-4k` and is
  shown by adding it to the `flame` list at the top of `fe3h.astro`.
- `astro.clips`: `false` today, so every slider is a still. Set it to `true` and a scene with a pair in a
  `videos` folder gets its clip instead (stacked the same way). Tried with the placeholder Stable burst: 12 frames,
  618 KB, plays in the component. It is off because that burst is not good footage.
- `astro.divider`: where each poster is split. It must equal the first number of that slider's `path` in
  `fe3h.astro` (the Stable's is 1.0: the slider opens on stock and wipes in).

Why the media is committed and not ignored: the site deploys by building `main` on GitHub, so an ignored folder would
publish a page with no pictures. What keeps the repo small is that nothing raw goes in: no capture PNG, no 4K frame,
1440-wide JPEG and MP4 only, inside the portfolio's own size budget.

What was added to the portfolio:

| file | what |
|---|---|
| `src/pages/nxremix/fe3h.astro` | the page: five sliders, the write-up, the tables |
| `src/components/FlameChart.astro` | SVG flame chart of one or more profiled frames on a shared time scale; pick a pass to read about it |
| `src/components/HudProof.astro` | the HUD crops, a recount in the visitor's browser, the five-scene table |
| `src/components/PageLink.astro` | a link card, registered for MDX in `[slug].astro` |
| `src/content/projects/nxremix.mdx` | one line: the card |

Checked: `npm run build` passes (10 pages). In headless Chrome through the preview server, at 1440 light and at an
emulated 390 phone in dark: no sideways scroll, no element past the right edge, all five videos load at 1440x1620,
the slider moves from the keyboard input, picking a pass in the flame chart swaps the note, and the HUD strip
recounted **0 of 368,401** in the browser. Both screenshots were read section by section; the two tables were
reshaped for the phone after that.

Left for Will:

- The `/nxremix/` write-up, its status line (`phase 1 in progress`) and its home-card blurb still describe Phase 1
  and mockups. Only the link card was added; rewriting his page was not asked for.
- The standalone build's stacked bar chart, pipeline diagram and material tiles were not ported. The flame chart and
  the timing table carry the performance story on the portfolio page.
- Not checked on that page: Safari, Firefox, a real phone, Lighthouse.
