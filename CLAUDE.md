# NXRemaster: notes for agents

The folder, the CLI and the environment variables still say `nxremix`. The project and the app are called NXRemaster.

What is left to do, in order: `MASTER_PLAN.md`. Tick a box there only when its "done when" was seen.

## The goal

Drop in any Switch game (`.nsp`, `.xci`, `.nup`) and an agent applies every trick we have taught it: native high
resolution, higher frame rates where the game allows them, better shadows and light, less pop-in, remade textures.
Each finished game becomes a **recipe** with a short report and no game files, so the next agent skips the hours of
digging. The look to aim for in Fire Emblem: `docs/targets.md`.

## Start here

1. `python3 tools/nxremix.py lookup <title ID | build ID | name | engine>`. Do this before any work on any game. It
   prints what works, what failed, and which other games share the engine.
2. Read that recipe's `REPORT.md`. The dead ends in it have already been tried.
3. Pick the next row from `playbooks/remaster_ladder.md`.
4. Write down what you learn in `findings.json`, failures included, then run `python3 tools/report.py`.

The full workflow for a new game is `skills/nxremaster/SKILL.md`.

## How the parts fit

- **nxnative** (`~/dev/nxnative`) runs the games: the game's own ARM code on a host (`dmhost`) that turns its graphics
  calls into Metal, with every shader translated to readable Metal source. Read its `AGENTS.md` before touching it.
- **This repo** changes what nxnative runs. It patches a copy of the game's binary, rewrites shaders, swaps textures,
  and starts the host in a sandbox. It never changes the installed app. A recipe with a `player` block in `game.json` is a finished
  app instead: NXRemaster saves the choices of its `settings.json` in the app's preferences and opens it. `import-nsp` makes it as its last step
  (`player_app.make`) and never replaces one. Will plays that one
  with his real save, so test it only in a throwaway home (`HOME`, `CFFIXED_USER_HOME`), never through Play.

| Path | What |
|---|---|
| `recipes/<game>/` | One game: `game.json`, binary sites, shader roles and patches, texture rules, `findings.json`, `REPORT.md` |
| `core/res_scaler/` | Resolution and memory patching |
| `core/scanner/` | Finds shader roles and candidate binary sites in a new game |
| `core/shader_patcher/`, `core/shaders/` | The patchers and the Metal code they insert |
| `core/assets/`, `core/critic/` | Texture pipeline; before/after frame checks |
| `playbooks/` | How to do one kind of job on any game |
| `tools/nxremix.py` | The CLI: `setup`, `lookup`, `import-nsp`, `new-game`, `seed`, `dump`, `draft-light`, `auto`, `apply`, `run`, `check`, `compare`, `status`, `revert`, `stop` |
| `tools/nxr.py` | Drives a run: buttons, screenshots, waits |
| `app/mac/` | The SwiftUI app. Build and install: `bash app/mac/build.sh` |

## Where the games stand (2026-12-28)

| Recipe | Works | Open |
|---|---|---|
| `fire-emblem-three-houses` | The full stack. Applied: 1152p + MetalFX, 2048 shadows, `phase6_fast_1440p` | 33 to 45 fps at 1800p; battle-map grass; five generated materials nobody has judged |
| `super-mario-odyssey` | 1440p and 4K at 60, 4096 shadows, soft shade and a finish pass in every kingdom. New nxnative (`nxremaster-next`) | Rare crash in Cap Kingdom; sun beams gain nothing so far; textures, pop-in |
| `pikmin-1` | Real 4K, world included, and replaceable world textures (Vulkan) | Look `light_trial` (added passes, host `nxremaster-next`) waits for a live judgement; that host lacks the sun shadows (`DM_VK_LIGHT`). The shader patchers do not read Vulkan shaders |
| `breath-of-the-wild` | 4K at 60, 1440p at about 100 fps, both changed while playing, 16:10, longer view. New nxnative (`nxremaster-next`) | Shrines, cutscenes and physics above 60; a look at it in a real window |
| `tears-of-the-kingdom` | 1800p at 60, up to 120 fps lower, both changed while playing; day tone, light shafts, ground, grass, longer view. The one Will plays | A stutter after a tower launch, a look in a real window above 60 |
| `bayonetta` | 1440p and 4K at 60, 1440p at 120 as a testing option | Nobody has played it through at 120 |
| `xenoblade-chronicles-de` | Switch 2 Edition at 1440p60, 16:9 and 16:10, with bigger shadow maps and longer grass and plant range. One finished app that NXRemaster opens with the player's own save (`player` in `game.json`, `tools/player_app.py`); shape and resolution are settings | Textures, pop-in of props, HDR. The colour grade only fits the older app |

NXRemaster shows a before/after slider for a game whose `<work>/compare/compare.json` lists
`[{"title", "before", "after"}]` (file names in that folder). "Before" is the game with the `Original Look` profile,
never an older remaster. The pictures show the game: they stay out of git.

Details are in each `REPORT.md`. How FE3H got here is in `docs/phase0.md` to `docs/phase6.md`.

## Which host a recipe needs

The paths below are Will's Mac. On another Mac `nxremix.py setup` puts nxnative beside this folder, `import-nsp` puts another branch
in `nxnative-<branch>` next to it, and `recipes/<game>/local.json` (not in git) holds that Mac's paths in place of those in `game.json`.

`host_ref` in each `game.json` names the branch and commit. They are branches of `willv678/nxnative`; none is upstream.

| Host | Branch | For |
|---|---|---|
| `~/dev/nxnative` | `nxremaster-host` | Pikmin, Bayonetta (`DM_APP_POOL_MB`, `DM_VK_RES`) |
| `~/dev/nxnative/.claude/worktrees/nxremix-gbuf` | `nxremix-gbuf` | FE3H up to phase 5 |
| `~/dev/nxnative/.claude/worktrees/nxremix-p6-shape` | `nxremix-p6-shape` | FE3H phase 6 `fast` sets and `phase7_showcase` (in use), 16:10 |
| `~/dev/nxnative/.claude/worktrees/nxremix-p6-host` | `worktree-nxremix-p6-host` | The same before 16:10; what the line above grew from |
| `~/dev/nxnative/.claude/worktrees/nxr-next` | `nxremaster-next` | Both Zeldas, Mario (added passes, the panel, up to 120 fps) |
| `~/dev/nxnative/.claude/worktrees/xc1-steps` | `xc1-steps` | Xenoblade (`make_app.py --host`): `xc1-next` with added passes |

`~/dev/nxnative` must stay on `nxremaster-host` when those hosts are rebuilt. Its `main` is clean upstream and lacks the
switches. Shader libraries belong to one chain version (`chain` in `game.json`); a host with another chain ignores them.

## Rules

- **Saves.** Never save in a game. Never write to `~/Library/Application Support/nxnative/`: those are real saves, synced
  to Will's Switch by WarpPoint. `nxremix.py run` uses a copy; keep it that way.
  The first Play starts from `<work>/seed/save`, which is Will's own save: a test that puts another one there puts his back.
- **Long runs.** The Mac falls asleep on its own and a sleeping game looks frozen or slow: `caffeinate -s -i -m` while measuring.
- **No game files in git.** No binaries, textures, dumped shaders, screenshots or keys. They stay in the game's work
  folder under `~/games/`. Offsets, hashes and short stock words are fine.
- **No secrets** in the repo or in a request to an outside service. Never print key values.
- **Ask Will first** before a long all-core build or a GPU-heavy run. Another job on the GPU also ruins timings: check first.
- Leave Will's Switch and the WarpPoint app alone. Stop only the runs you started.
- Commit and push only when Will asks. Plain commit messages, no co-author or "Generated with" lines. Never push to
  `seedds/nxnative`.
- Plain, direct writing. No emoji. Say what was seen live and what was not.

## Things that cost time before

- **Frame generation is parked** (local nxnative branch `parked/frame-gen`). It hurts responsiveness, which comes first.
  Maybe later for slow, turn-based games.
- **120 fps:** raw 120 Hz runs fixed-step games at 2x speed. The app offers 120 only when a recipe says so
  (`launcher.fps120`: `"free"` or `"testing"`, or the feature `fps_unlock`);
  prove it with an in-game timer against a real one.
- **The composite cannot be found from shader text alone.** Mario has 5,027 shaders that look like one. Take a pass dump
  in a 3D scene (`nxremix.py dump`) and use `nxremix.py auto --passdump`.
- **A resolution patch is rarely only the size.** Expect clamps, compares, viewports, crops and memory pools too.
- **Check which texture a patch really hooks.** A pass dump shows the size bound to each register. Mario's edge smoothing sat
  on the quarter-size bloom and looked "done".
- **A game with dynamic resolution that still misses frames** may be told a GPU time that is too short. Xenoblade needed
  `DM_NVN_GPU_TS=segment_gaps`; with it the game's own scaler held 60 fps in fights.
- **A new app of tens of GB sits still at its first start** while macOS checks it (36 GB: about three minutes). It is not hung.
- **Press buttons only on a confirmed still screen.** An A during FE3H's attract movie crashed it.
- **Offsets hold for one build ID.** Check the stock bytes; the patchers refuse a binary they do not know.

## Checks before a commit

`python3 tools/validate_recipes.py --strict` and the test list in `.github/workflows/ci.yml`. The texture tests need
numpy: use a venv (`<work>/venv` has it). Game-dependent shader checks: `python3 -m core.shader_patcher.verify_sets`.

`core/tests` needs FE3H's build and takes three minutes. The six failures of 2026-12-22 (sky clouds, an old patcher list) were
fixed in `9b2681c`: a failure now is new.

## Useful host switches

Search `docs/env_switches.tsv` in nxnative before assuming one is missing.

- `DM_CTL=<file>`: a control file read every 100 ms: buttons, `shot <png>`, `passdump <n>`, `texdump`, `peek`, `env K=V`.
- `DM_DETCLOCK=<ns>`: a fixed clock, for repeatable frames.
- `DM_NVN_GPUPROF=every:300`: GPU time per pass. `DM_NVN_CBDUMP`, `DM_NVN_TEXDUMP`, `DM_NVN_HILITE`: uniforms, textures,
  and which draws use a shader.
- `DM_NVN_TEXPACK`, `DM_MSL_DIR`, `DM_ROMFS_OVERLAY`: replacement textures, shader libraries, game files. (`DM_TEX_OVERRIDE_DIR`: Fire Emblem's hosts only.)
