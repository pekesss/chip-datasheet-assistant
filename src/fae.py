"""FAE 问答上下文与交付简报。"""
import re

from src.verifier import LOAD_INPUT, missing_operating_inputs

_MODEL = re.compile(r"(?<![A-Za-z0-9])NS[IM]\d[A-Z0-9-]*", re.I)
_PACKAGE = re.compile(r"(?:SOW|SOP|SSOP|LGA|QFN|DFN)\s*\d+", re.I)
_FOLLOWUP = re.compile(
    r"它|该(?:芯片|型号|器件)|这款|上述|(?:这(?:个|种|些)?|该|此)(?:工况|条件)"
    r"|换成|改成|再看|那.*呢|呢[？?]?$"
)


def resolve_followup(question, history, pending_inputs=()):
    if not history or _MODEL.search(question):
        return question
    if LOAD_INPUT in pending_inputs and re.fullmatch(r"\s*[±+\-]?\d+(?:\.\d+)?\s*[μµum]?A[。.]?\s*", question, re.I):
        question = "输出引脚电流 " + question.strip()
    supplies_pending = set(pending_inputs).difference(missing_operating_inputs(question))
    if not supplies_pending and not _FOLLOWUP.search(question):
        return question
    separator = "；本轮更新（以最新条件为准）："
    turns = history[-1].split(separator)
    prior = history[-1] if supplies_pending else separator.join([turns[0], *turns[1:][-1:]])
    if not _MODEL.search(prior):
        return question
    if _PACKAGE.search(question):
        prior = _PACKAGE.sub("", prior)
    return f"{prior}；本轮更新（以最新条件为准）：{question}"


def format_brief(question, result):
    verifier = result.get("verifier") or {}
    lines = ["# FAE 选型评估简报", "", "## 工程问题", "", question,
             "", "## 工程结论", "", result.get("answer", ""),
             "", "## 安全裕量与核验", ""]
    for row in result.get("safety_margin_card", []):
        lines.append(f"- 绝对最大额定值（不可作为连续工作条件） {row.get('scope_value')} "
                     f"{row.get('param_symbol') or row['param_name_std']} "
                     f"Min {row.get('min_raw')} / Max {row.get('max_raw')} {row.get('raw_unit')} "
                     f"[{row['doc_id']}.pdf, P.{row['source_page']}]")
    if not result.get("safety_margin_card"):
        lines.append("本次未返回独立的绝对最大额定值记录。")
    lines.extend(f"- {w}" for w in verifier.get("warnings", []))
    lines.extend(["", "## 本次检索的原文页", ""])
    for src in result.get("sources", []):
        lines.append(f"- {src['doc']}，" + "、".join(f"P.{p}" for p in src["pages"]))
    return "\n".join(lines) + "\n"
