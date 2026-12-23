> **History, not instructions.** The first sprint's orders, from phase 0 and 1. Paths and names in it are out of date. Current notes: [CLAUDE.md](../../CLAUDE.md).

# NXRemix 4-Track Sprint Directive

Read alongside `nxremix_kickoff.md`, `docs/res4k.md`, and the vision doc.
Repo: `~/dev/nx-remix` | Scratch: `~/games/FE3H-nxnative/010055D009F78000-work/nxremix`
Automation CLI: `~/dev/nx-remix/tools/nxr.py` | Runtime repo: `~/dev/nxnative`

Status: Phase 0 is closed. Native internal 4K (3840x2160) already renders 3D scenes
(see `docs/res4k.md`), with one blocking crash after pressing A at the title screen
(null return on G1M load, likely a fixed-size graphics sub-allocator).

## Repo Split (Concrete First, General by Construction)
1. `core/` -- Engine-agnostic tooling reusable on any `nxnative` Switch 1 game:
   - `DM_CTL` automation & deterministic pixel-diff harness
   - `passdump` / `shader_map.tsv` / `DM_NVN_CBDUMP` analyzers
   - Reusable MSL shader modules (AgX HDR, GTAO, rim-light, PBR sampler)
   - AST/pattern-based MSL shader patchers (covering permutations, not single files)
   - Local Python/MLX texture triage, upscaling, and PBR Normal/Roughness factory
2. `recipes/fe3h/` -- FE3H-specific artifacts only (zero copyrighted payloads):
   - Verified frame graph, shader role maps, constant-buffer layouts, binary patchers
   - 3D benchmark scene bookmarks (Garreg Mach courtyard / classroom)
3. `playbooks/` -- Reusable reverse-engineering procedures so future agents can repeat
   this exact process on Xenoblade, SMT V, BOTW, etc.

## Mandatory Plain-English Boundary Gate (Every Milestone)
Will is auditing boundaries and invariants, not raw lighting formulas. Before moving
past any milestone, output a 5-line report containing:
1. Exact boundary touched (pass index, binary offset, Metal slot, or file path).
2. One-sentence plain-English explanation of what changed and why.
3. Deterministic check result (compile status, crash-free boot, or 0% UI pixel diff).

## Hard Parallelization & Safety Rules
- **GAME LOCK:** ONLY Track 1 (main checkout) may launch `/Applications/Fire Emblem
  Three Houses.app`, write to `DM_CTL`, or touch live run folders in scratch.
  Tracks 2, 3, and 4 MUST stay 100% offline (read-only on scratch dumps, writing only
  inside their own git worktrees).
- Never save in FE3H. Never write to `~/Library/Application Support/nxnative/`.
- Always quit the FE3H app when done.
- Never commit game files, extracted assets, shader dumps, or keys.
- Never touch the Switch, WarpPoint, or `~/dev/nxnative-pr`.
- Plain commit messages (no co-author or "Generated with" trailers). Never push.
- Plain, direct technical docs. No emoji.

## The Four Parallel Tracks

### Track 1 (Main Checkout -- Opus 5.5) -- LIVE GAME OWNER
1. Fix the 4K post-title crash (`main+0x4e018c` G1M null return). Trace which
   fixed-size pool/sub-allocator runs out when 4K targets allocate, patch it cleanly,
   and confirm FE3H reaches the save list and loads into a 3D scene at 4K without crash.
2. Enable 16x AF using `nxnative`'s existing switch (check `env_switches.tsv`). Do NOT
   waste time fixing 1080p movie scaling yet.
3. Build a repeatable `DM_CTL` capture in `core/` + `recipes/fe3h/` for a 3D Garreg
   Mach Monastery courtyard or classroom scene. Capture stock 1080p vs. 4K+16xAF PNGs.
4. Run `passdump` and `DM_NVN_CBDUMP` on that 3D frame and save raw dumps to scratch
   (`.../nxremix/dumps/3d_scene/`) so Track 2 can inspect them offline.
5. Write `playbooks/internal_res_unlock.md`, commit, and pause for Will to merge Track 2.

### Track 2 (`nx-remix` worktree: `static-re` -- Fable 5.2) -- OFFLINE SHADER & BINARY RE
Never launches the game. Reads `~/dev/nxnative/dm/games/010055D009F78000/`
(`shader_map.tsv`, `shader_facts.tsv`, `pso_manifest.tsv`), scratch MSL files, and
`main.patched.bin`.
1. Classify FE3H shader families into `recipes/fe3h/shader_roles.json`:
   `SHADOW_DEPTH`, `ENV_WORLD`, `CHAR_CEL`, `SKYBOX_FOG`, `POST_PRE_UI`, `UI_2D`.
2. Locate shadow-map resolution allocations (512/1024 -> 4096) and LOD/culling
   distances in `main.patched.bin`, and build an idempotent patcher in
   `recipes/fe3h/patch_binary.py` (incorporating the 4K offsets from `docs/res4k.md`).
3. Write reusable MSL modules in `core/shaders/`:
   - `agx_hdr.metal` (pre-UI filmic tonemapping killing milky gray haze; zero UI touch)
   - `gtao.metal` (depth-buffer view-space normal reconstruction + horizon-based AO)
   - `char_npr_upgrade.metal` (warm silhouette rim light, warm shadow ramp, metal spec)
   - `env_pbr_sample.metal` (tangent-space normal + roughness sampling when bound)
4. Write reusable AST/pattern MSL patchers in `core/shader_patcher/` that inject these
   modules across matching shader permutations, with offline tests against scratch MSL.
5. Document procedures in `playbooks/shader_classification.md` and
   `playbooks/shadow_unlock.md`. Commit when done.

### Track 3 (`nxnative` worktree: `nxremix-hooks` -- Fable 5.2) -- OFFLINE METAL HOOKS
Lives in `~/dev/nxnative` (fresh worktree off `main`; never touch `~/dev/nxnative-pr`).
Follows `~/dev/nxnative/AGENTS.md` strictly. Never launches FE3H.
1. Audit `dm/gfx/nvn/nvn_mtl.m`, `docs/env_switches.tsv`, and
   `docs/agents/04-graphics.md` to confirm existing switches (do not rebuild 16x AF if
   already present).
2. Implement two minimal, opt-in env-gated hooks in `nvn_mtl` (off by default, zero
   stock regression):
   - `DM_EXPOSE_SCENE_DEPTH=1`: exposes the active 3D scene depth `MTLTexture` on a
     reserved Metal texture slot during post-process passes so `gtao.metal` can sample it.
   - `DM_TEX_DUMP_DIR` + `DM_TEX_OVERRIDE_DIR`: dumps deswizzled linear PNGs keyed by
     `xxHash64` of pixel bytes, and at runtime swaps in mipmapped ASTC/BC7 `.ktx2`
     overrides (`{hash}_albedo.ktx2`) while binding optional `{hash}_normal.ktx2` and
     `{hash}_rough.ktx2` to reserved Metal texture slots for `env_pbr_sample.metal`.
3. Verify `dmhost` compiles cleanly per `AGENTS.md` and write
   `docs/nxremix_hooks_proposal.md` with exact texture slot indices and build path so
   Track 1 can test it via `nxr.py start --host <path>`. Commit on branch.

### Track 4 (`nx-remix` worktree: `asset-factory` -- Opus 5.5) -- OFFLINE LOCAL MLX FACTORY
Never launches the game. Builds the $0 local Apple Silicon asset/PBR pipeline in
`core/assets/` so it runs locally after Will's Max plan ends.
1. `contact_sheet.py`: packs dumped `{hash}.png` textures into 5x5 (1024x1024) labeled
   grids with a JSON manifest.
2. `classify_mlx.py`: runs local Apple Silicon MLX VLM (`mlx-vlm`) on contact sheets to
   classify every hash into `UI_FONT`, `ANIME_CHAR`, `ENV_PBR`, or `SKYBOX`, outputting
   `recipes/fe3h/texture_rules.yaml`.
3. `build_pbr_cache.py`: class-specific local MPS/MLX processing:
   - `UI_FONT`: sharp alpha-preserving upscale only (zero diffusion hallucination)
   - `ANIME_CHAR`: clean anime line-art upscale preserving exact faces/crests
   - `ENV_PBR`: high-res upscale + local Normal & Roughness map synthesis with
     color-histogram locking to FE3H's original palette
   - Packs full mipmap chains into ASTC/BC7 `.ktx2` files matching Track 3's exact
     `{hash}_{albedo,normal,rough}.ktx2` contract.
4. Add `setup_venv.sh`, `README.md`, and synthetic end-to-end tests proving the full
   pipeline runs cleanly without real game files. Commit on branch.
