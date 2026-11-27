"""RRDBNet plumbing with random weights on CPU: layer names match the published checkpoints, output
is 4x, tiling does not change the result, and wrap padding keeps a tiling texture tiling. No weights
are downloaded; a real-weight check runs only if they are already cached."""
import numpy as np
import pytest

torch = pytest.importorskip('torch')
import esrgan  # noqa: E402


@pytest.fixture(scope='module')
def tiny():
    torch.manual_seed(0)
    return esrgan.build_rrdbnet(num_block=1, num_feat=8, num_grow=4).eval()


def test_state_dict_keys_match_published_layout():
    net = esrgan.build_rrdbnet(num_block=2)
    keys = set(net.state_dict())
    for k in ('conv_first.weight', 'body.0.rdb1.conv1.weight', 'body.1.rdb3.conv5.bias',
              'conv_body.weight', 'conv_up1.weight', 'conv_up2.weight', 'conv_hr.weight', 'conv_last.bias'):
        assert k in keys
    # Checkpoints wrap the weights in params_ema; load_state unwraps it.
    esrgan.load_state(net, {'params_ema': net.state_dict()})


def test_tiled_equals_untiled(tiny):
    rng = np.random.default_rng(0)
    img = rng.random((40, 52, 3)).astype(np.float32)
    whole = esrgan.run_tiled(tiny, img, 'cpu', tile=64, overlap=12)
    tiled = esrgan.run_tiled(tiny, img, 'cpu', tile=16, overlap=12)
    assert whole.shape == (160, 208, 3)
    # Receptive field of this tiny net is < 12 px, so tiles see the same context as the whole.
    assert np.abs(whole - tiled).max() < 1e-4


def test_wrap_padding_keeps_tiling(tiny):
    rng = np.random.default_rng(1)
    img = rng.random((24, 24, 3)).astype(np.float32)
    up = esrgan.run_tiled(tiny, img, 'cpu', tile=24, overlap=12, wrap=True)
    shifted = esrgan.run_tiled(tiny, np.roll(img, 8, axis=1), 'cpu', tile=24, overlap=12, wrap=True)
    assert np.abs(np.roll(up, 32, axis=1) - shifted).max() < 1e-4


@pytest.mark.skipif(not torch.backends.mps.is_available(), reason='no MPS')
def test_mps_matches_cpu(tiny):
    img = np.random.default_rng(2).random((16, 16, 3)).astype(np.float32)
    cpu = esrgan.run_tiled(tiny, img, 'cpu')
    mps = esrgan.run_tiled(tiny.to('mps'), img, 'mps')
    tiny.to('cpu')
    assert np.abs(cpu - mps).max() < 1e-3


@pytest.mark.skipif(not esrgan.have_weights('x4plus_anime_6B'), reason='weights not cached')
def test_real_weights_load():
    net, dev = esrgan.load_model('x4plus_anime_6B', 'cpu')
    out = esrgan.run_tiled(net, np.full((8, 8, 3), 0.5, np.float32), dev)
    assert out.shape == (32, 32, 3) and abs(out.mean() - 0.5) < 0.1
