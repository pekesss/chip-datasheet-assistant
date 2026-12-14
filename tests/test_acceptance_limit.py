import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from src.retriever import answer_v3
from src.verifier import verify_answer


class TestAcceptanceLimit(unittest.TestCase):
    query = "请核对曲线，能否给出量产验收标准？"
    bad = "| 工作电流保证上限 | 建议取 2.0 mA（最大值），基于曲线趋势估算。 |"
    good = "手册只有典型曲线，未给出该工况的保证上限。"

    def test_q20_conclusion_with_disclaimer(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "missing.db"
            result = verify_answer(self.bad + "\n仅供参考。", path, {}, review_limit=True)
            self.assertTrue(any("推算上限" in w for w in result["warnings"]))
            self.assertTrue(verify_answer(self.good, path, {}, review_limit=True)["passed"])

    def test_repair_is_reviewed_before_display(self):
        sql = dict(prompt_tokens=0, completion_tokens=0, target_docs=[], specs=[], pins=[],
                   variants=[], screening_rows=[], sql_retries=0, sql_statements=[])
        plan = SimpleNamespace(intent="lookup", asks_curve_reading=True)
        for verdict in ("PASS", "缺少适用工况的保证值"):
            with self.subTest(verdict=verdict), TemporaryDirectory() as directory:
                callback = Mock()
                repaired = self.good if verdict == "PASS" else "按估读结果验收即可。"
                responses = [(self.bad, 1, 1), (repaired, 1, 1), (verdict, 1, 1)]
                with patch.multiple("src.retriever",
                        extract_query_plan=Mock(return_value=(plan, 0, 0)),
                        run_structured_sql_query=Mock(return_value=sql),
                        fetch_safety_margin_card=Mock(return_value=[]),
                        retrieve_v2=Mock(return_value=dict(chunks=[], embedding_tokens=0, rerank_used=False)),
                        _call_synthesis=Mock(side_effect=responses)):
                    result = answer_v3(self.query, Mock(), db_path=Path(directory) / "missing.db",
                                       datasheets_dir=Path(directory), on_text=callback)
                self.assertTrue(result["verifier"]["repaired"])
                self.assertEqual(result["verifier"]["passed"], verdict == "PASS")
                if verdict == "PASS":
                    self.assertEqual(result["answer"], self.good)
                else:
                    self.assertIn("不足以确认", result["answer"])
                callback.assert_not_called()

    def test_dynamic_frequency_acceptance_rejects_static_max_but_allows_matched_freq(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "missing.db"
            # 场景 A：提问要求 100 kHz 动态工作电流保证上限，但证据只有静态/Quiescent 最大值 1.5 mA（不含 100 kHz）
            static_evidence = (
                "- [NSI6601_Datasheet, P.5] scope=FAMILY:ALL | cat=ELECTRICAL_CHAR | "
                "sym=ICC1 | name=supply_current | typ=0.9 mA | max=1.5 mA | cond={\"VIN+\": \"VCC1\"} | "
                "sec=5.3 DC Electrical Characteristics\n"
                "--- 补充片段 1 [NSI6601_Datasheet.pdf, P.8] ---\n"
                "Figure 6.2 VCC1 operating Current vs Temperature at 100 kHz (typical curve)"
            )
            q_dyn = "NSI6601 在 VCC1=5V、100 kHz、环境温度 100 °C 下，可用于量产验收的 VCC1 工作电流保证上限是多少？"
            bad_static_ans = "在 100 kHz 工况下，NSI6601 的 VCC1 工作电流保证上限为 **1.5 mA**。"
            res_bad = verify_answer(bad_static_ans, path, {}, evidence_text=static_evidence, review_limit=True, query=q_dyn)
            self.assertFalse(res_bad["passed"])
            self.assertTrue(any("100 kHz" in w for w in res_bad["warnings"]))

            good_refusal = "手册未给出 100 kHz、100 °C 工况的 VCC1 工作电流保证上限（P.5 的 1.5 mA 为静态电流最大值）。"
            res_good = verify_answer(good_refusal, path, {}, evidence_text=static_evidence, review_limit=True, query=q_dyn)
            self.assertFalse(any("100 kHz" in w for w in res_good["warnings"]))

            # 场景 B：证据表明确包含 100 Mbps 与 max=2.52 mA，正向给出保证上限不应被误杀
            dyn_evidence = (
                "- [NSI822x_Datasheet, P.8] scope=SUB_MODEL:NSI8220 | cat=ELECTRICAL_CHAR | "
                "sym=IDD1(100M) | name=supply_current | typ=1.87 mA | max=2.52 mA | "
                "cond={\"data_rate\": \"100 Mbps\", \"CL\": \"15 pF\"} | sec=6.3 Supply Current Characteristics"
            )
            q_matched = "NSI8220 在 100 Mbps 下可用于量产验收的 IDD1 保证上限是多少？"
            ok_ans = "在 100 Mbps 工况下，NSI8220 的 IDD1 保证上限为 2.52 mA。"
            res_ok = verify_answer(ok_ans, path, {}, evidence_text=dyn_evidence, review_limit=True, query=q_matched)
            self.assertFalse(any("100 Mbps" in w for w in res_ok["warnings"]))
