# Studio and offline replayer: handoff (2026-11-27)

Two offline tools, added on branch `worktree-studio-gui`. Neither starts the game, and neither writes to the
recipe, the app, nxnative's build folder or the real save folder.

- `tools/metal_replay/`: draws an NXRemix shader module on this Mac's GPU from a standalone Metal program, times
  the pass and writes the picture. A parameter test that cost a 3 to 5 minute boot takes about a second.
- `tools/studio/`: a local web page for a recipe's textures, shader values and reports.

## Launch

```
cd ~/dev/nx-remix-studio

# the replayer (the native tool builds itself on first use, about 1 s)
python3 tools/metal_replay/bench.py list
python3 tools/metal_replay/bench.py run composite --set phase5
python3 tools/metal_replay/bench.py params composite --set phase5
python3 tools/metal_replay/bench.py sweep composite --set phase5 --param ssr_strength=0,2 --param gtao_radius=0.06,0.2 --open
python3 tools/metal_replay/bench.py sweep sun_post --set phase4 --param bloom_threshold=0.5,0.9,1.3 --param haze_start=600,3000
python3 tools/metal_replay/bench.py sweep env_pbr --set phase5 --param pom_scale=0,0.015,0.05 --param stock=1 --size 4k

# on a real capture (read only): agx_hdr and sun_post
C=~/games/FE3H-nxnative/010055D009F78000-work/nxremix/captures
python3 tools/metal_replay/bench.py sweep agx_hdr --input-png $C/phase1/C1_4k_agx.png --param exposure=0.5,0.65,1.1 --size 1440p --open
python3 tools/metal_replay/bench.py sweep sun_post --set phase4 --input-png $C/phase1/C2_4k_agx_gtao_npr.png --param bloom_threshold=0.4 --input-depth plane --size 1440p
python3 tools/metal_replay/bench.py run agx_hdr --input-png $C/phase2/A_stock1080_stable.png --input-curve linear --json

# the studio
python3 tools/studio/server.py --open            # http://127.0.0.1:8765/

# tests (standard library only; the whole folder also passes under the work venv)
python3 -m unittest tools/tests/test_metal_replay.py tools/tests/test_studio.py tools/tests/test_studio_browser.py
```

A sweep writes `index.html` (the variants side by side with the timing table), `sheet_<size>.png`, `result.json`
and one PNG per variant and size. The default folder is `~/Library/Caches/nxremix/replay/<harness>`; `--out`
changes it, and a path inside the repository is refused. A sweep written to `<work>/studio/replay/<name>` is listed
on the studio's Showcase tab.

## The replayer

### What it measures

One draw of one fragment shader into an offscreen target, per size, in its own command buffer:
`MTLCommandBuffer.GPUEndTime - GPUStartTime`, in milliseconds. Each (variant, size) runs one warm-up frame and up to
six timed ones inside a 400 ms wall-clock budget (`--frames`, `--budget-ms`), so a run next to a live game is a few
short bursts. The table prints the minimum and the median. Another GPU job inflates the numbers: compare the minimum,
and trust the difference between two variants in one run more than an absolute value.

Measured on the M2 Pro with the Phase 5 recipe values and the synthetic inputs (minimum GPU ms):

| harness | 1440p | 1800p | 4K |
|---|---|---|---|
| `composite` (GTAO + sun_post + post_light + AgX) | 4.8 | 7.8 | 12.3 |
| `gtao` | 2.1 | 3.4 | 5.3 |
| `sun_post` | 1.2 | 2.0 | 3.3 |
| `env_pbr` (ground plane) | 1.2 | 1.7 | 2.3 |
| `env_light` | 0.30 | 0.46 | 0.67 |
| `agx_hdr` | 0.21 | 0.29 | 0.44 |

With the Phase 4 values `sun_post` alone is 19 ms at 4K (its full-size bloom taps), against 3.3 ms with Phase 5's:
the same direction as the live per-pass profile in `docs/phase5.md`, which is the authority for the real frame.

### What it does not measure

These are the modules in a stand-in shader on a synthetic scene, not the game's patched shaders on a game frame.

- The game's own work in the same pass (its bloom composite, its lighting loop, its material code) is not there.
- Cost that depends on content follows the test card, not a scene: how much of the frame is glossy (SSR), how much
  is within parallax range, how much sky there is. `env_light`'s harness is a made-up deferred pass around the
  module; its picture shows what the gains do, its time is only the module's own arithmetic.
- The compile options are Metal's defaults, not nxnative's build.

So: use it to compare two values of a parameter, to see what a define does, and to catch a shader that no longer
compiles. Confirm a result that matters with a live run and `DM_NVN_GPUPROF`.

### Parts

| file | what |
|---|---|
| `replay.m` | the native tool (Objective-C, Metal, ImageIO; `build.sh` compiles it with clang into `build/`, which git ignores). Subcommands `run`, `thumb`, `sheet`, `info`. Its header comment is the reference. |
| `harness/*.metal` | one small fragment shader per replayable module, calling the module the way the patcher's injected code does. |
| `harnesses.json` | per harness: the module files placed ahead of it, default inputs by texture slot, its own defines, the patchers whose recipe values apply, parameter aliases. |
| `tunables.py` | reads a module's guarded `#define`s (name, default, comment) and turns a recipe patch into the defines it ends up with (including `pom_scale`, `pom_steps`, `pom_lod` from `params`). Shared with the studio. |
| `bench.py` | `list`, `params`, `run`, `sweep`; builds the native tool when it is missing or older than `replay.m`. |

Fragment source = a prelude (`ReplayU` uniforms, `ReplayV` varyings) + `#define`s + the modules in order + the
harness. A source that mentions `REPLAY_W` is compiled per size with `REPLAY_W` / `REPLAY_H` defined (parallax needs
the target size). Each variant of a sweep is its own compile with its defines over the common ones.

Inputs, by fragment texture slot (`core/shaders/slots.json`: 1 depth, 2 normal, 3 roughness, 4 G-buffer; the
harnesses use 5 for the light-shaft buffer and 6 for the bloom texture):

- `--tex SLOT=synth:KIND`: `scene depth gbuf galbedo bloom shaft` come from one small ray-cast courtyard (ground with
  a polished aisle, pillars, crates, a wall, a low sun), made at the render size, so depth, normals, gloss, shadow
  and colour agree with each other; the shaft buffer carries the sun in its alpha the way `sun_relay` writes it.
  `albedo normal rough` are a tiling cobble material with height in the normal map's alpha.
- `--tex SLOT=path[,srgb][,depth][,mips]`: a PNG, an EXR or anything else ImageIO reads. 8-bit files load as RGBA8
  (never premultiplied), 16-bit and float files as RGBA16Float; `depth` makes a `Depth32Float` texture from the red
  channel. A finished game frame is display-referred, not the composite's HDR: it previews a look and times
  correctly, but it is not what the composite saw. Any output made from a game file is game-derived.

### Captured frames (`--input-png`)

`agx_hdr` and `sun_post` take a finished game frame as the scene. The four-variant 1440p sweep above takes 1.5 s
here; at 4K about 2.5 s (decoding and writing 4K PNGs is most of it). What happens to the frame:

- It is an 8-bit picture after the tonemap, so it is first taken back to scene-linear HDR: AgX is inverted per channel
  through a 256-entry table (`agxinv=E/S/P` in `replay.m`), with the look the frame was made with. That look is the
  recipe's `agx_hdr` values unless `--input-look EXPOSURE/SLOPE/POWER` says otherwise. Greys come back exactly (a
  frame replayed with its own look matches itself within 2 levels, tested); saturated colours are approximate, and
  whatever the frame clipped is gone.
- A stock capture went through the game's own curve, not AgX: use `--input-curve linear` (the sRGB-decoded picture is
  taken as the HDR). That is a look preview, not what the composite saw.
- A capture has no depth. `--input-depth none` (default) gives the 1x1 stand-in, so `sun_post` does bloom only,
  as the module does on a host without the depth switch. `plane` is a ground plane and sky as the synthetic camera
  sees them: it lets a haze value be seen at all, with a horizon band that the real scene does not have. A depth
  image of the frame can be given instead. For `sun_post` the frame also stands in for the light-shaft buffer.
- The HUD in the frame goes through the shader too. In the game the UI is drawn after the composite.
- With the Phase 5 values `sun_post` adds no bloom of its own (strength 0: the bloom is `bloom_bright` plus
  `post_light`), so sweep it on a capture with `--set phase4` or explicit `--define`s.

The frame is only read: the output folder may not be the capture's folder or anything under it.

`--json` on `list`, `params`, `run` and `sweep` prints the result as JSON and nothing else (per variant and size:
`gpu_ms` min / median / mean / max, the samples, the PNG path, a hash of its pixels, the defines; and `input` with
what was assumed about a capture). The studio calls the same function (`bench.replay`) in process.

`--geometry ground` (the `env_pbr` harness) draws a tiled plane through a pinhole camera (`--camera
height_cm,pitch_deg,tan_half_fov`, default 170, 10, 0.36397), so `gl_FragCoord.w` is 1 / view depth as in a
G-buffer pass.

Parameter names: the define itself (`NXR_SUN_HAZE_START`), any unambiguous tail of it (`haze_start`,
`gtao_radius`, `ssr_strength`, `pom_scale`), or an alias from `harnesses.json` (`sun_mult`, `exposure`,
`bloom_threshold`). `bench.py params <harness>` lists them.

Not covered: `char_npr` (it needs the game's ramp texture and character G-buffer; no harness), `bloom_warm`,
`shell_grass` (it has its own preview, `core/shaders/preview/grass_preview.m`).

### Adding a harness

Write `harness/<name>.metal` with `fragment float4 replay_fs(ReplayV in [[stage_in]], constant ReplayU& u
[[buffer(0)]], ...textures)`, add an entry to `harnesses.json`, run `python3 -m unittest
tools/tests/test_metal_replay.py`: the tests compile and draw every entry, with the module defaults and with the
recipe's Phase 4 and Phase 5 values.

## The studio

`python3 tools/studio/server.py [--port 8765] [--game NAME] [--work DIR] [--stage DIR] [--open]`. Python's
`http.server` and three static files; no package, nothing loaded from the network. It listens on 127.0.0.1, answers
only requests addressed to a local name, and takes changes only as JSON from its own page.

### Tabs

- **Textures.** Every texture in the rules or in a `texdump*` folder: thumbnail, class, hash, size. Filters by class
  (`ENV_PBR`, `ANIME_CHAR`, `UI_FONT`, `SKYBOX`, unclassified), `skip: true`, has PBR maps, staged, dump folder, and a
  search over hash, class and notes. The inspector shows the stock dump beside the albedo, normal, roughness and
  height maps of the selected `pbr-cache*` folder (KTX2 decoded by the GPU through `metal_replay thumb`), and has
  one-click re-classification, the `skip` switch, and `relief`, `normal_strength` and a note. `relief` is the
  per-texture depth control: it is what `build_pbr_cache.py` reads (it scales the height stored in the normal map's
  alpha). The "Unclassified (65)" button beside the search box shows the dumped textures that have no rule, in one
  click; `#tab=textures&class=UNCLASSIFIED` links to the same view.
- **Shaders.** A shader set's patches, each with sliders for the values the recipe sets and for the pinned ones
  (`exposure`, `sun_mult`, `haze_start`, `bloom_threshold`, `ssr_strength`, `pom_scale`, `rim_strength`); "every
  tunable" shows all of a module's defines with their comments. "Replay offline" draws the recipe's values and the
  edited ones through the replayer and shows both pictures with their GPU ms; for `agx_hdr` and `sun_post` the input
  can be any PNG under `<work>/captures` instead of the test card (as an AgX frame or a stock frame). "Export" writes
  a preset.
- **Showcase.** The strict HUD gate count, every critic JSON under `report/` by folder (verdict, HUD pixels changed,
  maximum difference, PSNR, detail ratio; a row opens its tone histogram, percentiles, HUD boxes and comparison
  sheet), the showcase galleries, per-pass GPU time parsed from runs made with `DM_NVN_GPUPROF`, kept replay sweeps,
  and the performance tables of `MORNING_BRIEF.md` and `docs/phase*.md`.

### What it writes

Everything goes to the stage folder, `<work>/studio` by default. A stage folder inside the repository, the app,
the build folder or the real save folder is refused.

| path | what |
|---|---|
| `texture_rules.edits.json` | the staged texture edits, by hash |
| `texture_rules.staged.yaml` | the recipe's rules with the edits applied; rebuilt from the recipe's current file on every change, so it cannot go stale |
| `texture_rules.staged.diff` | the same as a unified diff: `git apply <work>/studio/texture_rules.staged.diff` from the repository root |
| `presets/<name>/shader_patches.json`, `.diff`, `preset.json` | the recipe's patches with the slider values, the diff, and what changed |
| `thumbs/`, `replay/` | cached thumbnails and replay pictures (safe to delete) |

A texture edit changes only that texture's line (and moves the header's `counts:` by one each way on a class
change), sets `source: manual` so a classifier rerun keeps it, and disappears when it is set back to the recipe's
value. To use a preset:

```
git apply <work>/studio/presets/<name>/shader_patches.diff
python3 tools/nxremix.py apply --game fire-emblem-three-houses --shaders phase5
```

A slider writes to `params` where the patcher takes the value from there (`pom_scale`, `pom_steps`, `pom_lod`) and
to `defines` otherwise. Values are numbers or `floatN(...)` of numbers; anything else is refused.

### Parts

| file | what |
|---|---|
| `model.py` | all reading and writing: the line-preserving rules file, dumps and caches, thumbnails, tunables and presets, the replay call, critic JSON, markdown tables, the `gpuprof` log parser. Its header lists what is read and written. |
| `server.py` | routing and the HTTP checks. Its header lists every route. |
| `static/` | `index.html`, `style.css`, `app.js` (plain DOM; server text is inserted as text, never as HTML). |

Deep links: `#game=<recipe>&tab=textures&sel=<hash>`, `#...&tab=showcase&critic=report/final/<name>.json`.

## Things to know

- Per-texture depth is `relief`, because that is what `core/assets/build_pbr_cache.py` reads; the studio no longer
  offers a per-texture `pom_scale` (nothing read it) and refuses it in the rules API. A test checks that every numeric
  rule the studio can set is one the factory reads. `relief` takes effect when the cache is rebuilt, not live.
  `pom_scale` remains what it is in the recipe: one shader value per patch, on the Shaders tab.
- The header of `recipes/fire-emblem-three-houses/texture_rules.yaml` says `counts: {ANIME_CHAR: 68, ENV_PBR: 348}`
  while the entries are 112 and 304. The studio shows the real numbers and leaves the header alone apart from the
  one-step moves. Worth a look by whoever owns the classifier.
- 65 dumped textures have no rule; the "Unclassified (65)" button lists them and the inspector gives one a class.
- The Showcase's "27 of 80 strict gates at zero" counts every strict run on record, including the early ones that
  caught the minimap. The final five-scene result is in `report/final/*_final_tol0.json`.
- `http.server` looks up the machine's host name when it binds, which took 35 s here; `server.py` binds without it.
- Thumbnails are made on demand, two at a time, and cached. The first scroll through all 526 takes a few seconds.
- The test-card sky is bright, so the Phase 5 bloom reads strong on it. It is a test card.

## Tests

`tools/tests/test_studio_browser.py` (2) drives the real page in headless Chrome through the DevTools protocol (a
small WebSocket client in the test, no package): the Unclassified button, class / skip / maps / staged filters and the
search box; the `relief` slider, number boxes, the skip switch and re-classification, each checked against the staged
YAML on disk; the diff sheet against the `.diff` file, which is then applied with `git apply`; shader sliders, the
change list and a preset export checked on disk; an offline replay on the test card and on a captured frame; the
critic table, histogram and GPU profile; no page error, and the recipe byte-identical at the end. About 4 s. Skipped
where no Chrome, Chromium, Edge or Brave is installed (`NXREMIX_CHROME` names another).

`tools/tests/test_metal_replay.py` (22, with `--input-png`, the AgX round trip and the JSON modes): every harness compiles, draws and times with the module defaults and with
the recipe's Phase 4 and 5 values; output is byte-identical between runs; a define changes the picture; a file texture
passes through exactly; KTX2 and PNG thumbnails; the sweep's grid; compile errors and bad arguments; output never
in the repository. `tools/tests/test_studio.py` (34): every route against a stand-in recipe and work folder made in
a temporary folder, including that the staged diff and the preset diff apply with `git apply`, that the recipe's
files are byte-identical after each test, path traversal, foreign `Host` and `Origin`, and a check that the studio's
sources have no way to start a process other than the thumbnail tool.

## Next

1. A harness for `char_npr` (needs a synthetic ramp and character G-buffer).
2. Feed the replayer real inputs: a `passdump`-style export of the composite's scene, depth and G-buffer as EXR
   would make its timings track a real scene. That is a host-side change, to be proposed first.
3. `nxremix.py apply --patches <file>` so a preset can be applied without touching the recipe's file.
