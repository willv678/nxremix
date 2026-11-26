# NXRemix

Agent-driven visual remastering for Switch games running under
[nxnative](https://github.com/seedds/nxnative) on Apple Silicon. NXRemix rewrites a game's
translated Metal shaders and replaces its files at build time, checks the result against
fixed scenes, and records each change as a shareable recipe that contains no game data.

First target: Fire Emblem: Three Houses 1.2.0.

Status: early. See `docs/vision.md` for the idea and `docs/kickoff.md` for the first milestone.

## What is shared and what is not
- `recipes/`: rules, shader diffs, patches and scene scripts. Shareable.
- Anything extracted from or rendered by a game (textures, shader dumps, built libraries,
  screenshots) stays on your machine and is never committed.

MIT licence.
