#!/bin/sh
# Set up the asset factory's Python environment. Local and free: no API keys, no accounts.
#
#   core/assets/setup_venv.sh [--minimal] [--test] [--models]
#
#   --minimal  core packages only (no torch / mlx): enough for the tests and the Lanczos path
#   --test     run the test suite afterwards
#   --models   also fetch the Real-ESRGAN weights (85 MB) into $NXREMIX_MODELS
#              (default ~/.cache/nxremix/models) and Depth Anything V2 Small (95 MB, for
#              --pbr-mode learned) into the Hugging Face cache. The VLM downloads itself on first
#              classify run.
#
# The venv goes in $NXREMIX_ASSET_VENV (default core/assets/.venv, which git ignores).
# Uses uv when present (fast, fetches Python 3.12 itself); otherwise python3.12 -m venv + pip.
set -eu

here=$(cd "$(dirname "$0")" && pwd)
venv=${NXREMIX_ASSET_VENV:-$here/.venv}
minimal=0 test=0 models=0
for a in "$@"; do
  case $a in
    --minimal) minimal=1 ;;
    --test) test=1 ;;
    --models) models=1 ;;
    -h|--help) sed -n '2,15p' "$0"; exit 0 ;;
    *) echo "unknown option $a" >&2; exit 2 ;;
  esac
done

if [ "$(uname -s)" != Darwin ] || [ "$(uname -m)" != arm64 ]; then
  echo "note: built for Apple Silicon macOS; ML extras (torch MPS, mlx) will not work here" >&2
fi

reqs="-r $here/requirements.txt"
[ $minimal = 1 ] || reqs="$reqs -r $here/requirements-ml.txt"

if command -v uv >/dev/null 2>&1; then
  [ -x "$venv/bin/python" ] || uv venv --python 3.12 "$venv"
  # shellcheck disable=SC2086
  VIRTUAL_ENV=$venv uv pip install $reqs
else
  py=$(command -v python3.12 || command -v python3.13 || true)
  [ -n "$py" ] || { echo "need uv or python3.12 (brew install uv)" >&2; exit 1; }
  [ -x "$venv/bin/python" ] || "$py" -m venv "$venv"
  "$venv/bin/python" -m pip install -q --upgrade pip
  # shellcheck disable=SC2086
  "$venv/bin/python" -m pip install $reqs
fi

if [ $models = 1 ]; then
  [ $minimal = 0 ] || { echo "--models needs the ML packages (drop --minimal)" >&2; exit 2; }
  "$venv/bin/python" -I -c "
import sys; sys.path.insert(0, '$here')
import esrgan, pbr_learned
for name in esrgan.MODELS: print(esrgan.download(name))
pbr_learned.DepthAnything(pbr_learned.MODEL_ID, 'cpu', allow_download=True); print(pbr_learned.MODEL_ID)"
fi

"$venv/bin/python" -I -c "
import sys; sys.path.insert(0, '$here')
import ktx2, contact_sheet, classify_mlx, build_pbr_cache
try:
    import torch; mps = torch.backends.mps.is_available()
except ImportError: mps = None
try:
    import mlx_vlm; vlm = True
except ImportError: vlm = False
print('asset factory ready:', sys.executable)
print('  torch MPS:', {None: 'not installed', True: 'yes', False: 'no'}[mps], ' mlx-vlm:', 'yes' if vlm else 'not installed')"

if [ $test = 1 ]; then
  cd "$here" && "$venv/bin/python" -m pytest -q tests
fi
