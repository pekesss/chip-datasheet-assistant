"""验证 Pint 物理单位归一化与 rms/peak/pp/dc 修饰词剥离。"""

import unittest

from src.unit_normalizer import normalize_spec_values


class TestUnitNormalizer(unittest.TestCase):
    """覆盖电压/电流/时间/电容/速率/热阻/温度与修饰词隔离测试用例。"""

    def test_voltage_qualifiers_rms_vs_peak(self) -> None:
        smin, _, _, sunit, qual = normalize_spec_values(5.7, None, None, "kVrms")
        self.assertAlmostEqual(smin, 5700.0)
        self.assertEqual(sunit, "V")
        self.assertEqual(qual, "rms")

        pmin, _, _, punit, pqual = normalize_spec_values(7.07, None, None, "kVpk")
        self.assertAlmostEqual(pmin, 7070.0)
        self.assertEqual(punit, "V")
        self.assertEqual(pqual, "peak")

        vpmin, _, _, vpunit, vpqual = normalize_spec_values(1414.0, None, None, "VPEAK")
        self.assertAlmostEqual(vpmin, 1414.0)
        self.assertEqual(vpunit, "V")
        self.assertEqual(vpqual, "peak")

        rmin, _, _, runit, _ = normalize_spec_values(100.0, None, None, "kQ")
        self.assertAlmostEqual(rmin, 100000.0)
        self.assertEqual(runit, "ohm")

    def test_current_time_capacitance_rate_cmti(self) -> None:
        # uA -> A
        _, typ_a, max_a, u_a, _ = normalize_spec_values(None, 200.0, 500.0, "µA")
        self.assertAlmostEqual(typ_a, 2e-4)
        self.assertAlmostEqual(max_a, 5e-4)
        self.assertEqual(u_a, "A")

        # ns -> s
        _, typ_s, max_s, u_s, _ = normalize_spec_values(None, 15.0, 30.0, "ns")
        self.assertAlmostEqual(typ_s, 1.5e-8)
        self.assertAlmostEqual(max_s, 3.0e-8)
        self.assertEqual(u_s, "s")

        # pF -> F
        _, _, max_f, u_f, _ = normalize_spec_values(None, None, 0.6, "pF")
        self.assertAlmostEqual(max_f, 6e-13)
        self.assertEqual(u_f, "F")

        # Mbps -> bps
        _, _, max_bps, u_bps, _ = normalize_spec_values(None, None, 150.0, "Mbps")
        self.assertAlmostEqual(max_bps, 1.5e8)
        self.assertEqual(u_bps, "bps")

        # kV/us -> V/s
        smin_cmti, _, _, u_cmti, _ = normalize_spec_values(150.0, None, None, "kV/μs")
        self.assertAlmostEqual(smin_cmti, 1.5e11)
        self.assertEqual(u_cmti, "V/s")

    def test_temperature_and_thermal_resistance_preserved(self) -> None:
        tmin, _, tmax, tunit, _ = normalize_spec_values(-40.0, None, 125.0, "℃")
        self.assertEqual(tmin, -40.0)
        self.assertEqual(tmax, 125.0)
        self.assertEqual(tunit, "degC")

        _, rtyp, _, runit, _ = normalize_spec_values(None, 97.0, None, "°C/W")
        self.assertEqual(rtyp, 97.0)
        self.assertEqual(runit, "degC/W")


if __name__ == "__main__":
    unittest.main()
