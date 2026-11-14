import unittest
from tools.HStool.trace_arm64_dataflow import trace


class DataflowTests(unittest.TestCase):
    def test_struct_base_add_load(self):
        rows=trace([0x90000019,0x910de339,0xf9400321],0x1000,{0x1378})
        self.assertEqual(rows[0]['slot'],'0x1378')

    def test_pair_second_slot(self):
        rows=trace([0x90000000,0xa9400801],0x1000,{0x1008})
        self.assertEqual(rows[0]['kind'],'LDP')
        self.assertEqual(rows[0]['destination'],2)

    def test_call_clobbers_volatile_not_saved(self):
        self.assertEqual(trace([0x90000000,0x94000001,0xf9400001],0x1000,{0x1000}),[])
        self.assertEqual(len(trace([0x90000013,0x94000001,0xf9400261],0x1000,{0x1000})),1)

    def test_unknown_and_branch_clear_facts(self):
        for ins in [0,0x14000001,0x54000020]:
            self.assertEqual(trace([0x90000000,ins,0xf9400001],0x1000,{0x1000}),[])

    def test_raw_indirect_pointer_chain(self):
        rows=trace([0x90000000,0xf9400001,0xf9400022],0x1000,{0x2000},{0x1000:0x2000})
        self.assertEqual(rows[0]['slot'],'0x2000')


if __name__=='__main__':unittest.main()
