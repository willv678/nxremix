# V1 platform track: handoff (2026-11-27)

Branch `worktree-v1-platform`, offline only. FE3H was never started, nothing under
`recipes/fire-emblem-three-houses/` and not `MORNING_BRIEF.md` was changed, nothing was pushed.
nxnative was read, not changed. Every file below is new except
`docs/switch2_fortunes_weave_blueprint.md`, which was rewritten.

## What is new

| path | what | lines |
|---|---|---|
| `core/scanner/msl_features.py` | Structural features of one translated shader: targets, texture taps and where their coordinates come from, literal output channels, light loops, tone-curve literals, vertex position class | 235 |
| `core/scanner/shader_classifier.py` | Roles with confidence and reasons from three evidence layers (MSL, source path, pass dump); draft `shader_roles.json` and `shader_patches.json`; validation against a truth map | 470 |
| `core/scanner/binary_probe.py` | Candidate render-size, shadow-map and pool sites in an AArch64 binary; draft site table; recall against confirmed sites | 319 |
| `core/scanner/truth/010055D009F78000.json` | FE3H's 1,372 shaders in the scanner's role vocabulary, derived from the recipe's roles and patch selections (keys and labels only) | |
| `tools/nxremix_init.py` | `new-game`: a starter `recipes/<slug>/` that loads in `tools/nxremix.py` | 405 |
| `core/scanner/tests/` | 48 tests (26 classifier and features, 22 probe), hand-written MSL and synthetic binaries | |
| `tools/tests/test_nxremix_init.py` | 19 tests, including the generated recipe loaded by the real `nxremix.Game` | |
| `docs/architecture.md` | Pipeline, slot and G-buffer contracts, parallax gates, hashing, the UI gate, M2 Pro timings | |
| `docs/switch2_fortunes_weave_blueprint.md` | Switch 1 vs Switch 2 inside nxnative (from code), and the porting path for Fortune's Weave | |
| `README_v1.md` | Public README | |

No existing file was edited, so `main` merges without conflict unless it also touches the
blueprint.

## Tests

```
python3 -m unittest                                    179 tests, OK (8 skipped)
    core/tests 99, core/res_scaler/tests 32, core/scanner/tests 48
python3 -m unittest discover -s tools/tests            49 tests with the work venv (26 CLI, 19 new-game, 4 showcase)
                                                       45 with plain python3; test_showcase needs numpy (as before)
<work>/venv/bin/python -m unittest discover -s core/critic/tests     42, OK
cd core/assets && <venv>/bin/python -m pytest -q tests               143 passed
```

One scanner test is skipped by default: it measures the classifier on the real FE3H library and
fails if a role falls under the thresholds in the truth map. Run it with
`NXREMIX_FE3H_LIBRARY=~/games/FE3H-nxnative/010055D009F78000_build/shader/cache/b-ac039319bdb1.img`
(21 s, passes). `core/assets/tests` is a pytest suite with its own venv (`core/assets/setup_venv.sh`);
it was run with the main checkout's `core/assets/.venv` interpreter on this worktree's files.

Every suite in the repository passes: 179 + 49 + 42 + 143 = 413 tests.

## Hook-up in `tools/nxremix.py`: three lines

Not applied (this track adds files only). Each line goes directly after the line shown.

```python
from core.res_scaler.tiers import NAMED, parse_resolution              # noqa: E402
sys.path.insert(0, str(REPO / 'tools')); import nxremix_init          # noqa: E402     <-- 1
```
```python
    sp = ap.add_subparsers(dest='cmd', required=True)
    nxremix_init.add_subcommand(sp)                                                    # <-- 2
```
```python
    a = ap.parse_args(argv)
    if a.cmd == 'new-game': return a.f(a)                                              # <-- 3
```

`new-game` has no `--game` (the recipe does not exist yet), which is why line 3 returns before
`Game(...)` is made. `test_the_three_lines_apply_to_nxremix_itself` applies exactly these lines to
the source of `tools/nxremix.py` in memory and runs `new-game` and `status` through its `main()`;
it fails if an anchor line moves. Until the lines are in, the command is
`python3 tools/nxremix_init.py new-game ...`.

## Validation against FE3H

All from files already on this Mac: the build folder's shader library (1,372 shaders with MSL),
the stock `main.patched.bin` kept in the work folder, and four pass dumps left by earlier runs.

### Shader classifier

Pixel shaders (859), MSL plus source layers, no pass dump:

| role | tp | fp | fn | precision | recall |
|---|---|---|---|---|---|
| `GBUF_WORLD` | 131 | 0 | 2 | 1.00 | 0.985 |
| `GBUF_CHAR` | 134 | 0 | 0 | 1.00 | 1.00 |
| `DEFERRED_LIGHT` | 8 | 0 | 0 | 1.00 | 1.00 |
| `CHAR_NPR` | 127 | 0 | 0 | 1.00 | 1.00 |
| `FORWARD_LIT` | 128 | 5 | 0 | 0.962 | 1.00 |
| `COMPOSITE_TONEMAP` | 3 | 0 | 0 | 1.00 | 1.00 |
| `BLOOM_CHAIN` | 5 | 7 | 2 | 0.417 | 0.714 |
| `POST_FX` | 138 | 11 | 7 | 0.926 | 0.952 |
| `SKYBOX` | 8 | 0 | 3 | 1.00 | 0.727 |
| `SHADOW_CAST` | 2 | 5 | 1 | 0.286 | 0.667 |
| `UI_2D` | 40 | 4 | 4 | 0.909 | 0.909 |
| `OTHER` | 97 | 6 | 19 | 0.942 | 0.836 |

Accuracy 821 of 859 (0.956). MSL alone: 820. With the four pass dumps: 822; on the 60 pixel
shaders those dumps saw, 49 right, and the 45 vertex shaders they saw 44 right (shadow casters 3
of 3). Vertex shaders overall: 347 of 364, but `SHADOW_CAST` precision is 0.32 without a dump.

Draft patch lists against the recipe's own selections (confidence 0.6 and up):

| patch | scanner | recipe | shared | missed | extra |
|---|---|---|---|---|---|
| `agx_hdr`, `gtao` | 3 | 3 | 3 | 0 | 0 |
| `env_light` | 8 | 8 | 8 | 0 | 0 |
| `char_npr` | 127 | 127 | 127 | 0 | 0 |
| `env_pbr` | 128 | 119 | 116 | 3 | 12 |
| `bloom_bright` | 0 | 1 | 0 | 1 | 0 (12 candidates held back as low confidence) |

Read these with three cautions:

1. **In-sample.** The rules were written while looking at FE3H's shaders. The numbers show the
   features can separate these roles; they are not a forecast for another engine. Two rules lean on
   KTGL habits: the character test (a per-pixel index into a uniform table, KTGL's indexed ramp)
   and the world / character G-buffer split (which channels of the third target are literals).
2. **Weak roles.** `BLOOM_CHAIN` candidates include the luminance and light-shaft filters, which
   have the same shape; the real bright pass has one tap and is missed. `SHADOW_CAST` pixel
   shaders are a few statements long and look like any alpha-test shader. Both need a pass dump,
   and the four dumps on disk each cover one frame (60 of 859 pixel shaders), so the pass layer is
   tested but barely exercised.
3. **The source layer did almost nothing here** (one shader). FE3H's labels are LINKDATA indices.
   It should matter on games whose labels are file paths (Fortune's Weave).

### Binary probe

Stock `main.patched.bin`, 35,778,496 bytes, 7 s:

| group | candidates at score 0.6 and up | confirmed sites among them |
|---|---|---|
| render size | 42 | all 14 constant sites of the recipe's `res` and `output` groups |
| shadow map | 4 | 4 of 4: the size word (ranked first), the scissor rectangle (its two patched fields), the second 1024x1024 object's width and height |
| pools | 10 | 4 of 4: pool A and pool B ranked first and second, the main heap third, the memory region tenth |

Against the recipe's 27-site profile the probe reports 18: the other 9 are the instruction
rewrites of the `ui2d` and `text` groups, which are logic changes and outside what a constant
scanner can find. The other 28 render-size candidates are real 1280x720, 1600x900 and 1440x810
table entries and second copies of 1920x1080; which of them matter is still a person's call. The
same caution applies as above: the "next to a render-size site" and "large enough to hold the
pools" scores were added after seeing where FE3H's sites sit.

### Scaffolder

Covered by its tests on a stand-in app and dump: the generated folder loads in `nxremix.Game`,
`status` reports no problem, `run --dry-run` plans a stock start, `apply --shaders stock` works,
and unconfirmed things refuse (`--shadows 2048`, an unknown shader set). It was not run against the
real FE3H app into this repository's `recipes/`, to keep that folder to one recipe; a dry run
against the real library is `python3 tools/nxremix_init.py new-game --title 010055D009F78000
--app "/Applications/Fire Emblem Three Houses.app" --shaders <library> --slug fe3h-scan --dry-run`.

## First out-of-sample run: a Switch 2 library

Xenoblade Chronicles DE Switch 2 Edition's built library is on this Mac
(`~/games/XenobladeChronicles/0400FF500E34A001_build/shader/cache/b-8d5d076c5c9c.img`, 16,971
shaders with MSL: another engine, NVN2). The classifier was run on it, read only, no game started,
nothing written outside the scratch folder. There is no truth map for it, so this is a sanity
read, not a score.

- **The parser holds on Switch 2 MSL.** 16,971 shaders read in 165 s with four processes. Of
  11,417 pixel shaders, 22 came out with no statements and 190 with no textures; texture kinds
  parse (2D, 3D, cube, cube array, depth).
- **G-buffer detection holds.** 8,875 pixel shaders write 3 or more colour targets (7,582 write
  five), and they sit where they should: 5,479 of the 6,099 `map` shaders and 2,891 of 3,134
  character-model shaders.
- **The world / character split does not.** 5,304 of the `map` G-buffer shaders came out
  `GBUF_CHAR`. This is caution 1 below, confirmed: that rule reads which channels of the third
  target are literals, which is FE3H's layout. The scanner knew it was unsure: all 8,339
  `GBUF_CHAR` rows and 529 of 536 `GBUF_WORLD` rows are under confidence 0.6, so the draft patch
  lists hold them back. On this game the source path (`map` / `chr`) is the right splitter.
- **Tone curve:** 88 pixel shaders carry the second Hable literal pair (0.50 / 0.05); 16 were
  called `COMPOSITE_TONEMAP`, all in the engine library package. Plausible, unchecked.
- **Source layer:** it moved 273 pixel shaders to `UI_2D`, against 1 on FE3H.

What to change next, from this: make the world / character split a per-game choice (source path
when the labels carry one, the literal-channel rule otherwise) instead of one global rule.

## Things to know before building on this

- `LEAD_DIRECTIVE.md`, which the task named as required reading, is not in this worktree. The work
  followed `CLAUDE.md`, `MORNING_BRIEF.md` and the task text.
- The blueprint's nxnative facts come from a read of local `main` (129 commits behind
  `origin/main`) and the `nxremix-gbuf` worktree. No Fortune's Weave build or shader source exists
  on this Mac, so nothing in it was checked against that game's shaders.
- nxnative's `nxremix-gbuf` has a commit newer than the one `MORNING_BRIEF.md` names: `350ef43a`,
  `DM_NXR_HALF_KERNEL` (a recipe compute kernel on the scene depth, half-size output in fragment
  texture slot 5). `docs/architecture.md` lists the slot and says no shader set here uses it yet.
- `msl_features.extract` takes about 50 ms a shader; the classifier reads a library with four
  processes by default (`--jobs`). FE3H's 1,372 shaders take 21 s. Fortune's Weave has 16,888.
- A draft `shader_patches.json` has no `members`, `params` or `defines`. Those are the part a
  person (or an agent with the shader open) still writes; each patch's `todo` says what is missing.
- `README_v1.md` is a separate file so `README.md` and its showcase are untouched. Replacing one
  with the other is a decision for the merge.

## Next, in order of value

1. Apply the three lines.
2. Take one pass dump per FE3H tour scene and rerun the scanner with all of them, so the pass
   layer is measured on more than 60 shaders. No new host work.
3. Make the world / character G-buffer split per game (see the Switch 2 run above), then check a
   sample of the Xenoblade roles by hand to turn that run into a second truth map.
4. Fortune's Weave Phase 0, as listed in the blueprint, when Will says so.
