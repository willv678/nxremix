# Phase 6 bring-up runbook (written 2026-11-28, offline)

For the live session that takes `worktree-p6-staging` (`c1c511c`) and the pinned host `dmhost-ac039319bdb1` (nxnative
`48b3fabc`) live. One tool drives it: `tools/phase6_bringup.py`. It was written and tested offline. **It has never
started the game**: what was checked is listed in section 7, and every limit in section 8 is something only a live
frame can settle.

Branch `worktree-p6-bringup` is `worktree-p6-staging` plus one commit (the tool, its tests, this file). No recipe or
shader file differs from staging.

## 1. Before the window opens

1. Quit every running game. The tool refuses to start while any process named `dmhost*` exists and never stops one
   it did not start. (It looks at executable names, so it also sees `dmhost-ac039319bdb1`, which `pgrep -x dmhost`
   misses.)
2. Pick where to run from. Either works, the recipe is the same in both:
   - `cd ~/dev/nx-remix && git merge --ff-only worktree-p6-bringup` (this also brings in staging), or
   - `cd ~/dev/nx-remix-p6-bringup` and leave `main` alone until the sets have been seen live.
3. The first `apply` of each Phase 6 set builds 264 shader libraries, one at a time. Four sets are built in the full
   ladder (`phase6_1800p`, `phase6h`, `phase6_fast`, `phase6g_fast`), and `phase6h` is built again in part when step 2
   goes to 4K. That time was not measured offline and is the largest unknown in the schedule. Will's rule on long
   builds applies: get his OK first.

## 2. The morning commands

```
cd ~/dev/nx-remix                                   # or ~/dev/nx-remix-p6-bringup
python3 tools/phase6_bringup.py --all --dry-run | less      # read the plan once: every command, limit and path
python3 tools/phase6_bringup.py --step 0                    # preflight, about 50 s, reads only
python3 tools/phase6_bringup.py --step 1                    # phase6_1800p on the recipe host
python3 tools/phase6_bringup.py --step 2                    # phase6h on the pinned host, 1800p and 4K
python3 tools/phase6_bringup.py --step 3                    # phase6_fast and phase6g_fast
python3 tools/phase6_bringup.py --step 4                    # clips, staged site inputs, the sync command
```

`--all` runs the five in order and stops at the first failure. Running them one at a time is the safer habit: each
ends with a verdict and the line `applied now: <tier>, shaders <set>`, and nothing is lost between invocations (a
finished capture is kept and skipped; `--force` takes it again).

Any time:

```
python3 tools/phase6_bringup.py --report            # the tables from what has been captured so far
python3 tools/phase6_bringup.py --rollback          # back to what was live before the first step
python3 tools/nxremix.py status --game fire-emblem-three-houses
```

Exit status: 0 PASS, 2 FLAG (finished, something to read), 1 FAIL (stopped and rolled back).

## 3. Time

A capture is one boot: about 3 min 40 s (measured on the `p5F` runs), with a hard limit of 7 min on the route.

| command | captures | capture time | set builds |
|---|---|---|---|
| `--all` | 37 | about 136 min | 4 full, 1 partial |
| `--all --gate-ref phase5` | 32 | about 117 min | the same |
| `--all --gate-ref phase5 --tiers 1800p` | 26 | about 95 min | 4 full |
| `--all --gate-ref phase5 --tiers 1800p --skip-ao-only --no-battlefield` | 22 | about 81 min | 4 full |

**The full ladder does not fit three hours with any slack once the builds are added.** Recommended for the window:
`--gate-ref phase5` from the start (section 5 says what it gives up), and decide on 4K after step 1 from how long the
first build took. What each cut drops:

- `--gate-ref phase5`: no stock-shader captures. The HUD is gated against this session's Phase 5 frames (which passed
  against stock in Phase 5), the table has no stock column, and the clips show Phase 5 against Phase 6.
- `--tiers 1800p`: step 2 does not measure at 4K. No size change, so no partial rebuild.
- `--skip-ao-only`: step 2 runs only `phase6h` with the camera block and the history, not the AO-only run before it.
- `--no-battlefield`: no battlefield attempt in step 3 (the route is known to stop at the save list).
- `--profile-scenes cathedral`: step 2 on one scene instead of two.
- `--burst 60,2` goes the other way: 2-second clips at 30 fps instead of 1 second at 20, for more capture time.

## 4. What each step does and leaves applied

| step | does | on PASS or FLAG leaves | on FAIL leaves |
|---|---|---|---|
| 0 | host files and their switches, host worktree commit, no `dmhost*`, seed save unchanged, work copy state, venv, references, disk, then `verify_sets` on the four sets at 1800p | nothing changed | nothing changed |
| 1 | first scene end to end (stock, Phase 5, `phase6_1800p`, gate), then the other four | `phase6_1800p` at 1800p | what it found |
| 2 | Phase 5, `phase6h` (AO only), `phase6h` + camera block + history, on two scenes at 1800p and 4K; logs each frame-time change | what it found (a measurement, nothing promoted) | what it found |
| 3 | `phase6_fast` and `phase6g_fast` on all five scenes, battlefield if it is reached; gate, host log, sanity check, the table | `phase6_fast` at 1800p | what it found |
| 4 | `video_showcase.py` on the bursts, a staged `inputs.json`, the sync command (`--sync-astro` runs it) | nothing changed in the work copy | nothing changed |

Step 2 is two runs on purpose. The recipe's `phase6h` is half-size AO only. The run named `p6ht` is the same built
shaders with `DM_CAMERA_BLOCK=1`, `DM_CAMERA_BLOCK_TABLE` and `DM_HALF_RES_TEMPORAL=1` added on the command line, so
the three host features arrive one at a time: AO, then camera and history, then the bounce in step 3.

Everything is written under `<work>/report/p6_bringup/`:

| file | what |
|---|---|
| `session.json` | every capture, gate, sanity result, frame-time change and step verdict; the state before the first step |
| `logs/NNN_<what>.log` | the exact command, its exit status and its output, one file a command |
| `phase6_table.md` | frame times (stock, Phase 5, phase6, phase6h, phase6_fast, phase6g_fast) and the checks per run |
| `gate/<run>.json`, `.png` | `compare.py` metrics and the comparison sheet of the best frame pair |
| `sanity/<run>.json` | the numbers behind the sanity verdict |
| `video/`, `video_spec.json` | the clips and the spec they were made from |
| `site/inputs.json`, `phase6_bench.md`, `astro_sync.sh` | step 4's staged inputs, the frame times in the table shape the site reads, the sync command |

Captures are ordinary run folders: `<work>/runs/p6b_<variant>_<tier>_<scene>/`.

## 5. Failure triage

**Step 0 fails.** The line marked `FAIL` says what. Common ones:

- `no dmhost process`: something is running. Quit it yourself; the tool will not.
- `pinned host worktree is at 48b3fabc`: the host worktree moved. If that is intended, `--host-commit <sha>`.
- `seed save ... changed since the first preflight`: a run should never write the seed. If you re-seeded on purpose,
  `--accept-seed`; if not, stop and find out what wrote it before starting anything.
- `shadow map is 4096`: `pcss` assumes it. `python3 tools/nxremix.py apply --game fire-emblem-three-houses --shadows 4096`.
- `shader sets build`: read `logs/*_verify_sets.log`. Nothing has been applied yet.

**"control failed before any Phase 6 frame" (step 1).** Phase 5 against stock shaders changed HUD pixels at 1800p.
That is not Phase 6. The mask's boxes were calibrated at 4K and are scaled to 1800p with their edges rounded
outward, and the strict gate has not been run at 1800p before, so an edge row of anti-aliased pixels is the likely
cause. Open the sheet named in the message: a thin line on a box edge confirms it. Then rerun with
`--gate-ref phase5`, which compares Phase 6 with Phase 5 through the same boxes. A changed pixel inside a box is a
real difference and needs a look before going on.

**"HUD regression in p6b_..." (any step).** The run was stopped and the previous state applied again. Look at
`gate/<run>.png` and the box names in `gate/<run>.json`.

- Changes only in the minimap boxes, a few thousand pixels, maximum difference 1 or 2: a missed pulse phase (Phase 5
  met this in the Greenhouse with a short burst). Take the two runs again with a longer burst:
  `--force --scenes <scene> --burst 40,3`.
- Anything else: Phase 6 draws on the HUD. Nothing in the sets should draw after the composite, so this is a real
  finding. Leave it rolled back. `phase6_nopcss` is the first A/B to try by hand.
- The verdict is kept with the capture: running the step again fails at the same place until the capture is taken
  again with `--force`.

**A capture fails ("no capture after 2 attempt(s)").** Each boot is tried twice. The reason is in the message and the
host's own log is `<work>/runs/<run>/log.txt`.

- `never reached the save list` or `the map never opened`: the route, not the shaders. Run the step again; finished
  captures are kept.
- `the host stopped ...`: a crash. Read the end of the run's `log.txt`. With a new set this is the finding of the
  day: note the set and the scene, and go on with the previous rung.
- `N of 20 burst frames`: the host has no frame-counted `shotf`. Step 0 checks both hosts for it.
- `was started on ... not on ...`: the set did not get its host. `nxremix.py run --dry-run` shows what the recipe
  would start.

**FLAG "the host log has no ... line" (steps 2 and 3).** The pass did not run on the host, so the shader used its
fallback and the frame time is not the feature's. The table marks the run `MISSING`. Read `log.txt` for a line
ending in `: ignored (...)` or a `[RED]` line: the host says there what it needs. For the bounce, no
`DM_HALF_RES_SSGI: the lit scene is` line means slot 7 kept its stand-in and there is no bounce in the picture.

**FLAG "no frame-time drop".** A measurement, not a fault. `phase6h` is compared with Phase 5, and Phase 6 also adds
the sky, the shadows and the grade; the like-for-like line (`phase6 -> phase6h`) is logged next to it at 1800p.

**"broken shading" (step 3 FAIL) or a sanity FLAG.** Look at the frame first:
`<work>/runs/<run>/shots/<scene>.png`. FAIL means pure magenta or green pixels, a black picture, or the character
box gaining more than 15 points of exactly-black or 10 points of exactly-white pixels. FLAG means the character box got much brighter, greyer or
glintier than in Phase 5. The limits are guesses (section 8). If the frame is fine, raise the limit in `SANITY` at
the top of the tool and rerun the step; nothing is recaptured.

**"ROLLBACK FAILED".** The work copy is in an unknown state. `nxremix.py status`, then
`python3 tools/nxremix.py revert --game fire-emblem-three-houses` puts the stock binary and shaders back, and
`apply --res 1800p --shadows 4096 --shaders phase5_1800p` returns to the Phase 5 state from there.

**Ctrl-C.** The running capture is stopped. Nothing is rolled back; the message says what is applied.
`--rollback` returns to the state before the first step.

**Out of time.** Stop after any step. Steps 1 and 3 leave a verified set applied; `--report` gives the tables; step
4 works from whatever is verified (a scene without a verified `phase6_fast` capture shows `phase6_1800p`).

## 6. Step 4 and the site

Step 4 does not edit the site checkout. It reads `~/dev/nx-remix-site/site/inputs.json` and writes a staged copy to
`<work>/report/p6_bringup/site/inputs.json` with:

- `videos`: the new clip folder; `astro.clips`: true;
- `gate.pairs`: the reference and Phase 6 bursts of each scene;
- `profiles`: one Phase 6 entry a scene (every capture runs with `DM_NVN_GPUPROF=every:300`);
- `bench`: `phase6_bench.md` first, so the chart gets a measured Phase 6 point at 1800p.

It then prints (and saves as `astro_sync.sh`) the command:

```
cd ~/dev/nx-remix-site && ~/dev/nx-remix/core/assets/.venv/bin/python -I tools/build_site.py \
    --inputs <work>/report/p6_bringup/site/inputs.json \
    --astro-assets ~/dev/portfolio-nxremix-fe3h/public/projects/nxremix/fe3h \
  && cd ~/dev/portfolio-nxremix-fe3h && npm run build
```

`--sync-astro` runs it. It writes into the portfolio worktree and commits nothing. Publishing is Will's step.

Left to do by hand for the page:

- The flame chart shows a Phase 6 profile only after `p6-cathedral-1800p` is added to the `flame` list at the top
  of `fe3h.astro` (the site handoff describes this).
- `showcase` still names the Phase 5 stills report. With clips on, every scene that has a clip shows it, so the five
  sliders are Phase 6; the stats strip and any scene without a clip still come from that report. A new
  `tools/showcase.py` report is not built by this tool.
- The clips are frame-counted bursts at the arrival camera: 20 frames, every third frame, so one second at 20 fps of
  a still camera. Both sides use the same step, which the placeholder clip did not.
- The built media is game-derived. The staged inputs and the bench file hold paths and numbers only.

## 7. What was checked offline

- 43 tests in `tools/tests/test_phase6_bringup.py`, all commands replaced by a stand-in: the dry run runs and writes
  nothing; each preflight failure; the gate's command line; a HUD regression stops the ladder and re-applies the
  previous size, shadow map and set; retries; a foreign host appearing mid-ladder; wrong host; missing host passes;
  the table; the staged inputs and the sync command; rollback. With the work folder's venv none is skipped
  (`tools/tests` as a whole: 188, OK).
- The real preflight was run on this Mac (it only reads): every check passed, and the four sets compile at the
  1800p viewport, `4 set(s), 0 problem(s)` in 49 s. Staging had compiled them at 4K only.
- The frame-time function gives 26.1 ms and 28.8 ms over 241 frames for `p5F_stable` and `p5F_cathedral`, the
  numbers `p4/bin/gpums.py` prints and `docs/phase5.md` quotes.
- The pair search and `compare.py`, run as the tool runs them on the real 4K bursts `w17_base_stable` against
  `p5F_stable`: 0 of 368,401 pixels, maximum difference 0, PASS, in 2 s.
- The sanity check on the stock and Phase 5 frames of all five scenes: PASS on each. Its first limits failed the
  Cathedral (a black cloak in a dark hall gains 3.3 points of black pixels from the Phase 5 grade), so they were
  loosened; see the comment above `SANITY`.
- Both hosts contain the strings `shotf` and their switch names; the pinned host's log lines the tool looks for were
  read from its source at `48b3fabc`.

## 8. What is not known

- The tool has not driven a live run. The capture path is the Phase 5 one (`nxremix.py run --headless --detclock
  --mute`, `tour.py --fpress --burst`), but `nxremix.py run` itself was not what made the `p5F` captures
  (`tools/nxr.py start` was), and no Phase 6 set has been started at all.
- The strict gate at 1800p is untested (section 5, control failure).
- The sanity limits are guesses. They pass good frames; whether they catch chrome skin or a NaN depends on what
  those look like live. A PASS from it is not a statement about image quality.
- The character box is one fixed rectangle read off two arrival frames. It suits the arrival camera only.
- Build time for a set, and whether the pinned host's passes engage in a real frame.
- `phase6g_fast` runs with `--experimental-grass`, and `nxremix.py run` then copies the set's `grass.tsv` into the
  texture cache folder (`pbr-cache-p5`). That is the tool's documented behaviour and the one write to a cache folder
  in this ladder.
- GPU medians include the burst (screenshots are taken inside the timing window), as the Phase 5 numbers did. All
  variants are measured the same way in one session, so the differences hold; the absolute numbers are not
  screenshot-free.
