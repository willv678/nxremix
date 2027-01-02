"""Where a pixel shader of the chain ends, for what is added last to its colour."""
import unittest
from core.shader_patcher.msl import Msl

HEAD = """struct spvDescriptorSetBuffer0
{
    texture2d<float> sA [[id(0)]];
};
struct main0_out
{
    float4 m_7 [[color(0)]];
};
static main0_out dm_body_main0(constant spvDescriptorSetBuffer0& spvDescriptorSet0)
{
    main0_out out = {};
"""
PLAIN = HEAD + "    out.m_7.x = 1.0;\n    dm_blend0(out, dm_blend);\n    return out;\n}\n"
CUT = HEAD + """    bool dm_disc = false;
    if (!dm_disc)
    {
    float _5 = 1.0;
    out.m_7.x = _5;
    dm_blend0(out, dm_blend);
    return out;
    }
    discard_fragment();
    return out;
}
"""


class End(unittest.TestCase):
    def test_added_where_the_colour_is_written(self):
        for text in (PLAIN, CUT):
            m = Msl(text); m.insert_before_return(['    out.m_7.x *= 2.0;']); L = m.text().split('\n'); at = L.index('    out.m_7.x *= 2.0;')
            self.assertTrue(L[at - 1].startswith('    out.m_7.x = ')); self.assertEqual(L[at + 1], '    dm_blend0(out, dm_blend);')


if __name__ == '__main__': unittest.main()
