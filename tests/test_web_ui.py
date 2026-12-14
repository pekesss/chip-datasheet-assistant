"""极简 FastAPI 问答界面离线单元测试。"""

from contextlib import ExitStack
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi.testclient import TestClient

import web_app
from src.fae import format_brief, resolve_followup


class TestWebUI(unittest.TestCase):
    """覆盖静态资产、引用抽取、按需安全告警、PDF 边界安全与 SSE 对话流。"""

    def setUp(self) -> None:
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.client = stack.enter_context(TestClient(web_app.app))

    def test_index_meta_and_static_assets_have_no_external_cdn(self) -> None:
        resp = self.client.get("/")
        self.assertEqual(resp.status_code, 200)
        html = resp.text
        self.assertIn("/static/style.css", html)
        self.assertIn("/static/app.js", html)
        self.assertNotIn("cdn.jsdelivr.net", html)
        self.assertNotIn("unpkg.com", html)
        self.assertNotIn("fonts.googleapis.com", html)

        css_resp = self.client.get("/static/style.css")
        self.assertEqual(css_resp.status_code, 200)
        js_resp = self.client.get("/static/app.js")
        self.assertEqual(js_resp.status_code, 200)

        meta = self.client.get("/api/meta")
        self.assertEqual(meta.status_code, 200)
        payload = meta.json()
        self.assertIn("stats", payload)
        self.assertEqual(bool(payload.get("starters")), bool(payload["catalog"]))
        self.assertLessEqual(len(payload["starters"]), 4)
        self.assertIn("catalog", payload)
        if payload["catalog"]:
            first = payload["catalog"][0]
            self.assertIn("doc_id", first)
            self.assertIn("category", first)
            self.assertIn("packages", first)
            self.assertIn("pdf_url", first)

    def test_catalog_drives_starters_and_counts(self):
        from src.db import init_db
        with TemporaryDirectory() as tmpdir:
            db = Path(tmpdir) / "empty.db"
            with patch.object(web_app, "SQLITE_DB_PATH", db):
                self.assertEqual(self.client.get("/api/meta").json()["starters"], [])
            init_db(db)
            with patch.object(web_app, "SQLITE_DB_PATH", db):
                empty = self.client.get("/api/meta").json()
                self.assertEqual(empty["catalog"], [])
                self.assertEqual(empty["starters"], [])
                self.assertEqual(empty["stats"]["doc_count"], 0)
        with patch.object(web_app, "_load_allowed_docs", return_value=[]):
            denied = self.client.get("/api/meta").json()
            self.assertEqual(denied["catalog"], [])
            self.assertEqual(denied["starters"], [])
            self.assertEqual(denied["stats"]["spec_count"], 0)
        with patch.object(web_app, "_load_allowed_docs", return_value=["NSI824x_Datasheet"]):
            one = self.client.get("/api/meta").json()
            if one["catalog"]:
                self.assertEqual(one["stats"]["doc_count"], 1)
                self.assertTrue(one["starters"])
                self.assertTrue(all("NSI824" in item["prompt"] for item in one["starters"]))

    def test_legacy_turn_has_no_invented_check_or_export(self):
        from src.fae import evidence_status
        with TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "sessions.json"
            web_app.append_thread_turn("legacy", "问题", "问题", {"trace_id": "legacy_unknown", "has_brief": True},
                                       brief_md="历史简报", sessions_path=path)
            with patch.object(web_app, "CHAT_SESSIONS_PATH", path):
                turn = self.client.get("/api/sessions/legacy").json()["turns"][0]
                self.assertEqual(turn["done"]["evidence_status"], "无核验记录")
                self.assertFalse(turn["done"]["has_brief"])
                self.assertEqual(self.client.get("/api/brief/legacy_unknown").status_code, 404)
        self.assertEqual(evidence_status({"verifier": {"passed": True}}), "未记录原表依据")
        self.assertEqual(evidence_status({"verifier": {"passed": True, "grounded_citations": ["P.8"]}}), "已定位原页")

    def test_extract_cited_pdf_pages_prioritizes_inline_and_filters_missing(self) -> None:
        with TemporaryDirectory() as tmpdir:
            d = Path(tmpdir)
            (d / "NSI6602_Datasheet.pdf").write_bytes(b"%PDF-1.4")
            (d / "NSI822x_Datasheet.pdf").write_bytes(b"%PDF-1.4")

            answer = (
                "RJA 见 [NSI6602_Datasheet.pdf, P.6]，耐压见 [NSI6602_Datasheet, P.8, P.17]，"
                "缺失文件 [MISSING.pdf, P.2] 应过滤。"
            )
            sources = [{"doc": "NSI822x_Datasheet.pdf", "pages": [5]}]
            picked = web_app.extract_cited_pdf_pages(answer, sources, datasheets_dir=d, max_items=8)
            self.assertEqual(
                [(p["doc"], p["page"], p["short_doc"]) for p in picked],
                [
                    ("NSI6602_Datasheet.pdf", 6, "NSI6602"),
                    ("NSI6602_Datasheet.pdf", 8, "NSI6602"),
                    ("NSI6602_Datasheet.pdf", 17, "NSI6602"),
                ],
            )
            self.assertIn("?p=6#page=6", picked[0]["url"])

            # 正文无显式引用时才回退 sources
            fallback = web_app.extract_cited_pdf_pages("无显式引用文本", sources, datasheets_dir=d, max_items=8)
            self.assertEqual([(p["doc"], p["page"]) for p in fallback], [("NSI822x_Datasheet.pdf", 5)])

    def test_should_show_safety_alert_is_conditional(self) -> None:
        card = [{"doc_id": "NSI6602_Datasheet", "param_symbol": "VDD", "max_raw": 6.5, "raw_unit": "V", "source_page": 4}]
        # 常规引脚/热阻/隔离耐压查询：静默不弹窗
        self.assertFalse(
            web_app.should_show_safety_alert(
                "NSI6602 从 SOW16 改用 SOP16，核对 12 脚、RJA 和 VISO。",
                {"safety_margin_card": card, "asks_abs_max": False, "answer": "12 脚分别为 NC 和 NRC。"},
            )
        )
        # 显式 asks_abs_max=True：触发
        self.assertTrue(
            web_app.should_show_safety_alert(
                "NSI8220 供电边界是什么？",
                {"safety_margin_card": card, "asks_abs_max": True, "answer": "推荐范围 2.5~5.5V。"},
            )
        )
        # 题干含 6.0V / 极限红线：触发
        self.assertTrue(
            web_app.should_show_safety_alert(
                "NSI8220 能否长期工作在 6.0V 供电？",
                {"safety_margin_card": card, "asks_abs_max": False, "answer": "不能长期工作在 6.0V。"},
            )
        )
        # 正文提及绝对最大额定值：触发
        self.assertTrue(
            web_app.should_show_safety_alert(
                "供电电压边界核对",
                {"safety_margin_card": card, "asks_abs_max": False, "answer": "6.5V 属于绝对最大额定值。"},
            )
        )
        # 无卡片数据时永不触发
        self.assertFalse(
            web_app.should_show_safety_alert(
                "NSI8220 绝对最大额定值",
                {"safety_margin_card": [], "asks_abs_max": True, "answer": "绝对最大额定值 6.5V。"},
            )
        )

    def test_pdf_endpoint_blocks_traversal_and_serves_allowed_pdf(self) -> None:
        bad = self.client.get("/api/pdf/..%5Cconfig.py")
        self.assertIn(bad.status_code, (400, 404))

        non_pdf = self.client.get("/api/pdf/README.md")
        self.assertEqual(non_pdf.status_code, 400)

        with TemporaryDirectory() as tmpdir:
            d = Path(tmpdir)
            (d / "NSI6602_Datasheet.pdf").write_bytes(b"%PDF-1.4\n%mock\n")
            with patch.object(web_app, "DATASHEETS_DIR", d), patch.object(
                web_app, "_load_allowed_docs", return_value=["NSI6602_Datasheet"]
            ):
                ok = self.client.get("/api/pdf/NSI6602_Datasheet.pdf")
                self.assertEqual(ok.status_code, 200)
                self.assertEqual(ok.headers.get("content-type"), "application/pdf")
                self.assertIn("inline", ok.headers.get("content-disposition", ""))

            with patch.object(web_app, "DATASHEETS_DIR", d), patch.object(
                web_app, "_load_allowed_docs", return_value=[]
            ):
                denied = self.client.get("/api/pdf/NSI6602_Datasheet.pdf")
                self.assertEqual(denied.status_code, 403)

    def test_chat_stream_and_brief_download_with_mocked_engine(self) -> None:
        def fake_query(query, **kwargs):
            on_stage = kwargs.get("on_stage")
            on_text = kwargs.get("on_text")
            if on_stage:
                on_stage("解析型号与工况")
            if on_text:
                on_text("不能沿用原设计。")
            return {
                "version": "V3",
                "route": "hybrid",
                "intent": "variant_compare",
                "asks_abs_max": False,
                "answer": "不能沿用原设计。[NSI6602_Datasheet.pdf, P.5]",
                "sql": "SELECT 1;",
                "safety_margin_card": [
                    {
                        "doc_id": "NSI6602_Datasheet",
                        "scope_value": "ALL",
                        "param_symbol": "VDD",
                        "param_name_std": "supply_voltage",
                        "min_raw": -0.3,
                        "max_raw": 6.5,
                        "raw_unit": "V",
                        "source_page": 4,
                    }
                ],
                "sources": [{"doc": "NSI6602_Datasheet.pdf", "pages": [5]}],
                "verifier": {"passed": True, "warnings": [], "repaired": False},
                "elapsed_sec": 1.23,
            }

        with TemporaryDirectory() as tmpdir:
            d = Path(tmpdir)
            (d / "NSI6602_Datasheet.pdf").write_bytes(b"%PDF-1.4")
            sessions_file = d / "chat_sessions.json"
            with patch.object(web_app, "LLM_API_KEY", "sk-test-key"), patch.object(
                web_app, "DATASHEETS_DIR", d
            ), patch.object(web_app, "CHAT_SESSIONS_PATH", sessions_file), patch.object(
                web_app, "_load_allowed_docs", return_value=["NSI6602_Datasheet"]
            ), patch.object(
                web_app, "query_assistant", side_effect=fake_query
            ), patch.object(web_app, "append_query_log", return_value="trace12345"):
                resp = self.client.post(
                    "/api/chat/stream",
                    json={"message": "NSI6602 封装对比", "session_id": "test_sess_1"},
                )
                self.assertEqual(resp.status_code, 200)
                events = []
                for block in resp.text.strip().split("\n\n"):
                    for line in block.splitlines():
                        if line.startswith("data:"):
                            events.append(json.loads(line[5:].strip()))

                kinds = [e["type"] for e in events]
                self.assertIn("stage", kinds)
                self.assertIn("delta", kinds)
                self.assertEqual(kinds[-1], "done")
                done_evt = events[-1]
                self.assertFalse(done_evt["show_safety"])
                self.assertEqual(done_evt["safety_card"], [])
                self.assertEqual(len(done_evt["citations"]), 1)
                self.assertTrue(done_evt["has_brief"])

                brief_resp = self.client.get("/api/brief/trace12345")
                self.assertEqual(brief_resp.status_code, 200)
                self.assertIn("FAE 选型评估简报", brief_resp.text)

    def test_session_history_crud_and_brief_persistence(self) -> None:
        def fake_query(query, **kwargs):
            return {
                "version": "V3",
                "route": "hybrid",
                "intent": "variant_compare",
                "asks_abs_max": False,
                "answer": "SOW16 为 NC，SOP16 为 NRC。[NSI6602_Datasheet.pdf, P.5]",
                "sql": "SELECT 1;",
                "safety_margin_card": [],
                "sources": [{"doc": "NSI6602_Datasheet.pdf", "pages": [5]}],
                "verifier": {"passed": True, "warnings": [], "repaired": False},
                "elapsed_sec": 1.1,
            }

        with TemporaryDirectory() as tmpdir:
            d = Path(tmpdir)
            (d / "NSI6602_Datasheet.pdf").write_bytes(b"%PDF-1.4")
            sessions_file = d / "chat_sessions.json"
            with patch.object(web_app, "LLM_API_KEY", "sk-test-key"), patch.object(
                web_app, "DATASHEETS_DIR", d
            ), patch.object(web_app, "CHAT_SESSIONS_PATH", sessions_file), patch.object(
                web_app, "_load_allowed_docs", return_value=["NSI6602_Datasheet"]
            ), patch.object(
                web_app, "query_assistant", side_effect=fake_query
            ), patch.object(web_app, "append_query_log", return_value="trace_hist_1"):
                # 1. 发送消息并自动持久化
                resp = self.client.post(
                    "/api/chat/stream",
                    json={"message": "NSI6602 SOW16 与 SOP16 12 脚区别", "session_id": "hist_sess_1"},
                )
                self.assertEqual(resp.status_code, 200)
                self.assertTrue(sessions_file.is_file())

                # 2. 列出历史会话并读取详情
                list_resp = self.client.get("/api/sessions")
                self.assertEqual(list_resp.status_code, 200)
                sessions = list_resp.json()["sessions"]
                self.assertEqual(len(sessions), 1)
                self.assertEqual(sessions[0]["session_id"], "hist_sess_1")
                self.assertEqual(sessions[0]["turn_count"], 1)

                detail_resp = self.client.get("/api/sessions/hist_sess_1")
                self.assertEqual(detail_resp.status_code, 200)
                detail = detail_resp.json()
                self.assertEqual(len(detail["turns"]), 1)
                self.assertIn("NSI6602", detail["turns"][0]["user"])

                # 3. 模拟重启清空内存缓存后，仍可从磁盘恢复简报
                web_app._BRIEFS.clear()
                web_app._SESSIONS.clear()
                brief_resp = self.client.get("/api/brief/trace_hist_1")
                self.assertEqual(brief_resp.status_code, 200)
                self.assertIn("FAE 选型评估简报", brief_resp.text)

                # 4. 删除会话后返回 404
                del_resp = self.client.delete("/api/sessions/hist_sess_1")
                self.assertEqual(del_resp.status_code, 200)
                self.assertEqual(self.client.get("/api/sessions/hist_sess_1").status_code, 404)
                self.assertEqual(self.client.get("/api/sessions").json()["sessions"], [])

    def test_followup_inheritance_brief_cleanup_and_feedback_endpoint(self) -> None:
        prior = ["NSI6602 从 SOW16 改用 SOP16，请核对两种封装的 12 脚各是什么。"]
        # 不带“它/呢”的自然追问也能继承芯片型号并替换封装
        f1 = resolve_followup("SOP16 的最大结温是多少？", prior)
        self.assertIn("NSI6602", f1)
        self.assertIn("SOP16", f1)
        self.assertNotIn("SOW16", f1)

        f2 = resolve_followup("14 脚是什么定义？", prior)
        self.assertIn("NSI6602", f2)

        # 全新品类筛选问句不能错误拼入上一轮芯片型号
        new_q = "推荐一款隔离耐压 5000V 的数字隔离器"
        self.assertEqual(resolve_followup(new_q, prior), new_q)

        # 导出简报不得出现 Min None / Max None 脏字
        brief = format_brief(
            "NSI6602 极限核对",
            {
                "answer": "结论。",
                "safety_margin_card": [
                    {
                        "doc_id": "NSI6602_Datasheet",
                        "scope_value": "SOP16",
                        "param_symbol": "",
                        "param_name_std": "gnda_to_gndb",
                        "min_raw": 1500.0,
                        "typ_raw": None,
                        "max_raw": None,
                        "raw_unit": "V",
                        "source_page": 6,
                    }
                ],
                "sources": [{"doc": "NSI6602_Datasheet.pdf", "pages": [6]}],
                "verifier": {"passed": True, "warnings": []},
            },
        )
        self.assertNotIn("None", brief)
        self.assertIn("Min 1500 V", brief)

        with patch.object(web_app, "record_feedback", return_value=True) as mock_fb:
            fb_resp = self.client.post("/api/feedback", json={"trace_id": "trace123", "rating": "up", "note": ""})
            self.assertEqual(fb_resp.status_code, 200)
            self.assertTrue(fb_resp.json()["ok"])
            mock_fb.assert_called_once_with("trace123", "up", "")


if __name__ == "__main__":
    unittest.main()
