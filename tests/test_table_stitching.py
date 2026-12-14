"""纯离线测试：目录路由锁页（NSI822x / NSI6602）与 4 条跨页/脚注缝合规则。"""

import unittest
from types import SimpleNamespace
from src.current_tables import read_supply_current_table

from src.config import DATASHEETS_DIR
from src.extractor import (
    expand_scope_values,
    render_aligned_table_text,
    split_html_fragments_into_chunks,
)
from src.pdf_parser import detect_table_crops, route_core_spec_pages
from src.table_ocr import OcrTableResult, stitch_logical_tables


class TestTableStitchingAndRouting(unittest.TestCase):
    """验证跨页缝合规则与真实手册目录路由。"""

    def test_four_stitching_rules_on_synthetic_tables(self) -> None:
        t1 = OcrTableResult(
            crop_id="demo_p5_t1",
            source_file="NSI822x_Datasheet.pdf",
            page_number=5,
            table_index=1,
            section_title="6.1. Electrical Characteristics",
            section_bucket="ELECTRICAL_CHAR",
            bbox_rel=(0.08, 0.55, 0.92, 0.91),
            lead_in_text="6.1. Electrical Characteristics\n(VDD1=2.5V~5.5V, Ta=-55℃ to 125℃. Unless otherwise noted, VDD=5V)",
            footnote_text="(1) Measured at 1 Mbps.",
            raw_html="""
            <table>
              <tr><th>Parameters</th><th>Symbol</th><th>Min</th><th>Typ</th><th>Max</th><th>Unit</th></tr>
              <tr><td colspan="6">NSI822x-DSPR</td></tr>
              <tr><td>Start Up Time</td><td>trbs</td><td></td><td>15</td><td>30</td><td>us</td></tr>
            </table>
            """,
        )
        t2 = OcrTableResult(
            crop_id="demo_p6_t1",
            source_file="NSI822x_Datasheet.pdf",
            page_number=6,
            table_index=1,
            section_title="6.1. Electrical Characteristics",
            section_bucket="ELECTRICAL_CHAR",
            bbox_rel=(0.08, 0.11, 0.92, 0.32),
            lead_in_text="NSI8220/NSI8221/NSI8222 Datasheet (continued)",
            footnote_text="(2) Guaranteed by design.",
            raw_html="""
            <table>
              <tr><th>Parameters</th><th>Symbol</th><th>Min</th><th>Typ</th><th>Max</th><th>Unit</th></tr>
              <tr><td colspan="6">NSI822x-DSWVR</td></tr>
              <tr><td>CMTI (2)</td><td>CMTI</td><td>±200</td><td>±250</td><td></td><td>kV/us</td></tr>
            </table>
            """,
        )
        logical = stitch_logical_tables([t2, t1])  # 故意乱序输入检验排序
        self.assertEqual(len(logical), 1)
        lt = logical[0]
        self.assertTrue(lt.stitched)
        self.assertEqual(lt.pages, [5, 6])
        self.assertIn("VDD1=2.5V~5.5V", lt.default_test_conditions)
        self.assertEqual(len(lt.rows), 2)
        self.assertEqual(lt.rows[0]["sub_header"], "NSI822x-DSPR")
        self.assertEqual(lt.rows[1]["sub_header"], "NSI822x-DSWVR")
        self.assertEqual(lt.rows[1]["footnotes"], ["(2) Guaranteed by design."])

    def test_toc_routing_excludes_curves_on_real_pdfs(self) -> None:
        nsi822x = DATASHEETS_DIR / "NSI822x_Datasheet.pdf"
        nsi6602 = DATASHEETS_DIR / "NSI6602_Datasheet.pdf"
        if nsi822x.exists():
            r1 = route_core_spec_pages(nsi822x)
            self.assertLess(len(r1["core_pages"]), r1["total_pages"])
            self.assertTrue(any(p in r1["core_pages"] for p in (3, 4, 5, 6)))
            for cp in r1["curve_pages"]:
                if cp not in (17,):  # 仅单独属于 Typical Performance 的页应被排除
                    self.assertNotIn(cp, r1["core_pages"])
        if nsi6602.exists():
            r2 = route_core_spec_pages(nsi6602)
            self.assertLess(len(r2["core_pages"]), r2["total_pages"])
            self.assertIn(8, r2["core_pages"])
            self.assertIn(10, r2["curve_pages"])
            self.assertNotIn(10, r2["core_pages"])

    def test_toc_routing_covers_nsm2013_and_nsi6611_curves(self) -> None:
        nsm2013 = DATASHEETS_DIR / "NSM2013_Datasheet.pdf"
        if nsm2013.exists():
            r_nsm = route_core_spec_pages(nsm2013)
            self.assertGreaterEqual(len(r_nsm["core_pages"]), 14)
            self.assertIn(4, r_nsm["core_pages"])
            self.assertIn(18, r_nsm["core_pages"])
            self.assertIn(28, r_nsm["core_pages"])
            self.assertNotIn(19, r_nsm["core_pages"])
            self.assertNotIn(20, r_nsm["core_pages"])

        nsi6611 = DATASHEETS_DIR / "NSI66x1A_NSI6611_Datasheet.pdf"
        if nsi6611.exists():
            r_6611 = route_core_spec_pages(nsi6611)
            for cp in (10, 11, 12, 13):
                self.assertIn(cp, r_6611["curve_pages"])
                self.assertNotIn(cp, r_6611["core_pages"])

    def test_split_html_fragments_into_chunks_preserves_headers_and_banners(self) -> None:
        # 空表 / 仅表头返回 []
        self.assertEqual(split_html_fragments_into_chunks(["<table><tr><th>Parameter</th></tr></table>"]), [])
        # 小表（<= 18 tr）原样返回单块以保证缓存兼容
        small = "<table><tr><th>Parameters</th><th>Min</th></tr><tr><td>VDD</td><td>2.5</td></tr></table>"
        self.assertEqual(split_html_fragments_into_chunks([small]), [small])

        # 36 行大表含分组横栏应按 max_rows 拆分，且第 2 块继承表头和最近生效的横栏
        rows = ["<tr><th>Parameters</th><th>Symbol</th><th>Typ</th><th>Unit</th></tr>"]
        rows.append('<tr><td colspan="4">NSI8220-DSPR</td></tr>')
        for i in range(20):
            rows.append(f"<tr><td>Param A{i}</td><td>IA{i}</td><td>{i}</td><td>mA</td></tr>")
        rows.append('<tr><td colspan="4">NSI8221-DSWVR</td></tr>')
        for i in range(15):
            rows.append(f"<tr><td>Param B{i}</td><td>IB{i}</td><td>{i}</td><td>mA</td></tr>")
        large_html = "<table>\n" + "\n".join(rows) + "\n</table>"
        chunks = split_html_fragments_into_chunks([large_html], max_rows=14)
        self.assertGreaterEqual(len(chunks), 3)
        for ch in chunks:
            self.assertIn("<th>Parameters</th>", ch)
        # 第二块（全部还是 A 组）应继承 NSI8220-DSPR 横栏
        self.assertIn("NSI8220-DSPR", chunks[1])

    def test_split_keeps_empty_min_across_rowspan_and_chunk_boundary(self):
        header = "<tr><th>Name</th><th>Symbol</th><th>Min</th><th>Typ</th><th>Max</th><th>Unit</th></tr>"
        rows = []
        for i in range(20):
            label = '<td rowspan="20">Current</td>' if i == 0 else ""
            rows.append(f"<tr>{label}<td>I{i}</td><td></td><td>{i}</td><td>{i+1}</td><td>mA</td></tr>")
        chunks = split_html_fragments_into_chunks(["<table>" + header + "".join(rows) + "</table>"], max_rows=5)
        rendered = "\n".join(map(render_aligned_table_text, chunks))
        for i in range(20):
            self.assertIn(f"[Name=Current] | [Symbol=I{i}] | [Min=(empty)] | [Typ={i}] | [Max={i+1}] | [Unit=mA]", rendered)

    def test_continuation_keeps_physical_page_and_submodel(self):
        first = "<table><tr><th>Symbol</th><th>Typ</th><th>Max</th></tr><tr><td colspan='3'>Model A</td></tr><tr><td>I1</td><td>4</td><td>5</td></tr></table>"
        second = "<table><tr><th>Symbol</th><th>Typ</th><th>Max</th></tr><tr><td>I2</td><td>8</td><td>9</td></tr></table>"
        chunks = split_html_fragments_into_chunks([first, second], pages=[7, 8])
        self.assertEqual(len(chunks), 2)
        self.assertIn('data-source-page="8"', chunks[1])
        self.assertIn("Model A", chunks[1])
        self.assertNotIn("<td>I1</td>", chunks[1])

    def test_unit_in_max_column_stops_extraction(self):
        from src.extractor import extract_specs_from_table
        data = "<table><tr><th>Symbol</th><th>Typ</th><th>Max</th><th>Unit</th></tr><tr><td>IDD1</td><td>9</td><td>mA</td><td></td></tr></table>"
        table = SimpleNamespace(html_fragments=[data], pages=[8], section_bucket="ELECTRICAL_CHAR")
        with self.assertRaisesRegex(ValueError, "第 8 页数值列出现单位"):
            extract_specs_from_table(None, "example", table)

    def test_current_budget_from_original_pdf_cells(self):
        pdf = DATASHEETS_DIR / "NSI824x_Datasheet.pdf"
        if not pdf.exists():
            self.skipTest("需要 NSI824x 原厂手册")
        table = SimpleNamespace(section_title="5.3. Supply Current Characteristics", pages=[7, 8])
        rows = {(r.scope_value, r.param_symbol): r for r in read_supply_current_table(pdf, table)}
        self.assertEqual(len(rows), 30)
        for key, expected in {
            ("NSI8241", "IDD1(100M)"): (6.55, 9.825),
            ("NSI8241", "IDD2(100M)"): (10.85, 20.31),
            ("NSI8241", "IDD1(10M)"): (3.47, 5.205),
            ("NSI8242", "IDD2(1M)"): (2.97, 4.455),
        }.items():
            row = rows[key]
            self.assertEqual((row.min_raw, row.typ_raw, row.max_raw, row.source_page), (None, *expected, 8))

    def test_switching_rows_follow_physical_page_across_sections(self):
        from src.current_tables import read_switching_table
        pdf = DATASHEETS_DIR / "NSI824x_Datasheet.pdf"
        if not pdf.exists():
            self.skipTest("requires NSI824x datasheet")
        for section, voltage, pages, last in [("5.6", "3.3", [10, 11], 11.8), ("5.7", "2.5", [11], 17.8)]:
            title = f"{section}. Switching Characteristics - {voltage}V Supply"
            rows = read_switching_table(pdf, SimpleNamespace(pages=pages, section_title=title))
            by_symbol = {r.param_symbol: r for r in rows}
            self.assertEqual(len(rows), len(by_symbol))
            self.assertEqual(len(rows), 14)
            row = by_symbol["tPZL"]
            self.assertEqual((row.min_raw, row.typ_raw, row.max_raw, row.raw_unit, row.source_page),
                             (None, last, 30, "ns", pages[0] + 1))
            self.assertEqual(by_symbol["tr"].source_page, 11)
            self.assertEqual(by_symbol["tPHL"].param_name_std, "propagation_delay")

    def test_regulatory_matrix_preserves_physical_scope(self):
        from src.regulatory_tables import read_regulatory_matrix
        pdf = DATASHEETS_DIR / "NSI824x_Datasheet.pdf"
        if not pdf.exists():
            self.skipTest("requires NSI824x datasheet")
        variants = [SimpleNamespace(mpn="NSI8241N0-DSPNR", package_code="SOP16(150mil)"),
                    SimpleNamespace(mpn="NSI8241S0-DSSR", package_code="SSOP16")]
        for ref, scope, volts in [("CQC21001289931", "SOP16(150mil)", 3750),
                                  ("CQC23001391258", "SSOP16", 3000)]:
            fragment = f"<table><tr><td>E500602 40057024 {ref} R50574061</td></tr></table>"
            table = SimpleNamespace(pages=[20], html_fragments=[fragment], section_title="6.4. Regulatory Information")
            rows = read_regulatory_matrix(pdf, table, variants)
            self.assertEqual(len(rows), 6)
            self.assertEqual({r.scope_value for r in rows}, {scope})
            ul = next(r for r in rows if r.param_symbol == "UL isolation voltage")
            self.assertEqual((ul.typ_raw, ul.raw_unit, ul.source_page), (volts, "Vrms", 20))
            self.assertIn("pending approval", ul.test_conditions)
        table.html_fragments = ["<p>E500602</p>"]
        self.assertEqual(read_regulatory_matrix(pdf, table, variants), [])

    def test_nsi6602_page5_table11_classified_as_pin_config(self) -> None:
        nsi6602 = DATASHEETS_DIR / "NSI6602_Datasheet.pdf"
        if not nsi6602.exists():
            self.skipTest("缺少 NSI6602_Datasheet.pdf")
        routing = route_core_spec_pages(nsi6602)
        crops = detect_table_crops(nsi6602, routing_info=routing)
        p5_crops = [c for c in crops if c.page_number == 5]
        buckets = [c.section_bucket for c in p5_crops]
        self.assertIn("PIN_CONFIG", buckets)
        self.assertIn("ABSOLUTE_MAX_RATING", buckets)

    def test_render_aligned_table_text_and_expand_scope_values(self) -> None:
        html = """
        <table>
          <tr><td>Table 1.1 NSI6602 Pin Configuration</td></tr>
          <tr><td>PIN NO.</td><td>SYMBOL</td><td>FUNCTION</td></tr>
          <tr><td>LGA 13</td><td>SOW 16</td><td>SOP 16</td><td>SOW 14</td></tr>
          <tr><td>/</td><td>/</td><td>12</td><td>/</td><td>NRC</td><td>Internally connected to GNDB</td></tr>
        </table>
        """
        aligned = render_aligned_table_text(html)
        self.assertIn("[SOP 16=12]", aligned)
        self.assertIn("[SOW 16=/]", aligned)
        self.assertEqual(expand_scope_values("PACKAGE", "SOW 16/14"), ["SOW16", "SOW14"])
        self.assertEqual(expand_scope_values("PACKAGE", "SOP16&SOW16"), ["SOP16", "SOW16"])

        html_sub = """
        <table>
          <tr><td>Table 1.1 NSI822x Pin Configuration</td></tr>
          <tr><td>NSI8220W</td><td>NSI8221W</td><td>NSI8222W</td><td>SYMBOL</td><td>FUNCTION</td></tr>
          <tr><td>PIN NO.</td><td>PIN NO.</td><td>PIN NO.</td></tr>
          <tr><td>2</td><td>7</td><td>2</td><td>INA</td><td>Logic Input A</td></tr>
        </table>
        """
        aligned_sub = render_aligned_table_text(html_sub)
        self.assertIn("[NSI8220W (PIN NO.)=2]", aligned_sub)
        self.assertIn("[NSI8221W (PIN NO.)=7]", aligned_sub)
        self.assertIn("[SYMBOL=INA]", aligned_sub)


if __name__ == "__main__":
    unittest.main()
