# Scene: Remire Village battle prep, map view

Save: Will's File 2 (Part I, White Clouds 11/25, Ch. 8 "The Flame in the Darkness", Preparations),
loaded from a sandbox copy of the save (`nxr.py seed`). Never saved.

Route, gated on reference screenshots (`nxr.py waitfor`; references live in the work folder's
`refs/`, taken from a stock run, never committed):

1. Boot; the opening movie, then the title's attract loop (class showcases, the flyover movie).
2. Get to the title menu (`refs/title_menu.png`): a single A on "Press any button".
3. A (Continue) → save list (`refs/save_list.png`). The cursor starts on File 2.
4. A → loading → battle prep wheel (`refs/battle_prep.png`), cursor on Units.
5. Left, A → map view (`refs/prep_map.png`).

Frame-numbered `DM_KEYS` does not reproduce this route: the attract loop and loading land on
different frames from run to run, so the presses go astray (tried 2026-11-26).
