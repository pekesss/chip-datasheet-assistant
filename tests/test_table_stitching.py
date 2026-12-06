"""纯离线测试：目录路由锁页（NSI822x / NSI6602）与 4 条跨页/脚注缝合规则。"""

import unittest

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
