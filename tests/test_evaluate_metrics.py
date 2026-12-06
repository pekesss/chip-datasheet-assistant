"""纯离线测试：黄金评测集双批合并校验、页码召回率及四维消融指标聚合计算。"""

import json
import tempfile
import unittest
from pathlib import Path

from scripts.evaluate import (
    EVAL_DIR,
    aggregate_metrics,
    compute_gold_page_recall,
    extract_allowed_pages_by_doc,
    merge_and_validate_golden_batches,
)


class TestEvaluateMetricsOffline(unittest.TestCase):
    """验证 golden_qa 合并完整性与四维指标聚合逻辑（零 API 消耗）。"""

    def test_merge_and_validate_real_golden_batches(self) -> None:
        b1 = EVAL_DIR / "golden_qa_batch1.json"
        b2 = EVAL_DIR / "golden_qa_batch2.json"
        if not (b1.exists() and b2.exists()):
            self.skipTest("缺少 golden_qa_batch1/2.json")

        with tempfile.TemporaryDirectory() as tmpdir:
            out_path = Path(tmpdir) / "golden_qa_all.json"
            merged = merge_and_validate_golden_batches([b1, b2], output_path=out_path)
            self.assertEqual(len(merged), 20)
            self.assertEqual(sum(len(q["atomic_claims"]) for q in merged), 80)
            self.assertEqual(merged[0]["question_id"], "Q01")
            self.assertEqual(merged[-1]["question_id"], "Q20")

    def test_gold_page_recall_and_metric_aggregation(self) -> None:
        sources_v1 = [{"doc": "NSI6602_Datasheet.pdf", "page_start": 5, "page_end": 7}]
        sources_v3 = [{"doc": "NSI6602_Datasheet.pdf", "pages": [6, 17]}]
        m1 = extract_allowed_pages_by_doc(sources_v1)
        m3 = extract_allowed_pages_by_doc(sources_v3)
        gold = [
            {"filename": "NSI6602_Datasheet.pdf", "page": 6},
            {"filename": "NSI6602_Datasheet.pdf", "page": 17},
        ]
        self.assertEqual(compute_gold_page_recall(gold, m1), 0.5)
        self.assertEqual(compute_gold_page_recall(gold, m3), 1.0)

        records = [
            {
                "question_id": "Q01",
                "category": "单器件",
                "version": "V1",
                "repeat": 1,
                "gold_page_recall": 0.5,
                "verifier_passed": True,
                "claim_verdicts": [True, True, False, False],
                "exact_pass": False,
                "abs_max_confusion": True,
                "variant_bleeding": False,
                "abstention_correct": None,
                "error_codes": ["E6"],
                "elapsed_sec": 10.0,
                "prompt_tokens": 3000,
                "completion_tokens": 500,
                "embedding_tokens": 25,
            },
            {
                "question_id": "Q02",
                "category": "拒答",
                "version": "V1",
                "repeat": 1,
                "gold_page_recall": 1.0,
                "verifier_passed": False,
                "claim_verdicts": [True, True, True, True],
                "exact_pass": True,
                "abs_max_confusion": False,
                "variant_bleeding": False,
                "abstention_correct": True,
                "error_codes": [],
                "elapsed_sec": 20.0,
                "prompt_tokens": 4000,
                "completion_tokens": 600,
                "embedding_tokens": 30,
            },
        ]
        agg = aggregate_metrics(records)
        v1 = agg["versions"]["V1"]
        self.assertEqual(v1["atomic_faithfulness"], 0.75)
        self.assertEqual(v1["exact_4of4_rate"], 0.5)
        self.assertEqual(v1["abs_max_confusion_rate"], 0.5)
        self.assertEqual(v1["abstention_accuracy"], 1.0)
        self.assertEqual(v1["gold_page_recall"], 0.75)
        self.assertEqual(v1["error_counts"]["E6"], 1)


if __name__ == "__main__":
    unittest.main()
