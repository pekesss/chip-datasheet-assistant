"""Sprint 3.2 离线展示包、架构图与无密钥前端回退行为测试。"""

import json
import tempfile
import unittest
from pathlib import Path

from src.access_control import (
    check_rate_limit,
    filter_allowed_doc_ids,
    get_doc_policies,
    set_doc_policy,
    verify_login_password,
)
from src.config import PROCESSED_DIR, PROJECT_ROOT
from src.query_logger import append_query_log, load_query_logs, record_feedback
from src.retriever import query_assistant


class TestShowcaseArtifacts(unittest.TestCase):
    """验证 sample_chips.json、architecture.png 及无密钥回退路径（零网络消耗）。"""

    def test_sample_chips_bundle_schema_and_real_metrics(self) -> None:
        sample_path = PROCESSED_DIR / "sample_chips.json"
        self.assertTrue(sample_path.exists(), f"缺少演示包: {sample_path}")
        data = json.loads(sample_path.read_text(encoding="utf-8"))

        self.assertEqual(len(data.get("documents") or []), 9)
        self.assertEqual(len(data.get("variants") or []), 77)
        self.assertGreater(len(data.get("key_specs") or []), 100)

        presets = data.get("demo_qa_presets") or []
        self.assertGreaterEqual(len(presets), 5)
        for p in presets:
            self.assertIn("V3", p.get("versions", {}))
            self.assertTrue(p["versions"]["V3"].get("answer"))

        versions = (data.get("ablation_summary") or {}).get("versions") or {}
        for ver in ("V1", "V2", "V3.0", "V3.1"):
            self.assertIn(ver, versions)
        self.assertAlmostEqual(versions["V3.1"]["atomic_faithfulness"], 0.85, places=4)
        self.assertAlmostEqual(versions["V3.1"]["abs_max_confusion_rate"], 0.0, places=4)
        self.assertAlmostEqual(versions["V3.1"]["verifier_pass_rate"], 1.0, places=4)

    def test_architecture_png_exists_and_valid(self) -> None:
        arch_path = PROJECT_ROOT / "docs" / "architecture.png"
        self.assertTrue(arch_path.exists(), f"缺少架构图: {arch_path}")
        raw = arch_path.read_bytes()
        self.assertTrue(raw.startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertGreater(len(raw), 50_000)

    def test_query_assistant_missing_key_graceful_fallback(self) -> None:
        res = query_assistant("测试查询", version="V3", api_key="your_placeholder_key")
        self.assertEqual(res["version"], "V3")
        self.assertEqual(res["intent"], "unconfigured")
        self.assertFalse(res["verifier"]["passed"])

    def test_query_logger_append_feedback_and_reload(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            log_file = Path(tmpdir) / "query_logs.jsonl"
            tid = append_query_log(
                "NSI8220 供电电压范围是多少？",
                {
                    "version": "V3",
                    "route": "hybrid",
                    "intent": "spec_lookup",
                    "sql": "SELECT * FROM spec_parameters LIMIT 10",
                    "sources": [{"doc": "NSI822x_Datasheet.pdf", "pages": [4]}],
                    "verifier": {"passed": True, "warnings": []},
                    "safety_margin_card": [{"param_symbol": "VDD"}],
                    "elapsed_sec": 12.5,
                    "prompt_tokens": 1200,
                    "completion_tokens": 300,
                    "answer": "推荐供电范围为 2.5V~5.5V。",
                },
                log_path=log_file,
            )
            self.assertTrue(tid)
            self.assertTrue(record_feedback(tid, "down", "测试标为 Bad Case", log_path=log_file))
            logs = load_query_logs(log_path=log_file, limit=10)
            self.assertEqual(len(logs), 1)
            self.assertEqual(logs[0]["trace_id"], tid)
            self.assertEqual(logs[0]["feedback"], "down")
            self.assertEqual(logs[0]["feedback_note"], "测试标为 Bad Case")
            self.assertEqual(logs[0]["safety_card_count"], 1)

    def test_access_control_policies_rbac_and_rate_limit(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            pol_file = Path(tmpdir) / "doc_policies.json"
            all_docs = ["NSI6602_Datasheet", "NSI822x_Datasheet"]
            default_pol = get_doc_policies(all_docs, policy_path=pol_file)
            self.assertEqual(default_pol["NSI822x_Datasheet"], "PUBLIC")

            self.assertTrue(set_doc_policy("NSI822x_Datasheet", "INTERNAL", policy_path=pol_file))
            updated_pol = get_doc_policies(all_docs, policy_path=pol_file)
            self.assertEqual(updated_pol["NSI822x_Datasheet"], "INTERNAL")

            self.assertEqual(filter_allowed_doc_ids(all_docs, "guest", policy_path=pol_file), ["NSI6602_Datasheet"])
            self.assertEqual(filter_allowed_doc_ids(all_docs, "internal_fae", policy_path=pol_file), all_docs)
            self.assertEqual(filter_allowed_doc_ids(all_docs, "admin", policy_path=pol_file), all_docs)

            self.assertTrue(verify_login_password("admin123", "admin123"))
            self.assertFalse(verify_login_password("wrong", "admin123"))

            ts = [100.0, 105.0]
            ok, ts = check_rate_limit(ts, max_per_minute=3, now=110.0)
            self.assertTrue(ok)
            blocked, ts = check_rate_limit(ts, max_per_minute=3, now=112.0)
            self.assertFalse(blocked)

    def test_query_assistant_rbac_empty_allowed_blocks_offline(self) -> None:
        res = query_assistant("查询任意参数", version="V3", api_key="your_placeholder_key", allowed_doc_ids=[])
        self.assertEqual(res["route"], "rbac_blocked")
        self.assertEqual(res["intent"], "access_denied")
        self.assertTrue(res["verifier"]["passed"])


if __name__ == "__main__":
    unittest.main()
