# core/scanner: a new game's roles and patch sites, drafted from structure

Works on any game nxnative has built with MSL sources. Reads the shader library and the binary in
place; writes only the files named on its command lines. Nothing here is specific to an engine.

| path | what |
|---|---|
| `msl_features.py` | One shader's MSL → a feature dict: stage, colour targets, texture taps with the class of their coordinates (varying / dependent / const / screen), literal output channels, light loops, tone-curve literals, vertex position class. Never raises on text it does not understand. |
| `shader_classifier.py` | Features (+ source paths, + pass dumps) → a role, a confidence and the reasons per shader. Writes draft `shader_roles.json` / `shader_patches.json`. `--truth` prints precision and recall against a truth map. |
| `binary_probe.py` | An AArch64 `main` → candidate render-size, shadow-map and pool sites, scored, with a draft table and recall against confirmed sites. |
| `cull_probe.py` | The `cull` group of the above: what limits how far away things are drawn. Distance tables that code indexes, functions named after a distance (games that kept symbols), and code that loads such a name. |
| `frame_inputs.py` | One dumped frame (`nxremix.py dump`) → where the game keeps what the added passes read: light shaders and slots, distances, shadow map, camera rows, and the numbers only rain has. |
| `draft_light.py` | One dumped frame → a first `passes.json` for `soft_light`, with a confidence, a reason and alternatives for every part (`nxremix.py draft-light`). `draw_list.py` reads the frame, NVN or Vulkan, into one list of draws. |
| `score_light.py` | A draft beside the `passes.json` a game really uses. Run it on every dump you have after changing a rule, and keep one game out while you write rules. |
| `shrink_dump.py` | A dump cut down for `tests/frames`: shader hashes, sizes, states and the camera's rows, nothing else. |
| `truth/<title id>.json` | Hand-checked roles of a finished game, in this vocabulary. Keys and labels only. |
| `tests/` | `python3 -m unittest discover -s core/scanner/tests -t .` |

```
# roles for every shader of a library, measured against FE3H's truth map
python3 -m core.scanner.shader_classifier --library <build>/shader/cache/b-<chain>.img \
    --truth core/scanner/truth/010055D009F78000.json

# with a frame's pass dump, and drafts written to the work folder
python3 -m core.scanner.shader_classifier --library <lib> --passdump <dump.txt> \
    --out-roles <work>/draft_roles.json --out-patches <work>/draft_patches.json

# candidate binary sites, compared with a recipe's confirmed profile
python3 -m core.scanner.binary_probe <main.patched.bin> \
    --known-profile recipes/fire-emblem-three-houses/fe3h_120.py --tsv <work>/res_candidates.tsv
```

`tools/nxremix_init.py new-game` runs both and writes a starter recipe folder.

How to read a result: a role with confidence under 0.6 is a candidate, and its `runner_up` is the
other reading. The three evidence layers are named in every reason line (`msl:`, `source:`,
`pass:`). Measured accuracy and its limits: `docs/v1_platform_handoff.md`.

Draw distance: FE3H's three known tables are the top three of its six hits. Bayonetta's hits are game logic, so read the
code around a table before patching it, then prove it with an absurdly short value.

Adding a rule: features go in `msl_features.extract` (keep them counts and flags, not names),
scores in `_score_pixel` / `_score_vertex`, each with a reason a person can check against the
shader. Then run `--truth` and look at what moved.
