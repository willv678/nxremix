# Phase 3 report: overnight remaster run (2026-11-27)

Host: `nxremix-hooks` at `ba6520c0` unless stated. Game-derived outputs are in the work folder
(`captures/wave*/`, `report/wave*/`).

## Wave 0: the dirt fix

Phase 2's dirt ground read as sandpaper. Three causes, all fixed:

1. Wrong uv. The replacement normal and roughness maps are made from the albedo, but the patch
   read them at the uv of the game's own normal / specular sample. Many FE3H G-buffer shaders
   sample the normal map with another uv set: the Stable's ground takes its albedo at `m_33.xy`
   and its normal map at `m_33.wz` (axes swapped). So the synthesized relief did not line up with
   the albedo or with the parallax, which marches in the albedo's uv. Now every replacement read
   uses the albedo's uv (moved by parallax when it runs), computed once at the top of the body,
   and the normal's direction is carried into the game normal map's uv set through the two sets'
   screen derivatives (`nxr_env_normal_at`, a covector transform N^-T A^T). Patcher option
   `albedo_uv` (default true).
2. Replace, not layer. The normal was a 50% lerp from the game's normal to the replacement, which
   halved the game's own normal map. On the dirt that map draws the painted dark streaks, so they
   faded. Now the replacement is layered over the game's normal (whiteout blend,
   `NXR_ENV_NORMAL_DETAIL 1`) at `NXR_ENV_NORMAL_STRENGTH` 0.7: the artist's shapes stay, the
   replacement adds the fine relief.
3. One strength for everything. Ground, plaster and grass (12 textures) now build with
   `normal_strength: 0.6` and `relief: 0.3`; nine mixed prop atlases with `relief: 0.25` (a parallax
   ray must not march across atlas islands). Stone, brick, paving, cobbles, wood and thatch keep
   full relief. `relief` is a new rule key: it scales the stored height range towards flat, the
   per-texture lever for a parallax depth that is one number per shader. Four grass textures are
   tagged `tag: ENV_GRASS` for the shell grass pass.

Also: the character rim was a hard warm band stacked on the game's own grey edge band; it is now
`NXR_NPR_RIM_STRENGTH` 0.55, `NXR_NPR_RIM_WIDTH` 3.0.

Live (`w0_P2b`, 4K, same route and frame count as Phase 2): boots, no crash, the same four stock
reflection lines. The dirt has its painted streaks back with fine grain on top; wall, kerb and
paving keep their relief. Compared with Phase 1 (`report/wave0/P1_vs_P2b`): p50 104 → 102,
p95 146 → 149, clipping 0. Strict UI gate: 0 changed pixels in all seven static HUD boxes; the
minimap's pulsing speech-bubble markers differ (9,865 px), the same animation-phase difference as
Phase 2, to be settled with a frame-counted capture.
