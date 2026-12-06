from contextlib import nullcontext
import io
import json
import pandas as pd
import streamlit as st
from types import SimpleNamespace
import sqlite3
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from streamlit.testing.v1 import AppTest

from src.config import SQLITE_DB_PATH
from src.db import resolve_variant_specs, variant_pin_rows
from src.operating_check import check_pin_load, exact_current_budget
from src.extractor import _to_float_or_none
from src.fae import resolve_followup, format_brief
from src.text2sql import _load_screening_tables
from src.retriever import _call_synthesis
from src.verifier import missing_operating_inputs, verify_answer


class TestFAEDelivery(unittest.TestCase):
    def test_standalone_conditions_request_clarification(self):
        from src.retriever import query_assistant
        result = query_assistant("最高环境温度 85 °C，输出引脚电流 2 mA。")
        self.assertEqual(result["route"], "clarification")
        self.assertIn("料号", result["answer"])

    @unittest.skipUnless(SQLITE_DB_PATH.exists(), "需要本地手册库")
    def test_user_budget_from_matching_reviewed_rows(self):
        query = "NSI8220N0-DSPR 两侧均为 3.3 V，所有输入以 100 Mbps 翻转，CL = 15 pF。请列出 IDD1、IDD2。"
        docs = ["NSI822x_Datasheet"]
        answer, pages = exact_current_budget(query, SQLITE_DB_PATH, docs)
        self.assertEqual(pages, {8})
        self.assertIn("IDD1：典型 1.87 mA，最大 2.52 mA", answer)
        self.assertIn("IDD2：典型 8.76 mA，最大 11.83 mA", answer)
        self.assertIsNone(exact_current_budget(query.replace("15 pF", "25 pF"), SQLITE_DB_PATH, docs))
        self.assertIsNone(exact_current_budget(query, SQLITE_DB_PATH, []))

    def test_unsolicited_whole_device_power_ranking(self):
        self.assertFalse(verify_answer("整体功耗表现更优。", SQLITE_DB_PATH, {},
                                      unrequested_power_ranking=True)["passed"])

    @unittest.skipUnless(SQLITE_DB_PATH.exists(), "需要本地手册库")
    def test_pin_matrix_and_csv_against_datasheets(self):
        bundle = json.loads((SQLITE_DB_PATH.parent / "sample_chips.json").read_text(encoding="utf-8"))
        download = st.download_button
        exports = {}

        def capture(*args, **kwargs):
            if kwargs.get("key") == "user_dl_matrix":
                exports["matrix"] = kwargs["data"]
            return download(*args, **kwargs)

        cases = [
            (["NSI6602B-DSPNR", "NSI6602B-DSWR"], {"12": ("NRC", "NC")}, 5),
            (["NSI8240N0-DSPNR", "NSI8241N0-DSPNR"],
             {"6": ("IND", "OUTD"), "7": ("NC", "EN1"), "11": ("OUTD", "IND")}, 3),
        ]
        with patch.object(st, "download_button", side_effect=capture):
            ui = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"), default_timeout=30).run()
            for parts, pins, page in cases:
                ui.multiselect(key="user_mat_mpns").set_value(parts)
                ui.multiselect(key="user_mat_cats").set_value(["引脚定义", "ELECTRICAL_CHAR"]).run()
                self.assertFalse(list(ui.exception))
                matrix = next(d.value for d in ui.dataframe if all(m in d.value for m in parts))
                csv = pd.read_csv(io.BytesIO(exports["matrix"]), encoding="utf-8-sig", keep_default_na=False)
                pd.testing.assert_frame_equal(matrix.fillna("").reset_index(drop=True), csv, check_dtype=False)
                for i, mpn in enumerate(parts):
                    variant = next(v for v in bundle["variants"] if v["mpn"] == mpn)
                    demo = {r["pin_number"]: r for r in variant_pin_rows(variant, sample_pins=bundle["pins"])}
                    for number, names in pins.items():
                        value = csv.loc[csv["符号"].eq("Pin " + number), mpn].item()
                        self.assertTrue(value.startswith(names[i] + " · "))
                        self.assertIn(f"(P.{page})", value)
                        self.assertEqual(demo[number]["pin_name"], names[i])
                if page == 3:
                    for side, values in [(1, ((3.56,5.34), (3.74,5.61))),
                                         (2, ((4.26,6.68), (4.09,6.135)))]:
                        matched = csv[csv["符号"].eq(f"IDD{side}(10M)") & csv["测试条件"].str.contains("5 V ±10%", regex=False)]
                        for mpn, (typ, maximum) in zip(parts, values):
                            self.assertEqual(matched[mpn].item(), f"typ={typ}, max={maximum} mA (P.6)")

    @unittest.skipUnless(SQLITE_DB_PATH.exists(), "需要本地手册库")
    def test_gate_driver_withstand_by_package(self):
        for suffix, expected in [("DSPNR", 3000), ("DSWR", 5700), ("DSWKR", 5700), ("DLAR", 2500)]:
            with self.subTest(suffix=suffix):
                rows = resolve_variant_specs(SQLITE_DB_PATH, f"NSI6602B-{suffix}")
                relevant = [r for r in rows if r["param_name_std"] == "withstand_isolation_voltage"]
                self.assertEqual({r["source_page"] for r in relevant}, {17, 20})
                self.assertEqual({(r["typ_raw"], r["raw_unit"]) for r in relevant}, {(expected, "Vrms")})

    @unittest.skipUnless(SQLITE_DB_PATH.exists(), "需要本地手册库")
    def test_compare_supplied_conditions_to_the_correct_rows(self):
        doc = "NSI822x_Datasheet"
        query = "NSI8220N0-DSPR，最高环境温度 85 °C、输出引脚电流 2 mA。"
        answer, pages = check_pin_load(query, SQLITE_DB_PATH, [doc])
        self.assertEqual(pages, {5})
        self.assertIn("85 °C 落在", answer)
        self.assertIn("IOH ≤ 4 mA", answer)
        self.assertIn("IOL ≤ 4 mA", answer)
        self.assertNotIn("15 mA", answer)
        out, _ = check_pin_load(query.replace("85 °C", "130 °C").replace("2 mA", "5 mA"), SQLITE_DB_PATH, [doc])
        self.assertIn("130 °C 超出", out)
        self.assertIn("超出这一电流条件", out)
        self.assertIsNone(check_pin_load(query, SQLITE_DB_PATH, ["NSI6602_Datasheet"]))
        self.assertIsNone(check_pin_load(query + " 对比 NSI6602B-DSWR", SQLITE_DB_PATH, [doc]))

    def test_fill_requested_conditions(self):
        budget = "NSI8220N0-DSPR 两侧 3.3 V、100 Mbps、CL=15 pF 的 IDD2？"
        context = resolve_followup("这个工况能否长期运行？", [budget])
        pending = missing_operating_inputs(context)
        values = "最高环境温度 85 °C、输出引脚电流 2 mA。"
        combined = resolve_followup(values, [context], pending)
        self.assertIn(context, combined)
        self.assertTrue(combined.endswith(values))
        self.assertEqual(missing_operating_inputs(combined), [])
        partial = resolve_followup("85 °C", [context], pending)
        completed = resolve_followup("2 mA", [partial], missing_operating_inputs(partial))
        self.assertIn(context, completed)
        self.assertEqual(missing_operating_inputs(completed), [])
        self.assertEqual(resolve_followup(values, [context]), values)
        new_part = "NSI6602，最高环境温度 85 °C"
        self.assertEqual(resolve_followup(new_part, [context], pending), new_part)

    def test_scope_followup(self):
        question = "查询NSI6602 SOP16 的热阻"
        follow = resolve_followup("它换成 SOW16 呢？", [question])
        self.assertIn("NSI6602", follow)
        self.assertIn("SOW16", follow)
        self.assertNotIn("SOP16", follow)
        self.assertEqual(resolve_followup("NSI8220 电流？", [follow]), "NSI8220 电流？")

    def test_operating_condition_followup(self):
        prior = "请给出 NSI8220N0-DSPR 两侧 3.3 V、100 Mbps、CL=15 pF 时 IDD1 和 IDD2 的典型和最大电流。"
        question = "这个工况能否长期运行？"
        resolved = resolve_followup(question, [prior])
        self.assertIn(prior, resolved)
        self.assertTrue(resolved.endswith(question))
        self.assertEqual(resolve_followup(question, []), question)
        other = "NSI6602 在这个工况下的电流是多少？"
        self.assertEqual(resolve_followup(other, [prior]), other)

    @unittest.skipUnless(SQLITE_DB_PATH.exists(), "需要本地手册库")
    def test_reviewed_data_and_citations(self):
        for mpn in ("NSI8220N0-DSPR", "NSI8220N1-DSPR"):
            rows = resolve_variant_specs(SQLITE_DB_PATH, mpn)
            values = {r["param_symbol"]: (r["min_raw"], r["typ_raw"], r["max_raw"])
                      for r in rows if r["source_page"] == 8}
            self.assertEqual(values["IDD1(100M)"], (None, 1.87, 2.52))
            self.assertEqual(values["IDD2(100M)"], (None, 8.76, 11.83))
        with sqlite3.connect(SQLITE_DB_PATH) as conn:
            row = conn.execute("SELECT max_raw, source_page, footnote_text FROM spec_parameters "
                               "WHERE param_name_std='rail_to_rail_output_voltage'").fetchone()
        self.assertEqual(row[:2], (None, 6))
        self.assertIn("VCC - 0.1", row[2])
        self.assertIsNone(_to_float_or_none("VCC-0.1"))
        for answer in ("[NSI822x_Datasheet.pdf, P.7]", "[NSI822x_Datasheet.pdf, P.7-8]", "IDD1 为 2.52 mA"):
            self.assertFalse(verify_answer(answer, SQLITE_DB_PATH, {"NSI822x_Datasheet": {8}})["passed"])

    @unittest.skipUnless(SQLITE_DB_PATH.exists(), "需要本地手册库")
    def test_screening_snapshot(self):
        with sqlite3.connect(":memory:", uri=True) as conn:
            _load_screening_tables(conn, SQLITE_DB_PATH, ["NSI822x_Datasheet"])
            self.assertEqual(conn.execute("SELECT DISTINCT doc_id FROM documents").fetchall(), [("NSI822x_Datasheet",)])
            self.assertEqual(conn.execute("SELECT count(*) FROM spec_parameters WHERE spec_category='ABSOLUTE_MAX_RATING'").fetchone()[0], 0)

    def test_streamed_synthesis(self):
        client = MagicMock()
        chunks = [SimpleNamespace(usage=None, choices=[SimpleNamespace(delta=SimpleNamespace(content=s))])
                  for s in ("片段一", "片段二")]
        chunks.append(SimpleNamespace(usage=SimpleNamespace(prompt_tokens=12, completion_tokens=3), choices=[]))
        client.chat.completions.create.return_value = nullcontext(iter(chunks))
        drafts = []
        result = _call_synthesis(client, "system", "question", drafts.append)
        self.assertEqual(result, ("片段一片段二", 12, 3))
        self.assertEqual(drafts, ["片段一", "片段一片段二"])

    @unittest.skipUnless(SQLITE_DB_PATH.exists(), "前台实时模式需要本地库")
    def test_live_ui_followup_and_download(self):
        queries = []
        def answer(q, **kwargs):
            queries.append(q)
            kwargs["on_stage"]("生成草稿")
            kwargs["on_text"]("测试流片段")
            return dict(answer="见原表 [NSI6602_Datasheet.pdf, P.6]", verifier={"passed": True},
                        sources=[{"doc":"NSI6602_Datasheet.pdf", "pages":[6]}],
                        safety_margin_card=[], route="sql")
        with patch("src.retriever.query_assistant", side_effect=answer), patch("src.query_logger.append_query_log", return_value="test"), patch.dict("os.environ", {"SILICONFLOW_API_KEY":"test-only"}):
            ui = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"), default_timeout=30).run()
            for q in ("NSI6602 SOP16 的热阻", "它换成 SOW16 呢？"):
                ui.text_area(key="user_qa_input").set_value(q)
                ui.button(key="user_ask_btn").click().run()
                self.assertFalse(list(ui.exception))
            self.assertIn("NSI6602", queries[-1])
            self.assertNotIn("SOP16", queries[-1])
            self.assertTrue(any("FAE" in b.label for b in ui.get("download_button")))
            brief = format_brief(queries[-1], ui.session_state["user_live_result"])
            self.assertIn("P.6", brief)
            self.assertIn("SOW16", brief)
