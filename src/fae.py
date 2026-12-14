"""FAE 问答上下文与交付简报。"""
import re

from src.operating_check import FOLLOWUP_SEPARATOR, budget_point, current_budget_inputs
from src.verifier import LOAD_INPUT, missing_operating_inputs

_MODEL = re.compile(r"(?<![A-Za-z0-9])NS[IM]\d[A-Z0-9-]*", re.I)
_PACKAGE = re.compile(r"(?:SOW|SOP|SSOP|LGA|QFN|DFN)\s*\d+", re.I)
_FOLLOWUP = re.compile(
    r"它|该(?:芯片|型号|器件)|这款|上述|(?:这(?:个|种|些)?|该|此)(?:工况|条件)"
    r"|换成|改成|改回|改为|降到|升到|再看|那.*呢|呢[？?]?$"
)
_STANDALONE_CONDITIONS = re.compile(
    r"(?:(?:最高|实际)?环境温度\s*[-+]?\d+(?:\.\d+)?\s*(?:℃|°\s*C)|输出(?:引脚)?电流\s*[±+\-]?\d+(?:\.\d+)?\s*[μµum]?A|[\s，,。；;、:=：和与]){2,}",
    re.I,
)
_NEW_SCREENING = re.compile(
    r"数字隔离器|隔离放大器|门极驱动|栅极驱动|隔离\s*CAN|电流传感器"
    r"|哪几款|哪些(?:芯片|器件|型号)|推荐(?:一款|型号)|所有(?:芯片|型号)|筛选",
    re.I,
)
_IMPLICIT_FOLLOWUP = re.compile(
    r"引脚|脚|热阻|结温|耐压|电压|电流|电容|封装|延迟|脉宽|带宽|增益|失调|温漂"
    r"|极限|额定|推荐|工作范围|曲线|为什么|多少|怎么|什么|吗[？?]?$|[？?]$",
    re.I,
)


def resolve_followup(question, history, pending_inputs=()):
    if not history or _MODEL.search(question):
        return question
    if LOAD_INPUT in pending_inputs and re.fullmatch(r"\s*[±+\-]?\d+(?:\.\d+)?\s*[μµum]?A[。.]?\s*", question, re.I):
        question = "输出引脚电流 " + question.strip()
    supplies_pending = set(pending_inputs).difference(missing_operating_inputs(question))
    explicit_followup = bool(_FOLLOWUP.search(question))
    implicit_followup = (
        not _STANDALONE_CONDITIONS.fullmatch(question.strip())
        and not _NEW_SCREENING.search(question)
        and bool(_PACKAGE.search(question) or _IMPLICIT_FOLLOWUP.search(question))
    )
    budget_value = re.fullmatch(r"(?:CL\s*=\s*)?\d+(?:\.\d+)?\s*(?:V|Mbps|pF)[。.]?", question.strip(), re.I)
    rail_update = re.search(r"(?:VDD\s*[12]|[一二12]次侧|第[一二12]侧).*?(?:\d+(?:\.\d+)?\s*V|未知|待定|不确定)", question, re.I)
    if budget_value or rail_update:
        last_budget = current_budget_inputs(history[-1], allow_missing=True)
        if last_budget:
            explicit_followup = True
            inputs = last_budget[1]
            if budget_value and re.fullmatch(r"\d+(?:\.\d+)?\s*V[。.]?", question.strip(), re.I):
                if ("VDD1" in inputs) != ("VDD2" in inputs):
                    missing_rail = "VDD2" if "VDD1" in inputs else "VDD1"
                    question = f"{missing_rail}={question.strip()}"
    if not supplies_pending and not explicit_followup and not implicit_followup:
        return question
    separator = FOLLOWUP_SEPARATOR
    turns = history[-1].split(separator)
    prior = history[-1] if supplies_pending else separator.join([turns[0], *turns[1:][-1:]])
    previous_budget = current_budget_inputs(history[-1], allow_missing=True) if len(turns) > 2 else None
    if previous_budget and not supplies_pending:
        mpn, inputs = previous_budget
        prior = budget_point(mpn, inputs) + " 两侧供电电流。"
    if not _MODEL.search(prior):
        return question
    if _PACKAGE.search(question):
        prior = _PACKAGE.sub("", prior)
    return f"{prior}{separator}{question}"


def _format_brief_range(row):
    bits = []
    if row.get("min_raw") is not None:
        bits.append(f"Min {row['min_raw']:g}")
    if row.get("typ_raw") is not None:
        bits.append(f"Typ {row['typ_raw']:g}")
    if row.get("max_raw") is not None:
        bits.append(f"Max {row['max_raw']:g}")
    unit = str(row.get("raw_unit") or "").strip()
    return (" / ".join(bits) + (f" {unit}" if unit else "")).strip() or "-"


def evidence_status(result):
    verifier = result.get("verifier") or {}
    passed = verifier.get("passed")
    if passed is False:
        return "有待核对项"
    if passed is not True:
        return "无核验记录"
    budget = result.get("current_budget") or {}
    if budget.get("complete") and budget["rows"] and all(r["matched"] for r in budget["rows"]):
        return "已匹配原表行列"
    if verifier.get("grounded_citations"):
        return "已定位原页"
    return "未记录原表依据"


def budget_evidence(result):
    rows = (result.get("current_budget") or {}).get("rows", [])
    return [f"{r['scope']} {r['symbol']} · P.{r['page']} · {r['quote']}"
            for r in rows if r["quote"]]


def format_brief(question, result):
    verifier = result.get("verifier") or {}
    if result.get("current_budget"):
        lines = ["# FAE 选型评估简报", "", "## 本轮预算", "", result["answer"],
                 "", "## 核对依据", "", evidence_status(result)]
        lines.extend("- " + quote for quote in budget_evidence(result))
        return "\n".join(lines) + "\n"
    lines = ["# FAE 选型评估简报", "", "## 工程问题", "", question,
             "", "## 工程结论", "", result.get("answer", ""),
             "", "## 安全裕量与核验", ""]
    for row in result.get("safety_margin_card", []):
        name = row.get("param_symbol") or row.get("param_name_std") or "-"
        lines.append(
            f"- 绝对最大额定值（不可作为连续工作条件） {row.get('scope_value', '-')} "
            f"{name} {_format_brief_range(row)} "
            f"[{row['doc_id']}.pdf, P.{row['source_page']}]"
        )
    if not result.get("safety_margin_card"):
        lines.append("本次未返回独立的绝对最大额定值记录。")
    lines.append(evidence_status(result))
    lines.extend(f"- {w}" for w in verifier.get("warnings", []))
    lines.extend(["", "## 本次检索的原文页", ""])
    for src in result.get("sources", []):
        lines.append(f"- {src['doc']}，" + "、".join(f"P.{p}" for p in src["pages"]))
    return "\n".join(lines) + "\n"
