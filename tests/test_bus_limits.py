import unittest
from unittest.mock import patch

from src.operating_check import render_bus_limits, same_voltage_bus_limits


class TestBusLimits(unittest.TestCase):
    def test_fault_uses_scoped_supply_and_input_limits(self):
        def row(doc, category, symbol, name, value, scope="ALL"):
            return dict(doc_id=doc, scope_level="FAMILY" if scope=="ALL" else "SUB_MODEL",
                        scope_value=scope, spec_category=category, param_symbol=symbol,
                        param_name_std=name, max_raw=value, source_page=4)
        rec = "RECOMMENDED_OPERATING"
        data = {
            "driver": [row("driver", rec, "vcc2_vee2", "driver_side_supply_voltage", 24, "PART1"),
                       row("driver", rec, "vcc2_vee2", "driver_side_supply_voltage", 17, "PART2")],
            "bus": [row("bus", rec, "VI", "voltage_at_bus_pins", 20),
                    row("bus", "ABSOLUTE_MAX_RATING", "VCANH", "bus_pin_voltage", 40),
                    row("bus", rec, "VOH", "output_voltage", 3)]}
        query = "PART1 的 VCC2−VEE2 推荐上限与 CANH 同电位，求推荐正上限及绝对最大正上限。"
        with patch("src.operating_check.execute_readonly_query", side_effect=lambda db, sql, args, max_rows: data[args[0]]):
            limits = same_voltage_bus_limits(query, None, list(data))
            self.assertEqual([r["max_raw"] for _, r in limits], [24,20,40])
            self.assertIn("不能保证正常通信", render_bus_limits(limits))
            data["bus"].append(dict(data["bus"][0], max_raw=25))
            self.assertIsNone(same_voltage_bus_limits(query, None, list(data)))
