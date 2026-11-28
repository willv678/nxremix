#!/bin/zsh
# A sunlit battlefield reachable from File 3 without the save list: end free time (L, Yes), instruct automatically,
# step through the week (25 A), close any prompt (B B), Sunday menu row 2 (Battle), list row 4 (Battle at Lake
# Teutates), deploy (Left, A), save prompt (B until it closes: never saves), replenish prompt (B), battle prep map.
# Sandbox copy of the seed save. The game autosaves "Before Battle" into that copy; the real save is never opened.
# Usage: battle_lake.sh <run> <msl dir> [--env K=V ...]; BF_HOST, BF_DM, BF_CACHE, BF_LIMIT, BF_EXTRA, EXPLORE_SLOW.
# bf_route.sh <run> <msl dir> [extra --env ...]: File 3 -> end free time -> auto instruction -> Sunday -> Battle ->
# Battle at Lake Teutates -> deploy (Yes) -> save prompt (B: cancel, never Yes) -> replenish (B) -> battle prep -> Map; burst 10,3.
W=~/games/FE3H-nxnative/010055D009F78000-work/nxremix; R=$1; MSL=$2; shift 2
cd ~/dev/nx-remix; HOST=${BF_HOST:-$HOME/dev/nxnative/.claude/worktrees/nxremix-gbuf/dm/host/gen/010055D009F78000/dmhost}
if pgrep -x dmhost >/dev/null; then echo BUSY; exit 3; fi
python3 tools/nxr.py start $R --msl $MSL --host $HOST --dm ${BF_DM:-$W/cli/dm} --env DM_APP_POOL_MB=6144 --env DM_NVN_ANISO=16 --env DM_EXPOSE_SCENE_DEPTH=1 --env DM_EXPOSE_SCENE_GBUF=1 --env DM_TEX_OVERRIDE_DIR=${BF_CACHE:-$W/pbr-cache-p5} "$@" >/dev/null
timeout ${BF_LIMIT:-595} $W/venv/bin/python /Users/willvarner/dev/nx-remix/recipes/fire-emblem-three-houses/scenes/steps.py $R wait:12 L Left A wait:6 Right A wait:5 $(for i in $(seq 1 25); do printf "A "; done) wait:3 B B menu:2 A~f1 wait:5 list:4 A~f3 wait:3 Left~f1 wait:1 A~f3 wait:8 until:B~f3 wait:12 wait:10 wait:6 until:B~f6:2.5 wait:4 Left~f1 A~f3 wait:6 wait:4 burst:10,3 ${=BF_EXTRA} 2>&1 | grep -v png | tail -2
python3 tools/nxr.py stop $R; sleep 2; P=$(cat $W/runs/$R/pid); kill -0 $P 2>/dev/null && kill -9 $P && echo KILLED_OWN
echo "$R bursts=$(ls $W/runs/$R/shots | grep -c bf_b)"
