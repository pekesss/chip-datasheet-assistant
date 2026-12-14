"""后置引用与实体核验器（Post-Check Verifier）：零额外 Token 拦截占位符、越界页码与捏造 MPN。"""

import re
from pathlib import Path
from typing import Dict, Iterable, List, Set

from src.db import execute_readonly_query

_PLACEHOLDER_RE = re.compile(
    r"\[(?:文件名|文档名|Doc(?:ument)?|source_file|filename)\s*[,，]\s*(?:P\.?\s*\d+|P\.?\s*X|页码)\]",
    re.IGNORECASE,
)

# 匹配形如 [NSI6602_Datasheet.pdf, P.6]、[NSI6602_Datasheet, P.5-6]、[NSI822x_Datasheet.pdf, P.4, P.5]
_CITATION_BLOCK_RE = re.compile(
    r"\[([A-Za-z0-9_.-]+(?:_Datasheet(?:\.pdf)?)?)\s*[,，]\s*([^\]]+)\]"
)
_PAGE_TOKEN_RE = re.compile(r"P\.?\s*(\d+)(?:\s*[-–~]\s*(?:P\.?\s*)?(\d+))?", re.IGNORECASE)
_FULL_MPN_RE = re.compile(r"\bNS[IM]\d{3,4}[A-Z0-9]*-[A-Z0-9]{2,}\b", re.IGNORECASE)


_CURRENT_QUERY = re.compile(r"电流|电源预算|IDD\d*|supply current|current budget", re.I)
_OPERATING_SAFETY = re.compile(
    r"长期|可靠性|寿命|安全(?:工作|运行|使用)|连续(?:安全|可靠)?(?:工作|运行|使用)"
    r"|long[- ]term|service life|reliability|safe (?:operation|to operate)|continuous operation", re.I
)


_ACCEPTANCE_OR_CURVE_RE = re.compile(
    r"量产验收|验收(?:标准|上限|限值)|保证(?:的)?(?:上限|最大值)|曲线|figure\s*\d|图\s*\d",
    re.IGNORECASE,
)
_NEGATED_SAFETY_RE = re.compile(
    r"不能|不可|不得|无法|严禁|禁止|不建议|不代表|不能证明|不保证|非长期|切勿|不能作为|不可作为|cannot|not\s+guaranteed",
    re.IGNORECASE,
)


def current_budget_only(query: str) -> bool:
    return bool(
        _CURRENT_QUERY.search(query)
        and not _OPERATING_SAFETY.search(query)
        and not _ACCEPTANCE_OR_CURVE_RE.search(query)
    )


def _has_affirmative_safety_claim(answer: str) -> bool:
    """仅当句中出现正向长期/连续安全工作评价，且非否定警示句时返回 True。"""
    for clause in re.split(r"[。！？；;\n]", answer or ""):
        if _OPERATING_SAFETY.search(clause) and not _NEGATED_SAFETY_RE.search(clause):
            return True
    return False


_SUPPLY_CURRENT = re.compile(r"IDD\d*|供电电流|电源电流|supply current", re.I)
_OUTPUT_CURRENT = re.compile(r"输出(?:引脚)?电流|Iout|output current", re.I)
_TEMP_VALUE = re.compile(r"[-+]?\d+(?:\.\d+)?\s*(?:℃|°\s*C)", re.I)
_LOAD_VALUE = re.compile(
    r"(?:输出(?:引脚)?(?:电流|负载)|Iout|负载电阻|R[Ll])\s*(?:为|是|约|[:：=])?\s*"
    r"[±+\-]?\d+(?:\.\d+)?\s*(?:[μµum]?A|[kM]?Ω|[kM]?ohm)|(?:输出)?空载", re.I
)


TEMPERATURE_INPUT = "实际工作温度（含最高环境温度）"
LOAD_INPUT = "输出引脚的实际负载（源出或灌入电流，或负载电阻及其接法）"


def missing_operating_inputs(query: str) -> list[str]:
    """按用户提供的现场条件检查；CL 不能代替引脚源出或灌入电流。"""
    missing = []
    if not _TEMP_VALUE.search(query):
        missing.append(TEMPERATURE_INPUT)
    if not _LOAD_VALUE.search(query):
        missing.append(LOAD_INPUT)
    return missing


def supply_reliability_query(query: str) -> bool:
    return bool(_SUPPLY_CURRENT.search(query) and _OPERATING_SAFETY.search(query))


def mixes_current_limits(answer: str) -> bool:
    """识别同一判断中将供电电流拿来计算引脚电流裕量的表述。"""
    for clause in re.split(r"[。！？；;\n]", answer):
        if not (_SUPPLY_CURRENT.search(clause) and _OUTPUT_CURRENT.search(clause)):
            continue
        if re.search(r"不能比较|不可比较|不能直接比较|不能用|不可用|不能据此", clause):
            continue
        if re.search(r"接近|超过|低于|高于|小于|大于|已占|占比|裕量|余量|[<>≤≥]", clause):
            return True
    return False


def _normalize_doc_id(doc_label: str) -> str:
    cleaned = doc_label.strip()
    if cleaned.lower().endswith(".pdf"):
        cleaned = cleaned[:-4]
    return cleaned


def _expand_page_tokens(pages_str: str) -> List[int]:
    pages: List[int] = []
    for m in _PAGE_TOKEN_RE.finditer(pages_str):
        p0 = int(m.group(1))
        p1 = int(m.group(2)) if m.group(2) else p0
        if p1 < p0 or (p1 - p0) > 20:
            pages.append(p0)
            if p1 != p0:
                pages.append(p1)
        else:
            pages.extend(range(p0, p1 + 1))
    return pages


def _looks_truncated(answer: str) -> bool:
    """检测输出是否在粗体、Markdown 表格或句中连接符处被截断。"""
    text = (answer or "").rstrip()
    if not text:
        return False
    lines = [ln.rstrip() for ln in text.splitlines() if ln.strip()]
    if not lines:
        return False
    last_line = lines[-1]

    # 1. 末行未闭合的粗体标记
    if last_line.count("**") % 2 == 1 and not re.search(r"[。！？.!?）)」】\"']$", last_line):
        return True

    # 2. 未完成的 Markdown 表格分隔行、孤立竖线或半截单元格
    if last_line.lstrip().startswith("|"):
        stripped = last_line.strip()
        if re.fullmatch(r"\|[\s:\-\|]*", stripped) or not stripped.endswith("|") or stripped.count("|") < 2:
            return True

    # 3. 末尾落在冒号、逗号、顿号、左括号或连接符上（排除水平分割线）
    if not re.fullmatch(r"[-*_]{3,}", last_line.strip()) and re.search(r"[:：，,、(\[（【\-—]$", last_line):
        return True

    return False


def verify_answer(
    answer: str,
    db_path: Path,
    allowed_pages_by_doc: Dict[str, Set[int]],
    evidence_text: str = "",
    current_only: bool = False,
    supply_reliability: bool = False,
    unrequested_power_ranking: bool = False,
    review_limit: bool = False,
    truncated: bool = False,
    query: str = "",
) -> Dict[str, object]:
    """
    校验生成回答中的出处引用与完整料号实体：
    1. 拦截 `[文件名, P.X]` 等模板占位符；
    2. 校验所有 `[Doc, P.N]` 页码在 1..total_pages 内且属于本次检索到的证据页；
    3. 校验所有完整订购料号（如 NSI6602B-DSWR）真实存在于 SQLite 或本次检索文本中。
    """
    placeholder_hits = _PLACEHOLDER_RE.findall(answer or "")
    invalid_citations: List[str] = []
    ungrounded_citations: List[str] = []
    grounded_citations: List[str] = []
    fabricated_mpns: List[str] = []
    warnings: List[str] = []

    doc_pages_limit: Dict[str, int] = {}
    known_mpns_upper: Set[str] = set()
    if Path(db_path).exists():
        for r in execute_readonly_query(
            db_path, "SELECT doc_id, total_pages FROM documents", max_rows=100
        ):
            doc_pages_limit[r["doc_id"].lower()] = int(r["total_pages"])
        for r in execute_readonly_query(
            db_path, "SELECT mpn FROM part_variants", max_rows=500
        ):
            known_mpns_upper.add(r["mpn"].upper())

    # 规范化 allowed_pages_by_doc 键（去掉 .pdf 后缀并小写比对）
    allowed_lower: Dict[str, Set[int]] = {}
    for k, pset in allowed_pages_by_doc.items():
        norm_k = _normalize_doc_id(k).lower()
        allowed_lower.setdefault(norm_k, set()).update(int(p) for p in pset)

    for m in _CITATION_BLOCK_RE.finditer(answer or ""):
        raw_doc = m.group(1)
        raw_pages_str = m.group(2)
        if raw_doc in ("文件名", "文档名", "Doc", "Document", "filename", "source_file"):
            continue
        doc_key = _normalize_doc_id(raw_doc).lower()
        cited_pages = _expand_page_tokens(raw_pages_str)
        if not cited_pages:
            continue

        max_page = doc_pages_limit.get(doc_key)
        cite_str = m.group(0)
        if max_page is None:
            invalid_citations.append(f"{cite_str}（未知文档）")
            continue

        out_of_range = [p for p in cited_pages if p < 1 or p > max_page]
        if out_of_range:
            invalid_citations.append(f"{cite_str}（页码越界，总页数={max_page}）")
            continue

        allowed_set = allowed_lower.get(doc_key, set())
        if not set(cited_pages).issubset(allowed_set):
            ungrounded_citations.append(f"{cite_str}（未出现在本次召回证据页 {sorted(allowed_set)}）")
        else:
            grounded_citations.append(cite_str)

    # 校验完整订购料号（排除 <family>-<package> 简写如 NSI6602-SOW16 / NSI822x-SOP8 以及证据文本已包含的编号）
    pkg_shorthand_re = re.compile(r"-(?:SOP|SOW|SSOP|LGA|QFN|DFN)\d+$", re.IGNORECASE)
    evidence_upper = (evidence_text or "").upper()
    for mpn_match in _FULL_MPN_RE.finditer(answer or ""):
        cand_mpn = mpn_match.group(0).upper()
        if pkg_shorthand_re.search(cand_mpn):
            continue
        if cand_mpn not in known_mpns_upper and cand_mpn not in evidence_upper:
            if cand_mpn not in fabricated_mpns:
                fabricated_mpns.append(cand_mpn)

    if placeholder_hits:
        warnings.append(f"存在未替换引用占位符: {placeholder_hits}")
    if invalid_citations:
        warnings.append(f"存在无效或越界页码引用: {invalid_citations}")
    if ungrounded_citations:
        warnings.append(f"存在脱离本次证据页的引用: {ungrounded_citations}")
    if fabricated_mpns:
        warnings.append(f"存在数据库与检索证据均未见过的完整料号: {fabricated_mpns}")

    has_quantity = re.search(r"\d\s*(?:[mkµμun]?[AVWF]|°C|Mbps|MHz|kHz|dB|ns|ms)\b", answer or "", re.I)
    missing_source = bool(has_quantity and not grounded_citations)
    if missing_source:
        warnings.append("数值结论缺少本次证据页引用")
    outside_budget = bool(current_only and _has_affirmative_safety_claim(answer or ""))
    if outside_budget:
        warnings.append("本题只问电流预算，请保留数值、测试条件和引用，删除长期运行与可靠性评价。")
    if unrequested_power_ranking and re.search(
        r"(?:整体|总|整机|综合)功耗[^。！？\n]{0,16}(?:优|劣|更低|更高|较低|较高)|更省电",
        answer,
    ):
        outside_budget = True
        warnings.append("用户只要求分域电流与引脚。删除整机功耗排名，保留原表 Typ/Max 和引脚差异。")
    mixed_currents = supply_reliability and mixes_current_limits(answer)
    if mixed_currents:
        warnings.append("供电电流与输出引脚电流属于不同参数，请删除跨参数比较及由此得出的运行结论。")
    if review_limit:
        # Keep a table row together. A disclaimer elsewhere cannot justify its recommendation.
        for claim in re.split(r"[。！？；;\n]", answer):
            if (re.search(r"验收|保证上限", claim)
                    and re.search(r"(?<!不)(?<!勿)(?:建议取|建议采用|设为|定为|可取)\s*\d", claim)
                    and re.search(r"曲线|趋势估算|估读|典型值", claim)):
                warnings.append("同一结论将曲线或典型估值用作验收保证值。请删除推算上限并说明手册证据的适用范围。")
                break
        # 通用动态频率/速率守卫：提问指定开关频率/速率且回答正向宣称数值保证上限时，
        # 证据表中必须存在覆盖该频率/速率条件的 Max 保证行，防止以静态/DC 最大值冒充动态工作电流上限。
        freq_matches = re.findall(r"\b(\d+(?:\.\d+)?)\s*(kHz|MHz|Mbps)\b", query or "", re.I)
        if freq_matches and evidence_text:
            affirmative_limit = False
            for clause in re.split(r"[。！？；;\n]", answer or ""):
                if (re.search(r"保证(?:的)?(?:上限|最大值)|验收(?:标准|上限|限值)", clause)
                        and re.search(r"(?:为|是|取|设为|定为|[:：])\s*[*`]*\d+(?:\.\d+)?", clause)
                        and not _NEGATED_SAFETY_RE.search(clause)
                        and not re.search(r"未给出|没有|缺少|无(?:法|明确)|不(?:能|可|足以)", clause)):
                    affirmative_limit = True
                    break
            if affirmative_limit:
                ev_lines = [ln for ln in (evidence_text or "").splitlines() if ln.strip()]
                missing_freqs = []
                for num_s, unit_s in freq_matches:
                    freq_re = re.compile(rf"\b{re.escape(num_s)}\s*{re.escape(unit_s)}\b", re.I)
                    has_max_at_freq = any(
                        freq_re.search(ln)
                        and re.search(r"\bmax\s*=\s*[-+]?\d", ln, re.I)
                        and not re.search(r"figure\s*\d|图\s*\d|typical\s+(?:performance\s+)?characteristics", ln, re.I)
                        for ln in ev_lines
                    )
                    if not has_max_at_freq:
                        missing_freqs.append(f"{num_s} {unit_s}")
                if missing_freqs:
                    warnings.append(
                        f"提问指定了动态频率/速率工况（{'、'.join(missing_freqs)}），但检索证据中的保证值表行未覆盖该频率条件"
                        "（严禁以静态/DC 最大值冒充动态工作电流保证上限）。请明确说明手册未给出该工况的保证上限。"
                    )
    is_truncated = bool(truncated or _looks_truncated(answer or ""))
    if is_truncated:
        warnings.append("回答在输出中途被长度上限截断，请精简冗余表述并完整输出结论与表格。")
    passed = not warnings
    return {
        "passed": passed,
        "truncated": is_truncated,
        "outside_current_budget": outside_budget,
        "mixed_current_limits": mixed_currents,
        "warnings": warnings,
        "placeholder_hits": placeholder_hits,
        "invalid_citations": invalid_citations,
        "ungrounded_citations": ungrounded_citations,
        "grounded_citations": grounded_citations,
        "fabricated_mpns": fabricated_mpns,
    }
