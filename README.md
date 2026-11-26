<h1 align="center">
  <img src="docs/img/wordmark-light.png#gh-light-mode-only" height="72" alt="NXRemix">
  <img src="docs/img/wordmark-dark.png#gh-dark-mode-only" height="72" alt="NXRemix">
</h1>

<p align="center">
  <b>Switch games, remastered by agents. Native on Apple Silicon.</b><br>
  NXRemix reads a game's own shaders, rewrites its lighting, rebuilds its textures,<br>
  checks every change against the real frame, and shares the result as a recipe with no game files in it.
</p>

<p align="center">
  <img alt="Apple Silicon: native" src="https://img.shields.io/badge/Apple%20Silicon-native-8b5cff?style=flat-square&labelColor=1b1730">
  <img alt="Metal: MSL rewrites" src="https://img.shields.io/badge/Metal-MSL%20rewrites-ff5e7e?style=flat-square&labelColor=1b1730">
  <img alt="Runs on nxnative" src="https://img.shields.io/badge/runs%20on-nxnative-ffba49?style=flat-square&labelColor=1b1730">
  <img alt="Phase 0: done" src="https://img.shields.io/badge/phase%200-done-78dcbe?style=flat-square&labelColor=1b1730">
  <img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-9ea6bc?style=flat-square&labelColor=1b1730">
</p>

<p align="center">
  <img src="docs/showcase/hero.webp" width="100%" alt="Fire Emblem: Three Houses: a glowing seam wipes across the courtyard, a battle and the classroom, turning the stock Switch frame into the remastered target look">
</p>

<p align="center"><sub>
  Fire Emblem: Three Houses. <b>On the left:</b> the game untouched, running via nxnative.
  <b>On the right:</b> our target, a mockup of what <i>should</i> be achievable with the same frame.
</sub></p>

---

## Sharper mud is still mud

Run a 2019 Switch game on an M-series Mac (or any piece of tech in the past 5+ years) and you have far more GPU than it will ever ask for.
4K, 60 fps, no problem. Yet it still looks like an Xbox 360 game: milky tonemapping, soft shadow maps, no
ambient occlusion, 512px textures on every wall. Upscalers, like what most emulators employ, can't fix that. DLSS and MetalFX
reconstruct pixels, but they don't add light that was never rendered.

NXRemix goes after the ingredients instead. Thanks to some people much smarter than me, we have access to the internals and don't have to guess from the outside anymore.

[nxnative](https://github.com/seedds/nxnative) runs Switch games as native Apple Silicon apps,
and it translates every one of the game's shaders into **readable Metal Shading Language**.
That's our opening. The renderer stops being this black box and becomes source code an agent can
read, reason about and rewrite: find the tonemap pass, swap in a filmic curve, inject contact
shadows from the depth buffer, give the cel-shader a rim light. Then render the exact same frame
again and prove it got better.

<p align="center">
  <img src="docs/img/loop.png" width="100%" alt="The loop: 01 Run (nxnative runs the game natively on Metal), 02 Read (frame graph, passes, uniforms, textures), 03 Rewrite (agents edit the game's own shaders and assets), 04 Judge (same frame, stock vs new, pixel diff plus vision critic; not better, try again), 05 Recipe (diffs, rules, prompts, zero game files)">
</p>

## The target

Three scenes, three different problems. Every pair is the same frame: stock on the left, what
I'm going for on the right, plus a 2x crop so you can actually see the difference.

<table>
<tr><td>
<b>Garreg Mach courtyard.</b> Right now the ground has no idea anyone is standing on it. The target has an
actual sun, a real cast shadow, contact shadows under the knees, and cobblestones with some depth to them.
<img src="docs/showcase/compare-courtyard.jpg" width="100%" alt="Courtyard: stock vs target, with a 2x crop of Byleth kneeling, flat ground on the left and a hard cast shadow on lit cobblestone on the right">
</td></tr>
<tr><td>
<b>Battle.</b> A flat green floor and a clear-blue skybox. The target has depth, haze, golden-hour light
and grass you'd believe. Same camera, same units, same UI.
<img src="docs/showcase/compare-battle.jpg" width="100%" alt="Battle view: stock vs target, with a 2x crop of the archer standing on flat ground on the left and dense lit grass on the right">
</td></tr>
<tr><td>
<b>Classroom.</b> This one's my favorite. Look at the curtain: stock is dim, even and grey, and the target
has sunlight pouring through it, dust in the air, and wood and stone that actually react to light.
The dialogue box and the portrait don't change at all, which is the point.
<img src="docs/showcase/compare-classroom.jpg" width="100%" alt="Classroom: stock vs target, with a 2x crop of the curtain and window, flat on the left and a sunbeam with dust on the right">
</td></tr>
</table>

<sub>Full honesty: the right-hand frames are mockups an image model made from the stock screenshots.
They're the bar, not results. I'll swap in real NXRemix captures as milestones land.</sub>

## How it gets there

| Layer | What changes | How |
|---|---|---|
| **Shaders** | Tonemap, AO, rim light, shadow filtering, cel-shading | Edit the game's translated MSL by shader key, rebuild only those libraries, point `DM_MSL_DIR` at them. Pattern rules, not hand patches, so one rule covers every permutation. |
| **Engine** | Internal resolution, shadow map size, LOD distance | nxnative's own switches first; ExeFS patches where the engine hardcodes a number. |
| **Textures** | Walls, ground, wood, skyboxes | Dump, classify by what each texture *is* (UI, anime face, stone, sky), then upscale and generate normal and roughness maps per class, locally on the Mac. Faces and UI are never repainted. |
| **The critic** | Nothing, on purpose | Every change renders the same deterministic frame (`DM_DETCLOCK`) and gets diffed against stock: pixels for the UI, a vision model for "did faces survive". |
| **Recipe** | What you share | Shader diffs, rules, prompts, scene scripts. Kilobytes. Apply it to your own copy of the game. |

Why not just slap a real-time AI filter over the frame? Because it boils between frames, mutates
faces and melts UI text. NXRemix does the heavy AI work once, offline, and then the game runs on
plain, deterministic Metal at full frame rate.

## Where it is today

Phase 0 is done for now. That's why I'm starting this repo: to track everything in public.

- [x] One pixel shader rebuilt from MSL through nxnative's own build steps, **byte-identical to
  stock** when unedited (`tools/psrebuild.py`).
- [x] FE3H's tonemap and composite pass found in the frame graph (fragment `1abcf3e67b889673`).
- [x] A first grade injected into it and running live in the game, from a recipe that contains
  no game code (`recipes/fire-emblem-three-houses/shaders/grade_v1.metal`).
- [x] Live shader reload: swap the rebuilt shader and see before and after in the same run
  (a small nxnative change, in a local branch for now).
- [ ] **Milestone 1:** a 3D benchmark scene and a verified frame graph: depth, shadows, world,
  characters, the last pass before the UI, camera and light in the uniforms.
- [ ] **Milestone 2:** AgX filmic tonemapping before the UI, plus resolution and shadow map
  unlocks. Proven UI-untouched by pixel diff.
- [ ] **Milestone 3:** GTAO contact shadows and the character cel-shader upgrade: rim light, warm
  shadow ramps, cleaner metal.
- [ ] **Milestone 4:** runtime texture swaps and a local PBR material factory for stone, wood and
  terrain.

The full plan is in [docs/vision.md](docs/vision.md); the Phase 0 write-up, with every command,
is in [docs/phase0.md](docs/phase0.md).

## Beyond Fire Emblem

FE3H is the first target because I want to play it again. It also has gorgeous art and a great
style that's held back by its renderer. Nothing about the approach is FE3H-specific, though. Each
game gets a recipe; the tools, the shader rules and the playbooks for finding a frame graph are
shared. Most Switch games sit on a handful of engines (Koei Tecmo's, Unreal 4, Unity, Monolith
Soft's, Nintendo's own), so one engine adapter carries a whole shelf of games.

What's next isn't locked in. The big one I want is the new Fire Emblem, Fortune's Weave. After
that: once this is proven on Switch 1, seeing how much better newer Switch 2 games can look too.

## Repo layout

```text
tools/          the runner, shader rebuild, MSL patcher (Python 3.12+)
recipes/<game>/ shareable output: shader snippets, rules, scene scripts. No game data.
docs/           vision, phase reports, findings
```

## The rules

NXRemix contains no Nintendo code and no game assets, and never will. Recipes hold diffs, rules
and prompts; you apply them to a game you **legally own** and dumped yourself. Built shader libraries, dumped
textures and captures stay on your machine. The only game imagery here is the handful of
comparison frames in `docs/showcase/` for this page.

Not affiliated with Nintendo, Intelligent Systems or Koei Tecmo. Only use it with games you own.

## Also by me

[WarpPoint](https://github.com/willv678/WarpPoint): keeps your Switch saves and your Mac's Switch
games in sync, on its own. Play on the Switch, pick up in an nxnative port, go back.

## License

MIT. See [LICENSE](LICENSE).
