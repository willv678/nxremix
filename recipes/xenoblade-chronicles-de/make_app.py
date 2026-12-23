#!/usr/bin/env python3
"""Turn your own packed Xenoblade Chronicles DE (Switch 2 Edition) app into the remastered one.

  python3 recipes/xenoblade-chronicles-de/make_app.py --app <packed app> --host <dmhost> --out <new app> [--shape 16x9|16x10]

The packed app is what nxnative's build_ipa_from_nsp.py --platform mac-app makes. It is copied, never changed: on an
APFS disk the copy shares its data with the original and takes almost no space. The copy gets
  - the words of patches.tsv in its main.patched.bin (stock bytes are checked first, all or nothing)
  - a mod folder with the engine's settings file, changed as settings.json says
  - the host switches of settings.json in Resources/dm/env.txt, and fullscreen as the default display mode
  - the host given with --host (game.json's host_ref: the equal-size upscaler pass needs it)
  - its own bundle ID, so its launcher settings are separate
It keeps the title ID, so it opens the same save as the original app. Run only one of them at a time.
"""
import argparse, json, plistlib, re, shutil, struct, subprocess, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
TITLE = '0400FF500E34A001'
SHAPES = {'16x9': 'Xenoblade Remastered', '16x10': 'Xenoblade Remastered 16x10'}
INI = 'monolib/shader/lib_nx.ini'


def rows(shape):
    """→ [(offset, stock word, new word, note)] of patches.tsv for one picture shape."""
    out = []
    for line in (HERE / 'patches.tsv').read_text().splitlines():
        if not line or line.startswith(('#', 'group\t')): continue
        group, off, stock, new, note = line.split('\t')
        if group in SHAPES and group != shape: continue
        out.append((int(off, 16), int(stock, 16), int(new, 16), note))
    return out


def patch(data: bytes, table) -> bytes:
    """The patched binary. Raises when any stock word differs: a different build, or one already patched."""
    out, bad = bytearray(data), []
    for off, stock, new, note in table:
        have = struct.unpack_from('<I', data, off)[0] if off + 4 <= len(data) else None
        if have != stock: bad.append(f'{off:#x} ({note}): {"past the end" if have is None else f"{have:08x}"}, expected {stock:08x}')
        else: struct.pack_into('<I', out, off, new)
    if bad: raise SystemExit('this main.patched.bin is not the stock 2.0.0 build; nothing written:\n  ' + '\n  '.join(bad[:5]))
    return bytes(out)


def change_ini(text: str, changes: dict) -> str:
    """The settings file with the last line of each key changed. Every key must be there already."""
    lines = text.split('\n')
    for key, value in changes.items():
        hits = [i for i, l in enumerate(lines) if re.match(rf'\s*{re.escape(key)}\s*=', l)]
        if not hits: raise SystemExit(f'the settings file has no `{key}`')
        lines[hits[-1]] = re.sub(r'(=\s*)[^\s;]+', lambda m: m[1] + value, lines[hits[-1]], count=1)
    return '\n'.join(lines)


def change_defaults(launcher: dict, changes: dict) -> dict:
    """launcher.json with new defaults. The player's own saved choice still wins over them."""
    out = json.loads(json.dumps(launcher))
    for env, value in changes.items():
        hit = [s for s in out['settings'] if s.get('env') == env]
        if len(hit) != 1 or value not in [o[0] for o in hit[0].get('options', [])]: raise SystemExit(f'launcher.json has no choice {env}={value}')
        hit[0]['default'] = value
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


def sign(*targets):
    for t in targets: subprocess.run(['codesign', '--force', '--sign', '-', str(t)], check=True, capture_output=True)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--app', required=True, type=Path); ap.add_argument('--host', required=True, type=Path)
    ap.add_argument('--out', required=True, type=Path); ap.add_argument('--shape', choices=SHAPES, default='16x9')
    a = ap.parse_args()
    app, host, out = (p.expanduser().resolve() for p in (a.app, a.host, a.out))
    info = plistlib.loads((app / 'Contents/Info.plist').read_bytes())
    if info.get('DMTitleID') != TITLE: raise SystemExit(f'{app} is not {TITLE}')
    if out.exists(): raise SystemExit(f'{out} exists: move it away first')
    cfg = json.loads((HERE / 'settings.json').read_text())
    binary = patch((app / 'Contents/Resources/dm/main.patched.bin').read_bytes(), rows(a.shape))   # every check before the copy
    ini = change_ini(stock_ini(app), cfg['ini'])
    launcher = change_defaults(json.loads((app / 'Contents/Resources/dm/launcher.json').read_text()), cfg['launcher'])
    env = {**cfg['env'], **cfg.get('env_' + a.shape, {})}

    tmp = out.with_name(out.name + '.partial')
    if tmp.exists(): shutil.rmtree(tmp)
    subprocess.run(['cp', '-Rc', str(app), str(tmp)], check=True)
    c, name = tmp / 'Contents', SHAPES[a.shape]
    (c / 'Resources/dm/main.patched.bin').write_bytes(binary)
    (c / 'Resources/dm/env.txt').write_text('# NXRemaster, recipes/xenoblade-chronicles-de/settings.json\n' + ''.join(f'{k}={v}\n' for k, v in env.items()))
    (c / 'Resources/dm/launcher.json').write_text(json.dumps(launcher, indent=1, ensure_ascii=False) + '\n')
    shutil.copy2(host, c / 'MacOS/dmhost')
    mods = c / 'PlugIns/Mods.bundle'
    shader = mods / 'Contents/Resources/mods/000/monolib/shader'; shader.mkdir(parents=True)
    for n in ('lib_nx.ini', 'lib_nx.inx'): (shader / n).write_bytes(ini.encode('utf-8', 'surrogateescape'))   # .inx is what the patched game asks for
    bid = f'org.nxremaster.{TITLE.lower()}.{a.shape}'
    (mods / 'Contents/Info.plist').write_bytes(plistlib.dumps({'CFBundleIdentifier': bid + '.data.mods', 'CFBundleInfoDictionaryVersion': '6.0',
                                                               'CFBundleName': 'Mods', 'CFBundlePackageType': 'BNDL'}))
    info.update(CFBundleIdentifier=bid, CFBundleName=name, CFBundleDisplayName=name)
    (c / 'Info.plist').write_bytes(plistlib.dumps(info))
    sign(mods, c / 'MacOS/dmhost', tmp)
    tmp.rename(out)
    print(f'{out}: {len(rows(a.shape))} words, {len(cfg["ini"])} settings, {a.shape}')
    return 0


if __name__ == '__main__': sys.exit(main())
