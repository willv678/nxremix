> **History, not instructions.** Written before the launcher cleanup and the Mac app; both are done. Current notes: [CLAUDE.md](../../CLAUDE.md).

# NXRemix Launcher Cleanup & Roadmap Plan

## Goal Description
Turn [launcher.py](../../tools/launcher.py) from a 32-preset developer harness into a clean, game-friendly launcher right now (Phase 1, fast/low-risk), while clearly laying out the larger architecture phases (Universal `NSP` -> `nxnative` -> Recipe Skill, and Native SwiftUI Library app modeled after [WarpPoint](WarpPoint)) for later execution.

### Why `nxnative` Is Needed & Where the Repo Fits
- **`nxnative` is required as the runtime engine:** `nxnative` compiles/translates Switch binaries and NVN shaders into native Apple Silicon apps (`dmhost` + readable `.metal` shaders). `nx-remix` does not emulate Switch code directly — it patches `nxnative`'s copy of the binary, rewrites its translated Metal shaders, swaps PBR texture overrides, and runs the `dmhost` binary cleanly in a sandbox.
- **Starter-recipe tooling already partially exists:** [nxremix_init.py](../../tools/nxremix_init.py) (`new-game`) already scans an `nxnative`-built `.app` + shader cache via `core/scanner/` to generate a draft `recipes/<slug>/` folder.

---

## User Review Required

> [!IMPORTANT]
> Only **Phase 1** is proposed for immediate implementation ("sub-5-minute cleanup") before you test FE3H. **Phase 2 (Universal Remaster Skill)** and **Phase 3 (Native SwiftUI Library App)** are outlined below for alignment and will **not** be started until you ask.

> [!NOTE]
> `xcrun metal` (`MetalToolchain`) is currently missing on this Mac, so only shader sets with pre-built `.metallib` caches on disk (such as `phase6_fast_1440p`, 261 shaders) can be switched to immediately without Xcode's Metal Toolchain. Phase 1 will mark unbuilt presets clearly in the UI so you don't hit an unexpected compile error while testing.

---

## Proposed Changes

### Phase 1 — Clean Up `tools/launcher.py` Right Now (In Scope on Approval)

#### [MODIFY] [launcher.py](../../tools/launcher.py)
1. **Curated Profiles instead of 32 `phase1..phase6_*` dev dumps:**
   - Map user-facing labels to underlying recipe sets when present:
     - `Remastered — Recommended (1440p Fast)` -> `phase6_fast_1440p`
     - `Remastered — Full Foliage & Clouds` -> `phase6g_fast`
     - `Remastered — Water & Sky` -> `phase6_fast_water`
     - `Remastered — Balanced (Lighter GPU)` -> `phase5`
     - `Original (Stock Switch Look)` -> `stock`
   - Add an **`Show all 32 dev presets (Advanced)`** checkbox (off by default) so developer/experimental sets stay hidden unless explicitly enabled, plus indicate `(built)` vs `(needs Metal Toolchain)` based on whether `.metallib` files exist on disk.
2. **Per-Game Library Sidebar + Saved Profiles:**
   - Replace the tiny top dropdown with a clean two-pane layout (`Games` list on the left showing discovered recipes + app/host status; `Play & Customize` card on the right for the selected game).
   - Keep pure checkboxes for everything modular (`HD Clouds (2048x2048)`, `Extended Grass Draw Distance`, `MetalFX Upscale`, `Show Metal FPS HUD`, `macOS Audio`, `Experimental Shell Grass`) plus `Render Resolution` and `Shadow Map`.
   - Store named per-game profiles in `<work>/launcher_profiles.json` (defaulting to an agent-seeded `"Recommended"` profile) with **Save Profile...** / **Delete** controls so custom per-game tweaks persist separately from `game.json`.
3. **Reinstall Desktop Bundle:**
   - Re-run `python3 tools/launcher.py --install-app` to update `~/Applications/NXRemix Launcher.app`.

#### [MODIFY] [test_launcher.py](../../tools/tests/test_launcher.py)
- Add unit tests covering curated profile filtering, advanced dev-preset toggle mapping, built-cache detection, and per-game named profile save/load/delete in `<work>/launcher_profiles.json` (with existing real-save path refusal preserved).

---

### Future Phases (For Later — Not Started Now)

#### Phase 2 — Universal Game Remaster Skill (`NSP/XCI -> nxnative -> Recipe`)
- Finish wiring `new-game` into `tools/nxremix.py` (per `docs/v1_platform_handoff.md`).
- Create a dedicated agent Skill (`SKILL.md`) that guides an agent given an `.nsp`/`.xci`:
  1. Run `nxnative` build/extract to produce the macOS `.app` and shader library (`b-<chain>`).
  2. Run `nxremix.py new-game` + `core/scanner/` to classify shaders and probe AArch64 render/shadow/grass sites.
  3. Confirm binary offsets (`res_profile.py`, `patch_binary.py`), apply curated remaster passes + PBR asset overrides, verify with headless capture + `core/critic/compare.py`, and output an initial `"Recommended"` launcher profile.

#### Phase 3 — Native SwiftUI Library App (`WarpPoint` Base)
- Port the macOS SwiftUI architecture from [WarpPoint/app/mac/Sources](WarpPoint) (`Library.swift`, `LibraryView.swift`, `GameDetail.swift`, `DropTarget.swift`, `Setup.swift`):
  - **Library grid** of remixed Switch `.app`s + drag-and-drop `.nsp`/`.app` **Add Game** workflow.
  - **Per-game sheet** with toggle switches, profile switcher, and embedded `dmhost` / pre-built `.metallib` packaging (removing external dependencies on `~/dev/nxnative` worktree paths for clean distribution).

---

## Verification Plan

### Automated Tests (After Phase 1 Edits)
Run:
```bash
python3 -m unittest tools.tests.test_launcher tools.tests.test_nxremix core.tests.test_core.BinaryPatch -v
```
Reinstall the `.app` and verify headless state/launch wiring:
```bash
python3 tools/launcher.py --install-app
python3 tools/nxremix.py status --game fire-emblem-three-houses --json
```

### Manual Verification
1. Open `~/Applications/NXRemix Launcher.app`.
2. Confirm the left Games list loads `fire-emblem-three-houses`, the **Graphics Profile** selector shows clean human names (instead of `32` `phase*` presets), **Recommended** defaults to `phase6_fast_1440p` with HD Clouds + Extended Grass Draw Distance checked, and toggling **Show all dev presets** reveals the full list.
3. Click **Save Profile...**, adjust checkboxes, switch back to `Recommended`, and confirm the saved profile restores cleanly.
4. Click **Apply & Play** and verify FE3H launches cleanly without rebuilding shaders.
