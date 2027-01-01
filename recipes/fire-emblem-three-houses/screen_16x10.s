// Fire Emblem: Three Houses 1.2.0 in 16:10. Our own code, put over the game's in main.patched.bin.
// python3 -m core.res_scaler.asm <this file> <main.patched.bin> prints the table in screen_16x10.py.
//
// The game lays its menus out on 1920x1080. On a taller screen the same width is 1920x1200, so a piece moves down by 60 and
// a piece that reaches from the top to the bottom is stretched to 1200. A picture that only ends at the top or the bottom (the
// roses around a tea party) stays at that edge. The game scales eight kinds of pieces, each in a function
// of its own with the same few lines; every one is written shorter here and goes through `fix`, which has the rule (at the end).
// The 3D camera keeps its width and sees more above and below.
.set B, 0x385244
.text
.p2align 2
base:
s_385244:                               // always scale the menus (the game skips it when its own size is the design size)
    .inst 0x1400000c
e_385244:
.org base+0x3876b4-B
s_3876b4:
    b tilt
e_3876b4:
.org base+0x397870-B
s_397870:                               // textured rectangle, corners at +0x30
    ldrb w8,[x0,#8]
    tbnz w8,#7,1f
    ldr q0,[x0,#0x30]
    ldr d2,[x1]
    mov v1.16b,v0.16b
    dup v2.2d,v2.d[0]
    adr x9,2f
    b picture
2:  str q0,[x0,#0x30]
1:  add x0,x0,#0x48
    ret
cam:                                    // s0: tangent of half the angle, s8: the camera's shape. The screen's own shape sees as wide as at 16:9
    fmov s1,#1.0
    ldr s2,9f
    fcmp s8,s2
    b.ne 8f
    ldr s2,9f+4
    fmul s0,s0,s2
8:  b base+0xa32c24-B
9:  .float 1.6, 1.1111111
e_397870:
.org base+0x399480-B             // four corners at +0x58
s_399480:
    ldrb w8,[x0,#8]
    tbnz w8,#7,1f
    ldur q0,[x0,#0x58]
    ldur q1,[x0,#0x68]
    ldr d2,[x1]
    dup v2.2d,v2.d[0]
    adr x9,2f
    b fix
2:  stur q0,[x0,#0x58]
    stur q1,[x0,#0x68]
    ldr s0,[x2]
    fmov s1,#1.0
    fcmp s0,s1
    b.pl 1f
    ldr s0,[x0,#0x7c]
    fmov s1,#0.5
    fmul s0,s0,s1
    str s0,[x0,#0x7c]
1:  add x0,x0,#0x80
    ret
e_399480:
.org base+0x399a70-B             // plain rectangle, corners at +0x10
s_399a70:
    ldrb w8,[x0,#8]
    tbnz w8,#7,1f
    ldr q0,[x0,#0x10]
    ldr d2,[x1]
    mov v1.16b,v0.16b
    dup v2.2d,v2.d[0]
    adr x9,2f
    b fix
2:  str q0,[x0,#0x10]
1:  add x0,x0,#0x28
    ret
tilt:                                   // the small camera of tilted menu parts: s0 is its tangent
    ldr s2,7f
    fmul s0,s0,s2
    mov v2.16b,v3.16b
    b base+0x3876b8-B
7:  .float 1.1111111
e_399a70:
.org base+0x39a540-B             // clip box: x y w h, whole numbers at +0x10
s_39a540:
    ldrb w8,[x0,#8]
    tbnz w8,#7,1f
    ldr w8,[x0,#0xc]
    cmp w8,#1
    b.ne 1f
    ldr q0,[x0,#0x10]
    ldr d2,[x1]
    scvtf v0.4s,v0.4s
    dup v2.2d,v2.d[0]
    movi v4.2d,#0
    mov v4.d[1],v0.d[0]
    fadd v0.4s,v0.4s,v4.4s
    mov v1.16b,v0.16b
    adr x9,2f
    b fix
2:  movi v4.2d,#0
    mov v4.d[1],v0.d[0]
    fsub v0.4s,v0.4s,v4.4s
    fcvtzs v0.4s,v0.4s
    str q0,[x0,#0x10]
1:  add x0,x0,#0x20
    ret
e_39a540:
.org base+0x39b940-B
s_39b940:
    ldrb w8,[x0,#8]
    tbnz w8,#7,1f
    ldr q0,[x0,#0x30]
    ldr d2,[x1]
    mov v1.16b,v0.16b
    dup v2.2d,v2.d[0]
    adr x9,2f
    b fix
2:  str q0,[x0,#0x30]
    ldp s2,s4,[x0,#0x4c]
    ldr s0,[x1]
    b 3f
e_39b940:
.org base+0x39b9a4-B
3:
.org base+0x39b9bc-B
1:
.org base+0x39c530-B
s_39c530:
    ldrb w8,[x0,#8]
    tbnz w8,#7,1f
    ldr q0,[x0,#0x30]
    ldr d2,[x1]
    mov v1.16b,v0.16b
    dup v2.2d,v2.d[0]
    adr x9,2f
    b fix
2:  str q0,[x0,#0x30]
    ldp s4,s5,[x0,#0x4c]
    ldp s2,s3,[x0,#0x54]
    ldr s0,[x1]
    b 3f
e_39c530:
.org base+0x39c598-B
3:
.org base+0x39c5bc-B
1:
.org base+0x39d010-B             // rectangle with a frame, corners at +0x30
s_39d010:
    ldrb w8,[x0,#8]
    tbnz w8,#7,1f
    ldr q0,[x0,#0x30]
    ldr d2,[x1]
    mov v1.16b,v0.16b
    dup v2.2d,v2.d[0]
    adr x9,2f
    b fix
2:  str q0,[x0,#0x30]
    ldp s4,s5,[x0,#0x54]
    b 3f
e_39d010:
.org base+0x39d05c-B
3:
.org base+0x39d08c-B
1:
.org base+0x39da80-B             // the same with more parts
s_39da80:
    ldrb w8,[x0,#8]
    tbnz w8,#7,1f
    ldr q0,[x0,#0x30]
    ldr d2,[x1]
    mov v1.16b,v0.16b
    dup v2.2d,v2.d[0]
    adr x9,2f
    b fix
2:  str q0,[x0,#0x30]
    ldp s5,s6,[x0,#0x54]
    ldp s4,s7,[x0,#0x5c]
    b 3f
e_39da80:
.org base+0x39dad0-B
3:
.org base+0x39db0c-B
1:  nop
.org base+0x39eb60-B
s_39eb60:                               // the box a point of the 3D world is put into to place its label: 0, 0, 1920, 1200, moved up by 60 (the pieces above move down again)
    ldr s0,[x0,#0x274]
    movz w8,#0xc270,lsl #16             // -60
    fmov s1,w8
    fadd s0,s0,s1
    str s0,[x1]
    movz w8,#0x4496,lsl #16             // 1200
    stp w8,wzr,[x1,#4]
    movz w8,#0x44f0,lsl #16             // 1920
    str w8,[x1,#12]
    ret
e_39eb60:
.org base+0x4b48ec-B                    // the movie player draws its picture (the rectangle itself is set in fe3h_120.py)
s_4b48ec:
    bl movie
e_4b48ec:
.org base+0x53b7b0-B
s_53b7b0:
    b base+0x53b780-B                   // the height over 1080 is the width over 1920
e_53b7b0:
.org base+0x7f42dc-B                    // nn::ui2d, Picture::DrawSelf (menus with depth: the battle wheel, title cards)
s_7f42dc:
    bl pane
e_7f42dc:
.org base+0x7fcaa0-B                    // the same for Window::DrawSelf
s_7fcaa0:
    bl pane
e_7fcaa0:
.org base+0xa32c20-B
s_a32c20:
    b cam
e_a32c20:
.org base+0xafe320-B                    // empty space after the game's code
s_afe320:
picture:                                // a picture in a corner of the screen, or a strip along the top or bottom, stays there. Others (a portrait, the turn counter) keep to the pieces around them
    mov w10,#1
    b 1f
fix:                                    // v0, v1: x y x y; v2: scale; back to x9
    mov w10,#0
1:  ldr q7,shift
    uzp2 v3.4s,v0.4s,v1.4s
    fmaxv s5,v3.4s                      // s4, s5: top and bottom
    fminv s4,v3.4s
    uzp1 v3.4s,v0.4s,v1.4s
    fmaxv s17,v3.4s                     // s16, s17: left and right
    fminv s16,v3.4s
    fmov s6,#1.0
    fcmp s4,s6
    b.gt 2f
    ldr s6,bottom
    fcmp s5,s6
    b.lt 2f
    ldr q7,stretch                      // from top to bottom
    fmul v0.4s,v0.4s,v7.4s
    fmul v1.4s,v1.4s,v7.4s
    b 9f
2:  ldr s6,right
    fcmp s17,s6
    b.lt 3f
    fmov s6,#1.0
    fcmp s16,s6
    b.gt 3f
    ldr q6,low                          // from left to right: an end that touches the top or bottom reaches the real one
    fcmge v3.4s,v6.4s,v0.4s
    and v3.16b,v3.16b,v7.16b
    fsub v0.4s,v0.4s,v3.4s
    fcmge v3.4s,v6.4s,v1.4s
    and v3.16b,v3.16b,v7.16b
    fsub v1.4s,v1.4s,v3.4s
    ldr q6,high
    fcmge v3.4s,v0.4s,v6.4s
    and v3.16b,v3.16b,v7.16b
    fadd v0.4s,v0.4s,v3.4s
    fcmge v3.4s,v1.4s,v6.4s
    and v3.16b,v3.16b,v7.16b
    fadd v1.4s,v1.4s,v3.4s
    b 8f
3:  cbz w10,8f
    fcmp s16,#0.0                       // in a corner, or a strip
    b.eq 4f
    ldr s6,right+4
    fcmp s17,s6
    b.eq 4f
    fsub s6,s5,s4
    ldr s16,strip
    fcmp s6,s16
    b.gt 8f
4:  fcmp s4,#0.0
    b.eq 9f
    ldr s6,bottom+4
    fcmp s5,s6
    b.ne 8f
    fadd v0.4s,v0.4s,v7.4s
8:  fadd v0.4s,v0.4s,v7.4s
    fadd v1.4s,v1.4s,v7.4s
9:  fmul v0.4s,v0.4s,v2.4s
    fmul v1.4s,v1.4s,v2.4s
    br x9
pane:                                   // x0: a pane as large as the screen or wider, 1080 high, becomes 1200 high around the same middle
    ldp w8,w9,[x0,#0x50]
    movz w10,#0x4487,lsl #16            // 1080
    cmp w9,w10
    movz w10,#0x44f0,lsl #16            // 1920; positive floats compare as whole numbers
    ccmp w8,w10,#8,eq
    b.lt 1f
    movz w8,#0x4496,lsl #16             // 1200
    str w8,[x0,#0x54]
1:  b base+0x7ee680-B
movie:                                  // the same call twice: first the whole screen in black, so nothing shows beside the movie
    stp x29,x30,[sp,#-0x40]!
    stp x0,x1,[sp,#0x10]
    str x2,[sp,#0x20]
    ldp w8,w9,[x1,#8]                   // right, bottom; the top is as far from the other edge
    ldr w10,[x1,#4]
    add w9,w9,w10
    stp wzr,wzr,[sp,#0x30]
    stp w8,w9,[sp,#0x38]
    add x1,sp,#0x30
    movz w3,#0xff00,lsl #16
    bl base+0x9d50d0-B
    ldp x0,x1,[sp,#0x10]
    ldr x2,[sp,#0x20]
    mov w3,#-1
    movi d0,#0
    bl base+0x9d50d0-B
    ldp x29,x30,[sp],#0x40
    ret
.p2align 4
shift: .float 0.0, 60.0, 0.0, 60.0
stretch: .float 1.0, 1.1111111, 1.0, 1.1111111
low: .float -1e9, 1.0, -1e9, 1.0
high: .float 1e9, 1079.0, 1e9, 1079.0
bottom: .float 1079.0, 1080.0
right: .float 1919.0, 1920.0
strip: .float 100.0
e_afe320:
