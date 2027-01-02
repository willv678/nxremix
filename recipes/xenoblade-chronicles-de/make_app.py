#!/usr/bin/env python3
"""Turn your own packed Xenoblade Chronicles DE (Switch 2 Edition) app into the remastered one NXRemaster starts.

  python3 recipes/xenoblade-chronicles-de/make_app.py --app <packed app> --host <dmhost> [--out <new app>] [--textures <pack.nxtp>] [--replace]

The packed app is what nxnative's build_ipa_from_nsp.py --platform mac-app makes. It is copied, never changed: on an
APFS disk the copy shares its data with the original and takes almost no space. --out defaults to game.json's
`player.bundle`. The copy gets
  - patches.tsv as Resources/dm/main.words.tsv: the host writes the chosen words when the game starts, so one app holds
    every screen shape and resolution (stock bytes are checked here first, all or nothing)
  - a mod folder with the engine's settings file, changed as settings.json says
  - the host switches of settings.json in Resources/dm/env.txt, and its choices in Resources/dm/launcher.json
  - the texture pack of --textures (core/assets/texpack.py makes one from your own game) as Resources/dm/characters.nxtp;
    without one the game draws its own textures
  - the added passes of game.json's `player.passes` (docs/added_passes.md) as Resources/dm/steps.txt and its Metal files
  - the host given with --host (game.json's host_ref)
  - its own bundle ID, so its saved choices are separate
It keeps the title ID, so it opens the same save as the original app. Run only one of them at a time.
"""
from __future__ import annotations
import argparse, json, plistlib, re, shutil, struct, subprocess, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
TITLE = '0400FF500E34A001'
INI = 'monolib/shader/lib_nx.ini'


def rows():
    """→ [(when, offset, stock word, new word, note)] of patches.tsv."""
    out = []
    for line in (HERE / 'patches.tsv').read_text().splitlines():
        if not line or line.startswith(('#', 'when\t')): continue
        when, off, stock, new, note = line.split('\t')
        out.append((when, int(off, 16), int(stock, 16), int(new, 16), note))
    return out


def chosen(table, env):
    """{offset: new word} for one set of choices: what the host writes (nxnative's dm/host/words.h)."""
    out = {}
    for when, off, _, new, _ in table:
        if when != '-' and any(env.get(t.split('=')[0]) != t.split('=')[1] for t in when.split(',')): continue
        if off in out: raise ValueError(f'{off:#x} is chosen twice')
        out[off] = new
    return out


def check(data: bytes, table):
    """Raise when any stock word differs: a different build, or one already patched."""
    bad = []
    for _, off, stock, _, note in table:
        have = struct.unpack_from('<I', data, off)[0] if off + 4 <= len(data) else None
        if have != stock: bad.append(f'{off:#x} ({note}): {"past the end" if have is None else f"{have:08x}"}, expected {stock:08x}')
    if bad: raise SystemExit('this main.patched.bin is not the stock 2.0.0 build; nothing written:\n  ' + '\n  '.join(bad[:5]))


def change_ini(text: str, changes: dict) -> str:
    """The settings file with the last line of each key changed. Every key must be there already."""
    lines = text.split('\n')
    for key, value in changes.items():
        hits = [i for i, l in enumerate(lines) if re.match(rf'\s*{re.escape(key)}\s*=', l)]
        if not hits: raise SystemExit(f'the settings file has no `{key}`')
        lines[hits[-1]] = re.sub(r'(=\s*)[^\s;]+', lambda m: m[1] + value, lines[hits[-1]], count=1)
    return '\n'.join(lines)


def add_options(launcher: dict, options: list) -> dict:
    """launcher.json with the recipe's choices first. A setting the app has already keeps its row and gets the new default."""
    out = json.loads(json.dumps(launcher)); new = []
    for o in options:
        hit = [s for s in out['settings'] if s.get('env') == o['env']]
        if hit:
            offered = [v[0] for v in hit[0]['options']] if hit[0]['kind'] == 'choice' else [hit[0].get('on', '1'), hit[0].get('off', '0')]
            if any(v[0] not in offered for v in o['options']): raise SystemExit(f'launcher.json: {o["env"]} does not take every value of settings.json')
            hit[0]['default'] = o['default']
        else:
            new.append({'env': o['env'], 'kind': 'choice', 'section': 'Game', 'label': o['label'], 'note': o.get('note', ''), 'default': o['default'], 'level': 'basic', 'options': o['options']})
    out['settings'] = new + out['settings']
    return out


def stock_ini(app: Path) -> str:
    """The settings file the game reads: the one in the upgrade add-on's image (the base game's copy is older)."""
    sys.path.insert(0, str(REPO))
    from core.nxn import nxn_import
    for img in sorted((app / 'Contents/PlugIns/AddOnContent.bundle/Contents/Resources/aoc').glob('*.img')):
        index = nxn_import('romfs_image').read_index(str(img))
        hit = index.get(INI) or index.get('/' + INI)
        if hit and not hit[0]:
            with open(img, 'rb') as f: f.seek(hit[1]); return f.read(hit[2]).decode('utf-8', 'surrogateescape')
    raise SystemExit(f'no {INI} in the app\'s add-on images')


def added_passes():
    sys.path.insert(0, str(REPO))
    from core import added_passes as ap
    return ap


def added_files() -> dict:
    """{file name: text} of the added passes the app gets: our own code and shader keys, nothing of the game's."""
    game = json.loads((HERE / 'game.json').read_text()); ap = added_passes()
    text, files = ap.steps_file(ap.load(HERE / game['shaders']['passes']), game['player']['passes'])
    return {'steps.txt': text, **files}


def check_host(app: Path, host: Path, steps: str):
    """The host looks for the shader library of its own translation chain. With another one the game runs without shaders.
    One word of the steps file that it does not know, and it leaves all the new light out and only says so in its log."""
    libs = sorted(p.name[2:].split('.')[0] for p in app.glob('Contents/**/msl/b-*'))
    data = host.read_bytes()
    if not libs: raise SystemExit(f'{app} holds no shader library: pack the game again')
    if not any(b'\0' + v.encode() + b'\0' in data for v in libs):
        raise SystemExit(f'{host} was built for another shader library than {app} holds ({", ".join(libs)}): pack the game with the nxnative this host comes from')
    if lacks := added_passes().host_lacks(data, steps):
        raise SystemExit(f'{host} is too old for the new light, the Lighting setting would do nothing (it does not know: {", ".join(lacks)}). Use one built from the branch in game.json (host_ref)')


def in_use(out: Path, commands=None) -> bool:
    if commands is None: commands = subprocess.run(['ps', '-axo', 'command='], capture_output=True, text=True, check=True).stdout.splitlines()
    return any(c.casefold().startswith(f'{out}/Contents/MacOS/'.casefold()) for c in commands)   # ~/games and ~/Games are one folder on a Mac


def recover(out: Path):
    """A swap that was cut short left the earlier app beside the place it belongs."""
    old = out.with_name(out.name + '.old')
    if old.exists() and not out.exists(): old.rename(out)


def swap(tmp: Path, out: Path):
    """The new app takes the old one's place with two renames. The old one is deleted only after that."""
    old = out.with_name(out.name + '.old')
    if old.exists(): shutil.rmtree(old)
    if out.exists(): out.rename(old)
    try: tmp.rename(out)
    except OSError: recover(out); raise
    if old.exists(): shutil.rmtree(old)


def sign(*targets):
    for t in targets: subprocess.run(['codesign', '--force', '--sign', '-', str(t)], check=True, capture_output=True)


def build(app: Path, host: Path, out: Path, replace=False, textures: Path | None = None) -> str:
    app, host, out = (Path(p).expanduser().resolve() for p in (app, host, out))
    info = plistlib.loads((app / 'Contents/Info.plist').read_bytes())
    if info.get('DMTitleID') != TITLE: raise SystemExit(f'{app} is not {TITLE}')
    if out == app: raise SystemExit('--out is the packed app itself')
    recover(out)
    if out.exists() and not replace: raise SystemExit(f'{out} exists: --replace builds it again')
    game, cfg = (json.loads((HERE / f).read_text()) for f in ('game.json', 'settings.json'))
    player = game['player']
    if out.exists() and plistlib.loads((out / 'Contents/Info.plist').read_bytes()).get('CFBundleIdentifier') != player['bundle_id']:
        raise SystemExit(f'{out} is not an app this script made: left alone')
    if in_use(out): raise SystemExit(f'{out.stem} is running: quit it first')
    if not textures and (out / 'Contents/Resources/dm/characters.nxtp').is_file(): textures = out / 'Contents/Resources/dm/characters.nxtp'   # the pack it already has
    if textures:
        with open(textures, 'rb') as f:
            if f.read(4) != b'NXTP': raise SystemExit(f'{textures} is not a texture pack')
    check((app / 'Contents/Resources/dm/main.patched.bin').read_bytes(), rows())   # every check before the copy
    ini = change_ini(stock_ini(app), cfg['ini'])
    added = added_files(); check_host(app, host, added['steps.txt'])
    options = [o for o in cfg['options'] if textures or not o['default'].endswith('.nxtp')]   # no pack in the app, nothing to choose
    launcher = add_options(json.loads((app / 'Contents/Resources/dm/launcher.json').read_text()), options)

    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.name + '.partial')
    if tmp.exists(): shutil.rmtree(tmp)
    subprocess.run(['cp', '-Rc', str(app), str(tmp)], check=True)
    c, name, bid = tmp / 'Contents', out.stem, player['bundle_id']
    shutil.copy2(HERE / 'patches.tsv', c / 'Resources/dm/main.words.tsv')
    (c / 'Resources/dm/env.txt').write_text('# NXRemaster, recipes/xenoblade-chronicles-de/settings.json\n' + ''.join(f'{k}={v}\n' for k, v in cfg['env'].items()))
    (c / 'Resources/dm/launcher.json').write_text(json.dumps(launcher, indent=1, ensure_ascii=False) + '\n')
    for n, text in added.items(): (c / 'Resources/dm' / n).write_text(text)
    if textures: subprocess.run(['cp', '-c', str(textures), str(c / 'Resources/dm/characters.nxtp')], check=True)
    shutil.copy2(host, c / 'MacOS/dmhost')
    mods = c / 'PlugIns/Mods.bundle'
    shader = mods / 'Contents/Resources/mods/000/monolib/shader'; shader.mkdir(parents=True)
    for n in ('lib_nx.ini', 'lib_nx.inx'): (shader / n).write_bytes(ini.encode('utf-8', 'surrogateescape'))   # .inx is what the patched game asks for
    (mods / 'Contents/Info.plist').write_bytes(plistlib.dumps({'CFBundleIdentifier': bid + '.data.mods', 'CFBundleInfoDictionaryVersion': '6.0',
                                                               'CFBundleName': 'Mods', 'CFBundlePackageType': 'BNDL'}))
    info.update(CFBundleIdentifier=bid, CFBundleName=name, CFBundleDisplayName=name)
    (c / 'Info.plist').write_bytes(plistlib.dumps(info))
    sign(mods, c / 'MacOS/dmhost', tmp)
    if in_use(out): raise SystemExit(f'{out.stem} was started meanwhile: quit it and run this again')
    swap(tmp, out)
    return f'{out}: {len(rows())} optional words, {len(options)} choices'


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--app', required=True, type=Path); ap.add_argument('--host', required=True, type=Path)
    ap.add_argument('--out', type=Path, default=Path(json.loads((HERE / 'game.json').read_text())['player']['bundle'])); ap.add_argument('--textures', type=Path); ap.add_argument('--replace', action='store_true')
    a = ap.parse_args()
    print(build(a.app, a.host, a.out, a.replace, a.textures))
    return 0


if __name__ == '__main__': sys.exit(main())
