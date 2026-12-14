"""Sprint 2.2 纯离线单元测试：验证后置引用核验器（Verifier）、目标文档解析、曲线意图检测与真实 chips.db 护栏。"""

import unittest
from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from src.config import SQLITE_DB_PATH
from src.db import init_db, upsert_document
from src.retriever import _call_synthesis, _format_sql_evidence, answer_v3
from src.text2sql import (
    _CURVE_READ_RE,
    _EXPLICIT_CURVE_CUE_RE,
    QueryPlan,
    _rank_specs_with_scope_priority,
    fetch_safety_margin_card,
    resolve_target_docs,
    run_structured_sql_query,
)
from src.verifier import current_budget_only, missing_operating_inputs, supply_reliability_query, verify_answer


class TestV3EngineOffline(unittest.TestCase):
    """覆盖 Verifier、目标映射、曲线拦截规则及真实库隔离校验（零 API 消耗）。"""

    def test_supply_current_cannot_establish_pin_margin(self):
        query = "NSI8220N0-DSPR，两侧 3.3 V、100 Mbps、CL=15 pF，IDD2；这个工况能否长期运行？"
        self.assertTrue(supply_reliability_query(query))
        self.assertEqual(len(missing_operating_inputs(query)), 2)
        self.assertEqual(len(missing_operating_inputs(query + "环境温度85°C")), 1)
        self.assertEqual(missing_operating_inputs(query + "环境温度85°C，输出电流=2 mA"), [])
        bad = "IDD2 = 11.83 mA 已接近输出引脚电流极限 15 mA。"
        result = verify_answer(bad, SQLITE_DB_PATH, {}, supply_reliability=True)
        self.assertTrue(result["mixed_current_limits"])
        self.assertFalse(result["passed"])
        good = "不能用供电电流推算输出引脚电流裕量。"
        self.assertTrue(verify_answer(good, SQLITE_DB_PATH, {}, supply_reliability=True)["passed"])

    def test_current_budget_scope(self):
        self.assertTrue(current_budget_only("NSI8220 的 IDD1 和 IDD2 典型值？"))
        self.assertFalse(current_budget_only("电流预算满足时能否长期运行？"))
        for text in ("该器件可长期安全工作。", "该工况允许连续运行。"):
            self.assertFalse(verify_answer(text, SQLITE_DB_PATH, {}, current_only=True)["passed"])
        self.assertTrue(verify_answer("该工况缺少最大电流规格。", SQLITE_DB_PATH, {}, current_only=True)["passed"])

    def test_verifier_catches_placeholders_oob_pages_and_fabricated_mpns(self) -> None:
        if not SQLITE_DB_PATH.exists():
            self.skipTest("缺少 chips.db")

        allowed = {"NSI6602_Datasheet": {6, 17}}
        bad_ans = (
            "SOP16 耐压 3000 Vrms [文件名, P.5]，越界引用 [NSI6602_Datasheet.pdf, P.999]，"
            "未召回页 [NSI6602_Datasheet.pdf, P.22]，推荐虚构型号 NSI9999X-DSWR。"
        )
        res_bad = verify_answer(bad_ans, SQLITE_DB_PATH, allowed, evidence_text="NSI6602B-DSWR SOP16 3000 Vrms")
        self.assertFalse(res_bad["passed"])
        self.assertTrue(res_bad["placeholder_hits"])
        self.assertTrue(any("999" in x for x in res_bad["invalid_citations"]))
        self.assertTrue(any("22" in x for x in res_bad["ungrounded_citations"]))
        self.assertIn("NSI9999X-DSWR", res_bad["fabricated_mpns"])

        good_ans = (
            "NSI6602B-DSWR（即 NSI6602-SOW16）隔离耐压 5700 Vrms [NSI6602_Datasheet.pdf, P.17]，"
            "SOP16 RJA=150.5 °C/W [NSI6602_Datasheet.pdf, P.6]。"
        )
        res_good = verify_answer(good_ans, SQLITE_DB_PATH, allowed, evidence_text="NSI6602B-DSWR")
        self.assertTrue(res_good["passed"])
        self.assertEqual(res_good["fabricated_mpns"], [])
        self.assertEqual(len(res_good["grounded_citations"]), 2)

        shorthand_ans = "NSI822x-SOP8 封装支持隔离通信 [NSI6602_Datasheet.pdf, P.6]，而 NSI9999X-DSWR 属于虚构型号。"
        res_mix = verify_answer(shorthand_ans, SQLITE_DB_PATH, allowed, evidence_text="")
        self.assertFalse(res_mix["passed"])
        self.assertEqual(res_mix["fabricated_mpns"], ["NSI9999X-DSWR"])

    def test_resolve_target_docs_and_safety_margin_card_on_real_db(self) -> None:
        if not SQLITE_DB_PATH.exists():
            self.skipTest("缺少 chips.db")

        p1 = QueryPlan(target_chips=["NSi8220"])
        self.assertEqual(resolve_target_docs(SQLITE_DB_PATH, p1), ["NSI822x_Datasheet"])

        p2 = QueryPlan(target_chips=["NSi6611"])
        self.assertEqual(resolve_target_docs(SQLITE_DB_PATH, p2), ["NSI66x1A_NSI6611_Datasheet"])

        p3 = QueryPlan(target_chips=["NSI1042"])
        self.assertEqual(resolve_target_docs(SQLITE_DB_PATH, p3), ["NSI1042-Q1_Datasheet"])

        p4 = QueryPlan(target_chips=["NSI6602"])
        self.assertEqual(resolve_target_docs(SQLITE_DB_PATH, p4), ["NSI6602_Datasheet"])

        card = fetch_safety_margin_card(SQLITE_DB_PATH, ["NSI822x_Datasheet"])
        self.assertGreaterEqual(len(card), 5)
        self.assertTrue(any(r.get("max_raw") == 6.5 for r in card))

    def test_curve_reading_regex_trigger(self) -> None:
        self.assertTrue(_CURVE_READ_RE.search("请根据 NSi6602 手册中的热降额曲线图，给出环境温度 105℃ 时最大功耗"))
        self.assertTrue(_CURVE_READ_RE.search("Read the exact value at 105C from the derating curve"))
        self.assertFalse(_CURVE_READ_RE.search("NSI6602 SOP16 的 RJA 热阻是多少？"))
        osc_query = "用示波器验证 NSI1042-Q1 的隐性位宽"
        self.assertIsNone(_CURVE_READ_RE.search(osc_query))
        self.assertIsNone(_EXPLICIT_CURVE_CUE_RE.search(osc_query))

    def test_verifier_detects_truncation_flag_and_broken_tail(self) -> None:
        if not SQLITE_DB_PATH.exists():
            self.skipTest("缺少 chips.db")

        allowed = {"NSI6602_Datasheet": {6}}
        complete = (
            "**结论**：NSI6602B-DSWR 隔离耐压 5700 Vrms [NSI6602_Datasheet.pdf, P.6]。\n\n"
            "| 型号 | RJA |\n| --- | --- |\n| NSI6602B-DSWR | 97.0 °C/W |"
        )
        res_ok = verify_answer(complete, SQLITE_DB_PATH, allowed, evidence_text="NSI6602B-DSWR")
        self.assertTrue(res_ok["passed"])
        self.assertFalse(res_ok["truncated"])

        res_flag = verify_answer(complete, SQLITE_DB_PATH, allowed, evidence_text="NSI6602B-DSWR", truncated=True)
        self.assertFalse(res_flag["passed"])
        self.assertTrue(res_flag["truncated"])

        broken_samples = [
            "候选为 **NSI822x",
            "| 项目 | 规格 |\n|---|---|\n|",
            "| 项目 | 规格 |\n|---|---|",
            "| 项目 | 值 |\n| VISO | 5000",
            "结论如下：",
        ]
        for sample in broken_samples:
            with self.subTest(sample=sample):
                res = verify_answer(sample, SQLITE_DB_PATH, allowed)
                self.assertFalse(res["passed"])
                self.assertTrue(res["truncated"])

    def test_call_synthesis_records_finish_reason_meta(self) -> None:
        client = MagicMock()
        client.chat.completions.create.return_value = SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content="完整回答"), finish_reason="length")],
            usage=SimpleNamespace(prompt_tokens=10, completion_tokens=3200),
        )
        meta = {}
        result = _call_synthesis(client, "sys", "usr", meta=meta)
        self.assertEqual(result, ("完整回答", 10, 3200))
        self.assertEqual(meta["finish_reason"], "length")
        self.assertEqual(client.chat.completions.create.call_args.kwargs["max_tokens"], 3200)

        stream_chunks = [
            SimpleNamespace(usage=None, choices=[SimpleNamespace(delta=SimpleNamespace(content="片段一"), finish_reason=None)]),
            SimpleNamespace(usage=None, choices=[SimpleNamespace(delta=SimpleNamespace(content="片段二"), finish_reason="length")]),
            SimpleNamespace(usage=SimpleNamespace(prompt_tokens=12, completion_tokens=3200), choices=[]),
        ]
        client.chat.completions.create.return_value = nullcontext(iter(stream_chunks))
        drafts = []
        stream_meta = {}
        stream_res = _call_synthesis(client, "sys", "usr", on_text=drafts.append, meta=stream_meta)
        self.assertEqual(stream_res, ("片段一片段二", 12, 3200))
        self.assertEqual(stream_meta["finish_reason"], "length")
        self.assertEqual(client.chat.completions.create.call_args.kwargs["max_tokens"], 3200)

    def test_specified_candidate_screening_uses_deterministic_sql_without_truncation(self) -> None:
        if not SQLITE_DB_PATH.exists():
            self.skipTest("缺少 chips.db")

        plan1 = QueryPlan(
            intent="screening",
            target_chips=["NSI822x", "NSI6602", "NSI66x1A"],
            target_packages=["SOP8", "SOW8", "SOW16"],
            param_keywords=["VISO", "VIOWM", "CIO"],
        )
        res1 = run_structured_sql_query(
            "只评估隔离栅规格。候选为 NSI822x SOP8/SOW8、NSI6602 SOW16、NSI66x1A SOW16，要求 VISO >= 5000 Vrms, VIOWM >= 1500 Vrms, CIO <= 0.6 pF。",
            plan1,
            client=None,
            db_path=SQLITE_DB_PATH,
        )
        self.assertEqual(
            set(res1["target_docs"]),
            {"NSI822x_Datasheet", "NSI6602_Datasheet", "NSI66x1A_NSI6611_Datasheet"},
        )
        self.assertLessEqual(len(res1["specs"]), 80)
        for did in res1["target_docs"]:
            cnt = sum(1 for r in res1["specs"][:80] if r["doc_id"] == did)
            self.assertGreaterEqual(cnt, 20)

        plan2 = QueryPlan(
            intent="screening",
            target_chips=["NSI824x", "NSI6601", "NSI1042-Q1"],
            target_packages=["SOP16(600mil)", "SOW8", "SOP16(300mil)"],
            param_keywords=["CLR", "DTI", "CIO"],
        )
        res2 = run_structured_sql_query(
            "候选 NSI824x SOP16(600mil)、NSI6601 SOW8、NSI1042-Q1 SOP16(300mil)，要求 CLR >= 8 mm, DTI >= 28 um, CIO <= 1 pF。",
            plan2,
            client=None,
            db_path=SQLITE_DB_PATH,
        )
        self.assertEqual(
            set(res2["target_docs"]),
            {"NSI824x_Datasheet", "NSI6601_Datasheet", "NSI1042-Q1_Datasheet"},
        )
        for did in res2["target_docs"]:
            cnt = sum(1 for r in res2["specs"][:80] if r["doc_id"] == did)
            self.assertGreaterEqual(cnt, 20)

    def test_single_submodel_query_deprioritizes_overridden_family_all(self) -> None:
        if not SQLITE_DB_PATH.exists():
            self.skipTest("缺少 chips.db")

        plan_single = QueryPlan(
            intent="spec_lookup",
            target_chips=["NSI1300D25"],
            param_keywords=["RIN", "single_ended_input_resistance", "PSRR"],
        )
        res_single = run_structured_sql_query(
            "NSI1300D25 的典型单端输入电阻 RIN 和 PSRR 是多少？",
            plan_single,
            client=None,
            db_path=SQLITE_DB_PATH,
        )
        rin_rows = [
            (i, r["scope_level"], r["scope_value"], r["typ_raw"])
            for i, r in enumerate(res_single["specs"])
            if r["param_name_std"] == "single_ended_input_resistance"
        ]
        sub_idx = next(i for i, sl, sv, val in rin_rows if sl == "SUB_MODEL" and sv == "NSI1300D25" and val == 19.0)
        fam_indices = [i for i, sl, sv, _ in rin_rows if sl == "FAMILY" and sv == "ALL"]
        if fam_indices:
            self.assertLess(sub_idx, fam_indices[0])

        plan_multi = QueryPlan(
            intent="screening",
            target_chips=["NSI1300D05", "NSI1300D25"],
            param_keywords=["RIN", "single_ended_input_resistance"],
        )
        res_multi = run_structured_sql_query(
            "候选 NSI1300D05 和 NSI1300D25，按典型单端输入电阻至少 19 kΩ 选型。",
            plan_multi,
            client=None,
            db_path=SQLITE_DB_PATH,
        )
        rin_vals = {
            (r["scope_level"], r["scope_value"], r["typ_raw"])
            for r in res_multi["specs"]
            if r["param_name_std"] == "single_ended_input_resistance"
        }
        self.assertIn(("SUB_MODEL", "NSI1300D25", 19.0), rin_vals)
        self.assertIn(("FAMILY", "ALL", 4.75), rin_vals)

    def test_answer_v3_can_disable_rule_shortcuts_for_clean_eval(self) -> None:
        plan = QueryPlan(intent="spec_lookup", target_chips=["NSI8220N0-DSPR"], param_keywords=["IDD1", "IDD2"])
        sql = {
            "target_docs": ["NSI822x_Datasheet"],
            "sql_statements": [],
            "variants": [],
            "specs": [],
            "pins": [],
            "screening_rows": [],
            "sql_retries": 0,
            "prompt_tokens": 0,
            "completion_tokens": 0,
        }
        with TemporaryDirectory() as tmpdir:
            temp_db = Path(tmpdir) / "test.db"
            init_db(temp_db)
            upsert_document(
                temp_db,
                {
                    "doc_id": "NSI822x_Datasheet",
                    "doc_sha256": "test_sha_nsi822x",
                    "vendor": "NOVOSENSE",
                    "family_name": "NSI822x",
                    "category": "Digital Isolator",
                    "revision": "2.0",
                    "total_pages": 34,
                },
            )
            with patch.multiple(
                "src.retriever",
                extract_query_plan=MagicMock(return_value=(plan, 0, 0)),
                run_structured_sql_query=MagicMock(return_value=sql),
                fetch_safety_margin_card=MagicMock(return_value=[]),
                retrieve_v2=MagicMock(
                    return_value={
                        "chunks": [
                            {
                                "id": "c1",
                                "text": "IDD1 typ 1.87 mA, max 2.52 mA",
                                "doc_id": "NSI822x_Datasheet",
                                "source_file": "NSI822x_Datasheet.pdf",
                                "page_start": 8,
                                "page_end": 8,
                            }
                        ],
                        "embedding_tokens": 0,
                        "rerank_used": False,
                        "dense_fallback": True,
                    }
                ),
                build_current_budget=MagicMock(side_effect=AssertionError("should not call shortcut when disabled")),
                psrr_evidence=MagicMock(side_effect=AssertionError("should not call psrr shortcut when disabled")),
                same_voltage_bus_limits=MagicMock(side_effect=AssertionError("should not call bus shortcut when disabled")),
                _call_synthesis=MagicMock(return_value=("IDD1 典型 1.87 mA [NSI822x_Datasheet.pdf, P.8]。", 10, 5)),
            ):
                res = answer_v3(
                    "NSI8220N0-DSPR 两侧 3.3 V、100 Mbps、CL = 15 pF 的 IDD1 与 IDD2？",
                    MagicMock(),
                    db_path=temp_db,
                    datasheets_dir=Path(tmpdir),
                    enable_rule_shortcuts=False,
                )

        self.assertTrue(res["dense_fallback"])
        self.assertTrue(res["verifier"]["passed"])
        self.assertIn("1.87 mA", res["answer"])

    def test_current_budget_only_excludes_acceptance_limit_and_allows_negative_caveats(self) -> None:
        self.assertFalse(current_budget_only("NSI6601 在 100 kHz 时可用于量产验收的 VCC1 工作电流保证上限是多少？请看图 6.2。"))
        self.assertTrue(current_budget_only("NSI8220 的 IDD1 和 IDD2 典型值与最大值是多少？"))

        caveat_ans = "IDD1 典型 1.87 mA [NSI822x_Datasheet.pdf, P.8]。绝对极限值不可作为长期工作条件。"
        res_ok = verify_answer(
            caveat_ans,
            SQLITE_DB_PATH,
            {"NSI822x_Datasheet": {8}},
            current_only=True,
        )
        self.assertTrue(res_ok["passed"])

        bad_ans = "IDD1 典型 1.87 mA [NSI822x_Datasheet.pdf, P.8]，该器件可长期安全工作。"
        res_bad = verify_answer(
            bad_ans,
            SQLITE_DB_PATH,
            {"NSI822x_Datasheet": {8}},
            current_only=True,
        )
        self.assertFalse(res_bad["passed"])
        self.assertTrue(res_bad["outside_current_budget"])

    def test_format_sql_evidence_includes_source_section(self) -> None:
        sql_res = {
            "variants": [],
            "screening_rows": [],
            "pins": [],
            "specs": [
                {
                    "doc_id": "NSI1300_Datasheet",
                    "scope_level": "FAMILY",
                    "scope_value": "ALL",
                    "spec_category": "ELECTRICAL_CHAR",
                    "param_symbol": "PSRR",
                    "param_name_std": "psrr_ac",
                    "min_raw": -97.0,
                    "raw_unit": "dB",
                    "test_conditions": "{}",
                    "source_page": 5,
                    "source_section": "5.1. Electrical Characteristics: NSI1300D05",
                    "source_quote": "PSRR -97 dB",
                }
            ],
        }
        evidence_str, _ = _format_sql_evidence(sql_res, [])
        self.assertIn("sec=5.1. Electrical Characteristics: NSI1300D05", evidence_str)

    def test_single_submodel_ranking_demotes_other_submodel_section_rows(self) -> None:
        rows = [
            {
                "doc_id": "NSI1300_Datasheet",
                "scope_level": "FAMILY",
                "scope_value": "ALL",
                "spec_category": "ELECTRICAL_CHAR",
                "param_symbol": "psrr_ac",
                "param_name_std": "psrr_ac",
                "source_section": "5.1. Electrical Characteristics: NSI1300D05",
                "source_quote": "PSRR -97 dB",
            },
            {
                "doc_id": "NSI1300_Datasheet",
                "scope_level": "SUB_MODEL",
                "scope_value": "NSI1300D25",
                "spec_category": "ELECTRICAL_CHAR",
                "param_symbol": "PSRR_dc",
                "param_name_std": "psrr_dc",
                "source_section": "5.2. Electrical Characteristics: NSI1300D25",
                "source_quote": "PSRR -90 dB",
            },
        ]
        ranked = _rank_specs_with_scope_priority(
            rows,
            keywords=["PSRR", "psrr"],
            priority_cats=["ELECTRICAL_CHAR"],
            target_pkgs=[],
            target_chips=["NSI1300D25"],
        )
        self.assertEqual(ranked[0]["scope_value"], "NSI1300D25")
        self.assertIn("NSI1300D05", ranked[1]["source_section"])


if __name__ == "__main__":
    unittest.main()
