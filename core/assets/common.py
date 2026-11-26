"""Shared pieces of the asset factory: texture classes, dump naming, image I/O, color math, and the
guard that keeps game-derived output out of this repo.

The dump contract (Track 3, nvn_mtl `DM_TEX_DUMP_DIR`): one deswizzled, linear (not tiled) RGBA8 PNG
per texture, named `{hash}.png`, where `hash` is the xxHash64 of the texture's pixel bytes as 16
lowercase hex digits. The factory never recomputes or renames a hash: the runtime looks overrides up
by the hash of the original texture, so every output file carries the source file's stem.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image

CLASSES = ('UI_FONT', 'ANIME_CHAR', 'ENV_PBR', 'SKYBOX')
HASH_RE = re.compile(r'^[0-9a-f]{16}$')
ROLES = ('albedo', 'normal', 'rough')
# Which override files each class produces. Only ENV_PBR gets normal and roughness maps: the
# env_pbr_sample.metal module (Track 2) samples them for world geometry only.
CLASS_ROLES = {
    'UI_FONT': ('albedo',),
    'ANIME_CHAR': ('albedo',),
    'ENV_PBR': ('albedo', 'normal', 'rough'),
    'SKYBOX': ('albedo',),
}

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]


def log(*a):
    print(*a, file=sys.stderr, flush=True)


def norm_hash(s: str) -> str | None:
    """The canonical 16-digit lowercase form of a hash, or None if it is not one."""
    s = str(s).strip().lower()
    if s.startswith('0x'):
        s = s[2:]
    return s if HASH_RE.match(s) else None


def list_dumps(dump_dir: Path) -> list[tuple[str, Path]]:
    """(hash, path) for every `{hash}.png` in a dump folder, sorted by hash. Other files are skipped
    with a note, never guessed at."""
    out, skipped = [], []
    for p in sorted(Path(dump_dir).iterdir()):
        if p.suffix.lower() != '.png' or not p.is_file():
            continue
        h = norm_hash(p.stem)
        (out.append((h, p)) if h else skipped.append(p.name))
    if skipped:
        log(f'note: skipped {len(skipped)} PNG(s) not named {{16 hex}}.png, e.g. {skipped[:3]}')
    seen = {}
    for h, p in out:
        if h in seen:
            raise SystemExit(f'duplicate hash {h}: {seen[h].name} and {p.name}')
        seen[h] = p
    return out


def pixel_hash(rgba: np.ndarray) -> str:
    """xxHash64 (seed 0) of an RGBA8 array's bytes, row-major, as 16 lowercase hex digits. Used to
    name synthetic fixtures the way the dumper names real textures."""
    import xxhash
    return xxhash.xxh64(np.ascontiguousarray(rgba, dtype=np.uint8).tobytes()).hexdigest()


def load_rgba(path: Path) -> np.ndarray:
    """An image as HxWx4 uint8 RGBA."""
    with Image.open(path) as im:
        return np.asarray(im.convert('RGBA'), dtype=np.uint8).copy()


def save_png(path: Path, arr: np.ndarray):
    arr = np.asarray(arr)
    if arr.dtype != np.uint8:
        arr = to_u8(arr)
    atomic_write(path, _png_bytes(arr))


def _png_bytes(arr: np.ndarray) -> bytes:
    import io
    buf = io.BytesIO()
    Image.fromarray(arr).save(buf, format='PNG')
    return buf.getvalue()


def to_f32(arr: np.ndarray) -> np.ndarray:
    return np.asarray(arr, dtype=np.float32) / 255.0


def to_u8(arr: np.ndarray) -> np.ndarray:
    return (np.clip(np.asarray(arr, dtype=np.float32), 0.0, 1.0) * 255.0 + 0.5).astype(np.uint8)


def srgb_to_linear(c: np.ndarray) -> np.ndarray:
    c = np.asarray(c, dtype=np.float32)
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4).astype(np.float32)


def linear_to_srgb(c: np.ndarray) -> np.ndarray:
    c = np.clip(np.asarray(c, dtype=np.float32), 0.0, 1.0)
    return np.where(c <= 0.0031308, c * 12.92, 1.055 * np.power(c, 1 / 2.4) - 0.055).astype(np.float32)


def luminance(rgb: np.ndarray) -> np.ndarray:
    return (rgb[..., 0] * 0.2126 + rgb[..., 1] * 0.7152 + rgb[..., 2] * 0.0722).astype(np.float32)


def atomic_write(path: Path, data: bytes):
    """Write through a temp file and rename, so a reader (the running game) never sees half a file."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix='.' + path.name + '.')
    try:
        with os.fdopen(fd, 'wb') as f:
            f.write(data)
        os.chmod(tmp, 0o644)   # mkstemp makes 0600; outputs are ordinary readable files
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def guard_outside_repo(path: Path, what: str, allow: bool = False):
    """Game-derived output (contact sheets, upscaled textures) must never land in a git checkout of
    this repo. Refuse a path inside one unless the caller says otherwise."""
    if allow:
        return
    p = Path(path).resolve()
    roots = {REPO}
    try:
        top = subprocess.run(['git', 'rev-parse', '--show-toplevel'], cwd=HERE, capture_output=True,
                             text=True, check=True).stdout.strip()
        roots.add(Path(top).resolve())
    except (OSError, subprocess.CalledProcessError):
        pass
    for r in roots:
        if p == r or r in p.parents:
            raise SystemExit(f'refusing to write {what} inside the repo ({p}). Game-derived output goes in '
                             f'the game work folder, e.g. ~/games/FE3H-nxnative/010055D009F78000-work/nxremix/.')
