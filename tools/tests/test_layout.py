"""core/assets/layout.py: menus and HUD moved to a taller screen, on small made-up layout files"""
import struct, sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from core.assets import layout


def section(kind, body): return kind.encode() + struct.pack('<I', 8 + len(body)) + body


def pack(magic, parts): return magic + b'\xff\xfe' + struct.pack('<HIIHH', 20, 0, 20 + sum(map(len, parts)), len(parts), 0) + b''.join(parts)


def pane(kind, name, x=0, y=0, w=30, h=40, origin=0, frame=(0, 0, 0, 0), part=''):
    b = bytes([1, origin, 255, 0]) + name.encode().ljust(32, b'\0') + struct.pack('<10f', x, y, 0, 0, 0, 0, 1, 1, w, h)
    b += struct.pack('<4H', 0, 0, 0, 0) + struct.pack('<4H', *frame) + bytes(4) if kind == 'wnd1' else bytes(12) + part.encode().ljust(24, b'\0') if kind == 'prt1' else b''
    return section(kind, b)


def flyt(*tree):
    out = [section('lyt1', bytes(4) + struct.pack('<4f', 1920, 1080, 0, 0))]
    def add(node, kids=()):
        out.append(node)
        if kids:
            out.append(section('pas1', b''))
            for k in kids: add(*k)
            out.append(section('pae1', b''))
    add(pane('pan1', 'RootPane', w=1920, h=1080), tree); return pack(b'FLYT', out)


def flan(name, what, *values):
    keys = b''.join(struct.pack('<3f', i, v, 0) for i, v in enumerate(values))
    curve = struct.pack('<BBBBHHI', 0, what, 2, 0, len(values), 0, 12) + keys
    entry = name.encode().ljust(28, b'\0') + bytes([1, 0, 0, 0]) + struct.pack('<I', 36) + b'FLPA' + bytes([1, 0, 0, 0]) + struct.pack('<I', 12) + curve
    return pack(b'FLAN', [section('pai1', struct.pack('<HBBHHI', 60, 0, 0, 0, 1, 20) + struct.pack('<I', 24)[:0] + struct.pack('<I', 24) + entry)])


def panes(data):
    out = {}
    def walk(p): out[p.name] = p; [walk(c) for c in p.kids]
    walk(layout.read(data)); return out


class Reshape(unittest.TestCase):
    def shaped(self, *tree, **more):
        src = flyt(*tree); parts = more.pop('parts', {}); r = layout.Reshape({'Menu': src, **parts}, 1.6, **more); new = r.layout('Menu')
        self.assertEqual(len(new), len(src)); self.r = r; return panes(new)

    def test_the_space_itself_grows(self):
        src = flyt(); new = layout.Reshape({'Menu': src}, 1.6).layout('Menu')
        self.assertAlmostEqual(struct.unpack_from('<f', new, 20 + 16)[0], 1200, 2); self.assertAlmostEqual(panes(new)['RootPane'].h, 1200, 2)

    def test_edges_move_out_and_the_middle_stays(self):
        p = self.shaped((pane('pic1', 'P_Top', y=480),), (pane('pic1', 'P_Mid', y=100),), (pane('pic1', 'P_Low', y=-480),))
        self.assertEqual([round(p[n].y) for n in ('P_Top', 'P_Mid', 'P_Low')], [540, 100, -540])

    def test_a_group_moves_as_one_piece(self):
        p = self.shaped((pane('pan1', 'N_Map', y=-300), [(pane('pic1', 'P_A', y=60),), (pane('pic1', 'P_B', y=-150),)]))
        self.assertEqual([round(p[n].y) for n in ('N_Map', 'P_A', 'P_B')], [-360, 60, -150])

    def test_backgrounds_grow_art_evenly_a_copy_of_the_picture_in_height(self):
        p = self.shaped((pane('pic1', 'P_Bg', w=1920, h=1080),), (pane('pic1', 'P_Capture', w=1920, h=1080),))
        self.assertEqual((round(p['P_Bg'].w), round(p['P_Bg'].h)), (2133, 1200)); self.assertEqual((round(p['P_Capture'].w), round(p['P_Capture'].h)), (1920, 1200))

    def test_a_windows_border_grows_with_it(self):
        src = flyt((pane('wnd1', 'W_One', w=700, h=1080, frame=(0, 0, 1080, 12)),), (pane('wnd1', 'W_Two', w=900, h=1080, frame=(5, 5, 540, 540)),), (pane('wnd1', 'W_Thin', w=900, h=1080, frame=(8, 8, 8, 8)),))
        new = layout.Reshape({'Menu': src}, 1.6).layout('Menu'); p = panes(new); frame = lambda n: struct.unpack_from('<4H', new, p[n].at + 92)
        self.assertEqual((frame('W_One'), frame('W_Two'), frame('W_Thin')), ((0, 0, 1200, 12), (5, 5, 600, 600), (8, 8, 8, 8)))

    def test_artwork_flush_with_one_edge_follows_it(self):
        self.assertEqual(round(self.shaped((pane('pic1', 'P_Deco', y=154, h=772),))['P_Deco'].y), 214)

    def test_a_row_of_parts_stays_together(self):
        rows = [(pane('prt1', f'Pa_Btn_0{i}', y=-200 - 120 * i, part='Btn'),) for i in range(3)]
        p = self.shaped(*rows, parts={'Btn': flyt((pane('pic1', 'P_B', w=100, h=60),))})
        self.assertEqual([round(p[f'Pa_Btn_0{i}'].y) for i in range(3)], [-200, -320, -440])

    def test_torn_rows_are_reported(self):
        self.shaped((pane('pan1', 'N_All', w=0, h=0), [(pane('pic1', 'P_Row_00', y=100),), (pane('pic1', 'P_Row_01', y=-460),)]))
        self.assertEqual([(f, n) for f, n, _ in self.r.torn()], [('Menu', 'N_All')])

    def test_what_a_recipe_says_wins(self):
        p = self.shaped((pane('pic1', 'P_Top', y=480),), (pane('pic1', 'P_Name', y=-200),), leave=['Menu/P_Top'], also=['Menu/P_Name'])
        self.assertEqual((round(p['P_Top'].y), round(p['P_Name'].y)), (480, -260))

    def test_animations_follow_and_16_9_changes_nothing(self):
        src = flyt((pane('pic1', 'P_Low', y=-480),)); r = layout.Reshape({'Menu': src}, 1.6); a = flan('P_Low', 1, -480, -600)
        new = r.animation('Menu', 'Menu_In', a); at = next(layout.curves(new))[2]
        self.assertEqual([round(struct.unpack_from('<f', new, o)[0]) for o in at], [-540, -660])
        same = layout.Reshape({'Menu': src}, 16 / 9); self.assertEqual(same.layout('Menu'), src); self.assertEqual(same.animation('Menu', 'Menu_In', a), a)

    def test_an_animation_belongs_to_the_longest_name(self): self.assertEqual(layout.owner('anim/App_00_Map_In.bflan', {'App_00', 'App_00_Map'}), 'App_00_Map')


if __name__ == '__main__': unittest.main()
