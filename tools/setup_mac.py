#!/usr/bin/env python3
"""What NXRemaster needs on a Mac: says what is missing, and gets it.

  python3 tools/nxremix.py setup            check, then ask before each thing it installs
  python3 tools/nxremix.py setup --check    only say what is missing (exit 1 when something is)

An app that was downloaded brings all of it along (tools/bundle_mac.py) and needs none of this. Working from a checkout
needs Xcode and Homebrew (you install those), and fetches the rest: Xcode's Metal Toolchain, three small tools from
Homebrew, nxnative (the part that runs Switch games) beside this folder, and nxnative's Python packages in a folder of
their own inside it. Nothing is installed for the whole system except the Homebrew tools and the Metal Toolchain.
"""
from __future__ import annotations

import json
import argparse
import os
import platform
import re
import shlex
import shutil
import struct
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import stoppable  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
NXN_REPO, NXN_BRANCH = 'https://github.com/willv678/nxnative.git', 'nxremaster-one'
BREW = ('xcodegen', 'zstd', 'glslang')
PACKAGES = ('lz4', 'capstone>=5,<6', 'fonttools', 'nsz', 'zbic', "backports.zstd; python_version < '3.14'")
FREE_GB = 60


def bundle() -> dict | None:
    """What was unpacked beside this repository, when the app brought everything it needs (tools/bundle_mac.py); None for a checkout."""
    try: return json.loads((REPO.parent / 'bundle.json').read_text())
    except (OSError, ValueError): return None


def nxnative_dir() -> Path:
    """$NXNATIVE, or nxnative beside this repository."""
    return Path(os.environ.get('NXNATIVE') or REPO.parent / 'nxnative').expanduser()


def venv_python(nxn: Path) -> Path: return REPO.parent / 'python/bin/python3' if bundle() else nxn / '.venv/bin/python'


def keys_file() -> Path: return Path.home() / '.switch/prod.keys'


def add_brew_to_path() -> None:
    """An app opened from Finder does not have Homebrew's tools in its PATH. One that brought its own tools uses those and nothing else."""
    if bundle():
        top = REPO.parent; os.environ.update(PATH=f'{top / "bin"}:{top / "python/bin"}:/usr/bin:/bin:/usr/sbin:/sbin', DM_PREBUILT=str(top / 'prebuilt'), DMSH_PCH='0', DM_METAL_SERVE='1'); return
    path = os.environ.get('PATH', '/usr/bin:/bin:/usr/sbin:/sbin')
    if '/opt/homebrew/bin' not in path.split(':'): os.environ['PATH'] = '/opt/homebrew/bin:' + path


def take_keys(src: Path) -> None:
    """Copy the player's own key file to where the tools look for it, readable by them only. What is in it is never shown."""
    try: text = src.read_text()
    except (OSError, UnicodeDecodeError): text = ''
    if not re.search(r'^\s*header_key\s*=\s*[0-9A-Fa-f]{64}\s*$', text, re.M): raise ValueError('That is not a prod.keys file from a Switch.')
    f = keys_file(); f.parent.mkdir(mode=0o700, exist_ok=True)
    with open(os.open(f, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), 'w') as h: h.write(text)


def ok(cmd, **kw) -> bool:
    try: return subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **kw).returncode == 0
    except OSError: return False


def out(cmd) -> str:
    try: return subprocess.run(cmd, capture_output=True, text=True).stdout.strip()
    except OSError: return ''


def brew() -> str | None:
    return shutil.which('brew') or next((p for p in ('/opt/homebrew/bin/brew',) if Path(p).is_file()), None)


def apps_folder(shared: Path = Path('/Applications')) -> Path:
    """Where a new game goes. An account without administrator rights cannot write to the shared folder: then the user's own, which Launchpad shows too."""
    return shared if os.access(shared, os.W_OK) else Path.home() / 'Applications'


def unused_xcode(apps: Path = Path('/Applications')) -> Path | None:
    """An Xcode that is installed but not chosen: whoever had Apple's Command Line Tools (or Homebrew) first keeps those until told otherwise."""
    return next((p for p in sorted(apps.glob('Xcode*.app')) if (p / 'Contents/Developer/usr/bin/xcodebuild').is_file()), None)


def python_for_venv() -> str | None:
    """An arm64 Python 3.12 or newer: nxnative's tools need it."""
    test = 'import sys, platform; sys.exit(0 if sys.version_info >= (3, 12) and platform.machine() == "arm64" else 1)'
    names = [sys.executable, '/opt/homebrew/bin/python3', *(f'/opt/homebrew/bin/python3.{v}' for v in (14, 13, 12))]
    return next((p for p in names if p and ok([p, '-c', test])), None)


def min_macos(nxn: Path) -> str:
    """The oldest macOS the programs that run the games start on (nxnative builds them for it)."""
    try: return re.search(r'^MACOS_MIN\s*:=\s*(\d+(?:\.\d+)?)', (nxn / 'dm/mac/min_os.mk').read_text(), re.M)[1]
    except (OSError, TypeError): return '26'


def checks(nxn: Path | None = None) -> list[dict]:
    """[{id, name, ok, why, by_hand, fix}]: in the order to fix them. `fix` is a list of commands; `by_hand` says what only the player can do."""
    nxn = nxn or nxnative_dir()
    rows = []
    def row(id, name, good, why='', by_hand='', fix=()): rows.append({'id': id, 'name': name, 'ok': bool(good), 'why': '' if good else why, 'by_hand': '' if good else by_hand, 'fix': [] if good else list(fix)})
    row('mac', 'Apple silicon Mac', platform.machine() == 'arm64' or out(['sysctl', '-n', 'hw.optional.arm64']) == '1', 'The games run on the Mac\'s own chip, so an Intel Mac cannot run them.', 'There is no way around this one.')
    need = min_macos(nxn); have = tuple(int(p) for p in re.findall(r'\d+', platform.mac_ver()[0] or '0')[:2])
    row('macos', f'macOS {need} or later', have >= tuple(map(int, need.split('.'))), f'This Mac has macOS {platform.mac_ver()[0]}.', 'Update macOS in System Settings.')
    if bundle(): return rows                                                # the rest came with the app
    xcode = 'Xcode.app' in out(['xcode-select', '-p']) or ok(['xcodebuild', '-version'])
    unused = None if xcode else unused_xcode()
    if unused: row('xcode', 'Xcode', False, 'Xcode is installed, but this Mac still uses the smaller Command Line Tools. Switching asks for your password.', '', [['sudo', 'xcode-select', '-s', str(unused / 'Contents/Developer')]])
    else: row('xcode', 'Xcode', xcode, 'Xcode builds the games\' graphics.', 'Install Xcode from the App Store and open it once, then check again.')
    row('metal', 'Metal Toolchain', xcode and ok(['xcrun', 'metal', '--version']), 'A part of Xcode that is a separate download.', '' if xcode else 'Get Xcode ready first.', [['xcodebuild', '-downloadComponent', 'MetalToolchain']] if xcode else [])
    b = brew()
    row('brew', 'Homebrew', b, 'It installs three small tools.', 'Install it from https://brew.sh, then check again.')
    lack = [t for t in BREW if not (shutil.which(t) or Path('/opt/homebrew/bin', t).is_file())]
    row('tools', 'Build tools', not lack, f'Missing: {", ".join(lack)}.', '' if b else 'Install Homebrew first.', [[b, 'install', *lack]] if b else [])
    py = python_for_venv()
    row('python', 'Python 3.12 or later', py, 'The build tools need it.', '' if b else 'Install Homebrew first.', [[b, 'install', 'python']] if b else [])
    have = (nxn / 'scripts/build_ipa_from_nsp.py').is_file()
    row('nxnative', 'nxnative', have, 'The part that runs Switch games. The download is about 200 MB and takes 1.2 GB on the disk.', '', [['git', 'clone', '--filter=blob:none', '--branch', NXN_BRANCH, NXN_REPO, str(nxn)]])
    vp = venv_python(nxn)
    packs = vp.is_file() and ok([str(vp), '-c', 'import lz4, capstone, fontTools, nsz, zbic'])
    row('packages', 'Python packages', packs, 'They read and check the game files.', '', [[py or 'python3', '-m', 'venv', str(nxn / '.venv')], [str(vp), '-m', 'pip', 'install', '-q', *PACKAGES]])
    return rows


def notes(nxn: Path) -> list[str]:
    """Not needed to finish setup, good to know."""
    said = []
    home = nxn if nxn.exists() else nxn.parent if nxn.parent.exists() else Path.home()
    free = shutil.disk_usage(home).free / 1e9
    if free < FREE_GB: said.append(f'{free:.0f} GB free. Adding a game takes about twice its size plus 10 GB.')
    if not keys_file().is_file(): said.append('No ~/.switch/prod.keys. Game files from a Switch need the keys from your own console there (.nup files and dump folders do not).')
    if (nxn / '.git').exists():
        b = branch_of(nxn)
        if b != NXN_BRANCH: said.append(f'nxnative is on the branch {b or "(none)"}; NXRemaster is made for {NXN_BRANCH}: git -C {nxn} switch {NXN_BRANCH}')
    return said


def branch_of(tree: Path) -> str:
    """The branch a checkout or a worktree is on, '' when on none (read from git's own files, so nothing is started)."""
    git = tree / '.git'
    try:
        if git.is_file(): git = (tree / git.read_text().split('gitdir:')[1].strip()).resolve()
        head = (git / 'HEAD').read_text().strip()
    except (OSError, IndexError): return ''
    return head.removeprefix('ref: refs/heads/') if head.startswith('ref: ') else ''


def worktrees(nxn: Path) -> list[Path]:
    """The other folders this checkout has a branch out in."""
    out = []
    for f in sorted((nxn / '.git/worktrees').glob('*/gitdir')) if (nxn / '.git').is_dir() else []:
        try: out.append(Path(f.read_text().strip()).parent)
        except OSError: pass
    return out


# ---- a recipe's own nxnative ------------------------------------------------------------------
def host_tree(cfg: dict, nxn: Path, make: bool = True, branch: str | None = None) -> Path:
    """The nxnative checkout a recipe's games are built with. Most use the main one; a recipe that names another branch gets
    that branch in a folder beside it, sharing the main one's Python packages."""
    if bundle(): return nxn                                                 # one for every game, and no git to fetch another
    branch = branch or (NXN_BRANCH if cfg.get('own_host') else (cfg.get('host_ref') or {}).get('branch')) or NXN_BRANCH      # `own_host`: built with the main one, run on another (nxremix.finish_host)
    own = Path(cfg.get('nxnative') or nxn).expanduser()
    for tree in (nxn, own, nxn.with_name(f'nxnative-{branch}'), *worktrees(nxn)):
        if (tree / 'scripts').is_dir() and branch_of(tree) == branch: return tree
    tree = nxn.with_name(f'nxnative-{branch}')
    if not make: return tree
    ref = f'refs/remotes/nxremaster/{branch}'; git = ['git', '-C', str(nxn)]; fetch = [*git, 'fetch', '-q', NXN_REPO, f'+{branch}:{ref}']
    if (tree / 'scripts').is_dir():
        if branch_of(tree) == '': update_tree(tree, fetch, ref)
        return tree
    stoppable.run(fetch, check=True)
    part = tree.with_name(tree.name + '.partial')                          # under its own name only when all of it is there: a half one would be taken for good
    def clear(): shutil.rmtree(part, ignore_errors=True); subprocess.run([*git, 'worktree', 'prune'])
    if part.exists(): clear()
    try:
        stoppable.run([*git, 'worktree', 'add', '--detach', str(part), ref], check=True)
        stoppable.run([*git, 'worktree', 'move', str(part), str(tree)], check=True)
    except BaseException: clear(); raise
    return tree


def update_tree(tree: Path, fetch: list, ref: str) -> None:
    """Bring a checkout this tool made (on no branch) to the newest version. Without a network, or with changes of someone's own in it, it stays as it is."""
    git = ['git', '-C', str(tree)]
    say = lambda *c: subprocess.run([*git, *c], capture_output=True, text=True).stdout.strip()
    if stoppable.run(fetch).returncode: print(f'Could not look for a newer nxnative; using the one in {tree}'); return
    half = Path(say('rev-parse', '--absolute-git-dir')) / 'nxremaster-updating'      # there while files change: an update that was stopped is done again, over what it left
    if not half.exists():
        if say('rev-parse', 'HEAD') == say('rev-parse', ref): return
        if say('status', '--porcelain', '--untracked-files=no'): print(f'{tree} has changes in it, so it was not updated'); return
    half.touch()
    if half.with_name('index.lock').exists(): half.with_name('index.lock').unlink()   # of the stopped one
    stoppable.run([*git, 'checkout', '-q', '-f', '--detach', ref], check=True)
    half.unlink()


# ---- which game a file is ----------------------------------------------------------------------
def base_title(t: str) -> str:
    """The base game's title ID for an update's (…800) or an add-on's (…001 and up, 0x1000 higher)."""
    return f'{int(t, 16) & ~0x1fff:016X}'


GAME_FILES = ('.nsp', '.nsz', '.xci', '.xcz')


def packages_in(folder: Path, title: str | None = None) -> list[Path]:
    """The game files in a folder and the folders inside it; with a title ID, without those that name another game."""
    out = {}
    for f in sorted(folder.rglob('*')):
        if f.suffix.lower() not in GAME_FILES or f.name.startswith('.') or not f.is_file(): continue
        ids = {base_title(t) for t in titles_in(f)}
        if title and ids and base_title(title) not in ids: continue        # Xenoblade's own ID ends in 001
        out.setdefault(f.name, f)
    return list(out.values())


def needs_keys(src: Path) -> bool:
    """Whether a game file or folder is locked: everything but a .nup file and the folders of a dump."""
    if src.is_file(): return src.suffix.lower() in GAME_FILES
    return bool(packages_in(src)) and not any(f.suffix.lower() == '.nup' for f in src.iterdir())


def no_game_in(folder: Path) -> bool:
    """No game file and no dump (code in a folder called exefs) anywhere in it."""
    return not any(f.name.lower() == 'exefs' or f.suffix.lower() in (*GAME_FILES, '.nup') and not f.name.startswith('.') for f in folder.rglob('*'))


def without_update(version: str | None) -> bool:
    """A recipe for the game as it was sold, before any update."""
    return version in ('1.0', '1.0.0')


def has_update(path: Path, title: str) -> bool:
    """An update of this game is among the files, as far as their names show."""
    return any(t.endswith('800') and base_title(t) == title.upper() for t in titles_in(path))


def updates_beside(src: Path, title: str) -> list[Path]:
    """The updates of this game in the folder a game file lies in, as far as their names show. Only that folder is looked at."""
    return [f for f in sorted(src.parent.iterdir()) if f != src and f.suffix.lower() in GAME_FILES and not f.name.startswith('.') and f.is_file() and has_update(f, title)]


def lacks_update(src: Path, recipe: dict) -> bool:
    """The recipe is for an updated game and there is no update, neither in what was chosen nor beside it. Only said when it is certain:
    a cartridge dump (.xci) can hold its update, and so can a file whose name and tickets say nothing."""
    title = recipe['title_id'].upper()
    if not recipe.get('game_version') or without_update(recipe['game_version']) or base_title(title) != title: return False
    files = [src] if src.is_file() else packages_in(src, title)
    if not files or any(f.suffix.lower() not in ('.nsp', '.nsz') or title not in {t.upper() for t in titles_in(f)} or has_update(f, title) for f in files): return False
    return src.is_dir() or not updates_beside(src, title)


def titles_in(path: Path) -> list[str]:
    """Title IDs a file (or the files of a folder) shows without keys: in its name, or in an NSP's ticket names."""
    files = [path] if path.is_file() else [f for f in sorted(path.rglob('*')) if f.suffix.lower() in ('.nsp', '.nsz', '.xci', '.xcz', '.nup')][:200]
    seen = []
    for f in files:
        found = re.findall(r'(?<![0-9A-Fa-f])(0[0-9A-Fa-f]{15})(?![0-9A-Fa-f])', f.name)
        if not found:
            try:
                with open(f, 'rb') as h:
                    magic, n, size = struct.unpack('<4sII', h.read(12))
                    if magic == b'PFS0' and n < 10000 and size < 1 << 22:
                        h.seek(16 + 24 * n); found = re.findall(r'\b(0[0-9a-f]{15})[0-9a-f]{16}\.tik', h.read(size).decode('latin1'))
            except (OSError, struct.error): pass
        seen += [t.upper() for t in found]
    return seen


def recipe_for(path: Path, title: str | None = None, recipes: Path | None = None) -> tuple[str, dict] | None:
    """(slug, game.json) of the recipe for a game file or folder, or None."""
    ids = {t.upper() for t in ([title] if title else titles_in(path))}
    ids |= {base_title(t) for t in ids if t.startswith('01')}
    for gj in sorted((recipes or REPO / 'recipes').glob('*/game.json')):
        c = json.loads(gj.read_text())
        if c['title_id'].upper() in ids: return gj.parent.name, c
    return None


# ---- command -----------------------------------------------------------------------------------
def main(a) -> int:
    nxn = nxnative_dir()
    if a.json:
        rows = checks(nxn); print(json.dumps({'ready': all(r['ok'] for r in rows), 'checks': rows, 'notes': notes(nxn), 'keys': keys_file().is_file()})); return 0
    tried = set()
    while True:
        rows = checks(nxn); bad = next((r for r in rows if not r['ok']), None)
        if a.check or not bad:
            for r in rows: print(f'{"ok     " if r["ok"] else "MISSING"} {r["name"]}' + (f'  {r["why"]} {r["by_hand"]}'.rstrip() if not r['ok'] else ''))
            for n in notes(nxn): print(f'note    {n}')
            if not bad: print('\nReady. There is nothing to install.' if bundle() else '\nReady. Build the app:  bash app/mac/build.sh')
            return 1 if bad else 0
        print(f'\n{bad["name"]}: {bad["why"]}')
        if bad['by_hand'] or not bad['fix']: print(f'  {bad["by_hand"]}'); return 1
        if bad['id'] in tried: print('  Installing it did not work. The messages above say why.'); return 1
        for c in bad['fix']: print('  ' + shlex.join(c))
        if not a.yes and input('  Run this now? [Y/n] ').strip().lower() not in ('', 'y', 'yes'): return 1
        tried.add(bad['id'])
        for c in bad['fix']:
            if subprocess.run(c).returncode: break


def on_old_python(script: str, argv: list[str]) -> int:
    """nxremix.py was started by a Python it cannot run on: go on with a newer one, or, before there is one, run setup itself."""
    add_brew_to_path(); py = python_for_venv()
    if py: os.execv(py, [py, script, *argv])
    if argv[:1] != ['setup']:
        print('This needs Python 3.12 or later. Run this first, it gets it for you: python3 tools/nxremix.py setup', file=sys.stderr); return 1
    ap = argparse.ArgumentParser(prog='nxremix.py'); add_parser(ap.add_subparsers())
    return main(ap.parse_args(argv))


def add_parser(sp):
    s = sp.add_parser('setup', help='check what this Mac needs for NXRemaster, and install it', description=__doc__)
    s.add_argument('--check', action='store_true', help='only say what is missing'); s.add_argument('--yes', action='store_true', help='do not ask before installing')
    s.add_argument('--json', action='store_true', help='the checks as JSON, for the app'); s.set_defaults(setup=True)
