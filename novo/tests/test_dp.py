import itertools
import unittest
from unittest.mock import patch
from algorithms.dp import optimize_energy


class AlgoTests(unittest.TestCase):
    def run_model(self, prices, solar, load, soc=0., **kw):
        return optimize_energy([dict(time=str(i), price=p) for i, p in enumerate(prices)],
                               10., 10., soc, 0., 1., solar, load,
                               kw.pop('margin', .1), kw.pop('minimum_profit', .8), **kw)

    def assert_balance(self, rows, initial=0.):
        soc = initial
        for row in rows:
            self.assertAlmostEqual(row['solar_kw'] + row['grid_import_kw'] + max(0, -row['battery_kw']),
                                   row['consumption_kw'] + max(0, row['battery_kw']) + row['grid_export_kw'])
            self.assertLessEqual(abs(row['battery_kw']), 10 + 1e-8)
            self.assertGreaterEqual(row['soc'], -1e-8)
            self.assertLessEqual(row['soc'], 1 + 1e-8)
            soc += row['battery_kw'] * .25 / 10
            self.assertAlmostEqual(soc, row['soc'])

    def test_sell_margin_and_negative_price(self):
        # Pogodba Marsigroup: oddaja po price × (1 − m), pri negativni ceni price × (1 + m); nakup ostane margin.
        rows = self.run_model([100, -100], [20, 20], [0, 0], manual=[0, 0], sell_margin=.3)
        self.assertAlmostEqual(rows[0]['result_eur'], 100 * .7 * 20 * .25 / 1000)
        self.assertAlmostEqual(rows[1]['result_eur'], -100 * 1.3 * 20 * .25 / 1000)
        bought = self.run_model([100], [0], [20], manual=[0], sell_margin=.3)
        self.assertAlmostEqual(bought[0]['result_eur'], -100 * 1.1 * 20 * .25 / 1000)

    def test_fixed_buy_prices(self):
        # fixed_marsi: nakup po fiksni ceni (brez marže), oddaja še vedno po BSP.
        rows = self.run_model([50, 50], [0, 20], [20, 0], manual=[0, 0], sell_margin=.3,
                              buy_prices=[140, 80])
        self.assertAlmostEqual(rows[0]['result_eur'], -140 * 20 * .25 / 1000)
        self.assertAlmostEqual(rows[1]['result_eur'], 50 * .7 * 20 * .25 / 1000)
        # Poceni MT nakup, praznjenje v dragem VT, tudi če je BSP povsod enak.
        rows = self.run_model([50, 50], [0, 0], [0, 10], minimum_profit=0, buy_prices=[80, 140])
        self.assertGreater(rows[0]['battery_kw'], 0)
        self.assertLess(rows[1]['battery_kw'], 0)

    def test_peak_penalty_flattens_import(self):
        # Enaka cena v bloku: brez kazni je vseeno, kdaj prazni; s kaznijo zgladi odjem.
        rows = self.run_model([100] * 4, [0] * 4, [10, 10, 2, 2], soc=.4, minimum_profit=0,
                              buy_prices=[140] * 4, peak_penalty=[.01] * 4)
        grid = [r['grid_kw'] for r in rows]
        self.assertAlmostEqual(max(grid) - min(grid), 0, delta=.5)

    def test_charge_grid_limit(self):
        # Polnjenje z mejo odjema 12 kW pri porabi 5 kW: baterija dobi največ 7 kW.
        rows = self.run_model([10, 10, 200], [0] * 3, [5, 5, 5], minimum_profit=0, charge_grid_limit=12)
        for row in rows:
            if row['battery_kw'] > 0:
                self.assertLessEqual(row['grid_kw'], 12 + 1e-6)
        self.assertGreater(rows[0]['battery_kw'], 0)

    def test_charge_power_limit(self):
        # Moč polnjenja omejena na 6 kW (60 % od 10 kW), praznjenje ostane do 10 kW.
        rows = self.run_model([10, 10, 200], [0] * 3, [5, 5, 10], minimum_profit=0, charge_power_limit=6)
        self.assertTrue(all(r['battery_kw'] <= 6 + 1e-6 for r in rows))
        # Za praznjenje 10 kW × 0,25 h = 2,5 kWh potrebuje 6 + 4 kW (brez meje bi zadostoval en interval).
        self.assertAlmostEqual(rows[0]['battery_kw'] + rows[1]['battery_kw'], 10)
        self.assertAlmostEqual(rows[2]['battery_kw'], -10)

    def test_early_charge_at_equal_price(self):
        # Enaka nočna cena: brez early_charge polni čim kasneje, z njim čim prej in nato čaka.
        prices, load = [80] * 4 + [200], [0] * 5
        late = self.run_model(prices, [0] * 5, load, minimum_profit=0, charge_power_limit=5)
        early = self.run_model(prices, [0] * 5, load, minimum_profit=0, charge_power_limit=5,
                               early_charge=[True] * 4 + [False])
        self.assertEqual([r['battery_kw'] for r in late[:4]], [0, 0, 5, 5])
        self.assertEqual([r['battery_kw'] for r in early[:4]], [5, 5, 0, 0])
        self.assertAlmostEqual(sum(r['result_eur'] for r in late), sum(r['result_eur'] for r in early))

    def test_no_export_discharge_only_to_load(self):
        # Visoka odkupna cena bi brez omejitve izpraznila baterijo v omrežje; z no_export samo do porabe.
        rows = self.run_model([500, 500], [0, 0], [3, 3], soc=1., minimum_profit=0, margin=0, no_export=True)
        for row in rows:
            self.assertGreaterEqual(row['grid_kw'], -1e-6)
        self.assertAlmostEqual(rows[0]['battery_kw'], -3)
        free = self.run_model([500, 500], [0, 0], [3, 3], soc=1., minimum_profit=0, margin=0)
        self.assertLess(free[0]['grid_kw'], 0)

    def test_no_export_allows_solar_surplus(self):
        # Polna baterija: presežka sonca ni mogoče shraniti, oddaja ostane dovoljena.
        rows = self.run_model([100], [20], [5], soc=1., no_export=True)
        self.assertEqual(rows[0]['battery_kw'], 0)
        self.assertEqual(rows[0]['grid_kw'], -15)

    def test_solar_continues_while_idle(self):
        rows = self.run_model([100], [33], [20], manual=[0])
        self.assertEqual(rows[0]['grid_kw'], -13)
        self.assertEqual(rows[0]['soc'], 0)
        self.assert_balance(rows)

    def test_grid_and_solar_can_charge_together(self):
        row = self.run_model([10], [23], [20], manual=[1])[0]
        self.assertEqual(row['solar_to_battery_kw'], 3)
        self.assertEqual(row['grid_to_battery_kw'], 7)
        self.assertEqual(row['grid_kw'], 7)

    def test_night_purchase(self):
        rows = self.run_model([10, 200], [0, 0], [0, 0])
        self.assertGreater(rows[0]['battery_kw'], 9.9)
        self.assertLess(rows[1]['battery_kw'], -9.9)
        self.assert_balance(rows)

    def test_sale_does_not_require_reserve(self):
        rows = self.run_model([200, 10], [0, 0], [0, 10], soc=.25)
        self.assertLess(rows[0]['grid_kw'], -9.9)
        self.assertGreater(rows[1]['grid_kw'], 9.9)
        self.assert_balance(rows, .25)

    def test_charge_penalty_unchanged(self):
        low = self.run_model([10, 20], [0, 0], [0, 0], minimum_profit=0)
        high = self.run_model([10, 20], [0, 0], [0, 0], minimum_profit=100)
        self.assertGreater(low[0]['battery_kw'], 0)
        self.assertEqual(high[0]['battery_kw'], 0)
        row = self.run_model([10], [0], [0], minimum_profit=5, manual=[1])[0]
        self.assertAlmostEqual(row['result_eur'], -(10 * 1.1 + 5) * 2.5 / 1000)

    def test_manual_limits_exact_soc(self):
        rows = self.run_model([-50, 100, 50], [0, 20, 0], [2, 5, 10], soc=.98765,
                              manual=[1, -1, 0])
        self.assertAlmostEqual(rows[0]['soc'], 1)
        self.assert_balance(rows, .98765)
        empty = self.run_model([50], [0], [10], manual=[-1])[0]
        self.assertEqual(empty['battery_kw'], 0)
        self.assertEqual(empty['grid_kw'], 10)

    def test_exact_initial_and_bounds(self):
        rows = self.run_model([-100, -100, 200, 200], [2]*4, [0]*4, soc=.98765)
        self.assert_balance(rows, .98765)

    def test_matches_exhaustive_small_problem(self):
        # Coarse states allow exhaustive comparison with independently computed cash flow.
        with patch('algorithms.dp.ENERGY_STEPS', 2):
            rows = self.run_model([12, 95, -10], [0, 3, 0], [1, 0, 2], soc=.25)
        best = -float('inf')
        for actions in itertools.product([-10, -5, 0, 5, 10], repeat=3):
            energy, score = 2.5, 0
            for p, pv, load, battery in zip([12, 95, -10], [0, 3, 0], [1, 0, 2], actions):
                energy += battery * .25
                if not 0 <= energy <= 10:
                    break
                net = load + battery - pv
                score += (p * .9 * max(-net, 0) - p * 1.1 * max(net, 0) - .8 * max(battery, 0)) * .25 / 1000
            else:
                best = max(best, score)
        self.assertAlmostEqual(sum(r['result_eur'] for r in rows), best)

    def test_invalid_forecast_fails(self):
        with self.assertRaises(ValueError):
            self.run_model([10], [float('nan')], [0])


if __name__ == '__main__':
    unittest.main()
