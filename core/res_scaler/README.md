# core/res_scaler: internal resolution patcher

Patches a game's own render size in a work-folder clone of nxnative's `main.patched.bin`, for any
16:9 target, and sizes the game's memory pools to match. Standard library only.

```
python3 -m core.res_scaler --tiers                          # sizes and memory per tier
python3 -m core.res_scaler <clone>/main.patched.bin --status
python3 -m core.res_scaler <clone>/main.patched.bin --res 1440p     # 1800p, 2160p, 4k, 2560x1440
python3 -m core.res_scaler <clone>/main.patched.bin --revert        # stock, byte for byte
python3 -m core.res_scaler --table 1440p                    # the same patch as a table
```

Then start the host on the clone with the `DM_APP_POOL_MB` the tool prints
(`nxr.py start <run> --dm <clone>`). It refuses to write to the installed app or to nxnative's build
folder.

| file | what |
|---|---|
| `arm64.py` | The instruction encodings a size patch needs (`movz`, `movk`, the `orr` immediate form) and their decoders. |
| `tiers.py` | Tier names, the 16:9 checks, and the memory model: pools grow with the pixel count from one measured point. |
| `patcher.py` | Sites, groups, plan / apply / revert / status, table output. Game-agnostic. |
| `games/fe3h_120.py` | The FE3H 1.2.0 profile: 27 sites in five groups. Game-specific; it moves to the recipe folder once Track 1's merge there is done. |
| `tables/*.tsv` | The FE3H patch per tier as offset / kind / was / now / note, the format `core/patch_table.py` applies. Generated; a test keeps them in step. |
| `tests/` | `python3 -m unittest discover -s core/res_scaler/tests -t .` |

Rules the patcher keeps:
- Every site must hold its stock word or a word this tool writes, or nothing is changed.
- Applying twice changes nothing the second time. Going from one tier to another gives the same
  bytes as going there from stock.
- `--revert` and `--res 1080p` restore the stock words.
- Groups are independent (`--groups res,pools`, `--with text`). The default set is the profile's.

What has run live and what has not: `res` and `pools` at 3840x2160 are Track 1's rows, byte for
byte (a test pins them). The `output`, `ui2d` and `text` groups and the 1440p and 1800p memory
sizes were worked out offline and have not been run. See `playbooks/viewport_2d_scaling.md`.

Adding a game: write a `games/<game>.py` with its sites and one measured memory point, and add it
to `games/__init__.py`.
