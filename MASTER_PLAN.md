# NXRemaster: master plan

Started 2026-12-24. This is the one list of what is left to do. Tick a box only when its "done when" was seen, not when
the code was written. What each game can do today is in `recipes/<game>/REPORT.md`; do not copy it here.

**Goal:** open one app, pick a Switch game, press Play, and get a version that is clearly better than the original or an
emulator. Each game teaches the next one through its recipe.

**What counts as better, in this order**
1. It plays right: correct speed, no crashes, saves safe.
2. It feels better: higher frame rate, steady, responsive.
3. It looks better at 1440p: light, shadows, draw distance, textures. 4K is not a goal.
4. It is easy: no folders, no jargon, no setup steps.

**Order of work (changed 2026-12-25 for the 1.0 goal):** section 0 first. After that, only work a player would
notice within ten minutes of play. When one item is stuck or waiting on a long build, take the next.

**Before starting anything: is this stupid?** It is, when no player would notice it, when it helps one place in one game,
or when it has taken two hours without a visible result. Then write down what is known and move on.

---

## 0. Version 1.0: someone else can use it

*Done when: on a Mac that has never seen this project, with only the README and their own game file, a person gets to a
remastered game without help.* Until now it only worked on Will's Mac: paths, saves and nxnative branches were his.

- [x] One setup command (`nxremix.py setup`): says what is missing, gets it, fetches the right nxnative
- [x] Import knows the game first, uses the nxnative its recipe needs, and points the recipe at the new files
- [x] The first Play works without a hand-made save: the player's own save if there is one, else a new game
- [x] Proven in an empty home folder from a fresh clone. Done: Pikmin (new game at 1440p), Bayonetta (menu, 120 fps chosen), Mario (19 minutes to add; opening scene at 1440p with 4096 shadows and our look), Zelda (from base/update/dlc folders to the opening scene, 1440p). Three Houses (4 minutes to add, 1 for the first look, title and menu)
- [x] What each game is without Will's private texture folders is known, and the README says that and no more
- [x] The app shows what is missing on a new Mac, with a button, instead of six games that cannot start
- [x] The shelf shows only games the player has; the empty shelf names the others
- [ ] Every game: minutes of play with the recommended settings, no crash, at the promised frame rate. Done: Three Houses (monastery, 7 minutes, 59.9 fps, GPU 11.4 ms; windowless), Zelda (Great Plateau, 8 minutes, 58-60 fps, one stretch of 30 s at 46-49 with the GPU at 14.7-17 ms; windowless, where the GPU clocks lower: look again in a window), Mario (Moon Kingdom, 8 minutes, 60 fps, GPU 6.9 ms), Pikmin (Impact Site, 5 minutes of walking, frame rate not logged), Bayonetta (Chapter II's fight, 6 minutes at 1440p and 120 fps, GPU 6.3 ms; windowless). Left: a window for Zelda and Bayonetta, Mario's Cap Kingdom crash, Xenoblade is Will's own playthrough
- [x] README for players first (what you get, what you need, three steps), developers after. No pictures: ours may not be in git, and AI concepts are not results
- [x] Version number, changelog, a way to report a problem that shares no game files
- [x] Release draft on GitHub. Publishing it is Will's button

## 1. Bayonetta

### 120 fps at normal speed
- [x] Find what sets the characters' speed (the master speed number)
- [x] Mission countdown at the right speed (59 a second, 60 is right)
- [x] The falling plane and city at the right speed. *Done when: the same background at the same countdown value as at 60 fps.*
- [ ] The scripted camera in that fight still steps 60 times a second (its script runs every second frame): make it smooth
- [ ] Find which of the 18 gated subsystems really need the gate, and drop the rest
- [x] Run, dodge and punch match 60 fps within 2 percent; the jump lasts as long but is 4 percent higher. *Done when: measured within 2 percent.*
- [x] Enemies' and other fixed per-frame timers: 412 corrected (`tools/frame_timers.py` finds them). *Seen: hits on the missile ride come as far apart as at 60; all 18 chapter openings run without errors.* The notes below are how it got there
  - Finds and corrects: written (`plan.py`, `correct.py` in the game's work folder). 616 of 1,033 groups of steps can be put right in place; read back, not run in the game yet
  - Which run on every frame: the host now counts it (`DM_PROBE_COUNT`). In the plane fight, standing still for 9 s, 42 of 1,104 steps ran at all: 10 on every frame (need a look), 9 on every second (right already), 6 now and then
  - In a real fight (punches, jumps, dodges; 8,809 places watched, whole-number counters too), 40 of the every-frame ones (plane fight and Chapter II's first fight) are now corrected in the test copy (`timers.py`). Both fights played for 20 to 60 s with no errors; the animation clock runs at half a step a frame, as it should
  - Left alone: `0x8e1438` (corrected, Plus no longer skips the opening movie; what it counts is not known), `0x7bb5e8` (a spring, needs its own fix), `0x8a8284` / `0x8a82c4` / `0x1ba544` (not read yet)
  - Several decays wait for a correction of their own
- [x] Every button press arrives at 120. *Before the fix most quick taps in the chapter menu were lost, because half-rate systems missed presses that began on the frame they skip; now 16 of 16 arrive, quick or held (`timers.py`, `pad`). Earlier fights ran without this fix*
- [x] Cutscenes at the right speed. *Seen: Chapter II's opening scene at about 115 fps, 0.99 to 1.02 of real time, still level with the 60 fps run after 44 s (windowless, 720p). The host shows 120 where a scene fits and 60 where it does not, and a late frame is followed by one full step, so nothing falls behind. Before, it ran 3 to 6% slow*
  - Still to do for the steps above: the same count in more levels, menus and cutscenes, since only what runs there shows up; compare how long HUD fades and enemy timers last against 60 fps
  - Not covered: about 340 groups whose constant is also used for something else, 99 with no fitting stored value, and the whole-number countdowns (624)
- [x] Witch Time lasts as long as at 60 fps. *Seen in Chapter II: 0.50-0.53, 1.50 and 2.00 s at 60; 0.51-0.52, 1.53-1.54 and 2.03-2.04 s at 120 (windowless runs, 117 to 120 fps). Hit pauses match too*
- [x] The dodge window lasts as long as at 60 fps. *Seen: long Witch Times 24 of 39 at 60, 34 of 51 at 120*
- [x] Camera turn speed and the camera reset button. *Seen in Chapter I: the same stick movements turn it 86, 86, 173 and 173 degrees at 60 and at 120; the reset snaps back as fast*
- [ ] Button-hold and combo timing
- [ ] Menus, loading screens, cutscenes (30 fps ones too), movies, sound in step
- [ ] A normal level from start to finish of one chapter, not only the plane fight
- [x] In the recipe and the app as "120 fps (testing)". 60 fps stays the default until all of the above passes

If parts cannot be fixed: keep the game at 60 and draw a true extra view between updates. Smoother, not more responsive.

### Full-screen 1440p
- [x] The 3D picture fills the whole screen, HUD, blur and refraction in the right place (host switch `DM_TARGET_SCALE`, no patch). *Seen: menus and Chapter II's fight at 2560x1440, 120 fps windowless*
- [ ] 16:10 for the MacBook screen

### Looks
- [ ] Pass dump of a normal level; find the final colour step, shadows and depth
- [x] Sharper shadows: nothing to sharpen where it was looked for. Chapter II's opening scene and first fight draw no shadow map, only the 3D picture and its depth; Bayonetta has no shadow on the ground there
- [ ] Corner shading and contact shadows, carried over from Three Houses: the change that would show most, since the fight has none. The depth picture they need is there (2560x1440)
- [ ] Colour: keep the game's own taste, fix only haze and banding
- [x] Smooth edges at 1440p, still 120 fps. Corner shading tried and dropped: it puts dots on the glows and darkens a dark game
- [x] World textures at 4x: tried, no difference to see, dropped
- [ ] Before/after check by Will

## 2. Breath of the Wild (going again: up to 120 fps)

It was the test for Tears of the Kingdom, which is the one Will wants to play. Open points below stay open; what was learned moves there.

Version 1.9.0 with its DLC. (Tears of the Kingdom was the first idea; there are no files for it yet.) nxnative already runs this game at 60 fps with a tested profile, so this is also the best test of
"any game in, remaster out".

- [x] Unpack; check the title IDs and the version
- [x] Build the app with nxnative (base + update + DLC)
- [x] Boot to the title and Will's saves in a sandbox; 60 fps on this Mac. *Done when: measured outdoors, not in a menu.*
- [x] Recipe started, with the ladder filled in
- [x] 1440p, and 16:10 (2560x1600), at 60 fps standing still and on most of a walk
- [x] The dip when a new area loads: it came from our longer view of people and creatures. That is now a choice; the default walk has 0 to 2 slow seconds in 32
- [x] People, animals, enemies and items from 1.5 times as far (four saves on the Great Plateau; no town tried yet)
- [x] Thicker grass in every field, at no cost
- [x] Grass that reaches further: a little fuller in the middle distance, at no cost
- [x] A long walk, the map, inventory and system menus with the recommended settings: 8.4 minutes of running on the Great Plateau, 8 of 504 seconds under 50 fps, no red line (no window)
- [ ] A town and a shrine (Will's saves are all on the Great Plateau)
- [x] Sharper sun shadows (896 to 4096)
- [x] Longer shadow distance outdoors (120 to 240)
- [ ] Corner shading, light shafts, distant haze that does not wash out
- [ ] Smooth the square light blotches on the towers and cliffs (low-resolution bump maps)
- [x] Ground and cliffs: fine grain up close, made from the game's own textures in the shader (about 0.3 ms). Great Plateau only so far
- [x] The same for rocks and the tower
- [ ] The same for tree bark and the ruins that use other shaders
- [x] The view at the top of the tower ran at 30 fps: macOS had lowered the GPU clock while the game stood still. Fixed in the host; not yet checked in a window
- [ ] Look at the ground in snow, sand and lava
- [x] Edge smoothing: ours takes the place of the game's own, which left speckles on faces
- [ ] 120 fps: the game already steps by real time, so it may be possible in light areas

## 3. The NXRemaster app

Direction: a calm game shelf, like a console home screen. Big art, one Play button, few words.

- [x] Remove the before/after picture
- [x] No engine names, title IDs or recipe words on the main screens
- [x] Shelf: large cover art, last played first, keyboard movement
- [ ] Controller movement tried with a real controller (written, not tried)
- [x] Game page: art, Play, and one short line on what is improved
- [ ] Settings a player understands: Look, Resolution (with "Match my screen"), Frame rate, Shadows. Advanced is folded away
- [ ] Each setting says what it costs or changes in plain words; nothing is offered that does not work
- [ ] Clear states: ready, preparing (with progress), needs something (with the button that fixes it)
- [ ] Add a game: drop files in, see each step, get a clear message when it fails
- [ ] One-button texture setup with a progress bar
- [ ] Light and dark, window sizes from small to full screen
- [x] Pikmin, Mario, Three Houses and Zelda start, show as playing and close from it, by keyboard
- [ ] Xenoblade and Bayonetta launch from it with the chosen settings. *Bayonetta seen: the app's Play code brings an older patch up to date and starts it at 1440p with 120 fps chosen, no errors. Its speed in a window is not measured: the screen was locked*
- [ ] Will looks at it and says it is good

## 4. The other games

- [ ] **Pikmin 1**: test with a full squad, other areas and a full day. HDR and 60 fps only if cheap; otherwise finished
- [ ] **Mario Odyssey**: the Cap Kingdom crash (needs Will's yes first); edge smoothing on the scene: done with `finish`;
      120 fps by drawing between updates
- [ ] **Three Houses**: try 120 fps; grass on battle maps; the sky; corner shading fix
- [x] **Xenoblade Chronicles**: finished and being played. Change nothing unless Will asks. A Colour setting (Vibrant by default) was added at his wish on 2026-12-26; fights hold 60 fps in 16:9 and 16:10. Ray tracing tried and dropped

## 5. For every game

- [x] A 120 fps guide from Bayonetta: `playbooks/fps120.md`
- [ ] The gate tool as a shared part, not a Bayonetta script
- [x] One command that runs a game's check: `nxremix.py check` (boots, frame rate, screenshot, red lines, real save untouched). Tried on Mario
- [x] HDR to the screen: nxnative's own (BT.2446), brought to the main host and offered in the app for every game (Three Houses on its own host). Zelda seen running with it in a window at 60 fps (headroom 16x on the MacBook)
- [x] A gentler curve of our own (`DM_HDR_GLOW`): the picture stays, bright parts go up to 3x. nxnative's lifts everything 2 to 4 times
- [ ] Will looks at HDR on the MacBook screen and says if it is good
- [ ] Clean old test runs (they use a lot of disk; list them for Will before deleting)
- [ ] README and site show real results only

## 6. Waiting on Will

- Mario's Cap Kingdom crash fix: yes or no
- Taste checks: Bayonetta's look, the app, Pikmin's ground textures

## Now (2026-12-26)

- [x] **Bayonetta: larger textures.** Tried on Chapter I and dropped: at the game's camera distance they look the same. The main host can use texture packs now
- [x] **Tears of the Kingdom** (1.4.3): in the app at 1440p and 60 fps, with the Remastered look, everything 60 percent farther out, and a picture that shrinks a little in views that are too heavy
- [ ] **Tears of the Kingdom**, next: a real window, HDR on the MacBook's screen, contact shadows, real 16:10, shimmer and draw distance judged in motion, towns beyond Lookout Landing, a boss, rain, a cutscene
  - [x] The host: newest nxnative plus our texture packs, sharpening and screen shape (`nxremaster-next` on the fork)
  - [x] Read the game's code from the update. Not tried in the game yet, main 1.4.3: docked and handheld size at `0xd081f4` / `0xd08210`; render-target pool from the setting `DynamicTextureAllocatorMem`, else 96 MB (`0xd46f0c`)
  - [x] The game keeps its graphics settings in data files, so much of the work can be numbers instead of code: `System/GameGraphics/ModuleInitializeParam` (BaseResolution, FinalImageResolution, DynamicResolution), `LightRigSettingList`, `Grass/ResGeneralSetting`, `System/GameCull/CullModuleParam`. `core/assets/byml.py` reads and edits them
  - [x] Downloaded and unpacked (17 GB). The game carries Nintendo's own Switch 2 values: `Pack/Bootup` > `ModelSceneExtensionParam` > `ResolutionParam/Console_Main_Ounce` = 2560x1440. Memory is `System/HeapSize/Product`. Corner shading, sun shadow filter, bloom, sky and lights are AAMP files in `Env/GameScene…genvb`, which `core/assets/aamp.py` reads and edits

  - [x] **Runs from its recipe at 1440p and 60 fps** in two of Will's saves, GPU 11.6 ms. Shadows 2048. The look `clear_air`: fog further out, richer colour, all from the game's own settings
  - [x] A four-minute walk: no crash, 59.6 fps. macOS was lowering the GPU clock every 31 seconds; the player now holds it up
  - [x] Ground detail
  - [x] The Great Sky Island and the Depths: 59.6 fps, look right
  - [ ] Caves, towns, a boss, a real window
  - [ ] 16:10: the camera's shape and the HUD's size
  - [x] Corner shading of our own (`corner_light`): grass has depth now. 1 ms, 59.8 fps on the walk
  - [ ] Grass and draw distance

## Rules that hold all night

- Never save in a game; never touch the real saves. Tests run on copies.
- No game files, screenshots of textures or keys in git.
- One game running at a time when measuring speed.
- Installed apps are replaced only after the new version passed its check. Xenoblade's app is left alone.
- Say what was seen and what was not. A shortcut that failed is written down as a failed shortcut, not as "impossible".

## Log

| When | What |
|---|---|
| 2026-12-24 | Plan written. Bayonetta: characters and countdown right at 120 fps, plane and city still at 2x |
| 2026-12-24 | Bayonetta at 120: 120.0 frames and a countdown of 60.0 a second; plane, camera, run, dodge and punch right. About 1,000 fixed per-frame steps left to sort |
| 2026-12-24 | Breath of the Wild built (18.4 GB). New home screen for the app: shelf, one Play button, plain settings, controller |
| 2026-12-24 | Breath of the Wild: 1440p and 16:10 at 60 fps with 4096 shadows, from Will's own saves in a sandbox |
| 2026-12-24 | New app installed. Four games started and closed from it by keyboard. Found and fixed: Three Houses refused to start after a resolution change; the shelf lost the game being played |
| 2026-12-24 | Breath of the Wild: draw distance x1.5, with the game's 512-entry lists enlarged. `apply` now undoes hand-made edits left in the sandbox copy: they had stacked up and spoiled an hour of tests |
| 2026-12-24 | All sandbox games: pipelines built while playing are kept for the next start (Zelda's test walk: 232 built the first time, 15 the third). Zelda's walk is 60 fps but for one dip at a new area |
| 2026-12-24 | Breath of the Wild: outdoor shadows reach twice as far. The first push of it (a few minutes) would not start from the app: a read-back mistake, fixed, with a test over every recipe |
| 2026-12-25 | Bayonetta: the step tool finds and corrects 616 groups on paper, none tried in the game. A new host counter shows only 10 steps run on every frame while standing in the plane fight. Zelda's app copy still had a test save in every slot; put back to the eight from the Switch dump |
| 2026-12-25 | Bayonetta: 31 timers that ran double speed at 120 are corrected and the plane fight still plays. The first try froze at start-up (wrong frame number), the second broke skipping the movie (one timer, left alone now) |
| 2026-12-25 | Bayonetta: Witch Time measured at 120, same length as at 60. Test runs can reach any chapter now (submenu, Chapter Select). They also check for a running game first; the check before this could not see one |
| 2026-12-25 | Bayonetta at 120 lost most quick button taps in menus: found and fixed. Cutscenes run slow at 120 because the GPU cannot keep up; plan is to play them at 60 |
| 2026-12-25 | Bayonetta switches between 120 and 60 by itself and keeps the right speed in both; a cutscene stays in step. "120 fps (testing)" is now a choice in the app, 60 is the default. The same fix lets any 120 fps game return to 120 after a heavy moment |
| 2026-12-25 | Tried it as a stranger: an empty home folder, a fresh clone, a game file. Adding a game had never worked for anyone: six faults found and fixed. Pikmin and Bayonetta now go from file to game |
| 2026-12-25 | Bayonetta draws at real 1440p and holds 120 fps there (60 at 4K). Done in the graphics layer, not in the game, so other games can use it. Mario goes from file to app as a stranger in 19 minutes |
| 2026-12-25 | Zelda: thicker grass, our edge smoothing in place of the game's speckled one, and the slow walks explained (our longer view of creatures; now a choice). Bayonetta: smooth edges at no cost. Corner shading in Bayonetta and edge smoothing in Mario tried and dropped |
| 2026-12-25 | Bayonetta at 120: enemies and hazards hit twice as often as at 60. Fixed, together with 411 other timers that count frames. One timer of the first version was corrected twice and ran at half speed; the search now proves where each step comes from |
| 2026-12-25 | Zelda: grass reaches further (far 120 to 200 m, near 51 to 90 m), free. Bayonetta: the dodge window at 120 is as long as at 60 |
| 2026-12-25 | Zelda: ground and cliffs keep their detail up close (`detail_layers`, a patcher any game with layered ground can use). Tried and dropped: full-size sun light (stripes), a larger ground texture file (not needed) |
| 2026-12-26 | Xenoblade: Colour setting in the app (old app kept as a backup). Ray tracing tried on one frame and dropped: too slow live, and it changes the game's look or hardly shows. Zelda: standing still no longer drops to 30 fps |
| 2026-12-26 | Tears of the Kingdom, before its download was complete: host built, the game's screen size and pool found in the code, and a tool to edit its settings files |
| 2026-12-26 | `nxremix.py check` says in one minute if a game is fine; all five pass. HDR switch in the app for every game |
| 2026-12-26 | Tears of the Kingdom: corner shading in the light passes; one table holds every actor's distance, now 60 percent farther. The view over Lookout Landing fell to 30: the graphics chip was 1.5 ms over, so the host now shrinks the world to 90 or 80 percent there (`DM_RENDER_SCALE_MIN`, any game with a render-scale stub) and it holds 59 to 60 |
| 2026-12-29 | Mario Odyssey: soft shade and a finish pass in every kingdom, 1440p and 4K at 60, New Donk City loads at 4K. Passes can hook a whole program, so a look no longer depends on finding each kingdom's shader. All six installed games checked in a window: 58.7 to 60 fps |

## Log: 27 December 2026, evening (modes and the new launcher)

- [x] Launcher: the chosen game on top, two rows of games below, Quality / Normal / Performance, Remaster with AI. Seen in drawn
  screens only; not clicked through yet.
- [ ] Modes per game, each measured in a busy place first. Bayonetta has all three (4K at 60, 1440p at 60, 120 for testing), from earlier
  runs without a window. Next: Tears of the Kingdom, then Breath of the Wild, Mario, Three Houses, Xenoblade, Pikmin.
- [ ] Tears of the Kingdom at 80 fps (even on a 120 Hz MacBook: 3 of its 1/240 s steps). The game steps by 60 / fps with a whole-number
  fps; only the frame step stub limits it to 60, 30 and 20. With the stub's number changed to 80 or 120 on a copy, Link runs
  the same way to about the same place at about the same game time as at 60. Not proof: the graphics chip was shared, and the 80 run was at
  80 for about half its frames. Next: again with the chip free, then jumping, gliding, fights, physics (Ultrahand), menus, cutscenes; then a proper stub
  with ticks of 1/240 s in the host.
- [ ] Tears of the Kingdom, tower launch: 30 to 40 fps for about 5 s while textures load, then held at 30 for 7 s although 60 would fit.
- [ ] "Highest" shadows in Tears of the Kingdom may cost 60 fps in dense grass. Measure with the chip free.
- [ ] Remaster with AI: try the whole way with a fresh AI on a game without a recipe.
- Before measuring: look at the graphics chip's use with no game running. A video in Chrome took two thirds of it this evening.

### Modes measured, 2026-12-27 (Chrome using 65-80 % of the graphics chip; no window)
- Tears of the Kingdom, 4K at 30: holds (29.6 fps, GPU 22 ms) walking in thick grass. In. 80 fps still to do.
- Breath of the Wild, 4K at 30 with the far view: 29.6 fps running over open ground, dips to 28. In. 1080p + upscaling gave 55.6 fps: no Performance mode yet.
- Mario Odyssey, 4K with the new look: 59.9 to 60.0 fps in four places (29 Dec), so Quality is 4K at 60. An older run gave 46 on the Moon. No Performance mode: the game's logic is fixed at 60.
- Pikmin 1 and Three Houses: only the title screen and the opening movie were reached. Not measured.
- Xenoblade: not measured.

## Log: night of 28 December 2026

- [x] Tears of the Kingdom hands a frame over before it waits for the last one: 1440p 64 to 81 fps. Up to 120 fps at the right speed; resolution and
  frame rate change while playing. Real speeds, no cap, thick grass: 4K 48, 1800p 62, 1440p 80, 1080p 102.
- [x] It drew at 80 percent of every chosen size. Fixed, and the older numbers corrected.
- [x] Contrast and colour by day (`clear_tone`), 0.15 ms. Nights and caves unchanged: seen with borrowed light settings in the field, not in a real cave.
- [x] Traced sun shadows and bounced light: built, tried with three settings, dropped. Dull grass for 2 ms.
- [x] Water looked at up close: its reflections and ripples are fine. Left alone.
- [x] Launcher: covers can be dragged, larger libraries get rows and a search field. Drawn screens and click tests only.
- [x] A new Mac's own Python could not start the first command of the README. Fixed, and checked by CI on a Mac.
- [x] `nxremix.py compare`; the skill rewritten around it; Claude Code finds it in the repo.
- [x] Breath of the Wild on the newer nxnative: 4K at 60, 1440p at about 100 fps, both changed while playing, and 16:10. Shadows flickered at first; the cause was our own change, in the order of two calls.
- [x] Tears of the Kingdom had the same mistake, hidden: about 46 of 4,000 data blocks a frame were two frames old. Fixed; the installed copy is updated. On screen it was whole frames without ground: 6 of 108 before, 0 of 216 now.
- [x] Tears of the Kingdom: shafts of sunlight. About 1 ms at 1440p with the sun in view. Seen at sunset, noon, on a cloudy night, in the Depths and in the sky.
- [x] The same light for Breath of the Wild. Its number blocks have the same rows, so the passes run there as they are. Seen in nine places, at night and in storms. Costs about 2 ms at 1440p and 4.5 at 4K, so Normal is 1440p and 4K is for 30 fps.
- [ ] In a real window on the 120 Hz screen: the panel, 61 to 119 fps, HDR with the new contrast. The screen was locked.
- The Mac slept twice around 04:35 because it got hot with its screen off ("Dark Wake Thermal Emergency"). Long builds: `taskpolicy -b`, and wake the Mac first.

## December 29

- [x] Rain wets the ground in Tears of the Kingdom and Breath of the Wild (`mirror_light`): 0.8 ms at 1440p in the first, 2 ms at 4K in the second, next to nothing when dry
- [x] Breath of the Wild's soft shade and far view read surface directions the wrong way since they were made. Corrected, compared in five places
- [x] Bayonetta: the shared light runs with only a depth buffer, and a fair comparison showed no gain. Left out
- [x] Puddles look like water: rings where drops fall, far cliffs and the grass at the edge mirrored
- [x] The pink hill at 5 PM in Tears of the Kingdom: measured, it is golden now, as lit air should be
- [x] Wet ground in Breath of the Wild: none in snow, and it dries over 8 seconds when a storm ends
- [ ] Wet ground: inside a shrine, rain starting, roofs outdoors
- [x] The brown veil our sun rays laid over Breath of the Wild by day is gone. Tears of the Kingdom does not have it
- [x] Our light costs less at 4K: draws share one pass, and its working size stops growing at 1800p. About 1.6 ms of 26.7 in Kakariko with rain forced on
- [ ] Xenoblade: soft shade and bounced light are ready on the branch `xenoblade-light-2`. Will's app is only replaced when he says yes
- [x] Three Houses keeps its own shade, bounced light and god rays. The shared passes would do the same again

### Open after 29 Dec, evening

- `check` without `DM_KEYS` measures the title menu. In the loaded save: Tears of the Kingdom 30 fps at 4K (24.7 ms), Breath of the Wild 59.2, Mario 60.
- `idle` saves nothing that can be measured in Breath of the Wild. `DM_FPS_60_FREE` helps frames just over 16.7 ms (30 to 37 fps in one room) but makes really late frames worse: keep it off.
- Flat walls no longer shade themselves (soft_light, all games). Seen live in Tears of the Kingdom (shrine, tower room, birch forest, Hateno in rain), Breath of the Wild (Kakariko) and Mario (Moon). Not seen: Xenoblade, Mario's Cap Kingdom.
- Haze settings for caves and shrines are not judged yet.
- Bayonetta's light works live in the first fight, but hardly shows beside the original: a trial look, not offered.
- Unmerged branches: `vk-steps` (also in nxnative; Pikmin untried), `xenoblade-light-2` (waits for a yes), `water` (in work).

## Night of 30 December: Tears of the Kingdom

- [x] Real clouds (`core/passes/clouds.metal`): day, sunset, rain, night, mirrored in open water. Seen live in 10 places and on a 3-minute walk, 0 red lines.
- [x] Gold evenings, puddles back in the rain, green shade on grass, noon sand not burnt out.
- [x] Showcase is the recommended look for this game.
- [ ] Not seen yet: a sun shower after its fix, snow, thunder, flying at cloud height.
- [x] Stutter: every slow frame of Will's last session (10 min, 28 Dec) sorted by cause, and a dive from 3000 m run twice (30 Dec).
  In view: 80 of 31,810 frames ran long, mostly by one 8 ms screen tick. The one-second gaps are the window being covered or the settings
  panel pausing the game. New pipelines slowed frames on the loading screen, and only two later. The dive has no slow frame of its own.
  Nothing to fix there. Not measured: a tower launch itself, which that session may not contain.
- [ ] Bayonetta speed test: stopped for this, starts again from the beginning.
- [x] The method on a second game: Breath of the Wild has the same sky as the look Showcase, by settings alone. `add-sky` does it in one command for any recipe that names camera, sun, distance and scene.
- [x] `add-sky` in Mario, which has no sun block, another unit and its own exposure per kingdom: seen at five saves.
- [x] Bayonetta at 120: the speed test passes in all 18 places. Open: a whole chapter by hand.
- [x] Three Houses battle ground textures: tried, not worth it (branch `fe3h-battle-textures`).
- [x] Shared passes in Three Houses (30 Dec): `draft-light` found its inputs once it could read a matrix from the world to the screen.
  soft_light ran as drafted in the yard and on a battle map. passes.json is in the recipe; no look uses it, because the installed host takes no added passes.
- [x] Sky for Three Houses (30 Dec): tried, not worth it. The clouds ran in the right place, but the game's own painted clouds already move and suit it,
  and ours cost 1.5 to 3 ms. `clouds.metal` and `showcase.metal` now read such a game's camera and sun, for the next one.
  Xenoblade: decided against (its sky is painted, little GPU time left).

## 31 December: the colours that jumped

- [x] Tears of the Kingdom switched between two looks while walking (seen by Will). Cause: the camera's near end was taken for "indoors", and it moves outdoors too. The wind says it now (`NXR_SHELTER`), counted in about 1,400 frames in each of 14 places.
- [x] Thunderstorms look like storms; grass in the shade is green, not teal.
- [x] Breath of the Wild had the same fault (16 jumps in 910 frames). The same wind block is there, so the same answer went in with recipe settings alone.

## 31 December, evening: Three Houses in 16:10
- [x] Menus, world, movies, battle cards and the battle wheel fill a 16:10 screen, nothing stretched but full-screen backdrops. In Settings, Screen shape. Will's choice stays 16:9 until he changes it
- [x] The first spell no longer stops the game for 2.3 seconds: recipes can bring the list of pipelines to prepare
- [ ] Not seen at 16:10: story cutscenes drawn by the game itself, scenes with two views, the window on the MacBook's own screen (the log has the right shape), combat scenes above 2048x1280
- [x] Settings say in one line what Original, Remastered and Showcase are
- [x] Every 16:10 size the app offers loads a save and reaches a battle. 4K crashed with the memory first set for it; fixed the same evening
- [x] Breath of the Wild: rain, night and the first cave seen with the showcase, light steady while walking
- [x] Tears of the Kingdom: no dark specks on fine textures and no pale lines around things (Showcase); edges a little smoother, measured while the camera turns too. Grain on walls tried: not worth it
- [x] Tears of the Kingdom: frames joined over time in Showcase at 4K (`join_frames`), for calm edges in motion. Not at 1440p: 2 to 3 fps too dear there
- [ ] Edges that are really smooth need several frames put together (temporal): motion and a shifted camera. The finest wires and seams still step
- [x] Three Houses: soft shadows indoors instead of black cut-outs, both looks; the black pit in the lake fights is the original's own
- [x] Three Houses: black patches on floors (Entrance Hall), in both looks since the soft shadows came in. Cause and fix in the recipe's findings
- [x] The five materials nobody had judged: three good, two made again
- [x] All 191 remade materials looked at beside their originals: 187 good, two made again, two taken out
- [x] Those two made again and seen in the game: notice boards and the market tent
- [x] Three Houses: pale squares on dark clothes, in both looks. Our own bounce light, too few rays and no smoothing; fixed in the host

## 1 January 2027: Tears of the Kingdom, textures
- [x] Every flat colour texture of the game read by name from its files (`core/assets/textogo.py`), without playing through it
- [x] People and gear redrawn larger: not visible, dropped. Walls and planks enlarged by a network: almost nothing to see, dropped
- [x] Link's edges are smooth on the inventory screen (`menu_edges`)
- [x] Cut-out textures (torn plaster, flowers) kept no holes in our packs and stood in black boxes. Found on the first look in the game, fixed. Xenoblade's pack has none of that kind
- [x] One wall in Hateno repainted by an image model and seen in the game: real stone. This is the way
- [x] A painter that runs on the Mac (`core/assets/paint_local.py`): no account, no quota. 23 textures that fill the screen repainted, 15 kept, no cost in speed
- [x] Woods and barks of the whole game the same way: 195 kept. Clear up close, small from a distance
- [x] The pale ghost around Link on wet floors (our rain's own fault)
- Stone, walls and metal: stopped at Will's word, 1 Jan 2027: the gain is too small. So is rounded light on people: the two tones are the art style
- [x] The ground (121 layers in one texture) looked at: photographs already, not worth repainting

## 1 January 2027: one engine, one download
- [x] Mario, both Zeldas, Bayonetta, Pikmin and Three Houses are installed on one engine (`nxremaster-one`), with their saves and settings. Each started from its installed place without errors. The apps and builds from before are in `<games folder>/before-one` until Will has played
- [x] Xenoblade on that engine: the finished app from the 31 GB file in 9 minutes, 60 fps in the field. Will's own installed app is still the older one until he says otherwise
- [x] The download brings everything: 134 MB, no Xcode, Homebrew or git (`tools/bundle_mac.py`). Seen as a new user with an empty home folder: Pikmin in 70 seconds, Mario in 10 minutes, both from the game file, at 1440p without errors
- [x] Mario's 27,212 shaders without Xcode: 40 minutes at first, now 8. Xcode took 9 and a half
- [x] Breath of the Wild as a new user, by the app's own buttons: added in 8 minutes, the look made in 21 seconds, the very first start about 4 minutes behind a bar, later ones 12 seconds. 4K at 60 in the opening
- [x] The downloadable app unpacks itself in an empty home folder; key file, adding, Play and Close work through the calls its buttons make
- [ ] The same in its window by hand, and on a second Mac
- [x] One new game Will supplied: Astral Chain. An agent that knew nothing made the first recipe in 80 minutes (60 fps, 1440p). Then 120 fps, and the whole way as a new user: one file picked, added in 2 min 51 s, 60 and 120 both reach the game. First level only
- [x] When a remaster is done is written down (`skills/nxremaster/SKILL.md`): five points, an hour each at most
- [x] Xenoblade with and without its texture pack (7.1 GB), two views at 1440p: the field, and Shulk in the equipment view. No difference seen in either, same GPU time. Not worth it in those views; cutscene close-ups not compared. Will decides about his own copy
- [x] The other three from their game files as a new user, no errors: Tears of the Kingdom added in 14 minutes, first start almost 9 minutes behind a bar, then 4K at 60 in the opening cave; Bayonetta in 4 minutes and Three Houses in 3, both seen only as far as their menus
- [x] The first Play is quick: adding a game also makes its look and pipelines. Tears of the Kingdom 18 seconds to the first frames instead of almost 9 minutes (added in 23 minutes instead of 14), Breath of the Wild 19 seconds instead of about 4 minutes (13 instead of 8). Xenoblade's own app does not do this yet
