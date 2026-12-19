# Contributing to NXRemaster

Thank you for helping grow the community library of Switch game remaster recipes!

## The Golden Rule: Zero Game Files
Every recipe in `recipes/<slug>/` must contain **only** metadata, shader keys, binary offsets/words, patch rules, and prompts:
- **Never commit:** `.nsp`, `.xci`, `.nup`, `.nca`, `.nso`, `.nro`, `.keys`, `.bin`, `.img`, `.png`, `.jpg`, `.webp`, `.ktx2`, `.astc`, `.dds`, `.metallib`, `.air`, `.gputrace`, or raw game dumps.
- **Never commit** machine-specific `/Users/<name>/` or `/home/<name>/` paths in `game.json` — use `~/` paths instead.

## Adding or Improving a Game Recipe
1. Use the agent skill in [skills/nxremaster/SKILL.md](skills/nxremaster/SKILL.md) (or run `python3 tools/nxremix.py new-game ...`).
2. Confirm binary offsets (resolution, memory pools, shadow maps, draw/cull distances) and shader roles against live captures on your own copy of the game.
3. Add or update metadata in `recipes/<slug>/game.json`:
   - `title_id` (16 hex digits)
   - `game_version` (e.g. `"1.2.0"`)
   - `engine` (e.g. `"KTGL"`, `"Nintendo EPD (sead/agl)"`, `"Monolith"`, `"UE4"`, `"Unity"`)
   - `status`: `"draft"`, `"experimental"`, `"playable"`, or `"verified"`
   - `features`: list of working features (`res_unlock`, `ultrawide`, `fps_unlock`, `shadows`, `draw_dist`, `lighting`, `ao`, `ssgi`, `pbr_textures`, `shell_grass`, `clouds`)
4. Validate before opening a PR:
   ```zsh
   python3 tools/validate_recipes.py --strict
   python3 -m unittest discover -s core/res_scaler/tests -t .
   python3 -m unittest discover -s core/scanner/tests -t .
   python3 -m unittest discover -s tools/tests -p "test_nxremix.py"
   python3 -m unittest discover -s tools/tests -p "test_validate_recipes.py"
   python3 -m unittest discover -s tools/tests -p "test_texture_pack.py"
   ```

## Optional Texture Packs
Do not PR copyrighted textures or upscaled PNGs/KTX2s. Share only `texture_rules.yaml` and prompt templates; users generate their own pack locally with:
```zsh
python3 tools/nxremix.py upscale-char --game <slug>
python3 tools/nxremix.py export-prompts --game <slug> --out ~/games/<slug>/texture_pack
python3 tools/nxremix.py import-pack --game <slug> --pack ~/games/<slug>/texture_pack
```
