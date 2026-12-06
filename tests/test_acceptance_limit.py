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
