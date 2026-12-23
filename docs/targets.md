# The look we are aiming for

Three images show the goal for Fire Emblem: Three Houses. The left half of each is a real Switch frame. The right
half is an **AI concept image**, not a render: nothing in this project has produced it yet.

- [Courtyard](showcase/compare-courtyard.jpg)
- [Classroom](showcase/compare-classroom.jpg)
- [Battle](showcase/compare-battle.jpg)

`showcase/hero.webp` in the README wipes between a stock frame and the same kind of concept image.

## What they ask for, and what we have

Row names are from [the ladder](../playbooks/remaster_ladder.md).

| In the images | Row | Where we are |
|---|---|---|
| Long, soft sun shadows that ground everything | `shadow_res`, `shadow_soft`, `contact_shadows` | Working |
| Warm shafts of light with dust in them | `god_rays`, `volumetric` | Shafts work but are kept faint. There is no dust and no real volume |
| Low golden sun, big clouds | `water_sky`, `tonemap` | The grade works. Clouds are written and were never judged live. The sun's height is the game's own |
| Real grass, moss between the stones | `grass`, `textures` | Blades in the monastery only. Nothing yet on battle maps |
| Stone and wood with depth | `textures`, `relief` | 191 world materials; the game has many more |
| Rim-lit hair, softer skin | `char_light`, `char_materials` | Rim light works. The hair and skin module is written, not judged live |

## Using them

Use the images for direction: light, warmth, density. Do not match them pixel for pixel. A concept image invents
geometry the game does not have, moves the interface, and can change a character's face. A remaster must do none of
those things: the interface check (`core/critic/compare.py --strict-ui`) still has to report 0.
