# NXRemix: notes for agents

NXRemix is an agent-driven remastering pipeline for Switch games running under nxnative
on Apple Silicon. It does not run games itself: it drives nxnative (`~/dev/nxnative`),
reads what nxnative outputs (screenshots, pass dumps, uniform dumps), and feeds it
replacements (rewritten MSL shader libraries, RomFS overlay files). First target: Fire
Emblem: Three Houses 1.2.0 (`010055D009F78000`).

Background: `docs/vision.md` (the long-term what and why) and `docs/kickoff.md` (the first
milestone and the original rules). This file wins where they disagree.

## Status
Phase 0 done (`docs/phase0.md`). Phase 1 done (`docs/phase1.md`): 4K with full-scale 2D and movies
(`core/res_scaler`), enlarged pools, 16x AF, `agx_hdr` + `gtao` + `char_npr`, and a 2048 shadow
map all run live on Track 3's host (`~/dev/nxnative/.claude/worktrees/nxremix-hooks`, chain pinned
to `ac039319bdb1`). Phase 2 done (`docs/phase2.md`): the sunlit scene is the Stable
(`scenes/stable.py`), its textures are dumped by hash (`texdump_scene`), classified
(`texture_rules.yaml`), rebuilt as KTX2 PBR maps (`<work>/pbr-cache`) and drawn live through
`env_pbr` with parallax. Open: frame-counted `DM_CTL` holds (the strict UI gate caught the minimap's
pulsing markers 13 frames apart), a data-map class in the classifier, dirt relief strength, GTAO
field of view.
Phase 4 done (`docs/phase4.md`): `env_light` (world deferred light: warm sun, cooler deeper shade, GGX sun
specular), `sun_post` + `sun_relay` (pre-UI sun bloom, depth haze, shafts from the game's sun), parallax distance
LOD, 2K `hybrid2k` hero sets in `<work>/pbr-cache-p4`; sets `phase4` (4K, 23-30 fps) and `phase4_1440p` (54-60 fps).
Phase 5 done (`docs/phase5.md`): bloom through the game's own quarter-size chain (`bloom_bright`), `post_light` (haze gated
by a sky fraction, window shafts, SSR on glossy floors from the G-buffer, contact shadows), quad-shared GTAO, character
key rim; recipe host is nxnative `nxremix-gbuf` (`DM_EXPOSE_SCENE_GBUF`, proposed PR); cache `<work>/pbr-cache-p5`
(v5 Nano sets, two Marketplace sets from p4); sets `phase5` (4K, 28-38 fps), `phase5_1800p` (41-48 fps, MetalFX to 4K) and `phase5_1440p` (60 fps). Battlefield:
`scenes/battle_lake.sh` (File 3 -> calendar -> Battle at Lake Teutates; menus need one-frame presses, `scenes/steps.py`). Per-pass GPU time: `DM_NVN_GPUPROF=every:300`.
Phase 6 live (`docs/phase6.md`): `phase6_fast` at 1800p on nxnative `nxremix-p6-host` (`c1c00f42`, the camera-table key fix) is the applied preset; five monastery scenes and Lake Teutates captured with 0 changed HUD pixels, 22-30 ms (2-4 ms over Phase 5); `phase6_fast_water` adds the water patches (seen on the lake only). Not run live: `phase6h`, `phase6_live`, `phase6g_fast`, 4K. Staging notes: `docs/phase6_staging_ready.md`: sets `phase6`, `phase6_1800p`, `phase6_1440p` (sky clouds,
backlit character rim, hex-tiling, scene-adaptive grade), `phase6g` (Foliage V2), `phase6_fast` / `phase6g_fast` (half-size AO, camera block, history and
half-size bounce on nxnative `nxremix-p6-host`; `phase6h` is AO only), `phase6_nopcss` (the same without the PCSS shadows), optional `phase6_gi`, `phase6_ng`, `phase6_water`. Phase 5's sets are unchanged. Check a whole set offline with
`python3 -m core.shader_patcher.verify_sets`.

## Tools
- `tools/nxr.py`: runs the installed app's host in a sandbox (never the launcher) and drives it:
  `seed`, `start` (`--host` for a worktree's dmhost), `ctl`, `step`, `shot`, `waitfor`, `stop`,
  `diff`. Press only on a confirmed still screen: an A during the attract movie crashed the game.
- `tools/nxremix.py`: front end for a recipe (`recipes/<game>/game.json`): `apply` (`--res`, `--shadows`,
  `--shaders`) on a work-folder copy of the app's `dm` (`<work>/cli/`), `run` (`--dry-run` prints the
  command and environment), `status`, `revert`, `stop`. It never writes to the app or the build folder.
  `run --experimental-grass` (shell grass, set `phase3g`) copies the set's `grass.tsv` into the cache folder;
  it needs the nxnative `nxremix-grass2` host (`docs/phase3.md`, Shell grass).
  `apply --shaders <set> --patches <file>` builds a set from another patches file (a Studio preset) without touching the
  recipe. `new-game` writes a starter recipe (`tools/nxremix_init.py`). A set may bring its own host, switches and grass
  values (`game.json`: `shaders.set_host`, `shaders.set_env`, `grass.set_params`).
- `core/shaders/preview/grass_preview.m`: shell grass drawn offline on a textured plane, as the host draws it
  (build line in its header; output and any game texture stay outside the repository).
- `tools/psrebuild.py`: one pixel shader's `_b`/`_bx`/`_bf` libraries from MSL, through
  nxnative's own build modules; `--stock` checks byte identity.
- `tools/patch_msl.py`: applies a recipe's grade snippet to a shader's MSL.
- `core/critic/`: offline admission gate for a stock vs candidate frame pair. `compare.py`
  (deterministic metrics, strict UI gate, comparison sheet), `rubric_mlx.py` (optional local
  VLM score, never downloads weights). See `core/critic/README.md`.
- Image work uses the work folder's venv (`<work>/venv`, Pillow + numpy); run it with `-I`.

## Layout
- `recipes/<game>/`: shareable output. Rules, shader diffs, patches, prompts, scene scripts.
  Never anything copied or derived from game files.
- `tools/`: NXRemix's own code (Python 3.12+).
- `docs/`: vision, kickoff, findings.
- Game-derived output (built shader libraries, dumped MSL, screenshots of the game, textures)
  lives outside this repo, in the game's work folder (below). `.gitignore` also blocks the
  usual names in case something lands here by mistake.

## Where things live
- nxnative: `~/dev/nxnative`. Read its `AGENTS.md` before touching it. Key reading for this
  project: `docs/agents/04-graphics.md`, `docs/reference/shaders.md`,
  `docs/reference/rendering.md`, `docs/env_switches.tsv` (search it before assuming a hook is
  missing), `dm/games/010055D009F78000/` (FE3H profile and note), `dm/gfx/tools/dmsh_build.py`.
- FE3H app: `/Applications/Fire Emblem Three Houses.app`.
- Game files: `~/games/FE3H-nxnative/` (Will's NSP folder; links to the XCI/NSPs in
  `~/games/Switch1Roms/`). nxnative's build is `010055D009F78000_build/` beside them:
  `extract/` (game files), `shader/cache/b-<chain>.img` (built shader libraries),
  `tools/dmhost`. Don't modify the build folder; it backs the installed app.
- NXRemix scratch: `~/games/FE3H-nxnative/010055D009F78000-work/nxremix/`. Never in this repo.
- The Switch is not used. Its sys-botbase / sys-ftpd may help later (reference shots from
  real hardware), but only after Will says so.

## nxnative hooks we use (don't rebuild these)
- `DM_CTL=<file>`: control file polled every 100 ms. Buttons, `shot <png>`, `texdump`,
  `passdump <n>`, `memdump`, `peek`, `env KEY=VALUE`.
- `DM_MSL_DIR`: parent of `b-<chain version>/` shader libraries. Layer 2 works by building
  FE3H's libraries into a scratch folder, editing MSL for chosen keys, rebuilding, and
  pointing `DM_MSL_DIR` there. Mind `DMSH_CHAIN` (`dm/gfx/nvn/dmsh_chain.h`) and the inputs
  stamp `b-<V>/inputs.tsv`.
- `DM_DETCLOCK=<step ns>` (+ `DM_DETCLOCK_PACE=1`): fixed clock per present and fixed random
  seed, for repeatable frames.
- `DM_NVN_PASSDUMP`, `DM_NVN_CBDUMP(_KEY)`, `DM_NVN_TEXDUMP`, `DM_NVN_HILITE`, `DM_GPU_CAPTURE`.
- `DM_ROMFS_OVERLAY`: file-level replacement of RomFS files.
- `DM_PRESENT_UPSCALE=metalfx`: spatial MetalFX at present.

## Rules
- The FE3H app: never save in the game. Never write to
  `~/Library/Application Support/nxnative/` (real saves, synced to Will's Switch by
  WarpPoint). Quit the app when done.
- Ask Will before long all-core builds or GPU-heavy runs; other sessions run timed
  benchmarks on this Mac.
- Don't touch the Switch (192.168.86.26), the WarpPoint app, or `~/dev/nxnative-pr`.
- nxnative changes: only when Phase 0 shows a hook is missing; a branch or worktree, its
  commit rules, never push. Describe them as proposed PRs first.
- Don't build anything in WarpPoint yet.
- This repo: MIT. Plain commit messages with no co-author or "Generated with" trailer. Don't
  push without Will. Commit only when asked.
- Legal split from day one: recipes are shareable; anything game-derived is not and stays
  out of git.
- Never put keys, passwords, API keys or game files in the repo or in requests to outside
  services. Don't print key values.
- Plain, direct writing in docs. No emoji.
