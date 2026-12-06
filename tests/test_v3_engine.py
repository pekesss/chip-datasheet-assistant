"""Sprint 2.2 纯离线单元测试：验证后置引用核验器（Verifier）、目标文档解析、曲线意图检测与真实 chips.db 护栏。"""

import unittest

from src.config import SQLITE_DB_PATH
from src.text2sql import (
    _CURVE_READ_RE,
    _EXPLICIT_CURVE_CUE_RE,
    QueryPlan,
    fetch_safety_margin_card,
    resolve_target_docs,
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


if __name__ == "__main__":
    unittest.main()
