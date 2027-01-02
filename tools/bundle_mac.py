#!/usr/bin/env python3
"""Everything a player's Mac needs, in one folder: no Xcode, no Homebrew, no git, nothing to install.

  python3 tools/bundle_mac.py <folder> [--nxnative <checkout>]      makes <folder>/payload.tar.xz (needs Xcode, cmake and a network, on the Mac of whoever builds the release)

`app/mac/build.sh --payload <folder>` puts that file in the app, which unpacks it on its first start to ~/Library/Application Support/NXRemaster:

  nx-remix/   this repository at the packed commit         nxnative/   nxnative at its packed commit, without its tests and pictures
  python/     Python and nxnative's packages               prebuilt/   the programs nxnative would compile (its scripts/prebuild_mac.sh)
  bin/        xcrun, metal, metallib (tools/toolbox/xcrun.m: shaders are compiled by macOS itself) zstd and glslangValidator
  bundle.json what is in it. setup_mac.py sees this file and then asks for nothing

Only committed files are packed, so a game's files, paths of this Mac (local.json) and keys cannot get in.
"""
from __future__ import annotations
import argparse, hashlib, json, os, shutil, subprocess, sys, tempfile, urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
PYTHON = ('https://github.com/astral-sh/python-build-standalone/releases/download/20261215/cpython-3.13.18%2B20261215-aarch64-apple-darwin-install_only_stripped.tar.gz',
          'd48c41b0e03bb060c3a87e18b00e4b1947671fb0286fa6c9066e1637f40c82c8')
PACKAGES = ('lz4==4.4.5', 'capstone==5.0.9', 'fonttools==4.68.0', 'nsz==5.0.0', 'zbic==1.0.1.post1', 'backports.zstd==1.8.0')
GLSLANG = ('https://github.com/KhronosGroup/glslang.git', '16.1.0')
MACOS_MIN = '26.0'
LEFT_OUT = ('docs/images', 'dm/gfx/tests', 'dm/host/tests', 'dm/tools/tests', 'dm/ios/tests', 'gui')      # of nxnative: nothing a build on the Mac reads
LEFT_OUT_HERE = ('docs/showcase', 'docs/history', 'site', 'core/tests', 'tools/tests', 'app/mac')


def run(*c, **kw): return subprocess.run([str(x) for x in c], check=True, **kw)
def text(*c) -> str: return subprocess.run([str(x) for x in c], check=True, capture_output=True, text=True).stdout.strip()


def checkout(repo: Path, out: Path, leave: tuple) -> str:
    """The files of a repository's commit, without its history. → the commit"""
    out.mkdir(parents=True)
    with subprocess.Popen(['git', '-C', str(repo), 'archive', 'HEAD', '.', *(f':(exclude){p}' for p in leave)], stdout=subprocess.PIPE) as p:
        run('tar', '-x', '-C', out, stdin=p.stdout)
    if p.returncode: raise SystemExit(f'git archive of {repo} failed')
    if text('git', '-C', repo, 'status', '--porcelain', '--untracked-files=no'): print(f'note: {repo} has changes that are not committed; they are not packed')
    return text('git', '-C', repo, 'rev-parse', 'HEAD')


def python(out: Path, cache: Path) -> None:
    url, sha = PYTHON; f = cache / url.rsplit('/', 1)[1]
    if not f.is_file(): urllib.request.urlretrieve(url, f)
    if hashlib.sha256(f.read_bytes()).hexdigest() != sha: f.unlink(); raise SystemExit('the Python download is not the one named here')
    run('tar', '-xzf', f, '-C', out.parent)                                 # a folder called python
    py = out / 'bin/python3'
    run(py, '-m', 'pip', 'install', '-q', '--no-warn-script-location', *PACKAGES)
    run(py, '-c', 'import lz4.block, capstone, fontTools, nsz, zbic, backports.zstd, zstandard, sqlite3, ssl')      # zstandard comes with nsz; core/assets/byml.py needs it
    lib = next(out.glob('lib/python3.*'))
    for d in ('test', 'idlelib', 'tkinter', 'turtledemo', 'ensurepip'): shutil.rmtree(lib / d, ignore_errors=True)
    for d in (*lib.glob('config-*'), out / 'include', out / 'share', *out.glob('lib/tcl*'), *out.glob('lib/tk*'), *out.glob('lib/itcl*'), *out.glob('lib/thread*')): shutil.rmtree(d, ignore_errors=True)
    for f in list((out / 'bin').iterdir()):                                     # pip, nsz and such: they start the Python of this folder, which is gone afterwards
        if f.is_file() and not f.is_symlink() and f.open('rb').read(2) == b'#!': f.unlink()
    for d in list(out.rglob('__pycache__')): shutil.rmtree(d, ignore_errors=True)


def toolbox(out: Path, cache: Path) -> None:
    out.mkdir()
    run('xcrun', 'clang', '-fobjc-arc', '-O2', '-Wall', f'-mmacosx-version-min={MACOS_MIN}', '-framework', 'Metal', '-framework', 'Foundation', '-o', out / 'xcrun', REPO / 'tools/toolbox/xcrun.m')
    for n in ('metal', 'metallib'): (out / n).symlink_to('xcrun')
    shutil.copy2(REPO / 'tools/toolbox/zstd', out / 'zstd')
    src, built = cache / f'glslang-{GLSLANG[1]}', cache / f'glslang-{GLSLANG[1]}-build/StandAlone/glslang'
    if not built.is_file():
        if not src.is_dir(): run('git', 'clone', '-q', '--depth', '1', '--branch', GLSLANG[1], GLSLANG[0], src)
        run('cmake', '-S', src, '-B', built.parents[1], '-DCMAKE_BUILD_TYPE=Release', '-DENABLE_OPT=OFF', '-DBUILD_SHARED_LIBS=OFF', '-DGLSLANG_TESTS=OFF',
            f'-DCMAKE_OSX_DEPLOYMENT_TARGET={MACOS_MIN}', '-DCMAKE_OSX_ARCHITECTURES=arm64', stdout=subprocess.DEVNULL)
        run('cmake', '--build', built.parents[1], '-j8', '--target', 'glslang-standalone', stdout=subprocess.DEVNULL)
    shutil.copy2(built, out / 'glslangValidator'); shutil.copy2(src / 'LICENSE.txt', out / 'glslang-LICENSE.txt')


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('folder', type=Path); ap.add_argument('--nxnative', type=Path, default=Path(os.environ.get('NXNATIVE') or REPO.parent / 'nxnative'))
    a = ap.parse_args(); a.folder.mkdir(parents=True, exist_ok=True); a.folder = a.folder.resolve(); nxn = a.nxnative.expanduser().resolve()
    cache = Path.home() / 'Library/Caches/nxremaster-bundle'; cache.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=a.folder) as t:
        top = Path(t) / 'NXRemaster'; top.mkdir()
        print('nx-remix and nxnative…', flush=True)
        here = checkout(REPO, top / 'nx-remix', LEFT_OUT_HERE); there = checkout(nxn, top / 'nxnative', LEFT_OUT)
        (top / 'nxnative/.nxnative-commit').write_text(there[:12] + '\n')
        print('programs…', flush=True)
        run(nxn / 'scripts/prebuild_mac.sh', top / 'prebuilt', stdout=subprocess.DEVNULL)
        if (top / 'prebuilt/commit').read_text().strip() != there: raise SystemExit('nxnative changed while it was packed')
        print('Python…', flush=True); python(top / 'python', cache)
        print('tools…', flush=True); toolbox(top / 'bin', cache)
        recipes = sorted(p.parent.name for p in (top / 'nx-remix/recipes').glob('*/game.json'))
        info = {'nx_remix': here, 'nxnative': there, 'recipes': recipes}
        info['id'] = hashlib.sha256(json.dumps([info, PYTHON, PACKAGES, GLSLANG, hashlib.sha256((top / 'bin/xcrun').read_bytes()).hexdigest()]).encode()).hexdigest()[:16]
        (top / 'bundle.json').write_text(json.dumps(info, indent=1) + '\n')
        print('packing…', flush=True)
        part = a.folder / 'payload.tar.xz.partial'
        run('tar', '--no-xattrs', '-cJf', part, '-C', t, 'NXRemaster', env={**os.environ, 'COPYFILE_DISABLE': '1', 'XZ_OPT': '-6 -T0'})
        part.replace(a.folder / 'payload.tar.xz'); (a.folder / 'payload.id').write_text(info['id'] + '\n')
    print(f'{a.folder / "payload.tar.xz"}: {(a.folder / "payload.tar.xz").stat().st_size / 1e6:.0f} MB, {info["id"]}')
    return 0


if __name__ == '__main__': sys.exit(main())
