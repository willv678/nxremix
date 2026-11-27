# Playbook: classify a game's shaders into roles, offline

Goal: a `recipes/<game>/shader_roles.json` that says, for every shader key nxnative built, what it
is for (shadow depth, world materials, cel characters, sky and fog, post before UI, 2D UI), with
the evidence, without launching the game. Done for FE3H in one sitting: 1,372 shaders, none
unmatched, no contradiction with a pass dump.

Nothing in this procedure writes game data anywhere. Game files and the built shader library are
read in place; scratch goes in the session scratchpad.

## Inputs
- `~/dev/nxnative/dm/games/<id>/shader_map.tsv`: every shader key and where it came from
  (`/DATA1.bin#507#GLSLC@0x1a44`). The `source` column is the handle for everything below.
- The Mac build's shader library, `<id>_build/shader/cache/b-<chain>.img`: translated MSL and
  nxnative's reflection JSON per key. Read it through `core.nxn.Library` (never unpack it).
- The extracted game files, `<id>_build/extract/<version>/` (`RomFS.img`, read through nxnative's
  `romfs` module).
- Optional: any pass dump a live run left in the work folder (`runs/*/passdump.txt`).

## 1. Look for the engine's own names first
Before measuring anything, dump the strings of a few shader packages. Compiled shaders often
travel with reflection (sampler and uniform names) and engines often wrap them in a container
that names the technique. One look decides the whole approach:

```python
# session scratchpad, not the repo
blob = Sources(extract).blob('/DATA1.bin#507')        # core/shader_classify/ktgl_reflect.py
print(re.findall(rb'[A-Za-z_][A-Za-z0-9_./:-]{5,}', blob)[:200])
```

FE3H (KTGL) gave three layers of names:
- technique per container: `PBB-ArGbIra6lnIriaNOfPt`, `SM-Psm`, `HeightFog`, `SKYPLN`;
- the feature list the technique was generated with, spelled out: `GBuffer`, `IndexedRamp`,
  `ClusterLightList`, `NormalMap`, `Dissolve`;
- per shader, GLSL sampler names with binding slots and uniform names with block offsets.

`IndexedRamp` is the cel ramp; `GBuffer` vs `ClusterLightList` splits deferred from forward
variants. That is the classification, stated by the engine.

For another KTGL game, `ktgl_reflect.py` works as it is. For another engine, write the equivalent
reader next to it (same return shape: technique, features, samplers, uniforms) and keep the rest.

## 2. Decode the reflection records, and prove the decode
Sampler slots are what the patchers need (`sRamp` → slot 1 → `fp_t_tcb_A`). The record layout is
not documented; this is how it was found, and how to redo it for another compiler version:
1. Find the name pool: the first run of NUL-terminated identifiers after a stretch of zeros.
2. Scan backward for `(offset, length)` pairs that land exactly on a name: those are the records.
   Print each record as a row of 32-bit words.
3. Read the columns: one is constant per type (type code), one counts up in 4/16-byte steps for
   uniforms (block offset), one is small and distinct for samplers (binding slot).
4. Prove it against a fact from a live run. FE3H's composite was known from Phase 0's pass dump
   to sample the HDR scene in slot 2, adapted luminance in 3, bloom in 4; the decode gives
   `smplScene=2 smplAdaptedLumLast=3 smplBloom=4`. That check is a test
   (`Fe3hOffline.test_reflection_matches_the_pass_dump_facts`).

The translator names a combined texture in NVN slot `r` as `fp_t_tcb_<hex(8 + 2r)>`.

## 3. Write the rules, most specific first
`recipes/<game>/classify_rules.json`: an ordered list, first match wins. Predicates: `family`
(technique up to the first `-`), `technique_regex`, `features_any/all/none`, `source_regex`,
`stage`, `names_any`, `keys` (last resort, with a `why`). Put a `why` on any rule that is an
inference rather than a name.

Roles beyond the six asked for are fine when shaders fit none of them (FE3H: `EFFECT`,
`LIGHT_CULL`); forcing them into a wrong role hides information.

## 4. Run it and read the cross-checks
```sh
python3 -m core.shader_classify.classify --title <id> \
  --extract <build>/extract/<version> --main-bin <work>/re/main.bin \
  --library <build>/shader/cache/b-<chain> --passdump <work>/runs/<run>/passdump.txt \
  --rules recipes/<game>/classify_rules.json --out recipes/<game>/shader_roles.json
```
- `unmatched` must be 0, or the leftover shaders need a rule or an honest `UNCLASSIFIED`.
- `pass_dump_check.conflicts` must be empty: a shader called `UI_2D` that draws into a
  three-target pass means a rule is wrong. The dump never assigns a role; it can only contradict.
- `pass_dump_check.composite_candidates`: the pixel shader of the first draw into the frame's
  output target. For FE3H it is `1abcf3e67b889673`, the same answer Phase 0 reached by hand.
- `gbuffer_layout`: for G-buffer writers, which sampler channel feeds which output channel
  (traced through the MSL's assignments by `core/shader_patcher/msl.py`). FE3H: target 0 rgb =
  albedo, target 1 xy = normal, target 1 z and target 0 a = two channels of the specular map,
  target 2 = occlusion / light map and `sLit`. Read it as "depends on", not as exact formulas.

## 5. When the engine gives no names
Fall back in this order, and say so in the rule's `why`:
1. Output signature from nxnative's reflection JSON (`raster.colors`): three or more colour
   outputs is a G-buffer writer; no colour output is depth only.
2. Pass dump kinds (`core/shader_classify/passdump.py`): depth-only square target = shadow map;
   passes after the first draw into the final target = UI.
3. Vertex inputs (skinning weights) to split characters from world, with low confidence.
4. Source package: shaders that ship together usually belong together.

## What to hand over
- `shader_roles.json` (keys, roles, technique identifiers; no shader code), `classify_rules.json`.
- For each role you intend to patch: the sampler names of its hooks, so the patch recipe
  (`shader_patches.json`) can select by name instead of by key.
