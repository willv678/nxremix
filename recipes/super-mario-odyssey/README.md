# Super Mario Odyssey (`0100000000010000`)

Engine: **Nintendo EPD (`sead/agl`)** | Tested Build: `v0` (`1.0.0`, `nnSdk-3_5_1`) | Status: **`verified`**

Built via `nxnative` (`/Applications/Super Mario Odyssey.app`, 9.1 GB, 27,212 shaders, chain `e467dfaeb0f3`). Run live in Cap Kingdom, on the Dark Side, in New Donk City and in Sand Kingdom.

The table is from the first port, before the new look. Current numbers: `look-cost` in findings.json.

## Verified Resolutions & Performance (Apple Silicon, 16× AF)

All resolutions were verified live via `passdump` on the G-buffer MRT, D32F depth, bloom pyramid, HDR compose, post-FX, and swapchain targets (not just swapchain crop):

| Tier | Internal G-Buffer | Bloom | Host Pool | Frame Time p50 | GPU p50 | Scene / Notes |
|---|---|---|---|---|---|---|
| Stock (900p) | `1600×900` | `400×225` | 3.2 GiB stock | `16.67 ms` (60.0 fps) | `6.58–7.48 ms` | Intro & Cap Kingdom, locked 60 |
| `1080p` | `1920×1080` | `480×270` | 3.2 GiB stock | `16.67 ms` (60.0 fps) | `6.89 ms` | Cap Kingdom, locked 60 |
| `1440p` | `2560×1440` | `640×360` | 6 GiB (`dmhost-6gb`) | `16.67 ms` (60.0 fps) | `9.35 ms` | Darker Side of the Moon, locked 60 |
| `4k` (`2160p`) | `3840×2160` | `960×540` | 6 GiB (`dmhost-6gb`) | `16.66 ms` (60.0 fps) | `9.65–10.33 ms` | Darker Side of the Moon, locked 60 |

### 120 Hz / Unlocked Framerate Test (Honest Findings)
- **Measured `120.0 fps` locked in-game** at `1080p` on Darker Side of the Moon using `DM_PRESENT_INTERVAL=display DM_PRESENT_HZ=120 DM_PRESENT_LINK=2 DM_VSYNC_HZ=120`:
  - `frame time p50`: **`8.27–8.32 ms`** (`120.0–120.1 fps`)
  - `GPU p50`: **`5.94–6.33 ms`** (2+ ms spare headroom inside the 8.33 ms budget)
  - `CPU`: `60%` of 1 core (`1.9 W`)
- **Measured `210–262 fps` uncapped** (`DM_PRESENT_HZ=0`) on the `1080p` menu/title loop (`frame time p50 3.63 ms`, `GPU p50 2.38 ms`).
- **Caveat (why `fps_unlock` is intentionally NOT claimed):** Super Mario Odyssey `1.0.0` uses **fixed-timestep 1-frame = 1/60 s simulation logic**. Disassembly of `sead::GameFrameworkNx::procCalc_` (`0x731fdc`) confirms it passes no delta-time float, and `al::getNerveStep` (`0x959c8c`) is an integer frame counter with no global `StepRate` / `VFR` multiplier in `sead` or `al`. Running raw `120 Hz` presentation makes Mario run and animations advance at **2× real-time speed** (confirmed by holding `LRight~0.8` s and comparing travel distance). Normal gameplay stays at a rock-solid **60.0 fps** unless host-side frame generation or a full per-actor tick rewrite is added.

## Confirmed Binary Sites (`v0` / `1.0.0`, `main.patched.bin`, 39,606,640 bytes)

All 11 sites are encoded in [res_profile.py](res_profile.py):
- `0x536f7c` (`boot`, fixed): `bl nn::oe::EnableGamePlayRecording` → `nop` (fixes `v0` / `nnSdk-3_5_1` null-proxy crash at `sdk+0x14f778` during `nninitStartup`).
- `0xa583b4`, `0xa583c8` (`unclamp`, fixed): `csel` clamps in `al::GraphicsQualityInfo::calcRenderResolution` → `nop` (removes the hardcoded `1600×900` cap).
- `0x51537c`, `0x515380` (`res`): `initAgl` docked width/height (`w22`, `w23`).
- `0x53667c`, `0x536680` (`res`): `sead::GraphicsNvn::setWindowCrop` docked width/height (`w3`, `w4`).
- `0x8a6400` (`pools`): `AglHeap` (`0x0aa00000` stock; scaled up to `570 MiB` at 4K).
- `0x8a6434` (`pools`): `agl::utl::DynamicTextureAllocator` pool (`0x06400000` stock; scaled up to `404 MiB` at 4K).
- `0x5157b8` (`pools`): `sead::RootHeap` (`0xbfc00000` stock; grows by `agl_heap` delta, since `dyn_tex` sits inside `agl_heap`).
- `0x536f44` (`pools`): `nn::os::SetMemoryHeapSize` (`0xc8000000` stock; grows by `agl_heap` delta; stays under the 32-bit `movz` 4 GiB ceiling even at `4K + 4096` shadows).

## The look

Two passes of our own, set up in [passes.json](passes.json) and explained in [added_passes.md](../../docs/added_passes.md):

- `soft_light`, right after the game's light pass: shade where things meet, and a little light bounced from bright surfaces.
- `finish`, after the tone map and before the HUD: smooth edges, light sharpening, deeper darks, richer colour.

They hook whole programs (`alDeferredShading`, `alHdrCompose`), so every kingdom gets them. Seen in Cap Kingdom, on the Dark Side,
in New Donk City and in two places in Sand Kingdom. The older patches in `shader_patches.json` changed single shaders and reached
only Cap Kingdom and the Dark Side; they are kept but no longer used. `air_light` (sun beams) works and is left out: it put a grey
veil over New Donk City and no place gained from it.

Apply with: `python3 tools/nxremix.py apply --game super-mario-odyssey --res 1440p --shadows 4096 --shaders remastered`

## Verified Live Shader Keys (`passdump`)

Confirmed in Cap Kingdom (`F11474`) and correctly classified by `core/scanner/shader_classifier.py`:
- `1068aa25d67ab129` — **`COMPOSITE_TONEMAP`** (`/ShaderData/alHdrCompose.szs/alHdrCompose.sharcb#BAHS@0xb3428`)
- `5345f3231650f0b7` — **`POST_FX`** (`/SystemData/AglResource.szs/.../agl_technique_pfx.sharcb`)
- `9b13e5d9ac99442e` — **`POST_FX`** (`/ShaderData/alProgramShader.szs/alProgramShader.sharcb#BAHS@0xdf78`, final blit)

## Verified Shadow Map Unlock (`2048` & `4096`)

Both world shadow maps are unlocked in [shadow_patches.py](shadow_patches.py) while keeping actor shadow maps at `256×256` (avoiding `DynamicTextureAllocator` exhaustion):

- `0xa1df64..0xa1df6c`: `al::ShadowDirector::update` `ShadowMapSize` clamp (`2048` max) → `mov w8, #<size>; nop; nop` before `agl::sdw::ShadowMap::setSize` (`0xbc0274`). Scales the main `D32F` directional shadow map (`shadow_map_depth`) and keeps `adjustTexelStable` / projection snapping in sync automatically.
- `0xa18088` → stub at `0xbf1840` (executable zero-padding after `TEXT_END` `0xbf1838`): guarded `>= 512.0f` hook on `al::DepthShadowMapDirector::createDepthTexture` (`0xa18110`). Scales `R16` static/baked stage depth shadow maps (`DepthShadowMapDepthTex`) while leaving `256×256` actor shadows untouched.

Verified live via `passdump` (`tools/nxremix.py apply`):
- **`1080p` + `shadows 2048` (Cap Kingdom, stock `3285 MiB` `app_pool`):** both `D32F` (`ser=35362`) and `R16` (`ser=38315`) bumped from `1024×1024` → **`2048×2048`**, locked `60.0 fps` (`16.66 ms`, `GPU p50 6.82–8.22 ms`).
- **`1080p` + `shadows 4096` (Cap Kingdom, `3840 MiB` `dmhost-6gb`):** both `D32F` (`ser=35390`) and `R16` (`ser=38343`) bumped from `1024×1024` → **`4096×4096`**, actor shadows stayed `256×256`, locked `60.0 fps` (`16.66 ms`, `GPU p50 8.62 ms`).
- **`1440p` + `shadows 4096` (Darker Side of the Moon, `6144 MiB` `dmhost-6gb`):** both `D32F` (`ser=35313`) and `R16` (`ser=38220`) bumped from `2048×2048` → **`4096×4096`** with `sc=0,0,4096,4096` / `vp=0,0,4096,4096`, actor shadows stayed `256×256`, locked `60.0 fps` (`16.66 ms`, `GPU p50 8.17 ms`).
- **`4k` + `shadows 4096` (Darker Side of the Moon, `6144 MiB` `dmhost-6gb`):** native `3840×2160` G-buffer + both `D32F` (`ser=35313`) and `R16` (`ser=38220`) at **`4096×4096`**, actor shadows stayed `256×256`, locked `60.0 fps` (`16.67 ms`, `GPU p50 11.80 ms`, `os_heap` `3920 MiB`).
- **`POOL_HEADROOM` for `4096`:** `tools/nxremix.py` adds `+320 MiB` `agl_heap` and `+272 MiB` `dyn_tex` (and bumps `root_heap`/`os_heap`/`app_pool_mb` accordingly) when `4096` shadows are active, keeping `1080p` + `2048` safely inside stock `3285 MiB`.

**Correction (2026-12-23):** `4k` + `4096` crashed while loading Cap Kingdom; it had only been run on the Dark Side. One shadow map
there lives in the scene heap, not the texture pool. `POOL_HEADROOM` now also gives `root_heap` and `os_heap` 64 MiB (16 for `2048`),
so `os_heap` is `3984 MiB`. 60 fps in Cap Kingdom, GPU p50 about 13 ms. A copy patched before this needs `apply --shadows 4096` again.

## Draw Distance

`apply --draw-dist far` doubles the far limit (`0x843878`) and the detail distance (`0x1880908`). Stock against `far` at 1080p:
Cap Kingdom 1208 → 1252 draws a frame, Dark Side 1021 → 1024 (60 fps, same GPU time). Control runs with tiny values prove both
sites. Not walked through a large kingdom yet, and not run at 4K.

**Correction (2026-12-22):** the stock 3285 MiB pool is too small for 1080p. The recipe now sets 3840, and gives 2048 shadows
their own texture room.

## Host and memory

The host is nxnative's `nxremaster-one`, as for every game. `apply` works out the memory a resolution and shadow size need and sets
`DM_APP_POOL_MB`; no hand-made 6 GiB host is needed any more.

**Correction (2026-12-29):** New Donk City aborted while loading at 4K, with any shadow size. The scene heap was too small. The recipe
gives it 96 MiB more at 4K (`scene-heap-4k` in findings.json). A copy patched before this needs `apply --res 4k` again.
