"""V3 神经符号核心：约束 JSON 抽取 -> Pint SI 换算 -> 只读 SQL 沙箱查询（含自纠错）与极限值安全裕量卡片。"""

from contextlib import closing
import sqlite3
import json
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional, Sequence, Tuple

from openai import OpenAI
from pydantic import BaseModel, Field

from src.config import LLM_BASE_URL, LLM_MODEL, SQLITE_DB_PATH
from src.db import execute_readonly_query, validate_readonly_sql, variant_pin_rows
from src.unit_normalizer import normalize_spec_values

IntentType = Literal[
    "spec_lookup",
    "variant_compare",
    "screening",
    "pin_lookup",
    "curve_or_graph",
    "application_rag",
    "hybrid",
]

_CHIP_TOKEN_RE = re.compile(r"\bNS[IM]\d{3,4}[A-Z0-9]*(?:-[A-Z0-9]+)?\b", re.IGNORECASE)
_PKG_TOKEN_RE = re.compile(
    r"\b(?:SOP16(?:\((?:600|300|150)mil\))?|SOW16|SOW14|SOP8(?:\(300mil\))?|SOW8|LGA13|SSOP16)\b",
    re.IGNORECASE,
)
_PIN_NUM_RE = re.compile(r"(?:pin|引脚)\s*#?\s*(\d{1,2})\b", re.IGNORECASE)
_EXPLICIT_CURVE_CUE_RE = re.compile(
    r"(?:曲线|降额|波形图|特性图|curve|derating|plot|graph|figure\s*\d|图\s*\d)",
    re.IGNORECASE,
)
_CURVE_READ_RE = re.compile(
    r"(?:曲线图|热降额曲线|降额曲线|特性曲线|波形图|derating\s+curve|typical\s+(?:performance\s+)?characteristics|"
    r"(?:figure|图)\s*\d+\.\d+.*(?:精确|数值|多少|功率|功耗|曲线))",
    re.IGNORECASE,
)
_PIN_HINT_RE = re.compile(r"(引脚|pin\b|\bnc\b|\bnrc\b)", re.IGNORECASE)
_ABS_MAX_HINT_RE = re.compile(r"(绝对最大|极限|损坏|耐受|长期|安全裕量|absolute\s+max)", re.IGNORECASE)

_CATEGORY_HINTS: List[Tuple[re.Pattern[str], List[str]]] = [
    (re.compile(r"(供电|电压|vdd|vcc|vddi|vdda|vddb|温度|ta\b|tj\b|工作范围|6\.?0\s*v)", re.IGNORECASE), ["RECOMMENDED_OPERATING", "ELECTRICAL_CHAR"]),
    (re.compile(r"(耐压|隔离|viso|viowm|viorm|cmt|爬电|电气间隙|安规|ul1577|vde|cio|ci0|dti|clr|绝缘|隔离电容|电容|间隙|绝缘厚度)", re.IGNORECASE), ["INSULATION_SAFETY", "ELECTRICAL_CHAR"]),
    (re.compile(r"(热阻|rja|rθja|rjc|结到|散热|thermal)", re.IGNORECASE), ["THERMAL_INFO"]),
    (re.compile(r"(延迟|脉宽|速率|mbps|上升时间|下降时间|td|tpd|switching)", re.IGNORECASE), ["SWITCHING_CHAR"]),
    (re.compile(r"(电流|灵敏度|量程|增益|失调|驱动|峰值|静态|icc|idd|电阻|rin|带宽|bw|psrr|uvlo|欠压|位宽|延迟|线性输入|输入范围)", re.IGNORECASE), ["ELECTRICAL_CHAR"]),
]


class NumericConstraint(BaseModel):
    """自然语言中抽取的带单位数值过滤条件。"""

    param_keyword: str
    op: Literal[">=", "<=", "=", ">", "<", "range"] = ">="
    value: float
    value_max: Optional[float] = None
    unit: Optional[str] = None
    si_value: Optional[float] = None
    si_value_max: Optional[float] = None
    si_unit: Optional[str] = None
    qualifier: Optional[str] = None


class QueryPlan(BaseModel):
    """结构化意图与检索计划。"""

    intent: IntentType = "spec_lookup"
    target_chips: List[str] = Field(default_factory=list)
    target_packages: List[str] = Field(default_factory=list)
    target_category: Optional[str] = None
    param_keywords: List[str] = Field(default_factory=list)
    pin_numbers: List[str] = Field(default_factory=list)
    numeric_constraints: List[NumericConstraint] = Field(default_factory=list)
    asks_abs_max: bool = False
    asks_curve_reading: bool = False
    need_rag_context: bool = True


def _get_doc_catalog(db_path: Path) -> List[Dict[str, Any]]:
    if not Path(db_path).exists():
        return []
    return execute_readonly_query(
        db_path,
        "SELECT doc_id, family_name, category, revision, total_pages FROM documents ORDER BY doc_id",
        max_rows=50,
    )


def _merge_unique(items: Sequence[str], extra: Sequence[str]) -> List[str]:
    seen = {x.upper(): x for x in items if str(x).strip()}
    for e in extra:
        s = str(e).strip()
        if s and s.upper() not in seen:
            seen[s.upper()] = s
    return list(seen.values())


def extract_query_plan(
    query: str, client: OpenAI, db_path: Path = SQLITE_DB_PATH, allowed_doc_ids=None
) -> Tuple[QueryPlan, int, int]:
    """抽取结构化查询意图与约束，并用 Pint 确定性换算数值约束为 SI 基准单位。"""
    catalog = _get_doc_catalog(db_path)
    if allowed_doc_ids is not None:
        catalog = [row for row in catalog if row["doc_id"] in allowed_doc_ids]
    catalog_lines = "\n".join(
        f"- {d['doc_id']} (family={d['family_name']}, category={d['category']})"
        for d in catalog
    )

    system_prompt = (
        "你是半导体芯片选型与规格书问答路由专家。请把用户问题解析为单行紧凑合法 JSON：\n"
        'Schema: {"intent":"spec_lookup|variant_compare|screening|pin_lookup|curve_or_graph|application_rag|hybrid",'
        '"target_chips":["如NSI6602"],"target_packages":["如SOP16"],'
        '"target_category":"如Isolated Gate Driver或null",'
        '"param_keywords":["如VDD/VISO/RJA/sensitivity"],'
        '"pin_numbers":["如12"],'
        '"numeric_constraints":[{"param_keyword":"isolation_voltage","op":">=","value":5,"unit":"kVrms"}],'
        '"asks_abs_max":false,"asks_curve_reading":false,"need_rag_context":true}\n'
        "判定准则：\n"
        "1. 若问某封装/子型号间的耐压、热阻、引脚差异，选 variant_compare 或 pin_lookup；\n"
        "2. 若跨全库按多条件筛选型号（未指定具体单一芯片），选 screening；\n"
        "3. 若明确要求读取热降额曲线图、特性曲线图或波形图上的具体读数，asks_curve_reading=true 且 intent='curve_or_graph'；\n"
        "4. 若询问某芯片是否可长期工作在某电压/温度下、或显式问绝对最大额定值，asks_abs_max=true。"
    )
    user_prompt = f"可用芯片文档目录：\n{catalog_lines or '(空)'}\n\n用户问题：{query}"

    extra_kwargs: Dict[str, Any] = {}
    if "dashscope" in LLM_BASE_URL.lower():
        extra_kwargs["extra_body"] = {"enable_thinking": False}

    pt = ct = 0
    raw_data: Dict[str, Any] = {}
    try:
        resp = client.chat.completions.create(
            model=LLM_MODEL,
            temperature=0.0,
            max_tokens=600,
            response_format={"type": "json_object"},
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            **extra_kwargs,
        )
        raw_text = (resp.choices[0].message.content or "").strip()
        raw_data = json.loads(raw_text)
        if resp.usage:
            pt = int(resp.usage.prompt_tokens or 0)
            ct = int(resp.usage.completion_tokens or 0)
    except Exception:
        raw_data = {}

    # 确定性规范化与正则兜底
    chips = _merge_unique(raw_data.get("target_chips") or [], _CHIP_TOKEN_RE.findall(query))
    pkgs = _merge_unique(
        [p.upper().replace(" ", "") for p in (raw_data.get("target_packages") or [])],
        [p.upper() for p in _PKG_TOKEN_RE.findall(query)],
    )
    pins = _merge_unique(
        [str(p).strip() for p in (raw_data.get("pin_numbers") or [])],
        _PIN_NUM_RE.findall(query),
    )

    constraints: List[NumericConstraint] = []
    for c in raw_data.get("numeric_constraints") or []:
        if not isinstance(c, dict) or c.get("value") is None:
            continue
        try:
            val = float(c["value"])
            val_max = float(c["value_max"]) if c.get("value_max") is not None else None
            unit = str(c.get("unit")).strip() if c.get("unit") else None
            si_min, _, si_max, si_u, qual = normalize_spec_values(val, None, val_max, unit)
            constraints.append(
                NumericConstraint(
                    param_keyword=str(c.get("param_keyword") or "").strip(),
                    op=c.get("op") if c.get("op") in (">=", "<=", "=", ">", "<", "range") else ">=",
                    value=val,
                    value_max=val_max,
                    unit=unit,
                    si_value=si_min,
                    si_value_max=si_max,
                    si_unit=si_u,
                    qualifier=qual,
                )
            )
        except Exception:
            continue

    asks_curve = bool(_CURVE_READ_RE.search(query)) or (
        bool(raw_data.get("asks_curve_reading")) and bool(_EXPLICIT_CURVE_CUE_RE.search(query))
    )
    asks_abs = bool(raw_data.get("asks_abs_max")) or bool(_ABS_MAX_HINT_RE.search(query))
    intent = raw_data.get("intent")
    if intent not in (
        "spec_lookup",
        "variant_compare",
        "screening",
        "pin_lookup",
        "curve_or_graph",
        "application_rag",
        "hybrid",
    ):
        if asks_curve:
            intent = "curve_or_graph"
        elif pins or _PIN_HINT_RE.search(query):
            intent = "pin_lookup"
        elif not chips:
            intent = "screening"
        else:
            intent = "spec_lookup"
    if asks_curve:
        intent = "curve_or_graph"

    plan = QueryPlan(
        intent=intent,
        target_chips=chips,
        target_packages=pkgs,
        target_category=raw_data.get("target_category"),
        param_keywords=[str(k).strip() for k in (raw_data.get("param_keywords") or []) if str(k).strip()],
        pin_numbers=pins,
        numeric_constraints=constraints,
        asks_abs_max=asks_abs,
        asks_curve_reading=asks_curve,
        need_rag_context=bool(raw_data.get("need_rag_context", True)),
    )
    return plan, pt, ct


def resolve_target_docs(db_path: Path, plan: QueryPlan) -> List[str]:
    """将用户提及的芯片前缀/子型号或品类映射为精确的 documents.doc_id 列表。"""
    if not Path(db_path).exists():
        return []
    docs = _get_doc_catalog(db_path)
    matched: List[str] = []

    if plan.target_chips:
        # 先查 part_variants 精确或前缀匹配
        all_vars = execute_readonly_query(
            db_path, "SELECT DISTINCT doc_id, mpn, sub_model FROM part_variants", max_rows=300
        )
        for chip in plan.target_chips:
            cu = chip.upper().strip()
            chip_hits: List[str] = []
            # 1) 变体 mpn 或 sub_model 命中
            for v in all_vars:
                if cu in v["mpn"].upper() or cu in v["sub_model"].upper() or v["sub_model"].upper() in cu:
                    if v["doc_id"] not in chip_hits:
                        chip_hits.append(v["doc_id"])
            # 2) family / doc_id 精确前缀命中
            for d in docs:
                did_u = d["doc_id"].upper()
                fam_u = d["family_name"].upper().rstrip("X")
                if cu in did_u or (fam_u and (cu.startswith(fam_u) or fam_u in cu)):
                    if d["doc_id"] not in chip_hits:
                        chip_hits.append(d["doc_id"])
            # 3) 仅当前型号尚未命中任何文档时，才启用前 6 位家族头兜底（避免 NSI6602 误命中 NSI6601）
            if not chip_hits:
                prefix4 = re.match(r"^(NS[IM]\d{2,3})", cu)
                p_head = prefix4.group(1) if prefix4 else ""
                if p_head and len(p_head) >= 6:
                    for d in docs:
                        if p_head in d["doc_id"].upper() and d["doc_id"] not in chip_hits:
                            chip_hits.append(d["doc_id"])
            for did in chip_hits:
                if did not in matched:
                    matched.append(did)

    if not matched and plan.target_category and plan.intent != "screening":
        cat_l = plan.target_category.lower()
        for d in docs:
            if cat_l in d["category"].lower():
                matched.append(d["doc_id"])

    return matched


def fetch_safety_margin_card(
    db_path: Path, doc_ids: Sequence[str]
) -> List[Dict[str, Any]]:
    """物理隔离查询 ABSOLUTE_MAX_RATING 记录，作为独立安全裕量风险卡片返回。"""
    if not Path(db_path).exists() or not doc_ids:
        return []
    placeholders = ", ".join("?" for _ in doc_ids)
    return execute_readonly_query(
        db_path,
        f"""
        SELECT doc_id, scope_level, scope_value, param_symbol, param_name_std,
               min_raw, typ_raw, max_raw, raw_unit, si_min, si_max, si_unit,
               test_conditions, source_page, source_quote
        FROM spec_parameters
        WHERE spec_category = 'ABSOLUTE_MAX_RATING'
          AND doc_id IN ({placeholders})
        ORDER BY doc_id, source_page, param_id
        """,
        tuple(doc_ids),
        max_rows=60,
    )


def _infer_priority_categories(query: str) -> List[str]:
    cats: List[str] = []
    for pat, c_list in _CATEGORY_HINTS:
        if pat.search(query):
            for c in c_list:
                if c not in cats:
                    cats.append(c)
    return cats


def _score_spec_relevance(
    row: Dict[str, Any],
    keywords: Sequence[str],
    priority_cats: Sequence[str],
    target_pkgs: Sequence[str],
    target_chips: Sequence[str] = (),
    query_cues: Sequence[str] = (),
) -> int:
    score = 0
    if row["spec_category"] in priority_cats:
        score += 10
    if row["spec_category"] == "RECOMMENDED_OPERATING":
        score += 6
    scope_val_upper = (row.get("scope_value") or "").upper()
    if row["scope_level"] == "PACKAGE" and any(p in scope_val_upper for p in target_pkgs):
        score += 8
    if target_chips and any(c.upper() in scope_val_upper or scope_val_upper in c.upper() for c in target_chips):
        score += 9
    hay = (
        f"{row.get('param_symbol') or ''} {row.get('param_name_std') or ''} "
        f"{row.get('test_conditions') or ''} {row.get('footnote_text') or ''} "
        f"{row.get('source_section') or ''} {row.get('source_quote') or ''}"
    ).lower()
    for kw in keywords:
        kl = kw.lower()
        if kl and len(kl) >= 2 and kl in hay:
            score += 5
    cond_hay = (
        f"{row.get('test_conditions') or ''} {row.get('footnote_text') or ''} "
        f"{row.get('source_section') or ''} {row.get('scope_value') or ''}"
    ).lower()
    for cue in query_cues:
        cl = cue.lower()
        if cl and cl in cond_hay:
            score += 4
    return score


def _chip_matches_scope(chip: str, scope_val: str) -> bool:
    cu = chip.upper().strip()
    su = scope_val.upper().strip()
    if not cu or not su or su == "ALL":
        return False
    return cu == su or cu in su or su in cu


def _chip_belongs_to_doc(chip: str, doc_id: str, variants: Sequence[Dict[str, Any]]) -> bool:
    cu = chip.upper().strip()
    du = doc_id.upper()
    if cu in du:
        return True
    fam_head = du.replace("_DATASHEET", "").rstrip("X")
    if fam_head and (cu.startswith(fam_head) or fam_head in cu):
        return True
    for v in variants:
        if v.get("doc_id") == doc_id:
            if cu in str(v.get("mpn") or "").upper() or cu in str(v.get("sub_model") or "").upper() or str(v.get("sub_model") or "").upper() in cu:
                return True
    return False


_SECTION_MODEL_RE = re.compile(r"\bNS[IM]\d{3,4}[A-Z0-9]+\b", re.IGNORECASE)


def _is_specific_submodel_token(chip: str, doc_id: str) -> bool:
    cu = chip.upper().strip()
    doc_stem = doc_id.upper().replace("_DATASHEET", "")
    if not cu or cu.endswith("X") or cu == doc_stem:
        return False
    return True


def _rank_specs_with_scope_priority(
    rows: Sequence[Dict[str, Any]],
    keywords: Sequence[str],
    priority_cats: Sequence[str],
    target_pkgs: Sequence[str],
    target_chips: Sequence[str] = (),
    query_cues: Sequence[str] = (),
    variants: Sequence[Dict[str, Any]] = (),
) -> List[Dict[str, Any]]:
    """按相关性打分排序，并在单子型号/单封装精确命中时降权已被覆盖的 FAMILY=ALL 通用行。"""
    specific_keys = set()
    pkg_uppers = [p.upper().strip() for p in target_pkgs if p.strip()]
    for r in rows:
        sl = (r.get("scope_level") or "").upper()
        sv = (r.get("scope_value") or "").upper()
        pstd = (r.get("param_name_std") or "").lower()
        if not pstd:
            continue
        if sl == "MPN" and any(_chip_matches_scope(c, sv) for c in target_chips):
            specific_keys.add((r.get("doc_id"), pstd))
        elif sl == "SUB_MODEL" and any(_chip_matches_scope(c, sv) for c in target_chips):
            specific_keys.add((r.get("doc_id"), pstd))
        elif sl == "PACKAGE" and any(p in sv or sv in p for p in pkg_uppers):
            specific_keys.add((r.get("doc_id"), pstd))

    single_submodel_docs = set()
    for did in {r.get("doc_id") for r in rows if r.get("doc_id")}:
        matched = [c for c in target_chips if _chip_belongs_to_doc(c, did, variants)]
        if len(matched) == 1 and _is_specific_submodel_token(matched[0], did):
            single_submodel_docs.add(did)

    def _effective_score(row: Dict[str, Any]) -> int:
        base = _score_spec_relevance(
            row,
            keywords,
            priority_cats,
            target_pkgs,
            target_chips=target_chips,
            query_cues=query_cues,
        )
        sl = (row.get("scope_level") or "").upper()
        sv = (row.get("scope_value") or "").upper()
        did = row.get("doc_id")
        pstd = (row.get("param_name_std") or "").lower()
        if sl == "MPN" and any(_chip_matches_scope(c, sv) for c in target_chips):
            base += 14
        elif sl == "SUB_MODEL" and any(_chip_matches_scope(c, sv) for c in target_chips):
            base += 12
        elif sl == "PACKAGE" and any(p in sv or sv in p for p in pkg_uppers):
            base += 10
        elif sl == "FAMILY" and (did, pstd) in specific_keys:
            if did in single_submodel_docs or (not target_chips and len(pkg_uppers) == 1):
                base -= 15
        if did and did in single_submodel_docs:
            sec_tokens = [
                m for m in _SECTION_MODEL_RE.findall(str(row.get("source_section") or ""))
                if _is_specific_submodel_token(m, did)
            ]
            if sec_tokens:
                if any(_chip_matches_scope(c, tok) for c in target_chips for tok in sec_tokens):
                    base += 6
                else:
                    base -= 18
        return base

    return sorted(rows, key=_effective_score, reverse=True)


def _clean_generated_sql(raw_text: str) -> str:
    txt = (raw_text or "").strip()
    m = re.search(r"```(?:sql)?\s*(.*?)```", txt, flags=re.S | re.I)
    if m:
        txt = m.group(1).strip()
    else:
        try:
            obj = json.loads(txt)
            if isinstance(obj, dict) and obj.get("sql"):
                txt = str(obj["sql"]).strip()
        except Exception:
            pass
    return txt


def _load_screening_tables(conn, db_path, allowed_doc_ids):
    """筛选查询使用独立的内存库，只包含获准文档与非极限规格。"""
    conn.execute("ATTACH DATABASE ? AS source", ("file:" + Path(db_path).resolve().as_posix() + "?mode=ro",))
    where = "1"
    params = ()
    if allowed_doc_ids is not None:
        params = tuple(allowed_doc_ids)
        where = "doc_id IN (" + ",".join("?" for _ in params) + ")" if params else "0"
    for table in ("documents", "part_variants", "spec_parameters"):
        condition = where
        if table == "spec_parameters":
            condition += " AND spec_category != 'ABSOLUTE_MAX_RATING'"
        conn.execute(f"CREATE TABLE {table} AS SELECT * FROM source.{table} WHERE {condition}", params)
    conn.execute("DETACH DATABASE source")
    conn.execute("PRAGMA query_only=ON")


def _run_dynamic_screening_sql(query, plan, client, db_path, allowed_doc_ids=None):
    with closing(sqlite3.connect(":memory:", uri=True)) as conn:
        conn.row_factory = sqlite3.Row
        _load_screening_tables(conn, db_path, allowed_doc_ids)
        return _screen_candidates(query, plan, client, conn)


def _screen_candidates(
    query: str,
    plan: QueryPlan,
    client: OpenAI,
    conn: sqlite3.Connection,
) -> Tuple[List[str], List[Dict[str, Any]], int, int, int]:
    """跨库多约束动态 Text-to-SQL，支持最多 2 次报错/空结果自纠错。"""
    def read_rows(sql, max_rows):
        return [dict(row) for row in conn.execute(validate_readonly_sql(sql)).fetchmany(max_rows)]

    distinct_pkgs = [
        r["package_code"]
        for r in read_rows(
            "SELECT DISTINCT package_code FROM part_variants ORDER BY package_code", max_rows=30
        )
    ]
    distinct_cats = [
        r["category"]
        for r in read_rows(
            "SELECT DISTINCT category FROM documents ORDER BY category", max_rows=30
        )
    ]
    param_catalog = read_rows(
        """
        SELECT param_name_std, spec_category, GROUP_CONCAT(DISTINCT si_unit) AS si_units, COUNT(*) AS cnt
        FROM spec_parameters
        WHERE spec_category != 'ABSOLUTE_MAX_RATING'
        GROUP BY param_name_std, spec_category
        ORDER BY cnt DESC
        LIMIT 80
        """,
        max_rows=80,
    )
    param_hint = "\n".join(
        f"- {p['param_name_std']} ({p['spec_category']}, si_unit={p['si_units']})"
        for p in param_catalog
    )
    constraints_json = json.dumps([c.model_dump() for c in plan.numeric_constraints], ensure_ascii=False)

    system_prompt = (
        "你是 SQLite 芯片选型 Text-to-SQL 专家。请输出单行合法 JSON：`{\"sql\": \"SELECT ...\"}`。\n"
        "数据库四张表（只读 SQLite）：\n"
        "1. documents(doc_id, vendor, family_name, category, revision, total_pages)\n"
        "2. part_variants(mpn, doc_id, sub_model, package_code, channel_config, default_output, isolation_grade, auto_grade)\n"
        "3. spec_parameters(doc_id, scope_level, scope_value, spec_category, param_symbol, param_name_std, "
        "min_raw, typ_raw, max_raw, raw_unit, si_min, si_typ, si_max, si_unit, value_qualifier, test_conditions, footnote_text, source_page, source_quote)\n"
        "4. pin_definitions(doc_id, sub_model, package_code, pin_number, pin_name, pin_type, description, source_page)\n\n"
        f"已知 documents.category 取值：{distinct_cats}\n"
        f"已知 part_variants.package_code 取值：{distinct_pkgs}\n"
        f"高频工作参数目录（真实存在于库中）：\n{param_hint}\n\n"
        "硬性规则（违反即失效）：\n"
        "1. 只能写单条 SELECT/WITH 语句，严禁写分号多语句或写操作；\n"
        "2. 凡查询 spec_parameters，必须显式带 `spec_category != 'ABSOLUTE_MAX_RATING'`；\n"
        "3. 同一料号的跨参数条件（如既有隔离耐压 >= 5000V，又有工作温度上限 >= 125℃）请对 spec_parameters 做分别 EXISTS / JOIN，"
        "匹配料号作用域用 `(s.scope_level='FAMILY' OR (s.scope_level='SUB_MODEL' AND s.scope_value LIKE '%'||v.sub_model||'%') OR (s.scope_level='PACKAGE' AND s.scope_value=v.package_code) OR (s.scope_level='MPN' AND s.scope_value=v.mpn))`；\n"
        "4. 对工作温度上限，注意库内既可能叫 `operating_temperature` 也可能叫 `ambient_temperature` 或 `ta`（优先 `s.spec_category='RECOMMENDED_OPERATING'` 且 `COALESCE(s.si_max, s.max_raw) >= 125`）；\n"
        "5. 对隔离耐压，可用 `s.param_name_std='withstand_isolation_voltage' AND COALESCE(s.si_typ, s.si_min, s.si_max) >= 5000`（并可结合 `v.isolation_grade` 验证）；\n"
        "6. `v.mpn` 是带封装后缀的完整订购料号，按子型号过滤请用 `v.sub_model` 或 `v.mpn LIKE ...`；`s.test_conditions` 永远非 NULL（默认为 `'{}'`），严禁写 `s.test_conditions IS NULL`；参数名匹配优先使用 `LIKE` 或同时匹配 `param_name_std` 与 `param_symbol`；\n"
        "7. SELECT 必须包含 `v.doc_id, v.mpn, v.sub_model, v.package_code, d.category, v.isolation_grade` 及命中的参数值和 `s.source_page`，加 `LIMIT 40`。"
    )

    messages: List[Dict[str, str]] = [
        {"role": "system", "content": system_prompt},
        {
            "role": "user",
            "content": (
                f"用户需求：{query}\n"
                f"Pint 换算后的数值约束：{constraints_json}\n"
                f"目标品类：{plan.target_category or '不限'} | 目标封装：{plan.target_packages or '不限'}"
            ),
        },
    ]

    extra_kwargs: Dict[str, Any] = {}
    if "dashscope" in LLM_BASE_URL.lower():
        extra_kwargs["extra_body"] = {"enable_thinking": False}

    executed_sqls: List[str] = []
    pt = ct = retries = 0
    rows: List[Dict[str, Any]] = []

    for attempt in range(3):
        resp = client.chat.completions.create(
            model=LLM_MODEL,
            temperature=0.0,
            max_tokens=900,
            response_format={"type": "json_object"},
            messages=messages,
            **extra_kwargs,
        )
        if resp.usage:
            pt += int(resp.usage.prompt_tokens or 0)
            ct += int(resp.usage.completion_tokens or 0)

        sql_raw = _clean_generated_sql(resp.choices[0].message.content or "")
        if "spec_parameters" in sql_raw.lower() and "ABSOLUTE_MAX_RATING" not in sql_raw:
            feedback = "安全规范拦截：查询 spec_parameters 时必须显式包含 `spec_category != 'ABSOLUTE_MAX_RATING'`。"
            retries += 1
            messages.append({"role": "assistant", "content": sql_raw})
            messages.append({"role": "user", "content": f"请修正 SQL：{feedback}"})
            continue

        try:
            executed_sqls.append(sql_raw)
            rows = read_rows(sql_raw, max_rows=60)
            if rows or attempt == 2:
                break
            retries += 1
            messages.append({"role": "assistant", "content": sql_raw})
            messages.append(
                {
                    "role": "user",
                    "content": (
                        "上一条 SQL 语法正确但返回 0 行。请放宽字符串匹配（例如同时匹配 `operating_temperature`/`ambient_temperature`/`ta` 或检查 `COALESCE(si_typ, si_min, si_max)`），重新输出 JSON `{\"sql\": ...}`。"
                    ),
                }
            )
        except Exception as exc:
            retries += 1
            messages.append({"role": "assistant", "content": sql_raw})
            messages.append(
                {
                    "role": "user",
                    "content": f"上一条 SQL 执行报错：{exc}。请修复语法或列名并重新输出 JSON `{{\"sql\": ...}}`。",
                }
            )

    return executed_sqls, rows, retries, pt, ct


def run_structured_sql_query(
    query: str,
    plan: QueryPlan,
    client: OpenAI,
    db_path: Path = SQLITE_DB_PATH,
    allowed_doc_ids=None,
) -> Dict[str, Any]:
    """根据 QueryPlan 执行确定性结构化查询或带自纠错的动态跨库筛选 SQL。"""
    if not Path(db_path).exists():
        return {
            "target_docs": [],
            "sql_statements": [],
            "variants": [],
            "specs": [],
            "pins": [],
            "screening_rows": [],
            "sql_retries": 0,
            "prompt_tokens": 0,
            "completion_tokens": 0,
        }

    target_docs = resolve_target_docs(db_path, plan)
    sql_statements: List[str] = []
    variants: List[Dict[str, Any]] = []
    specs: List[Dict[str, Any]] = []
    pins: List[Dict[str, Any]] = []
    screening_rows: List[Dict[str, Any]] = []
    sql_retries = pt = ct = 0

    use_deterministic = bool(target_docs) and (plan.intent != "screening" or bool(plan.target_chips))
    if use_deterministic:
        placeholders = ", ".join("?" for _ in target_docs)

        var_sql = (
            f"SELECT mpn, doc_id, sub_model, package_code, channel_config, default_output, isolation_grade, auto_grade "
            f"FROM part_variants WHERE doc_id IN ({placeholders}) ORDER BY doc_id, sub_model, package_code, mpn"
        )
        sql_statements.append(var_sql.replace("?", "'...'"))
        variants = execute_readonly_query(db_path, var_sql, tuple(target_docs), max_rows=120)

        # 按 doc_id 逐文档拉取非极限参数行，避免多文档合并查询触达单次上限而被截丢后续文档
        single_doc_spec_sql = (
            "SELECT doc_id, scope_level, scope_value, spec_category, param_symbol, param_name_std, "
            "min_raw, typ_raw, max_raw, raw_unit, si_min, si_typ, si_max, si_unit, value_qualifier, "
            "test_conditions, footnote_text, source_page, source_section, source_quote "
            "FROM spec_parameters WHERE doc_id = ? AND spec_category != 'ABSOLUTE_MAX_RATING'"
        )
        sql_statements.append(single_doc_spec_sql.replace("?", "'...'") + f" -- per doc ({len(target_docs)} docs)")

        priority_cats = _infer_priority_categories(query)
        all_kws = list(plan.param_keywords) + [c.param_keyword for c in plan.numeric_constraints] + list(plan.target_chips)
        query_cues = list(dict.fromkeys(
            re.findall(r"\b\d+(?:\.\d+)?\b", query)
            + [c for c in re.findall(r"[A-Za-z0-9_+-]{2,}", query) if c.upper() not in {x.upper() for x in plan.target_chips}]
        ))

        if len(target_docs) >= 2:
            per_doc_cap = max(20, 80 // len(target_docs))
            doc_ranked: Dict[str, List[Dict[str, Any]]] = {}
            for did in target_docs:
                doc_rows = execute_readonly_query(db_path, single_doc_spec_sql, (did,), max_rows=350)
                doc_ranked[did] = _rank_specs_with_scope_priority(
                    doc_rows,
                    all_kws,
                    priority_cats,
                    plan.target_packages,
                    target_chips=plan.target_chips,
                    query_cues=query_cues,
                    variants=variants,
                )[:per_doc_cap]
            specs = []
            max_len = max((len(v) for v in doc_ranked.values()), default=0)
            for idx in range(max_len):
                for did in target_docs:
                    if idx < len(doc_ranked[did]):
                        specs.append(doc_ranked[did][idx])
        else:
            doc_rows = execute_readonly_query(db_path, single_doc_spec_sql, (target_docs[0],), max_rows=350)
            specs = _rank_specs_with_scope_priority(
                doc_rows,
                all_kws,
                priority_cats,
                plan.target_packages,
                target_chips=plan.target_chips,
                query_cues=query_cues,
                variants=variants,
            )[:80]

        need_pins = (
            plan.intent == "pin_lookup"
            or bool(plan.pin_numbers)
            or bool(_PIN_HINT_RE.search(query))
        )
        explicit_parts = set(re.findall(r"NS[IM]\d[A-Z0-9]*-[A-Z0-9]+", query.upper()))
        exact_variants = [v for v in variants if v["mpn"].upper() in explicit_parts]
        if need_pins and exact_variants:
            for variant in exact_variants:
                for pin in variant_pin_rows(variant, db_path):
                    if not plan.pin_numbers or pin["pin_number"] in plan.pin_numbers:
                        pins.append(dict(pin, mpn=variant["mpn"]))
        elif need_pins:
            pin_sql = (
                f"SELECT doc_id, sub_model, package_code, pin_number, pin_name, pin_type, description, source_page "
                f"FROM pin_definitions WHERE doc_id IN ({placeholders})"
            )
            pin_params: List[Any] = list(target_docs)
            if plan.pin_numbers:
                p_ph = ", ".join("?" for _ in plan.pin_numbers)
                pin_sql += f" AND pin_number IN ({p_ph})"
                pin_params.extend(plan.pin_numbers)
            pin_sql += " ORDER BY doc_id, sub_model, package_code, CAST(pin_number AS INTEGER), pin_number"
            sql_statements.append(pin_sql.replace("?", "'...'"))
            pins = execute_readonly_query(db_path, pin_sql, tuple(pin_params), max_rows=120)
    else:
        # 跨芯片筛选或未命中具体型号时启用动态 Text-to-SQL
        dyn_sqls, screening_rows, sql_retries, pt, ct = _run_dynamic_screening_sql(
            query, plan, client, db_path, allowed_doc_ids
        )
        sql_statements.extend(dyn_sqls)
        target_docs = sorted({r["doc_id"] for r in screening_rows if r.get("doc_id")})
        if not target_docs and plan.target_category:
            target_docs = resolve_target_docs(db_path, plan)
        if not screening_rows:
            variants = execute_readonly_query(
                db_path,
                "SELECT v.mpn, v.doc_id, v.sub_model, v.package_code, d.category, v.isolation_grade, v.auto_grade "
                "FROM part_variants v JOIN documents d ON v.doc_id = d.doc_id ORDER BY d.doc_id, v.mpn",
                max_rows=80,
            )

    return {
        "target_docs": target_docs,
        "sql_statements": sql_statements,
        "variants": variants,
        "specs": specs,
        "pins": pins,
        "screening_rows": screening_rows,
        "sql_retries": sql_retries,
        "prompt_tokens": pt,
        "completion_tokens": ct,
    }
