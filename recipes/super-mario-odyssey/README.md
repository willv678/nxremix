# Super Mario Odyssey (`0100000000010000`) — Draft Recipe

Engine: **Nintendo EPD (`sead/agl`)** | Tested Build: `v0` (`1.0.0`, `nnSdk-3_5_1`) | Status: **`draft`**

Scaffolded via `tools/nxremix.py new-game` from `/Applications/Super Mario Odyssey.app` (9.1 GB, 27,210 translated Mac shaders, chain `ac039319bdb1`).

## Out-of-Sample Scanner Findings
Running `core/scanner` on Nintendo EPD's 27,210-shader library uncovered and fixed three real cross-engine gaps (now fixed in `core/`):
1. **`shader_map.tsv` integration:** `b-<chain>.img` reflection JSON only stores `<pkg>#<idx>`, hiding RomFS archive paths from `SOURCE_TOKENS`. `shader_classifier.extract_library()` and `tools/nxremix_init.py` now read `shader_map.tsv` automatically.
2. **Expanded engine-agnostic tokens + 3D LUT heuristic:** Added `hdrcompose`, `prepasslight`/`deferredshading`/`lght_lpp`, `shadowmask`/`depthshadow`/`technique_shdw`, `postprocess`/`vignett`/`technique_pfx`, `renderfog`/`volfog`, `rendersky`/`cloudlayer`, and `texture3d` LUT detection.
   - Classified `alDeferredShading` (664), `agl_technique_lght_lpp` (100), `alPrepassLight` (42), `alHdrCompose` (2,604), `alOceanCloudShader`/`alRenderCloudLayer`/`alRenderSky` (144), and `agl_technique_shdw`/`alStaticDepthShadowShader` (368+).
3. **Binary probe false-positive filtering:** Added packed 2-byte ASCII tag filtering (`"03"`, `"PN"`, `"PL"`) and `adrp`+`add` heap-label annotation (demoting `AudioHeap` / `AudioStationedResourceHeap`).

## Confirmed Binary Candidate Sites (`v0` / `1.0.0`)
Disassembled from `main.patched.bin` (`39,606,640` bytes):
- `0x51537c` / `0x515380`: `mov w22, #0x640` / `mov w23, #0x384` (docked `1600x900`)
- `0x515420` / `0x515424`: `mov w6, #0x500` / `mov w7, #0x2d0` (handheld `1280x720`)
- `0x53667c` / `0x536680`: `mov w3, #0x640` / `mov w4, #0x384` (docked `1600x900`)
- `0x5366b8` / `0x5366bc`: `mov w3, #0x500` / `mov w4, #0x2d0` (handheld `1280x720`)
- `0x515564`: `725 MB` (`StationedResourceHeap`)
- `0x535958`: `70 MB` (`EffectSystemHeap`)

These remain unpatched (`res_profile.py` is intentionally empty) until verified live on a booting build.

## Known Blocker for Live `v0` Boot
- The supplied NSP is `v0` (`1.0.0`, `nnSdk-3_5_1`), whereas `nxnative`'s profile `0100000000010000` targets **`v393216` (`1.4.1`, `nnSdk-7_3_2`)**.
- Running `v0` hits a null dereference at `sdk+0x14f778` during `nninitStartup` (`sdk+0x3cb738` returns null).
- **Next step:** supply the `1.4.1` (`v393216`) update NSP, rebuild with `nxnative`, re-run `new-game`, capture a Cap Kingdom `passdump`, and promote `status` to `experimental` -> `playable` -> `verified`.
