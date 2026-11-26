# NXRemix: kickoff for the first agent

Read this first, then the vision doc beside it:
`~/Downloads/nxremix_agentic_remastering_engine_for_switch_1_beyond.md`. The vision doc
says *what* and *why*. This page says where to work, what already exists, the first
milestone, and the rules.

## Where it lives
- **Its own repo,** separate from WarpPoint and from nxnative.
  - Suggested name `nxremix`, local `~/dev/nxremix`.
  - Will creates the GitHub repo; until then, work in a local git repo.
  - MIT licence.
  - Never commit game files, extracted assets, shader dumps or keys. Put them in `.gitignore` from the first commit.
- **nxnative** (`~/dev/nxnative`) is where the game runs. NXRemix drives it, reads what it outputs and feeds it replacements.
  - Changes to nxnative go in as small, separate pull requests that follow its `AGENTS.md`. Only make them when Phase 0 shows a hook is missing.
- **WarpPoint** (`~/dev/WarpPoint`) links in later:
  - its plugin store can carry recipes;
  - its Labs tools (`warp lab-launch`, the `DM_CTL` scripts) already drive and read an nxnative app.
  Don't build anything in WarpPoint for this yet.

## Read in nxnative before writing anything
- `AGENTS.md`: rules, especially where game files live, never in the home folder.
- `docs/agents/04-graphics.md`, `docs/reference/shaders.md`, `docs/reference/rendering.md`
- `docs/env_switches.tsv`: every switch. Search it before assuming something is missing.
- `dm/games/010055D009F78000/README.md` and that profile folder (FE3H 1.2.0): `shader_map.tsv`, `shader_facts.tsv`, `pso_manifest.tsv`
- `dm/gfx/nvn/dmsh_chain.h` and `dm/gfx/tools/dmsh_build.py`: the shader translation chain

## What nxnative already gives you (don't rebuild these)
- **`DM_CTL=<file>`:** a control file the app reads every 100 ms. It accepts:
  - button presses (`A`, `Plus`, `Up`, `Left~0.5` to hold);
  - `shot <png>` (a screenshot);
  - `texdump` (the next frame's colour targets);
  - `passdump <n>` (passes of the next n frames);
  - `memdump`, `peek`;
  - `env KEY=VALUE` (change some switches live).
  That's the automation surface for the "visual critic" loop. WarpPoint's `tools`, and the scratchpad's `mctl.sh` and `heapscan.py`, show it in use.
- **Shaders are translated ahead of time.** `dmsh_build.py` turns each game shader into MSL and compiled Metal libraries. The app loads them from `DM_MSL_DIR` (`b-<chain version>/`).
  - So **NXRemix can rewrite shaders at build time**: build FE3H's libraries into a scratch folder, change the MSL for chosen shader keys, rebuild, and point `DM_MSL_DIR` at it.
  - No runtime hook is needed for the vision doc's Layer 2.
  - Mind the chain version and the inputs stamp (`b-<V>/inputs.tsv`) described in `AGENTS.md`.
- **Inspecting frames and draws:** `DM_NVN_CBDUMP` (uniform blocks per draw, optionally filtered by shader key), `DM_GPU_CAPTURE` (an Xcode Metal trace), `DM_HITCH_DUMP`.
- **Upscaling and replacing files:**
  - `DM_PRESENT_UPSCALE=metalfx` (MetalFX spatial upscaling, at present).
  - `DM_ROMFS_OVERLAY` (an extra RomFS folder in the app's `env.txt`) replaces game files, so **file-level texture replacement already works** for archives you can rebuild.
  - Hash-keyed runtime texture swaps (Layer 3's runtime half) would be new: a later nxnative PR.

## Phase 0: the first milestone (replaces the vision doc's "Phase 0")
Goal: **one shader changed in FE3H, with a before-and-after screenshot of the same scene.**
1. **Rebuild unchanged.** Build FE3H's shader libraries with the chain into a scratch output folder outside the home folder, per `AGENTS.md`. Run the installed app (`/Applications/Fire Emblem Three Houses.app`) with `DM_MSL_DIR` pointing there, and check that frames are identical to stock (`shot`, compared pixel for pixel).
2. **A repeatable scene.** Using `DM_CTL`, from launch, get to the same spot every time: title screen, then a fixed save's first screen, or a New Game scene. Never save in the game.
   - Note any switch that makes frames deterministic (search `env_switches.tsv` for `DETCLOCK`).
   - Write it as a script in the NXRemix repo.
3. **Find the final colour pass.** Use `passdump` and `shader_map.tsv` to find the shader key of FE3H's last full-screen pass (tonemap, colour grading). Record how you found it.
4. **Change it.** Edit that one MSL, with a modest contrast and curve change, a deliberate and visible but tasteful look. Rebuild only what's needed, rerun the scene, and capture the pair.
5. **Report:** the commands, the shader key, the diff, the two screenshots, and what blocked you. If something needed an nxnative change, describe it as a proposed PR, but don't open it.

After that, the vision doc's Phase 1 (AgX/HDR, AO, rim light) builds on the same loop.

## Rules
- **The FE3H app:**
  - Never save in the game.
  - Never write to `~/Library/Application Support/nxnative/` (the app's saves; WarpPoint syncs them with Will's Switch).
  - Quit the app when done.
- **Check before heavy work:** ask Will before long all-core builds or GPU-heavy runs. Other sessions sometimes run timed benchmarks on this Mac.
- **Don't touch:** the Switch (192.168.86.26), the WarpPoint app, or `~/dev/nxnative-pr` (another session's worktree).
- **nxnative:** work in a branch or worktree, follow its commit rules, and don't push.
- **NXRemix repo:** commit messages are plain, with no co-author or "Generated with" trailer. Don't push without Will.
- **Legal design from day one:** recipes (rules, patches, shader diffs, prompts) are shareable; game-derived output (dumped textures, shaders, upscaled assets) is not. Keep them in separate folders, and gitignore the second.
- Plain, direct writing in docs, no emoji.

## Open questions for Will (ask, don't assume)
1. The repo's name and whether it's public from day one.
2. AI budget: local only (MLX) to start, or cheap APIs allowed for the classifier and critic later?
3. The first look to aim for in Phase 1, for example "cleaner Engage-style anime" or "richer lighting, same palette".
