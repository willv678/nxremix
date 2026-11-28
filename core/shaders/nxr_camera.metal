// NXRemix: the camera block a host hook hands to a patched shader (docs/temporal_pipeline_spec.md, hook H1; not built yet).
//
// FE3H's composite has no camera uniform, and no shader of the game has last frame's. The host reads this frame's
// world-to-clip matrix from a uniform block the game binds anyway (the G-buffer pass's mW2P), keeps last frame's, and
// puts the 160 bytes below in a fragment buffer slot of the later passes. core/shaders/temporal_reference.py
// (camera_block) makes the same bytes in Python; the tests check the two against each other through this struct.
//
// Conventions (FE3H, from its constant-buffer dumps: core/shader_classify/camera_layout.py):
// * ndc: x right, y up, z = 2 * raw depth - 1 (the depth buffer is reversed: raw 1 at the near plane, 0 at the far plane);
// * uv: 0..1 top-left, so ndc = (2u - 1, 1 - 2v, 2 raw - 1).
#ifndef NXR_CAMERA_DEFINED
#define NXR_CAMERA_DEFINED
struct nxr_camera
{
    float4x4 reproj;   //   0: this frame's ndc -> last frame's clip: prev mW2P * inverse(this mW2P), multiplied out in double on the host
    float4 wv[3];      //  64: this frame's world-to-view rows (KTGL mWV: view x right, y up, z towards the viewer)
    float4 eye;        // 112: this frame's camera position in the world (vEye), w = 1
    float4 jitter;     // 128: sub-pixel offset of this frame (xy) and of last frame (zw), in pixels; 0 when the host does not jitter
    float4 flags;      // 144: x = 1: the block holds this frame's camera (else every field is 0: a 2D screen, a movie)
                       //      y = 1: reproj is usable (last frame had a camera too and this is not the first frame after a cut)
                       //      z = 1: the camera did not move (reproj is the identity, bit for bit)
                       //      w: frames since the hook started, as a float (wraps at 2^24)
};
#endif
