# core: engine-agnostic tooling

Works on any Switch 1 game nxnative has built. Game-specific choices live in `recipes/<game>/`.
Everything here reads game files and the shader library in place and writes nothing game-derived
inside the repository.

| path | what |
|---|---|
| `nxn.py` | Finds nxnative, imports its modules, reads `shader_map.tsv` and a shader library (`Library`). |
| `shader_classify/ktgl_reflect.py` | KTGL engine names: technique, feature list, sampler slots, uniform offsets. |
| `shader_classify/passdump.py` | Reads a pass dump: targets and draws per pass, pass kinds, the composite candidate. |
| `shader_classify/classify.py` | Rule engine and CLI: recipe rules → `shader_roles.json`, with cross-checks. |
| `shaders/*.metal` | Reusable MSL modules: `agx_hdr`, `gtao`, `char_npr_upgrade`, `env_pbr_sample` (replacement normal / roughness, and parallax occlusion mapping from the height in the normal map's alpha). Each states its contract and tunables at the top. `reference.py` mirrors the colour math and the parallax geometry in Python. `slots.json` mirrors the texture slots of nxnative's hooks contract (depth 1, normal 2, roughness 3). |
| `shader_patcher/msl.py` | Structural view of a translated pixel shader: declarations, sample / fetch statements, dataflow, and insert-only edits. |
| `shader_patcher/patchers.py` | The four patchers. They find hooks by structure, so one patcher covers every permutation. |
| `shader_patcher/apply.py` | CLI: apply a recipe's patches across all matching shaders, optionally compile-check them. |
| `tests/` | `python3 -m unittest discover -s core/tests -t .` |

A patch only adds lines to a shader. With its module strength at 0, or with the host texture it
needs left unbound, the patched shader computes what the stock one did.

`tools/nxremix.py` is the front end for a game's recipe: it applies the binary and shader patches to
a work-folder copy of the app's game code and starts the host with the matching switches.
