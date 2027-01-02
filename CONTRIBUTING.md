# Contributing to NXRemaster

How to share a recipe, or make one better. To play, you need none of this: see the [README](README.md).

You need Xcode, Homebrew and a clone of this repository: [docs/developers.md](docs/developers.md#working-on-the-project) has the steps. Do not work in the copy the
downloaded app keeps for itself: an update of the app replaces it.

## The Golden Rule: Zero Game Files
Every recipe in `recipes/<slug>/` must contain **only** metadata, shader keys, binary offsets/words, patch rules, and prompts:
- **Never commit:** `.nsp`, `.xci`, `.nup`, `.nca`, `.nso`, `.nro`, `.keys`, `.bin`, `.img`, `.png`, `.jpg`, `.webp`, `.ktx2`, `.astc`, `.dds`, `.metallib`, `.air`, `.gputrace`, or raw game dumps.
- **Never commit** machine-specific `/Users/<name>/` or `/home/<name>/` paths in `game.json` — use `~/` paths instead.

## Adding or Improving a Game Recipe
0. Look first: `python3 tools/nxremix.py lookup <title ID or engine>`.
1. Use the agent skill in [skills/nxremaster/SKILL.md](skills/nxremaster/SKILL.md) (or run `python3 tools/nxremix.py new-game ...`).
2. Confirm binary offsets (resolution, memory pools, shadow maps, draw/cull distances) and shader roles against live captures on your own copy of the game.
3. Add or update metadata in `recipes/<slug>/game.json`:
   - `title_id` (16 hex digits)
   - `game_version` (e.g. `"1.2.0"`)
   - `build_id`: the build ID of the game's `main` module (`new-game` fills it in). Offsets hold for that build only
   - `host_ref`: the nxnative repository and branch the recipe was made with. Use `nxremaster-one`, the engine every game runs on
   - `recommended`: the `res`, `shadows` and `shaders` to apply
   - `engine` (e.g. `"KTGL"`, `"Nintendo EPD (sead/agl)"`, `"Monolith"`, `"UE4"`, `"Unity"`)
   - `status`: `"draft"`, `"experimental"`, `"playable"`, or `"verified"`
   - `features`: list of working features (`res_unlock`, `ultrawide`, `fps_unlock`, `shadows`, `draw_dist`, `lighting`, `ao`, `ssgi`, `pbr_textures`, `shell_grass`, `clouds`)
4. Write the report. This is what makes a recipe useful to the next person:
   - `findings.json` `ladder`: where the game stands on each row of [playbooks/remaster_ladder.md](playbooks/remaster_ladder.md) (`done`, `partial`, `possible`, `blocked`, `untried`). Every feature you claim needs its row.
   - `findings.json` `findings`: what the code does not say. One entry per fact, with offsets, how you found it, and one line of evidence. **Include dead ends** (`"status": "dead_end"`).
   - `python3 tools/report.py --game <slug>` turns it into `REPORT.md`. Do not edit that file by hand.
   - Say only what you saw. "Not checked live" is a good sentence.
5. Validate before opening a PR:
   ```zsh
   python3 tools/validate_recipes.py --strict
   python3 -m unittest discover -s core/res_scaler/tests -t .
   python3 -m unittest discover -s core/scanner/tests -t .
   python3 -m unittest discover -s tools/tests -p "test_nxremix.py"
   python3 -m unittest discover -s tools/tests -p "test_validate_recipes.py"
   ```
   `test_texture_pack.py` needs numpy and Pillow. `sh core/assets/setup_venv.sh --minimal` puts them in a folder of their own:
   ```zsh
   core/assets/.venv/bin/python -m unittest discover -s tools/tests -p "test_texture_pack.py"
   ```
   The full list is in `.github/workflows/ci.yml`.

## Optional Texture Packs
Do not PR copyrighted textures or upscaled PNGs/KTX2s. Share only `texture_rules.yaml` and prompt templates; users generate their own pack locally with:
```zsh
python3 tools/nxremix.py upscale-char --game <slug>
python3 tools/nxremix.py export-prompts --game <slug> --out ~/games/<slug>/texture_pack
python3 tools/nxremix.py import-pack --game <slug> --pack ~/games/<slug>/texture_pack
```
