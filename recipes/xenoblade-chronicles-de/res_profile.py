"""Xenoblade Chronicles DE (Switch 2) (0400FF500E34A001): resolution profile. DRAFT written by tools/nxremix_init.py: no site is confirmed yet.

With no sites the binary reads as stock and `nxremix.py apply --res` writes nothing. To make it real:
  1. open res_candidates.tsv (core/scanner/binary_probe.py found them; they are places to look, not patches)
  2. confirm a site on a work-folder clone (change one, run, look), then add it to SITES as a
     core.res_scaler.patcher.Site with its kind, stock word and note
  3. measure the pools at one higher resolution and fill MEMORY (stock sizes, growth at `ref`)
recipes/fire-emblem-three-houses/fe3h_120.py is a finished example. Offsets and words only: no game code here.
"""
from core.res_scaler.patcher import Profile, Site      # noqa: F401  (Site: for the rows you add)
from core.res_scaler.tiers import MB, MemoryModel

BASE = (1280, 720)

MEMORY = MemoryModel(
    base=BASE,
    ref=(3840, 2160),
    stock={},                    # name → bytes at BASE, for each `size32` / `u64` site
    ref_growth={},               # pool name → bytes added at `ref`, measured live
    containers={},               # heap or region name → the pools it holds
    step=16 * MB,
    app_pool_stock_mb=0,     # not found in nxnative's profile: fill it in
    app_pool_headroom_mb=256,
    app_pool_step_mb=256,
    app_pool_verified_mb={},     # (w, h) → a DM_APP_POOL_MB value that was run live
)

GROUPS = {
    'res': 'the game\'s own render size',
}

SITES = ()

PROFILE = Profile(
    name='Xenoblade Chronicles DE (Switch 2) main.patched.bin',
    file_size=20617516,
    memory=MEMORY,
    sites=SITES,
    groups=GROUPS,
    default_groups=('res',),
)
