import unittest
from pathlib import Path

from src.config import DATASHEETS_DIR
from src.psrr_tables import psrr_evidence, render_psrr_selection, unsupported_psrr_values


class TestPsrrEvidence(unittest.TestCase):
    def test_wrong_rail_or_column_is_rejected(self):
        row = "| PART | VDD2 | PSRRdc | -90 dB | PSRR vs VDD2, at DC | 已匹配原表行列 [example.pdf, P.8] |"
        self.assertFalse(unsupported_psrr_values(row, (row,)))
        for wrong in (row.replace("-90", "-104"), row.replace("VDD2", "VDD1", 1),
                      row.replace("P.8", "P.7"), "VDD2 为 -104 dB。"):
            self.assertTrue(unsupported_psrr_values(wrong, (row,)))

    @unittest.skipUnless((DATASHEETS_DIR / "NSI1300_Datasheet.pdf").is_file(), "需要原厂手册")
    def test_scoped_rows_across_page_break(self):
        rows = psrr_evidence("查 NSI1300D25 的 PSRR", ["NSI1300_Datasheet"], DATASHEETS_DIR)
        self.assertEqual(len(rows), 4)
        for rail, symbol, value, page in (("VDD2", "PSRRdc", "-90", 8), ("VDD2", "PSRRac", "-85", 9),
                                          ("VDD1", "PSRRdc", "-104", 8), ("VDD1", "PSRRac", "-102", 8)):
            matches = [row for row in rows if f"| {rail} | {symbol} | {value} dB |" in row]
            self.assertEqual(len(matches), 1)
            self.assertTrue(matches[0].endswith(f"P.{page}] |"))
        query = "VDD1、VDD2 的交流 PSRR？再查 VDD2 的直流 PSRR。"
        draft = "VDD2 直流为 -104 dB。折算到输入端。\n" + "\n".join(f"PSRR_ROW_{i}" for i in range(1, 5))
        answer = render_psrr_selection(draft, rows, query)
        self.assertNotIn("-104", answer)
        self.assertIn("折算到输入端", answer)
        self.assertEqual(sum(row in answer for row in rows), 3)
        self.assertFalse(unsupported_psrr_values(answer, rows))
        self.assertTrue(unsupported_psrr_values(render_psrr_selection("PSRR_ROW_9", rows), rows))
        self.assertFalse(psrr_evidence("查 NSI9999 的 PSRR", ["NSI1300_Datasheet"], DATASHEETS_DIR))
        self.assertIsNone(psrr_evidence("查 NSI1300D25 的 PSRR", [], Path(".")))
