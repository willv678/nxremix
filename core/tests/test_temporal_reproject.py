"""Offline tests of the temporal module (core/shaders/temporal_reproject.metal, nxr_camera.metal), of the camera block
the host would fill (core/shaders/temporal_reference.py) and of the camera survey (core/shader_classify/camera_layout.py).

    python3 -m unittest core.tests.test_temporal_reproject -v

Layers:
* always: the matrix maths, the camera block's bytes, reprojection between two made-up cameras of FE3H's shape, the
  neighbourhood clip, the running mean, and the whole resolve on a made-up frame (it converges, it drops history where
  the depth says the surface changed, it does not ghost);
* with the Metal compiler and a GPU: the shader reads the block's fields where Python wrote them, and reprojects and
  accumulates as the reference does; the module compiles as a host kernel;
* with FE3H's build on this Mac: what docs/temporal_pipeline_spec.md says about the game's uniforms (where the camera
  is, that no shader has last frame's) is read back from the game's own reflection;
* with the work folder's constant-buffer dumps: the bytes at those offsets are a camera (the cross-checks hold) and two
  real frames reproject onto each other.
"""
import json, math, os, re, struct, unittest
from pathlib import Path

from core.shader_classify import camera_layout as cl
from core.shader_patcher import apply as apply_mod
from core.shaders import temporal_reference as T
from core.tests import fx_harness
from core.tests.test_core import EXTRACT, HAVE_GAME, HAVE_METAL, REPO, TITLE
from core.tests.test_ssgi_bounce import lcg

HAVE_FX = HAVE_METAL and fx_harness.available()
WORK = Path(os.environ.get('NXR_FE3H_WORK', Path.home() / 'games/FE3H-nxnative/010055D009F78000-work/nxremix'))
DUMPS = WORK / 'dumps/3d_scene'
HAVE_DUMPS = HAVE_GAME and all((DUMPS / f'{t}_passdump.txt').exists() and (DUMPS / f'{t}_cb').is_dir() for t in ('C3', 'C3b'))
EYE = (12000.0, 1800.0, 30000.0)                                                                # a made-up place, far from the origin as the game's are
MODULE = T.CAMERA_METAL.read_text() + T.METAL.read_text()


def f32(x): return struct.unpack('<f', struct.pack('<f', x))[0]


def plane_frame(w2p, w, h, depth=800.0, noise=None, amp=0.0):
    """A wall facing a level camera at view depth `depth`, painted with stripes fixed in the world → (signal rows, raw depth rows).
    noise: a stream of numbers in 0..1; amp: how much of it is added to each channel."""
    raw = f32(T.raw_depth(depth))
    sig = []
    for y in range(h):
        row = []
        for x in range(w):
            wx, wy, _ = T.unproject(w2p, ((x + 0.5) / w, (y + 0.5) / h), raw)
            base = (0.5 + 0.3 * math.sin(wx / 45.0), 0.4 + 0.2 * math.sin(wy / 60.0), 0.3)
            row.append(tuple(max(b + (amp * (next(noise) - 0.5) if noise else 0.0), 0.0) for b in base))
        sig.append(row)
    return sig, [[raw] * w for _ in range(h)]


class Matrices(unittest.TestCase):
    def test_inverse_and_storage_order(self):
        g = lcg(5)
        for _ in range(50):
            m = tuple(tuple(next(g) * 4.0 - 2.0 for _ in range(4)) for _ in range(4))
            self.assertLess(cl.identity_error(cl.mul(m, cl.inverse(m))), 1e-9)
        f = [float(i) for i in range(16)]
        self.assertEqual(cl.mat_from_columns(f)[1], (1.0, 5.0, 9.0, 13.0))                       # bytes 0..15 are column 0
        self.assertEqual(cl.mat_from_rows3(f[:12])[2], (8.0, 9.0, 10.0, 11.0)); self.assertEqual(cl.mat_from_rows3(f[:12])[3], (0.0, 0.0, 0.0, 1.0))
        with self.assertRaises(ValueError): cl.inverse(((1.0, 0.0, 0.0, 0.0),) * 4)

    def test_the_made_up_camera_has_fe3hs_shape(self):
        # The projection constants the modules carry (NXR_PL_DEPTH_NEAR / OFFSET, tan 20 degrees) follow from near 25, far 150000.
        w2p, wv = T.fe3h_camera(EYE, yaw=0.3, pitch=0.2)
        p = cl.projection_params(w2p, wv + ((0.0, 0.0, 0.0, 1.0),))
        self.assertAlmostEqual(p['tan_half_fov_y'], 0.36397, places=9); self.assertAlmostEqual(p['aspect'], 16 / 9, places=9)
        self.assertAlmostEqual(p['near'], 25.0, places=6); self.assertAlmostEqual(p['far'], 150000.0, places=2)
        self.assertAlmostEqual(p['depth_near'], T.DEFAULTS['DEPTH_NEAR'], places=3); self.assertAlmostEqual(p['depth_offset'], T.DEFAULTS['DEPTH_OFFSET'], places=7)
        self.assertTrue(p['w_is_view_depth'])
        fwd = tuple(-x for x in wv[2][:3])                                                       # the camera looks down its -z
        on_axis = tuple(e + 500.0 * f for e, f in zip(EYE, fwd))
        u, v, raw = T.project(w2p, on_axis)
        self.assertAlmostEqual(u, 0.5, places=9); self.assertAlmostEqual(v, 0.5, places=9); self.assertAlmostEqual(T.view_depth(raw), 500.0, places=1)
        self.assertLess(T.project(w2p, (on_axis[0], on_axis[1] + 50.0, on_axis[2]))[1], 0.5)     # higher in the world is higher on screen (smaller v)
        self.assertLess(fwd[1], 0.0)                                                             # pitch > 0 looks down
        self.assertIsNone(T.project(w2p, tuple(e - 500.0 * f for e, f in zip(EYE, fwd))))        # behind the camera
        for a, b in zip(T.unproject(w2p, (u, v), raw), on_axis): self.assertAlmostEqual(a, b, places=4)

    def test_one_matrix_is_enough(self):
        # The host captures mW2P only: the view rows, the eye and the lens follow from it.
        for yaw, pitch in ((0.0, 0.0), (0.3, 0.2), (2.5, -0.1), (4.0, 0.5)):
            w2p, wv = T.fe3h_camera(EYE, yaw, pitch)
            got, eye, tan, aspect = T.view_from_w2p(w2p)
            for r in range(3):
                for c in range(4): self.assertAlmostEqual(got[r][c], wv[r][c], places=6)
            for a, b in zip(eye, EYE): self.assertAlmostEqual(a, b, places=5)
            self.assertAlmostEqual(tan, 0.36397, places=9); self.assertAlmostEqual(aspect, 16 / 9, places=9)

    def test_survey_and_previous_names(self):
        refl = {'a': {'role': 'ENV_WORLD', 'sub': 'gbuffer', 'stage': 'vs', 'uniforms': {'mW2P': (0, 16, cl.MAT4, 1), 'fThreshold': (0, 0, 0x24, 1)}, 'samplers': {}},
                'b': {'role': 'ENV_WORLD', 'sub': 'gbuffer', 'stage': 'vs', 'uniforms': {'mW2P': (0, 0, cl.MAT4, 1)}, 'samplers': {'smplAdaptedLumLast': 3}},
                'c': {'role': 'POST_PRE_UI', 'sub': 'post', 'stage': 'ps', 'uniforms': {'mPrevW2P': (0, 0, cl.MAT4, 1)}, 'samplers': {'sVelocity': 1}}}
        self.assertEqual(dict(cl.survey(refl)['mW2P'][('ENV_WORLD', 'gbuffer', 'vs')]), {(0, 16): 1, (0, 0): 1})
        self.assertEqual(dict(cl.previous_frame_names(refl)), {'smplAdaptedLumLast': 1, 'mPrevW2P': 1, 'sVelocity': 1})   # not fThreshold
        self.assertEqual(cl.offsets_by_key(refl, 'ENV_WORLD', 'gbuffer', 'vs'), {'a': {'mW2P': (0, 16)}, 'b': {'mW2P': (0, 0)}})

    def test_reading_a_dumped_block(self):
        w2p, wv = T.fe3h_camera(EYE, 0.4, 0.1)
        block = bytes(16) + struct.pack('<16f', *[w2p[r][c] for c in range(4) for r in range(4)]) + struct.pack('<12f', *[x for row in wv for x in row])
        got = cl.read_uniform(block, (0, 16, cl.MAT4, 1))
        for r in range(4):
            for c in range(4): self.assertAlmostEqual(got[r][c], f32(w2p[r][c]), places=12)
        self.assertEqual(cl.read_uniform(block, (0, 80, cl.VEC4, 3))[3], (0.0, 0.0, 0.0, 1.0))
        self.assertIsNone(cl.read_uniform(block, (0, 96, cl.MAT4, 1)))                           # past the end of the block
        self.assertEqual(cl.pass_keys('[pass] F1 K 7 st0 key=00000000000000aa_b nb=1\n[pass] F1 K 7 st0 key=00000000000000bb_b nb=1\n'), {(7, 0): '00000000000000aa'})


class CameraBlock(unittest.TestCase):
    def test_layout(self):
        self.assertEqual(T.metal_defaults(), T.DEFAULTS)
        src = T.CAMERA_METAL.read_text()
        fields = re.findall(r'^\s+(float4x4|float4) (\w+)(?:\[(\d)\])?; +// +(\d+):', src, re.M)
        self.assertEqual([(n, int(o)) for _, n, _, o in fields], [('reproj', 0), ('wv', 64), ('eye', 112), ('jitter', 128), ('flags', 144)])
        self.assertEqual(sum(64 if t == 'float4x4' else 16 * int(c or 1) for t, _, c, _ in fields), T.CAMERA_BYTES)
        cur, wv = T.fe3h_camera(EYE, 0.2, 0.1); prev, _ = T.fe3h_camera((EYE[0] + 10.0, EYE[1], EYE[2]), 0.21, 0.1)
        b = T.unpack_block(T.camera_block(T.f32(cur), T.f32(prev), wv, EYE, jitter=(0.25, -0.25), frame=7))
        self.assertEqual(b['flags'], (1.0, 1.0, 0.0, 7.0)); self.assertEqual(b['jitter'], (0.25, -0.25, 0.0, 0.0)); self.assertEqual(b['eye'][3], 1.0)
        self.assertEqual(b['wv'][1], tuple(f32(x) for x in wv[1]))

    def test_no_camera_no_history_still_camera(self):
        cur = T.f32(T.fe3h_camera(EYE, 0.2, 0.1)[0])
        self.assertEqual(T.camera_block(None), bytes(160))                                       # a 2D screen: every field 0, so flags.x says so
        first = T.unpack_block(T.camera_block(cur, None))
        self.assertEqual(first['flags'][:3], (1.0, 0.0, 0.0)); self.assertEqual(first['reproj'], T.IDENTITY)
        self.assertEqual(T.unpack_block(T.camera_block(cur, cur, cut=True))['flags'][1], 0.0)    # the first frame after a cut
        still = T.camera_block(cur, cur)
        self.assertEqual(T.unpack_block(still)['flags'][:3], (1.0, 1.0, 1.0)); self.assertEqual(T.unpack_block(still)['reproj'], T.IDENTITY)
        self.assertEqual(T.prev((0.123, 0.987), 0.031, still), (0.123, 0.987, 0.031))            # bit for bit: a still frame resolves texel on texel
        self.assertEqual(T.valid((0.5, 0.5, 0.03), None, first), 0.0); self.assertEqual(T.valid((0.5, 0.5, 0.03), None, still), 1.0)
        for off in ((-0.01, 0.5, 0.03), (0.5, 1.01, 0.03), (0.5, 0.5, 0.0), (0.5, 0.5, 1.2)): self.assertEqual(T.valid(off, None, still), 0.0)

    def test_reprojection_between_two_cameras(self):
        # The block from float matrices (as the game holds them), evaluated at a pixel of this frame, lands where last
        # frame's camera drew that world point. In 4K pixels: a few 1e-4 against the same float matrices, and under a
        # quarter of a pixel against the exact cameras (what the game's own float rounding costs) from 1 m out.
        g = lcg(3)
        worst = exact = 0.0
        for _ in range(60):
            eye = (EYE[0] + next(g) * 500.0, EYE[1] + next(g) * 50.0, EYE[2] + next(g) * 500.0)
            yaw, pitch = next(g) * 6.28, next(g) * 0.6 - 0.1
            cur_e, _ = T.fe3h_camera(eye, yaw, pitch)
            prv_e, _ = T.fe3h_camera(tuple(e + (next(g) - 0.5) * 40.0 for e in eye), yaw + (next(g) - 0.5) * 0.06, pitch + (next(g) - 0.5) * 0.03)
            cur, prv = T.f32(cur_e), T.f32(prv_e)
            block = T.camera_block(cur, prv)
            for _ in range(12):
                uv, raw = (next(g), next(g)), f32(T.raw_depth(100.0 * 10.0 ** (next(g) * 2.5)))
                p = T.prev(uv, raw, block)
                q, qe = T.project(prv, T.unproject(cur, uv, raw)), T.project(prv_e, T.unproject(cur_e, uv, raw))
                if q is None or qe is None: continue
                worst = max(worst, abs(p[0] - q[0]) * 3840.0, abs(p[1] - q[1]) * 2160.0)
                exact = max(exact, abs(p[0] - qe[0]) * 3840.0, abs(p[1] - qe[1]) * 2160.0)
                self.assertAlmostEqual(p[2], q[2], places=6)                                     # and at the depth it had there
        self.assertLess(worst, 2e-3); self.assertLess(exact, 0.25); self.assertGreater(exact, 0.0)

    def test_a_sideways_step_moves_near_things_more(self):
        cur, _ = T.fe3h_camera((EYE[0] + 20.0, EYE[1], EYE[2])); prv, _ = T.fe3h_camera(EYE)     # the camera stepped 20 cm to its right
        block = T.camera_block(T.f32(cur), T.f32(prv))
        near, far = T.prev((0.5, 0.5), f32(T.raw_depth(300.0)), block), T.prev((0.5, 0.5), f32(T.raw_depth(3000.0)), block)
        self.assertGreater(near[0], far[0]); self.assertGreater(far[0], 0.5)                     # last frame they were further right on screen
        self.assertAlmostEqual((near[0] - 0.5) / (far[0] - 0.5), 10.0, places=2)                 # parallax goes as 1 / depth
        self.assertAlmostEqual(near[0] - 0.5, 20.0 / (300.0 * 0.36397 * 16 / 9) * 0.5, places=5)
        self.assertAlmostEqual(near[1], 0.5, places=6)


class Resolve(unittest.TestCase):
    def test_clip(self):
        g = lcg(9)
        for _ in range(2000):
            mean = tuple(next(g) for _ in range(3)); dev = tuple(next(g) * 0.2 for _ in range(3)); hist = tuple(next(g) * 2.0 - 0.5 for _ in range(3))
            c, moved = T.clip(hist, mean, dev)
            half = [max(d * T.DEFAULTS['GAMMA'], 1e-5) for d in dev]
            for k in range(3): self.assertLessEqual(abs(c[k] - mean[k]), half[k] * (1.0 + 1e-9))                     # inside the box
            if moved == 0.0: self.assertEqual(c, hist)
            else:
                t = [(c[k] - mean[k]) / (hist[k] - mean[k]) for k in range(3) if abs(hist[k] - mean[k]) > 1e-9]
                self.assertLess(max(t) - min(t), 1e-9); self.assertGreater(min(t), 0.0); self.assertLess(max(t), 1.0)  # on the line to the mean
                self.assertAlmostEqual(max(abs(c[k] - mean[k]) / half[k] for k in range(3)), 1.0, places=9)           # and on the box's face
        self.assertEqual(T.clip((0.5, 0.5, 0.5), (0.5, 0.5, 0.5), (0.0, 0.0, 0.0)), ((0.5, 0.5, 0.5), 0.0))

    def test_the_running_mean(self):
        g = lcg(2)
        vals = [tuple(next(g) for _ in range(3)) for _ in range(40)]
        h, n = (0.0, 0.0, 0.0), 0.0
        for k, v in enumerate(vals, 1):
            h, n = T.resolve(v, h, n)
            if k <= 16:
                for c in range(3): self.assertAlmostEqual(h[c], sum(x[c] for x in vals[:k]) / k, places=12)            # the plain mean of what it has seen
            self.assertEqual(n, min(float(k), T.DEFAULTS['MAX_FRAMES']))
        step, _ = T.resolve((1.0, 1.0, 1.0), (0.0, 0.0, 0.0), 1e9)
        self.assertAlmostEqual(step[0], 1.0 / 17.0, places=12)                                   # a new frame never weighs less than this
        self.assertEqual(T.resolve((0.3, 0.2, 0.1), (9.0, 9.0, 9.0), 0.0), ((0.3, 0.2, 0.1), 1.0))   # no history: the frame itself

    def frames(self, n, amp, seed=4, w=24, h=16):
        cam = T.f32(T.fe3h_camera(EYE)[0])
        noise = lcg(seed)
        clean, depth = plane_frame(cam, w, h)
        return cam, clean, depth, [plane_frame(cam, w, h, noise=noise, amp=amp)[0] for _ in range(n)]

    @staticmethod
    def rms(a, b): return math.sqrt(sum((x - y) ** 2 for ra, rb in zip(a, b) for ca, cb in zip(ra, rb) for x, y in zip(ca[:3], cb[:3])) / (len(a) * len(a[0]) * 3))

    def test_a_still_camera_converges(self):
        cam, clean, depth, noisy = self.frames(16, 0.3)
        hist = None
        for i, sig in enumerate(noisy):
            hist = T.accumulate(sig, hist, depth, depth if i else None, T.camera_block(cam, cam if i else None))
        counts = [c[3] for row in hist for c in row]
        self.assertLessEqual(max(counts), 16.0); self.assertGreater(min(counts), 2.0); self.assertGreater(sum(counts) / len(counts), 13.0)    # a clip costs a pixel some history now and then
        one, acc = self.rms(noisy[-1], clean), self.rms(hist, clean)
        self.assertLess(acc, one / 3.0)                                                          # 16 frames: the noise is down by more than 3 (4 if nothing clipped)
        self.assertGreater(acc, one / 4.5)

    def test_a_changed_depth_drops_the_history(self):
        cam, clean, depth, noisy = self.frames(3, 0.2)
        block = T.camera_block(cam, cam)
        hist = T.accumulate(noisy[1], T.accumulate(noisy[0], None, depth, None, T.camera_block(cam, None)), depth, depth, block)
        self.assertGreater(hist[5][5][3], 1.5); self.assertLessEqual(hist[5][5][3], 2.0)
        nearer = [[f32(T.raw_depth(400.0)) if 8 <= x < 16 else d for x, d in enumerate(row)] for row in depth]         # something now stands in front
        out = T.accumulate(noisy[2], hist, nearer, depth, block)
        self.assertEqual(out[5][10], (*noisy[2][5][10], 1.0))                                    # there: this frame alone, counted as one
        self.assertGreater(out[5][3][3], 2.0)                                                    # beside it: still accumulating

    def test_no_ghost_of_a_light_that_went_out(self):
        cam = T.f32(T.fe3h_camera(EYE)[0])
        _, depth = plane_frame(cam, 12, 8)
        flat = [[(0.1, 0.1, 0.1)] * 12 for _ in range(8)]
        ghost = [[(3.0, 2.0, 1.0, 16.0)] * 12 for _ in range(8)]                                 # sixteen frames of something bright
        out = T.accumulate(flat, ghost, depth, depth, T.camera_block(cam, cam))
        for row in out:
            for c in row:
                for k in range(3): self.assertAlmostEqual(c[k], 0.1, places=4)                   # the neighbourhood is flat: history is clipped onto it
                self.assertLess(c[3], 10.0)                                                      # and trusted less afterwards

    def test_no_usable_history_is_the_frame(self):
        cam, clean, depth, noisy = self.frames(2, 0.2)
        hist = T.accumulate(noisy[0], None, depth, None, T.camera_block(cam, None))
        out = T.accumulate(noisy[1], hist, depth, depth, T.camera_block(cam, cam, cut=True))
        self.assertEqual(out, [[(*c, 1.0) for c in row] for row in noisy[1]])
        sky = [[0.0] * len(depth[0]) for _ in depth]
        self.assertEqual(T.accumulate(noisy[1], hist, sky, depth, T.camera_block(cam, cam))[0][0][3], 1.0)             # sky keeps no history


@unittest.skipUnless(HAVE_METAL, 'no Metal compiler')
class Compiles(unittest.TestCase):
    HEAD = '#include <metal_stdlib>\nusing namespace metal;\n'

    def test_as_a_host_kernel_and_in_a_fragment(self):
        self.assertEqual(apply_mod.metal_check(self.HEAD + T.CAMERA_METAL.read_text() + '#define NXR_TR_KERNEL 1\n' + T.METAL.read_text()), '')
        frag = self.HEAD + MODULE + '''
struct v_out { float4 pos [[position]]; float2 uv; };
fragment float4 f(v_out in [[stage_in]], texture2d<float> s [[texture(5)]], texture2d<float> h [[texture(6)]], depth2d<float> d [[texture(1)]], depth2d<float> pd [[texture(7)]],
                  constant nxr_camera& cam [[buffer(26)]])
{
    float3 mean, dev; nxr_tr_moments(s, in.uv, mean, dev);
    float3 p = nxr_tr_prev(in.uv, d.sample(nxr_tr_pt, in.uv), cam);
    float4 c = nxr_tr_clip(h.sample(nxr_tr_lin, p.xy).xyz, mean, dev);
    return nxr_tr_resolve(s.sample(nxr_tr_pt, in.uv).xyz, float4(c.xyz, nxr_tr_valid(p, pd, cam))) + nxr_tr_accumulate(s, h, d, pd, cam, in.uv) + float4(nxr_tr_motion(in.uv, 0.5, cam), 0.0, 0.0);
}
'''
        self.assertEqual(apply_mod.metal_check(frag), '')
        self.assertEqual(apply_mod.metal_check(self.HEAD + T.CAMERA_METAL.read_text() + T.CAMERA_METAL.read_text() + T.METAL.read_text()), '')   # the struct may be pasted twice

    def test_module_contract(self):
        src = T.METAL.read_text()
        body = src.split('#ifdef NXR_TR_KERNEL')[0]
        self.assertNotIn('[[texture(', body); self.assertNotIn('[[buffer(', body)                # slots are the caller's
        self.assertNotIn('struct nxr_camera', src)                                               # one definition: nxr_camera.metal


@unittest.skipUnless(HAVE_FX, 'no Metal compiler or no GPU for core/shaders/preview/fx_run.m')
class ShaderOnTheGpu(unittest.TestCase):
    ACC = MODULE + '''
fragment float4 fx_main(fx_v in [[stage_in]], texture2d<float> signal [[texture(0)]], texture2d<float> history [[texture(1)]], depth2d<float> depth [[texture(2)]],
                        depth2d<float> prev_depth [[texture(3)]], constant nxr_camera& cam [[buffer(0)]])
{
    return nxr_tr_accumulate(signal, history, depth, prev_depth, cam, in.uv);
}
'''

    def test_the_shader_reads_the_block_where_python_wrote_it(self):
        cur, wv = T.fe3h_camera(EYE, 0.2, 0.1); prv, _ = T.fe3h_camera((EYE[0] + 10.0, EYE[1] + 3.0, EYE[2]), 0.23, 0.12)
        block = T.camera_block(T.f32(cur), T.f32(prv), wv, EYE, jitter=(0.25, -0.125), prev_jitter=(0.5, 0.375), frame=9)
        src = MODULE + '''
fragment float4 fx_main(fx_v in [[stage_in]], constant nxr_camera& cam [[buffer(0)]])
{
    uint i = uint(in.pos.x);
    if (i < 4u) return cam.reproj[i];
    if (i < 7u) return cam.wv[i - 4u];
    return i == 7u ? cam.eye : i == 8u ? cam.jitter : cam.flags;
}
'''
        got = fx_harness.run(src, 10, 1, buffers={0: block})[0]
        self.assertEqual([x for px in got for x in px], list(struct.unpack('<40f', block)))

    def test_reprojection(self):
        cur, _ = T.fe3h_camera((EYE[0] + 14.0, EYE[1] - 4.0, EYE[2] + 9.0), 0.02, 0.11); prv, _ = T.fe3h_camera(EYE, 0.0, 0.1)
        block = T.camera_block(T.f32(cur), T.f32(prv))
        w, h = 32, 18
        g = lcg(6)
        depth = [[f32(T.raw_depth(150.0 * 10.0 ** (next(g) * 2.0))) for _ in range(w)] for _ in range(h)]
        src = MODULE + '''
fragment float4 fx_main(fx_v in [[stage_in]], depth2d<float> depth [[texture(2)]], constant nxr_camera& cam [[buffer(0)]])
{
    float3 p = nxr_tr_prev(in.uv, depth.sample(nxr_tr_pt, in.uv, level(0)), cam);
    return float4(p, length(nxr_tr_motion(in.uv, depth.sample(nxr_tr_pt, in.uv, level(0)), cam) - (p.xy - in.uv)));
}
'''
        got = fx_harness.run(src, w, h, {2: fx_harness.depth(depth)}, {0: block})
        worst = 0.0
        for y in range(h):
            for x in range(w):
                ref = T.prev(((x + 0.5) / w, (y + 0.5) / h), depth[y][x], block)
                worst = max(worst, abs(got[y][x][0] - ref[0]) * 3840.0, abs(got[y][x][1] - ref[1]) * 2160.0)
                self.assertAlmostEqual(got[y][x][2], ref[2], places=5); self.assertEqual(got[y][x][3], 0.0)
        self.assertLess(worst, 0.05)                                                             # 4K pixels, in the GPU's floats
        moved = max(abs(got[y][x][0] - (x + 0.5) / w) * 3840.0 for y in range(h) for x in range(w))
        self.assertGreater(moved, 20.0)                                                          # against a motion of tens of pixels

    def run_sequence(self, cams, w=24, h=16, amp=0.25):
        noise = lcg(8)
        gpu = ref = None
        prev_depth = None
        for i, cam in enumerate(cams):
            sig, depth = plane_frame(cam, w, h, noise=noise, amp=amp)
            block = T.camera_block(cam, cams[i - 1] if i else None)
            tex = {0: fx_harness.rgba(sig), 1: fx_harness.rgba(gpu) if gpu else fx_harness.rgba([[(0.0, 0.0, 0.0, 0.0)]]), 2: fx_harness.depth(depth),
                   3: fx_harness.depth(prev_depth or [[1.0]])}
            gpu = fx_harness.run(self.ACC, w, h, tex, {0: block})
            ref = T.accumulate(sig, ref, depth, prev_depth, block)
            prev_depth = depth
        return gpu, ref, plane_frame(cams[-1], w, h)[0], sig

    def test_accumulation_with_a_still_camera(self):
        cam = T.f32(T.fe3h_camera(EYE)[0])
        gpu, ref, clean, last = self.run_sequence([cam] * 8)
        err = max(abs(a - b) for rg, rr in zip(gpu, ref) for cg, cr in zip(rg, rr) for a, b in zip(cg, cr))
        self.assertLess(err, 1e-3)                                                               # floats against doubles: the deviation is a root of a small difference
        counts = [c[3] for row in gpu for c in row]
        self.assertLessEqual(max(counts), 8.0); self.assertGreater(min(counts), 2.0); self.assertGreater(sum(counts) / len(counts), 6.0)
        self.assertLess(Resolve.rms(gpu, clean), Resolve.rms(last, clean) / 2.2)                 # 8 frames: sqrt(8) = 2.8 if nothing clipped

    def test_accumulation_follows_a_moving_camera(self):
        cams = [T.f32(T.fe3h_camera((EYE[0] + 33.0 * i, EYE[1] + 9.0 * i, EYE[2]))[0]) for i in range(6)]             # a drift of about a pixel a frame here
        gpu, ref, clean, last = self.run_sequence(cams, w=32, h=20)
        step = T.prev((0.5, 0.5), f32(T.raw_depth(800.0)), T.camera_block(cams[1], cams[0]))
        self.assertGreater((step[0] - 0.5) * 32, 0.9); self.assertGreater((0.5 - step[1]) * 20, 0.3)
        err = [max(abs(a - b) for a, b in zip(cg, cr)) for rg, rr in zip(gpu, ref) for cg, cr in zip(rg, rr)]
        self.assertLess(max(err), 2e-2); self.assertLess(sum(err) / len(err), 2e-3)               # the GPU's bilinear weights are 8 bits wide
        inner = lambda f: [row[2:-8] for row in f[4:-2]]                                         # away from the edges the drift uncovers
        self.assertGreater(min(c[3] for row in inner(gpu) for c in row), 2.0)                    # history was found under the motion
        self.assertLess(Resolve.rms(inner(gpu), inner(clean)), Resolve.rms(inner(last), inner(clean)) / 1.4)          # and it was the right history: the stripes did not smear


@unittest.skipUnless(HAVE_GAME, 'FE3H build not on this Mac')
class Fe3hReflection(unittest.TestCase):
    """docs/temporal_pipeline_spec.md, read back from the game's own shader reflection."""

    @classmethod
    def setUpClass(cls):
        roles = json.loads((REPO / 'recipes/fire-emblem-three-houses/shader_roles.json').read_text())
        main = WORK / 're/main.bin'
        cls.refl = cl.reflect_all(TITLE, EXTRACT, roles, main if main.exists() else None)

    def test_no_shader_has_last_frames_camera_or_a_velocity(self):
        self.assertEqual(set(cl.previous_frame_names(self.refl)), {'smplAdaptedLumLast'})        # the exposure history: the only thing kept across frames

    def test_the_composite_has_no_camera(self):
        for k in ('1abcf3e67b889673', 'b62363f4324d97db', 'd173c968bf96d599'):
            self.assertEqual([n for n in self.refl[k]['uniforms'] if re.match(r'm[A-Z]|vEye|mat', n)], [], k)
            self.assertNotIn('sDepth', self.refl[k]['samplers'])

    def test_where_the_camera_is(self):
        s = cl.survey(self.refl)
        self.assertEqual(dict(s['mW2P'][('ENV_WORLD', 'gbuffer', 'vs')]), {(0, 16): 47, (0, 0): 12, (0, 32): 8})
        self.assertEqual(dict(s['mP2W'][('ENV_WORLD', 'deferred_light', 'ps')]), {(0, 944): 4, (0, 1168): 2, (0, 912): 1, (0, 992): 1})
        self.assertEqual(dict(s['vEye'][('ENV_WORLD', 'deferred_light', 'ps')]), {(0, 96): 8})
        self.assertEqual(dict(s['mWV'][('LIGHT_CULL', None, 'cs')]), {(0, 0): 25})
        env, char = cl.offsets_by_key(self.refl, 'ENV_WORLD', 'deferred_light', 'ps'), cl.offsets_by_key(self.refl, 'CHAR_CEL', 'deferred_light', 'ps')
        self.assertEqual(env['f54830a75e07e14a'], {'mP2W': (0, 944), 'mV2W': (0, 1008), 'vEye': (0, 96)})              # the two the dumped frames draw with
        self.assertEqual(char['094a2d11253f126c'], {'mP2W': (0, 2000), 'mV2W': (0, 2064), 'vEye': (0, 80)})
        for v in list(env.values()) + list(char.values()): self.assertEqual(v['mV2W'][1] - v['mP2W'][1], 64)           # mV2W always follows mP2W
        rows = cl.capture_table(self.refl)
        self.assertEqual(len(rows), 121)                                                         # every G-buffer vertex shader of the world and of characters has mW2P
        self.assertEqual({r[1:3] for r in rows}, {('vs', 0)}); self.assertEqual({r[3] for r in rows}, {0, 16, 32})
        tsv = REPO / 'recipes/fire-emblem-three-houses/camera_uniforms.tsv'
        self.assertEqual(tsv.read_text(), cl.capture_tsv(rows))                                  # the recipe's table is this survey's
        for k, v in self.refl.items():
            for n in cl.CAMERA:
                if n in v['uniforms'] and n != 'vEye': self.assertEqual(v['uniforms'][n][2], cl.VEC4 if n == 'mWV' else cl.MAT4, (k, n))


@unittest.skipUnless(HAVE_DUMPS, 'no constant-buffer dumps in the work folder')
class Fe3hDumps(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        roles = json.loads((REPO / 'recipes/fire-emblem-three-houses/shader_roles.json').read_text())
        main = WORK / 're/main.bin'
        refl = cl.reflect_all(TITLE, EXTRACT, roles, main if main.exists() else None)
        cls.blocks = {t: cl.decode(DUMPS, t, refl) for t in ('C3', 'C3b')}
        cls.cams = {t: cl.check(b) for t, b in cls.blocks.items()}

    def test_the_bytes_at_those_offsets_are_a_camera(self):
        for t, c in self.cams.items():
            self.assertLess(c['errors']['mW2P * mP2W - I'], 1e-3, t)
            self.assertLess(c['errors']['vEye - mV2W translation'], 1e-6, t)
            self.assertLess(c['errors']['mWV * mV2W - I'], 5e-3, t)                              # floats, with a translation of 3e4 in them
            p = c['projection']
            self.assertAlmostEqual(p['tan_half_fov_y'], 0.36397, places=4); self.assertAlmostEqual(p['aspect'], 16 / 9, places=3)
            self.assertAlmostEqual(p['near'], 25.0, delta=0.01); self.assertAlmostEqual(p['far'], 150000.0, delta=100.0)
            self.assertAlmostEqual(p['depth_near'], T.DEFAULTS['DEPTH_NEAR'], delta=0.002); self.assertAlmostEqual(p['depth_offset'], T.DEFAULTS['DEPTH_OFFSET'], delta=1e-7)
            self.assertTrue(p['w_is_view_depth'])

    def test_the_view_rows_follow_from_mw2p(self):
        for t, c in self.cams.items():
            wv, eye, tan, aspect = T.view_from_w2p(c['w2p'])
            for r in range(3):
                for k in range(3): self.assertAlmostEqual(wv[r][k], c['wv'][r][k], places=4, msg=t)
                self.assertAlmostEqual(wv[r][3], c['wv'][r][3], delta=0.05, msg=t)               # centimetres, at 3e4 from the origin
            for a, b in zip(eye, c['eye'][:3]): self.assertAlmostEqual(a, b, delta=0.05, msg=t)
            self.assertAlmostEqual(tan, 0.36397, places=4)

    def test_every_pass_of_a_frame_holds_the_same_camera(self):
        for t, blocks in self.blocks.items():
            scene = [b['values']['mW2P'] for b in blocks if 'mW2P' in b['values'] and b['kind'][0] != 'SHADOW_DEPTH']
            self.assertGreaterEqual(len(scene), 3, t)
            self.assertEqual(len(set(scene)), 1, t)                                              # G-buffer, outline, cloud and effect passes: bit for bit one matrix
            self.assertEqual(len({b['values']['mP2W'] for b in blocks if 'mP2W' in b['values']}), 1, t)
            kinds = {b['kind'] for b in blocks}
            self.assertIn(('ENV_WORLD', 'gbuffer', 'vs'), kinds); self.assertIn(('CHAR_CEL', 'deferred_light', 'ps'), kinds)

    def test_two_real_frames_reproject(self):
        a, b = self.cams['C3b'], self.cams['C3']                                                 # frame 8550, then 8642: the camera drifted a little
        self.assertNotEqual(a['w2p'], b['w2p'])
        block = T.camera_block(b['w2p'], a['w2p'], b['wv'][:3], b['eye'])
        self.assertEqual(T.unpack_block(block)['flags'][:3], (1.0, 1.0, 0.0))
        g = lcg(12)
        worst = moved = 0.0
        for _ in range(400):
            uv, raw = (next(g), next(g)), f32(T.raw_depth(100.0 * 10.0 ** (next(g) * 2.0)))
            p, q = T.prev(uv, raw, block), T.project(a['w2p'], T.unproject(b['w2p'], uv, raw))
            if q is None: continue
            worst = max(worst, abs(p[0] - q[0]) * 3840.0, abs(p[1] - q[1]) * 2160.0)
            moved = max(moved, abs(p[0] - uv[0]) * 3840.0, abs(p[1] - uv[1]) * 2160.0)
        self.assertLess(worst, 0.01); self.assertGreater(moved, 0.05)


if __name__ == '__main__':
    unittest.main()
