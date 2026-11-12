import unittest

from marsi.planner import adjusted_consumption, net_ratio


class MarsiPlannerTests(unittest.TestCase):
    def test_net_ratio(self):
        self.assertAlmostEqual(net_ratio(90., 80.), 1.125)   # poraba − sonce 12,5 % višje
        self.assertEqual(net_ratio(200., 80.), 1.5)           # omejeno navzgor
        self.assertEqual(net_ratio(10., 80.), .5)             # omejeno navzdol
        self.assertEqual(net_ratio(None, 80.), 1.)            # ni meritev
        self.assertEqual(net_ratio(50., 5.), 1.)              # napovedan neto premajhen

    def test_adjusted_consumption_scales_only_net(self):
        solar, load = [40., 40., 40., 50.], [120., 120., 120., 30.]
        out = adjusted_consumption(None, solar, load, [True, True, False, True], 1.1)
        self.assertEqual(out[:2], [128., 128.])   # neto 80 → 88, sonce ostane 40
        self.assertEqual(out[2], 120.)            # zunaj okna nespremenjeno
        self.assertEqual(out[3], 30.)             # sonce > poraba: ni neto, nespremenjeno


if __name__ == '__main__':
    unittest.main()
