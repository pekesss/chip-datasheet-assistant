"""Streamlit 产品应用：Apple HIG 视觉体系｜前台工程师工作台 + RBAC 隔离 + 管理员后台控制面板。"""

import json
import sqlite3
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional

import pandas as pd
import pymupdf
import streamlit as st

from src.fae import budget_evidence, evidence_status, resolve_followup, format_brief
from src.access_control import (
    DOC_POLICY_PATH,
    VALID_LEVELS,
    check_rate_limit,
    filter_allowed_doc_ids,
    get_admin_password,
    get_doc_policies,
    set_doc_policy,
    verify_login_password,
)
from src.config import (
    CHROMA_PERSIST_DIR,
    DATASHEETS_DIR,
    EMBEDDING_MODEL,
    LLM_API_KEY,
    LLM_BASE_URL,
    LLM_MODEL,
    OCR_MODEL,
    PROCESSED_DIR,
    RERANK_MODEL,
    SQLITE_DB_PATH,
)
from src.db import _SCOPE_PRIORITY, _canonical_tc_key, list_chips, resolve_variant_specs, variant_pin_rows
from src.pdf_parser import route_core_spec_pages
from src.query_logger import QUERY_LOG_PATH, append_query_log, load_query_logs, record_feedback
from src.retriever import query_assistant
from src.ui_theme import (
    inject_apple_css,
    render_chat_welcome,
    render_portal_hero,
    render_safety_margin_notice,
    render_section_header,
    render_sidebar_brand,
    render_status_pills,
)

SAMPLE_DATA_PATH = PROCESSED_DIR / "sample_chips.json"
LATEST_EVAL_PATH = PROCESSED_DIR / "eval_runs" / "latest_summary.json"
V30_EVAL_PATH = PROCESSED_DIR / "eval_runs" / "v3_0_baseline_summary.json"

ROLE_LABELS = {
    "guest": "外部工程师 · 仅公开手册",
    "internal_fae": "内部 FAE · 全量授权",
    "admin": "系统管理员 · 全量与后台",
}

ENGINE_LABELS = {
    "V3": "V3 神经符号引擎（SQL + 安全卡片 + 混合检索 + Verifier）",
    "V2": "V2 层次分块混合检索 + BGE Rerank",
    "V1": "V1 固定切片纯向量基线",
}

ERROR_DEFINITIONS = {
    "E1": "版式/OCR 抽取损坏",
    "E2": "跨页表格/脚注丢失",
    "E3": "关键证据未召回或排序遗漏",
    "E4": "多约束 SQL/筛选条件失误",
    "E5": "同手册子型号/封装/工况串行",
    "E6": "绝对极限值与推荐范围混淆",
    "E7": "上下文已给但读写算错",
    "E8": "特性曲线/缺项拒答不当",
}


@st.cache_data(show_spinner=False)
def load_sample_bundle(sample_path: Path = SAMPLE_DATA_PATH) -> Dict[str, Any]:
    if not Path(sample_path).exists():
        return {}
    return json.loads(Path(sample_path).read_text(encoding="utf-8"))


@st.cache_data(show_spinner=False)
def render_pdf_page_png(doc_filename: str, page_num: int, dpi: int = 135) -> Optional[bytes]:
    """安全渲染本地 Datasheet 指定页为高分辨率 PNG 供工程师眼见为实核验。"""
    safe_name = Path(doc_filename).name
    if safe_name != doc_filename or not safe_name.lower().endswith(".pdf"):
        return None
    pdf_path = DATASHEETS_DIR / safe_name
    if not pdf_path.exists():
        return None
    try:
        with pymupdf.open(str(pdf_path)) as doc:
            idx = int(page_num) - 1
            if idx < 0 or idx >= len(doc):
                return None
            pix = doc[idx].get_pixmap(dpi=dpi)
            return pix.tobytes("png")
    except Exception:
        return None


def has_ready_sqlite(db_path: Path = SQLITE_DB_PATH) -> bool:
    p = Path(db_path)
    if not p.exists():
        return False
    try:
        uri = f"file:{p.resolve().as_posix()}?mode=ro"
        with sqlite3.connect(uri, uri=True) as conn:
            cnt = conn.execute(
                "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='part_variants'"
            ).fetchone()[0]
            if not cnt:
                return False
            rows = conn.execute("SELECT COUNT(*) FROM part_variants").fetchone()[0]
            return rows > 0
    except Exception:
        return False


def has_ready_chroma(chroma_dir: Path = CHROMA_PERSIST_DIR) -> bool:
    p = Path(chroma_dir)
    return p.exists() and (p / "chroma.sqlite3").exists()


def load_documents_catalog(sample_bundle: Dict[str, Any]) -> List[Dict[str, Any]]:
    if has_ready_sqlite(SQLITE_DB_PATH):
        uri = f"file:{SQLITE_DB_PATH.resolve().as_posix()}?mode=ro"
        with sqlite3.connect(uri, uri=True) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                "SELECT doc_id, vendor, family_name, category, revision, total_pages FROM documents ORDER BY doc_id"
            ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["source_file"] = f"{d['doc_id']}.pdf"
                out.append(d)
            return out
    return list(sample_bundle.get("documents") or [])


def load_variants_catalog(sample_bundle: Dict[str, Any]) -> List[Dict[str, Any]]:
    if has_ready_sqlite(SQLITE_DB_PATH):
        return list_chips(SQLITE_DB_PATH, limit=500)
    return list(sample_bundle.get("variants") or [])


def resolve_specs_from_sample(
    sample_bundle: Dict[str, Any], variant_row: Dict[str, Any]
) -> List[Dict[str, Any]]:
    """无本地 SQLite 时的内存层级合并视图（与 db.resolve_variant_specs 保持同等优先级语义）。"""
    doc_id = variant_row["doc_id"]
    sub_model = variant_row["sub_model"]
    package_code = variant_row["package_code"]
    mpn = variant_row["mpn"]

    matched: List[Dict[str, Any]] = []
    for row in sample_bundle.get("key_specs") or []:
        if row.get("doc_id") != doc_id:
            continue
        sl = row.get("scope_level")
        sv = row.get("scope_value")
        if (
            sl == "FAMILY"
            or (sl == "SUB_MODEL" and sv == sub_model)
            or (sl == "PACKAGE" and sv == package_code)
            or (sl == "MPN" and sv == mpn)
        ):
            matched.append(dict(row))

    grouped: Dict[tuple, List[Dict[str, Any]]] = {}
    for item in matched:
        key = (
            item.get("param_name_std"),
            (item.get("param_symbol") or "").strip().lower(),
            item.get("spec_category"),
            _canonical_tc_key(item.get("test_conditions")),
            item.get("value_qualifier") or "",
        )
        grouped.setdefault(key, []).append(item)

    resolved: List[Dict[str, Any]] = []
    for candidates in grouped.values():
        max_prio = max(_SCOPE_PRIORITY.get(c.get("scope_level", ""), 0) for c in candidates)
        top_rows = [
            c for c in candidates if _SCOPE_PRIORITY.get(c.get("scope_level", ""), 0) == max_prio
        ]
        resolved.append(top_rows[0])
    return sorted(
        resolved,
        key=lambda x: (x.get("spec_category", ""), x.get("param_name_std", ""), x.get("source_page", 0)),
    )


def format_spec_value(row: Dict[str, Any]) -> str:
    bits = []
    if row.get("min_raw") is not None:
        bits.append(f"min={row['min_raw']}")
    if row.get("typ_raw") is not None:
        bits.append(f"typ={row['typ_raw']}")
    if row.get("max_raw") is not None:
        bits.append(f"max={row['max_raw']}")
    val = ", ".join(bits) if bits else "—"
    unit = (row.get("raw_unit") or "").strip()
    formatted = f"{val} {unit}".strip()
    note = row.get("footnote_text") or ""
    return f"{formatted} ({note})" if note else formatted


def load_ablation_data(sample_bundle: Dict[str, Any]) -> Dict[str, Any]:
    if LATEST_EVAL_PATH.exists():
        v31 = json.loads(LATEST_EVAL_PATH.read_text(encoding="utf-8"))
        versions = {
            "V1": v31["summary"]["versions"]["V1"],
            "V2": v31["summary"]["versions"]["V2"],
            "V3.1": v31["summary"]["versions"]["V3"],
        }
        by_category = {
            "V1": v31["summary"]["by_category"]["V1"],
            "V2": v31["summary"]["by_category"]["V2"],
            "V3.1": v31["summary"]["by_category"]["V3"],
        }
        if V30_EVAL_PATH.exists():
            v30 = json.loads(V30_EVAL_PATH.read_text(encoding="utf-8"))
            if "V3" in v30.get("summary", {}).get("versions", {}):
                versions["V3.0"] = v30["summary"]["versions"]["V3"]
                by_category["V3.0"] = v30["summary"]["by_category"]["V3"]
        return {
            "eval_meta": {
                "question_count": 20,
                "claim_count": 80,
                "generator_model": v31.get("generator_model", LLM_MODEL),
                "judge_model": v31.get("judge_model", "deepseek-ai/DeepSeek-V3"),
            },
            "versions": versions,
            "by_category": by_category,
        }
    return dict(sample_bundle.get("ablation_summary") or {})


def resolve_server_api_key() -> str:
    override_key = (st.session_state.get("admin_api_key_override") or "").strip()
    if override_key:
        return override_key
    try:
        secret_key = st.secrets.get("SILICONFLOW_API_KEY", "")
        if secret_key and str(secret_key).strip():
            return str(secret_key).strip()
    except Exception:
        pass
    if LLM_API_KEY and not LLM_API_KEY.startswith("your_"):
        return LLM_API_KEY
    return ""


def _resolve_secret_admin_password() -> Optional[str]:
    try:
        val = st.secrets.get("ADMIN_PASSWORD", "")
        if val and str(val).strip():
            return str(val).strip()
    except Exception:
        pass
    return None


def _render_sources_expander(sources: List[Dict[str, Any]], key_prefix: str) -> None:
    if not sources:
        return
    with st.expander("原文页码溯源与 PDF 原页核验", expanded=False):
        page_choices: List[tuple] = []
        for src in sources:
            doc_name = str(src.get("doc") or "")
            pages = src.get("pages") or []
            st.markdown(f"- `{doc_name}`：" + ", ".join(f"P.{p}" for p in pages))
            for p in pages:
                page_choices.append((doc_name, int(p)))

        if page_choices:
            has_local_pdfs = any((DATASHEETS_DIR / d).exists() for d, _ in page_choices)
            if has_local_pdfs:
                selected_ref = st.selectbox(
                    "选择引用页查看高清原件",
                    options=page_choices,
                    format_func=lambda pair: f"{pair[0]} — 第 {pair[1]} 页",
                    key=f"{key_prefix}_pdf_preview_sel",
                )
                if selected_ref:
                    png_bytes = render_pdf_page_png(selected_ref[0], selected_ref[1])
                    if png_bytes:
                        st.image(
                            png_bytes,
                            caption=f"{selected_ref[0]} · 第 {selected_ref[1]} 页",
                            width="stretch",
                        )
                    else:
                        st.caption("该引用页暂无法渲染（页码超出或原文件未就绪）。")
            else:
                st.caption("提示：当前云端演示环境未分发原厂 PDF，保留精确 `[文件名, P.X]` 页码溯源；本地部署可直接预览高清原页。")


def _build_safety_card_df(safety_card: List[Dict[str, Any]]) -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "文档": r.get("doc_id"),
                "类别": r.get("spec_category"),
                "适用范围": r.get("scope_value"),
                "符号": r.get("param_symbol") or "-",
                "标准参数名": r.get("param_name_std"),
                "规格范围": format_spec_value(r),
                "页码": f"P.{r.get('source_page')}",
            }
            for r in safety_card
        ]
    )


def _render_query_result(
    res: Dict[str, Any],
    show_debug_panels: bool = False,
    key_prefix: str = "res",
) -> None:
    verifier = res.get("verifier") or {}
    ver_passed = verifier.get("passed") is True

    if res.get("route") == "rbac_blocked":
        st.error(res.get("answer") or "访问受限")
        return
    if res.get("route") == "clarification":
        st.info(res["answer"])
        return

    with st.container(border=True):
        pills = [
            (evidence_status(res), "green" if ver_passed else "amber"),
            (f"路由 · {str(res.get('route', 'hybrid')).upper()}", "blue"),
            (f"耗时 {res.get('elapsed_sec', 0.0):.2f}s", "gray"),
        ]
        render_status_pills(pills)
        st.markdown(res.get("answer") or "未生成有效回答。")

        safety_card = res.get("safety_margin_card") or []
        if safety_card:
            render_safety_margin_notice()
            st.dataframe(_build_safety_card_df(safety_card), width="stretch", hide_index=True)

    _render_sources_expander(res.get("sources") or [], key_prefix=key_prefix)

    if show_debug_panels:
        if res.get("sql"):
            with st.expander("查看生成的只读 Text-to-SQL"):
                st.code(res["sql"], language="sql")
        if verifier:
            with st.expander("查看 Verifier 核验详情"):
                st.json(verifier)
    else:
        with st.expander("技术核验明细（只读 SQL / Verifier）", expanded=False):
            if res.get("sql"):
                st.code(res["sql"], language="sql")
            st.json(verifier)


def _render_assistant_message(res: Dict[str, Any], question: str, msg_idx: int) -> None:
    """在 AI 对话气泡内部渲染单轮检索结果、安全裕量卡片、PDF 溯源与紧凑操作栏。"""
    route = res.get("route")
    if route == "rbac_blocked":
        st.error(res.get("answer") or "访问受限")
        return
    if route == "clarification":
        st.info(res.get("answer") or "请补充查询条件。")
        return

    verifier = res.get("verifier") or {}
    ver_passed = verifier.get("passed") is True
    pills = [
        (evidence_status(res), "green" if ver_passed else "amber"),
        (f"路由 · {str(route or 'hybrid').upper()}", "blue"),
        (f"耗时 {res.get('elapsed_sec', 0.0):.2f}s", "gray"),
    ]
    render_status_pills(pills)
    st.markdown(res.get("answer") or "未生成有效回答。")

    safety_card = res.get("safety_margin_card") or []
    if safety_card:
        render_safety_margin_notice()
        with st.expander(f"查看绝对最大额定值明细（{len(safety_card)} 项，不可作为连续工作条件）", expanded=False):
            st.dataframe(_build_safety_card_df(safety_card), width="stretch", hide_index=True)

    _render_sources_expander(res.get("sources") or [], key_prefix=f"chat_msg_{msg_idx}")

    with st.expander("技术核验明细（只读 SQL / Verifier）", expanded=False):
        if res.get("sql"):
            st.code(res["sql"], language="sql")
        for quote in budget_evidence(res):
            st.text(quote)
        st.json(verifier)

    can_brief = bool(res.get("sources") and ver_passed)
    trace_id = res.get("trace_id")
    if can_brief or trace_id:
        fb_map = st.session_state.setdefault("user_feedback_map", {})
        c_brief, c_up, c_down, _ = st.columns([1.45, 0.85, 0.90, 2.0])
        if can_brief:
            c_brief.download_button(
                label="导出 FAE 简报",
                data=format_brief(question, res),
                file_name="FAE选型评估简报.md",
                mime="text/markdown",
                key=f"chat_dl_brief_{msg_idx}",
                width="stretch",
            )
        if trace_id:
            if c_up.button("👍 准确", key=f"chat_fb_up_{msg_idx}_{trace_id}", width="stretch"):
                if record_feedback(trace_id, "up", ""):
                    fb_map[trace_id] = ("up", "")
                    st.session_state.pop(f"chat_fb_open_{msg_idx}", None)
            if c_down.button("👎 反馈", key=f"chat_fb_down_{msg_idx}_{trace_id}", width="stretch"):
                st.session_state[f"chat_fb_open_{msg_idx}"] = True

            if st.session_state.get(f"chat_fb_open_{msg_idx}"):
                n_col, b_col = st.columns([3.2, 1.0])
                note = n_col.text_input(
                    "反馈备注",
                    key=f"chat_fb_note_{msg_idx}_{trace_id}",
                    placeholder="觉得哪里有遗漏或数值偏差？可选填备注",
                    label_visibility="collapsed",
                )
                if b_col.button("提交反馈", key=f"chat_fb_submit_{msg_idx}_{trace_id}", width="stretch"):
                    if record_feedback(trace_id, "down", note):
                        fb_map[trace_id] = ("down", note)
                        st.session_state.pop(f"chat_fb_open_{msg_idx}", None)

            saved_fb = fb_map.get(trace_id)
            if saved_fb:
                st.caption("已记录认可反馈，感谢使用。" if saved_fb[0] == "up" else "已记录至后台 Bad Case 队列，感谢反馈。")


def _render_variant_matrix_panel(
    variants_catalog: List[Dict[str, Any]],
    sample_bundle: Dict[str, Any],
    sqlite_ready: bool,
    allowed_doc_ids: List[str],
) -> None:
    allowed_set = set(allowed_doc_ids)
    visible_variants = [v for v in variants_catalog if v.get("doc_id") in allowed_set]

    if not visible_variants:
        st.warning("当前权限下暂无可访问芯片变体，请调整授权或联系管理员。")
        return

    df_vars = pd.DataFrame(visible_variants)

    with st.container(border=True):
        render_section_header(
            "PARAMETRIC CATALOG",
            "可订购料号多维筛选",
            f"当前权限可见 {len(df_vars)} / {len(variants_catalog)} 颗可订购料号",
        )
        f1, f2, f3, f4 = st.columns(4)
        sel_cat = f1.selectbox("产品大类", ["全部"] + sorted(df_vars["category"].dropna().unique().tolist()), key="user_mat_cat")
        sel_pkg = f2.selectbox("封装形式", ["全部"] + sorted(df_vars["package_code"].dropna().unique().tolist()), key="user_mat_pkg")
        sel_auto = f3.selectbox("车规等级", ["全部"] + sorted(df_vars["auto_grade"].dropna().unique().tolist()), key="user_mat_auto")
        kw_filter = f4.text_input("料号/关键字", placeholder="如 NSI6602 / DSWR", key="user_mat_kw")

        filtered_df = df_vars.copy()
        if sel_cat != "全部":
            filtered_df = filtered_df[filtered_df["category"] == sel_cat]
        if sel_pkg != "全部":
            filtered_df = filtered_df[filtered_df["package_code"] == sel_pkg]
        if sel_auto != "全部":
            filtered_df = filtered_df[filtered_df["auto_grade"] == sel_auto]
        if kw_filter.strip():
            kw_l = kw_filter.strip().lower()
            filtered_df = filtered_df[
                filtered_df.apply(lambda row: kw_l in " ".join(str(v) for v in row.values).lower(), axis=1)
            ]

        st.caption(f"匹配结果：{len(filtered_df)} 颗料号")
        st.dataframe(filtered_df, width="stretch", hide_index=True)
        st.download_button(
            label="导出当前筛选清单 (CSV)",
            data=filtered_df.to_csv(index=False).encode("utf-8-sig"),
            file_name="novosense_filtered_variants.csv",
            mime="text/csv",
            key="user_dl_variants",
        )

    with st.container(border=True):
        render_section_header(
            "SPEC MATRIX",
            "跨料号电气参数横向对比",
            "自动按 MPN > SUB_MODEL / PACKAGE > FAMILY 层级消解合并，默认隔离极限值",
        )
        mpn_options = filtered_df["mpn"].tolist() or df_vars["mpn"].tolist()
        preferred = [m for m in ("NSI6602A-DSWR", "NSI6602B-DSPR", "NSI6602B-DSWR") if m in mpn_options]
        default_mpns = preferred if preferred else mpn_options[: min(3, len(mpn_options))]

        c_left, c_right = st.columns([1.15, 1])
        chosen_mpns = c_left.multiselect(
            "选择对比料号（最多 6 颗）",
            options=mpn_options,
            default=default_mpns,
            max_selections=6,
            key="user_mat_mpns",
        )
        spec_cat_filter = c_right.multiselect(
            "参数类别过滤",
            options=[
                "RECOMMENDED_OPERATING",
                "INSULATION_SAFETY",
                "THERMAL_INFO",
                "ELECTRICAL_CHAR",
                "SWITCHING_CHAR",
                "ABSOLUTE_MAX_RATING",
                "引脚定义",
            ],
            default=["RECOMMENDED_OPERATING", "INSULATION_SAFETY", "THERMAL_INFO", "引脚定义"],
            key="user_mat_cats",
        )

        if chosen_mpns:
            var_lookup = {v["mpn"]: v for v in visible_variants}
            matrix_records: Dict[tuple, Dict[str, Any]] = {}
            for mpn in chosen_mpns:
                if not spec_cat_filter or "引脚定义" in spec_cat_filter:
                    for pin in variant_pin_rows(var_lookup[mpn], SQLITE_DB_PATH if sqlite_ready else None,
                                                sample_bundle.get("pins", [])):
                        symbol = f"Pin {pin['pin_number']}"
                        rec = matrix_records.setdefault(("引脚定义", symbol), {
                            "参数类别": "引脚定义", "符号": symbol, "标准参数名": "引脚功能", "测试条件": "",
                        })
                        value = f"{pin['pin_name']} · {pin.get('description') or ''} (P.{pin['source_page']})"
                        rec[mpn] = f"{rec[mpn]} | {value}" if mpn in rec else value
                if sqlite_ready:
                    specs = resolve_variant_specs(
                        SQLITE_DB_PATH,
                        mpn,
                        exclude_abs_max=("ABSOLUTE_MAX_RATING" not in spec_cat_filter),
                        categories=spec_cat_filter or None,
                    )
                else:
                    vrow = var_lookup.get(mpn)
                    all_specs = resolve_specs_from_sample(sample_bundle, vrow) if vrow else []
                    specs = [
                        s for s in all_specs if (not spec_cat_filter or s.get("spec_category") in spec_cat_filter)
                    ]

                for s in specs:
                    rkey = (
                        s.get("spec_category", ""),
                        s.get("param_symbol") or "-",
                        s.get("param_name_std", ""),
                        s.get("test_conditions") or "",
                    )
                    rec = matrix_records.setdefault(
                        rkey,
                        {"参数类别": rkey[0], "符号": rkey[1], "标准参数名": rkey[2], "测试条件": rkey[3]},
                    )
                    val_str = f"{format_spec_value(s)} (P.{s.get('source_page')})"
                    if mpn in rec and val_str not in rec[mpn]:
                        rec[mpn] = f"{rec[mpn]} | {val_str}"
                    else:
                        rec[mpn] = val_str

            if matrix_records:
                df_matrix = pd.DataFrame(list(matrix_records.values()))
                st.dataframe(df_matrix, width="stretch", hide_index=True)
                st.download_button(
                    label="导出横向参数矩阵 (CSV)",
                    data=df_matrix.to_csv(index=False).encode("utf-8-sig"),
                    file_name="novosense_comparison_matrix.csv",
                    mime="text/csv",
                    key="user_dl_matrix",
                )
            else:
                st.info("所选型号与参数类别组合暂无匹配记录。")


def _render_user_portal(
    user_role: str,
    live_ready: bool,
    effective_key: str,
    sqlite_ready: bool,
    allowed_doc_ids: List[str],
    variants_catalog: List[Dict[str, Any]],
    sample_bundle: Dict[str, Any],
    presets: List[Dict[str, Any]],
    active_view: str = "chat",
) -> None:
    if active_view == "matrix":
        render_portal_hero(
            eyebrow="HARDWARE ENGINEER WORKSPACE",
            title="多型号参数横向对比矩阵",
            subtitle="按 MPN > SUB_MODEL / PACKAGE > FAMILY 层级消解合并，默认隔离绝对极限值",
            status_text="实时引擎在线" if live_ready else "云端免密演示",
            status_tone="green" if live_ready else "blue",
            dark=False,
        )
        _render_variant_matrix_panel(variants_catalog, sample_bundle, sqlite_ready, allowed_doc_ids)
        return

    messages = st.session_state.setdefault("user_chat_messages", [])
    typed_prompt = st.chat_input(
        "输入芯片型号、选型条件或继续追问（Enter 发送，Shift+Enter 换行）…",
        key="user_chat_input",
    )
    pending_prompt = st.session_state.pop("user_pending_prompt", "")
    incoming_prompt = (typed_prompt or pending_prompt or "").strip()

    if not messages and not incoming_prompt:
        render_chat_welcome(live_ready)
        if presets:
            st.caption("典型高风险场景快捷体验（点击即发送）")
            shown = presets[:4]
            for row_start in range(0, len(shown), 2):
                cols = st.columns(2)
                for offset, preset in enumerate(shown[row_start : row_start + 2]):
                    q_preview = preset["question"].strip()
                    if len(q_preview) > 52:
                        q_preview = q_preview[:50] + "…"
                    btn_text = f"**{preset['category']}**\n\n{q_preview}"
                    if cols[offset].button(
                        btn_text,
                        key=f"user_preset_{preset['question_id']}",
                        width="stretch",
                    ):
                        st.session_state["user_pending_prompt"] = preset["question"]
                        st.rerun()
        return

    for idx, msg in enumerate(messages):
        if msg.get("role") == "user":
            with st.chat_message("user", avatar="👤"):
                st.markdown(msg.get("content") or "")
                if msg.get("resolved_note"):
                    st.caption(msg["resolved_note"])
        else:
            with st.chat_message("assistant", avatar="⚡"):
                _render_assistant_message(
                    msg.get("result") or {},
                    msg.get("question") or "",
                    msg_idx=idx,
                )

    if incoming_prompt:
        ok_rate, updated_ts = check_rate_limit(
            st.session_state.get("rate_limit_ts", []),
            max_per_minute=12,
        )
        st.session_state["rate_limit_ts"] = updated_ts
        if not ok_rate:
            st.error("请求过于频繁（单会话限制 12 次/分钟），请稍候再试。")
            return

        if live_ready:
            history = st.session_state.get("user_history", [])
            previous = st.session_state.get("user_live_result") or {}
            pending = previous.get("pending_operating_inputs") or []
            if pending:
                history = [previous["question"]]
            resolved = resolve_followup(incoming_prompt, history, pending)
            resolved_note = "已自动关联上一轮芯片与工况上下文" if resolved != incoming_prompt else ""

            with st.chat_message("user", avatar="👤"):
                st.markdown(incoming_prompt)
                if resolved_note:
                    st.caption(resolved_note)

            with st.chat_message("assistant", avatar="⚡"):
                status = st.status("正在解析型号与工况…", expanded=True)
                draft = st.empty()
                try:
                    res = query_assistant(
                        resolved,
                        on_stage=lambda stage: status.update(label=stage),
                        on_text=draft.markdown,
                        db_path=SQLITE_DB_PATH,
                        version="V3",
                        api_key=effective_key,
                        chroma_dir=CHROMA_PERSIST_DIR,
                        allowed_doc_ids=allowed_doc_ids,
                    )
                    draft.empty()
                    status.update(label="检索与核验完成", state="complete", expanded=False)
                    res["question"] = resolved
                    if res.get("sources") or res.get("current_budget"):
                        st.session_state["user_history"] = (history + [resolved])[-3:]
                    res["trace_id"] = append_query_log(resolved, res, user_role=user_role)
                    st.session_state["user_live_result"] = res
                    messages.append({"role": "user", "content": incoming_prompt, "resolved_note": resolved_note})
                    messages.append({"role": "assistant", "question": resolved, "result": res})
                    _render_assistant_message(res, resolved, msg_idx=len(messages) - 1)
                except Exception as exc:
                    draft.empty()
                    status.update(label="查询失败", state="error")
                    st.error(f"在线服务暂不可用：{exc}")
        else:
            with st.chat_message("user", avatar="👤"):
                st.markdown(incoming_prompt)
            matched_preset = next((p for p in presets if p["question"].strip() == incoming_prompt), None)
            with st.chat_message("assistant", avatar="⚡"):
                if matched_preset:
                    v3_rec = matched_preset.get("versions", {}).get("V3", {})
                    allowed_set = set(allowed_doc_ids)
                    cited_docs = {
                        Path(str(s.get("doc") or "")).stem
                        for s in (v3_rec.get("sources") or [])
                    }
                    if cited_docs and not cited_docs.issubset(allowed_set):
                        demo_res = {
                            "route": "rbac_blocked",
                            "answer": f"访问受限（RBAC 拦截）：示例 `{matched_preset['question_id']}` 引用了当前设置为 `INTERNAL` 的内部手册，访客权限不可查看。",
                        }
                    else:
                        demo_res = {
                            "version": "V3.1",
                            "route": "hybrid+sql",
                            "answer": v3_rec.get("answer", ""),
                            "sources": v3_rec.get("sources", []),
                            "safety_margin_card": matched_preset.get("safety_margin_card", []),
                            "verifier": {
                                "passed": v3_rec.get("verifier_passed", True),
                                "warnings": v3_rec.get("verifier_warnings", []),
                                "grounded_citations": v3_rec.get("grounded_citations", []),
                            },
                            "elapsed_sec": v3_rec.get("elapsed_sec", 0.0),
                        }
                    messages.append({"role": "user", "content": incoming_prompt})
                    messages.append({"role": "assistant", "question": incoming_prompt, "result": demo_res})
                    _render_assistant_message(demo_res, incoming_prompt, msg_idx=len(messages) - 1)
                else:
                    guide_res = {
                        "route": "clarification",
                        "answer": "当前处于云端零密钥演示模式，请点击欢迎页推荐场景体验预设案例，或由管理员在后台配置密钥启用实时问答。",
                    }
                    messages.append({"role": "user", "content": incoming_prompt})
                    messages.append({"role": "assistant", "question": incoming_prompt, "result": guide_res})
                    _render_assistant_message(guide_res, incoming_prompt, msg_idx=len(messages) - 1)


def _render_admin_console(
    live_ready: bool,
    chroma_ready: bool,
    sqlite_ready: bool,
    effective_key: str,
    docs_catalog: List[Dict[str, Any]],
    doc_policies: Dict[str, str],
    ablation_data: Dict[str, Any],
    presets: List[Dict[str, Any]],
) -> None:
    render_portal_hero(
        eyebrow="ADMIN CONSOLE · INTERNAL GOVERNANCE",
        title="后台控制面板与运营审计中心",
        subtitle="集中管理问答链路日志、Bad Case 标注回流、文档密级 RBAC 策略与引擎消融评测",
        status_text="管理员已认证",
        status_tone="blue",
        dark=True,
    )

    tab_audit, tab_assets, tab_lab, tab_cfg = st.tabs(
        ["问答审计与反馈", "手册资产与权限", "引擎实验室与评测", "模型与安全配置"]
    )

    with tab_audit:
        logs = load_query_logs(QUERY_LOG_PATH, limit=200)
        total_logs = len(logs)
        up_cnt = sum(1 for item in logs if item.get("feedback") == "up")
        down_cnt = sum(1 for item in logs if item.get("feedback") == "down")
        ver_ok_cnt = sum(1 for item in logs if item.get("verifier_passed", True))
        avg_lat = (sum(float(item.get("elapsed_sec") or 0.0) for item in logs) / total_logs) if total_logs else 0.0
        total_toks = sum(int(item.get("prompt_tokens") or 0) + int(item.get("completion_tokens") or 0) for item in logs)

        l1, l2, l3, l4 = st.columns(4)
        l1.metric("累计实时提问", f"{total_logs} 条")
        l2.metric("用户反馈 (好评 / 差评)", f"{up_cnt} / {down_cnt}")
        l3.metric("Verifier 通过率", f"{(ver_ok_cnt / total_logs * 100):.1f}%" if total_logs else "—")
        l4.metric("平均耗时", f"{avg_lat:.1f}s", delta=f"{total_toks:,} tokens" if total_logs else None)

        with st.container(border=True):
            render_section_header("AUDIT TRAIL", "在线提问链路与 Bad Case 队列")
            if not logs:
                st.info("暂无在线问答记录。用户在工作台发起实时查询后，全链路明细会自动落盘至此。")
            else:
                c_bad, c_kw = st.columns([1.3, 2])
                only_bad = c_bad.checkbox("仅筛选异常 / Bad Case", key="admin_only_bad")
                log_kw = c_kw.text_input("关键词或 Trace ID", placeholder="输入型号、用户角色或 trace_id", key="admin_log_kw")

                shown = []
                for item in logs:
                    is_bad = (
                        item.get("feedback") == "down"
                        or not item.get("verifier_passed", True)
                        or item.get("route") == "rbac_blocked"
                    )
                    if only_bad and not is_bad:
                        continue
                    if log_kw.strip():
                        kl = log_kw.strip().lower()
                        hay = f"{item.get('trace_id', '')} {item.get('user_role', '')} {item.get('query', '')} {item.get('feedback_note', '')}".lower()
                        if kl not in hay:
                            continue
                    shown.append(item)

                if shown:
                    log_df = pd.DataFrame(
                        [
                            {
                                "时间": item.get("timestamp"),
                                "Trace ID": item.get("trace_id"),
                                "角色": item.get("user_role", "guest"),
                                "用户提问": item.get("query"),
                                "引擎": item.get("version"),
                                "路由": item.get("route"),
                                "核验": "PASS" if item.get("verifier_passed") else "WARN",
                                "耗时(s)": round(float(item.get("elapsed_sec") or 0.0), 2),
                                "Tokens": int(item.get("prompt_tokens") or 0) + int(item.get("completion_tokens") or 0),
                                "反馈": "准确" if item.get("feedback") == "up" else ("问题" if item.get("feedback") == "down" else "未评价"),
                                "备注": item.get("feedback_note") or "",
                            }
                            for item in shown
                        ]
                    )
                    st.dataframe(log_df, width="stretch", hide_index=True)
                    st.download_button(
                        label="导出审计日志 (CSV)",
                        data=log_df.to_csv(index=False).encode("utf-8-sig"),
                        file_name="chip_assistant_audit_logs.csv",
                        mime="text/csv",
                        key="admin_dl_logs",
                    )
                    picked_id = st.selectbox(
                        "查看单条 Trace 链路明细",
                        options=[item["trace_id"] for item in shown if item.get("trace_id")],
                        format_func=lambda tid: next(
                            (f"{tid} | {x.get('user_role', 'guest')} | {str(x.get('query'))[:36]}" for x in shown if x.get("trace_id") == tid),
                            tid,
                        ),
                        key="admin_trace_pick",
                    )
                    picked = next((x for x in shown if x.get("trace_id") == picked_id), None)
                    if picked:
                        if picked.get("sql"):
                            st.code(picked["sql"], language="sql")
                        st.write("引用来源：", picked.get("sources"))
                        st.text_area("回答摘要", value=picked.get("answer_preview", ""), height=110, disabled=True, key="admin_trace_ans")
                else:
                    st.info("当前筛选条件下没有匹配的审计记录。")

    with tab_assets:
        with st.container(border=True):
            render_section_header(
                "RBAC GOVERNANCE",
                "手册资产与密级策略管控",
                "设为 INTERNAL 后，外部访客在前台对比矩阵与 AI 检索中均在召回前被物理屏蔽",
            )
            if docs_catalog:
                asset_rows = []
                for d in docs_catalog:
                    row = dict(d)
                    row["access_level"] = doc_policies.get(d["doc_id"], "PUBLIC")
                    asset_rows.append(row)
                st.dataframe(pd.DataFrame(asset_rows), width="stretch", hide_index=True)

                p_c1, p_c2, p_c3 = st.columns([2, 1.2, 1])
                sel_doc_id = p_c1.selectbox("选择芯片手册", options=[d["doc_id"] for d in docs_catalog], key="admin_pol_doc")
                cur_lvl = doc_policies.get(sel_doc_id, "PUBLIC")
                sel_lvl = p_c2.radio(
                    "密级策略",
                    options=list(VALID_LEVELS),
                    index=list(VALID_LEVELS).index(cur_lvl),
                    horizontal=True,
                    key="admin_pol_lvl",
                )
                if p_c3.button("保存策略", type="primary", key="admin_pol_save", width="stretch"):
                    if set_doc_policy(sel_doc_id, sel_lvl, policy_path=DOC_POLICY_PATH):
                        st.success(f"已将 `{sel_doc_id}` 更新为 `{sel_lvl}`。")
                        st.rerun()

        with st.container(border=True):
            render_section_header("PDF INGESTION PREVIEW", "新 Datasheet PDF 目录路由预检")
            uploaded_pdf = st.file_uploader("选择 PDF 手册文件（仅做本地结构预检）", type=["pdf"], key="admin_pdf_up")
            if uploaded_pdf is not None:
                pdf_bytes = uploaded_pdf.getvalue()
                with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp_pdf:
                    tmp_pdf.write(pdf_bytes)
                    tmp_path = Path(tmp_pdf.name)
                try:
                    route_info = route_core_spec_pages(tmp_path)
                finally:
                    tmp_path.unlink(missing_ok=True)
                sections = route_info.get("sections") or []
                st.success(f"`{uploaded_pdf.name}` 共 {route_info.get('total_pages', 0)} 页，识别章节 {len(sections)} 条，核心规格页 {route_info.get('core_pages', [])}。")
                if sections:
                    st.dataframe(
                        pd.DataFrame(
                            [{"层级": s.level, "章节标题": s.title, "页码范围": f"P.{s.start_page}-{s.end_page}", "路由分桶": s.bucket} for s in sections[:25]]
                        ),
                        width="stretch",
                        hide_index=True,
                    )
                if DATASHEETS_DIR.exists() and st.button(f"保存至 `{DATASHEETS_DIR.name}/{uploaded_pdf.name}`", key="admin_pdf_save"):
                    (DATASHEETS_DIR / uploaded_pdf.name).write_bytes(pdf_bytes)
                    st.success("已保存。运行 `python scripts/ingest_sql.py` 与 `python scripts/ingest_rag.py` 即可全量写入双库。")

    with tab_lab:
        versions_map = ablation_data.get("versions") or {}
        if versions_map:
            v31_m = versions_map.get("V3.1") or {}
            v1_m = versions_map.get("V1") or {}
            k1, k2, k3, k4 = st.columns(4)
            k1.metric("V3.1 Atomic Faithfulness", f"{v31_m.get('atomic_faithfulness', 0.0) * 100:.1f}%", delta=f"+{(v31_m.get('atomic_faithfulness', 0.0) - v1_m.get('atomic_faithfulness', 0.0)) * 100:.1f} pp vs V1")
            k2.metric("Exact 4/4 全对率", f"{v31_m.get('exact_4of4_rate', 0.0) * 100:.1f}%", delta=f"+{(v31_m.get('exact_4of4_rate', 0.0) - v1_m.get('exact_4of4_rate', 0.0)) * 100:.1f} pp vs V1")
            k3.metric("Abs-Max 混淆率", f"{v31_m.get('abs_max_confusion_rate', 0.0) * 100:.1f}%")
            k4.metric("Verifier 通过率", f"{v31_m.get('verifier_pass_rate', 0.0) * 100:.1f}%")

            ver_order = [v for v in ("V1", "V2", "V3.0", "V3.1") if v in versions_map]
            df_ab = pd.DataFrame(
                [
                    {
                        "版本": v,
                        "Atomic Faithfulness (%)": round(versions_map[v].get("atomic_faithfulness", 0.0) * 100, 1),
                        "Exact 4/4 (%)": round(versions_map[v].get("exact_4of4_rate", 0.0) * 100, 1),
                        "Gold Page Recall (%)": round(versions_map[v].get("gold_page_recall", 0.0) * 100, 1),
                        "Abs-Max 混淆 (%)": round(versions_map[v].get("abs_max_confusion_rate", 0.0) * 100, 1),
                        "P50 延时 (s)": versions_map[v].get("p50_latency_sec", 0.0),
                        "错误总数": sum((versions_map[v].get("error_counts") or {}).values()),
                    }
                    for v in ver_order
                ]
            )
            with st.container(border=True):
                render_section_header("ABLATION BENCHMARK", "20 题 / 80 原子声明 跨模型盲审实测汇总")
                st.dataframe(df_ab, width="stretch", hide_index=True)
                c_l, c_r = st.columns(2)
                with c_l:
                    st.caption("核心准确率演进 (%)")
                    st.bar_chart(df_ab.set_index("版本")[["Atomic Faithfulness (%)", "Exact 4/4 (%)", "Gold Page Recall (%)"]])
                with c_r:
                    st.caption("E1–E8 错误标签收敛")
                    st.dataframe(
                        pd.DataFrame(
                            [
                                {"错误码": f"{ec} ({ed})", **{vn: (versions_map[vn].get("error_counts") or {}).get(ec, 0) for vn in ver_order}}
                                for ec, ed in ERROR_DEFINITIONS.items()
                            ]
                        ),
                        width="stretch",
                        hide_index=True,
                    )

        with st.container(border=True):
            render_section_header("ENGINE SANDBOX", "在线引擎对比实验室（V1 / V2 / V3）")
            engine_choices = ["V3", "V2", "V1"] if chroma_ready else ["V3"]
            lab_ver = st.radio("选择被测引擎", options=engine_choices, format_func=lambda k: ENGINE_LABELS[k], key="admin_lab_ver")
            lab_q = st.text_input("实验室对比测试问题", key="admin_lab_q", placeholder="输入问题对比指定架构版本的输出")
            if st.button("运行对比测试", type="primary", key="admin_lab_run"):
                if not live_ready:
                    st.warning("当前环境缺少本地 `chips.db` 或 API 密钥。")
                elif lab_q.strip():
                    with st.spinner(f"正在调用 {lab_ver} ..."):
                        st.session_state["admin_lab_res"] = query_assistant(
                            lab_q.strip(),
                            db_path=SQLITE_DB_PATH,
                            version=lab_ver,
                            api_key=effective_key,
                            chroma_dir=CHROMA_PERSIST_DIR,
                        )
            if st.session_state.get("admin_lab_res"):
                _render_query_result(st.session_state["admin_lab_res"], show_debug_panels=True, key_prefix="admin_lab_res")

        if presets:
            with st.container(border=True):
                render_section_header("BLIND JUDGE SNAPSHOTS", "5 道真题 V1 / V2 / V3.1 盲审对照快照")
                sel_pq = st.selectbox(
                    "选择真题",
                    options=[p["question_id"] for p in presets],
                    format_func=lambda qid: next((f"{p['question_id']} · {p['category']}" for p in presets if p["question_id"] == qid), qid),
                    key="admin_preset_pick",
                )
                chosen_p = next((p for p in presets if p["question_id"] == sel_pq), None)
                if chosen_p:
                    t3, t2, t1 = st.tabs(["V3.1", "V2", "V1"])
                    for tb, vk in ((t3, "V3"), (t2, "V2"), (t1, "V1")):
                        with tb:
                            r = chosen_p.get("versions", {}).get(vk, {})
                            _render_query_result(
                                {
                                    "version": "V3.1" if vk == "V3" else vk,
                                    "route": vk.lower(),
                                    "answer": r.get("answer", ""),
                                    "sources": r.get("sources", []),
                                    "safety_margin_card": chosen_p.get("safety_margin_card", []) if vk == "V3" else [],
                                    "verifier": {
                                        "passed": r.get("verifier_passed", True),
                                        "claim_verdicts": r.get("claim_verdicts"),
                                        "error_codes": r.get("error_codes"),
                                        "judge_reason": r.get("brief_reason"),
                                    },
                                    "elapsed_sec": r.get("elapsed_sec", 0.0),
                                },
                                show_debug_panels=True,
                                key_prefix=f"admin_p_{sel_pq}_{vk}",
                            )

    with tab_cfg:
        with st.container(border=True):
            render_section_header("SYSTEM CONFIGURATION", "服务端模型配置、密钥托管与安全状态")
            st.markdown(
                f"- **LLM 接口地址**：`{LLM_BASE_URL}`\n"
                f"- **主推理与 SQL 模型**：`{LLM_MODEL}`\n"
                f"- **视觉表格 OCR 模型**：`{OCR_MODEL}`\n"
                f"- **向量与重排模型**：`{EMBEDDING_MODEL}` / `{RERANK_MODEL}`\n"
                f"- **单会话限流窗口**：近 60 秒已发起 **{len(st.session_state.get('rate_limit_ts', []))} / 12** 次请求\n"
                f"- **服务端密钥状态**：{'已就绪（前端零暴露）' if effective_key else '未配置'}"
            )
            key_input = st.text_input(
                "临时覆盖运行时 API Key（仅存服务端会话，绝不暴露给前台）",
                type="password",
                key="admin_key_input",
            )
            if st.button("应用会话密钥", type="primary", key="admin_key_apply"):
                st.session_state["admin_api_key_override"] = key_input.strip()
                st.success("已更新当前管理员会话密钥。")
            st.caption("企业内网 SSO、私有化 vLLM 与 Langfuse 架构规划详见 docs/product_architecture_v4.md。")


def main() -> None:
    st.set_page_config(
        page_title="Chip Datasheet Assistant",
        page_icon="⚡",
        layout="wide",
    )
    inject_apple_css()

    if "user_role" not in st.session_state:
        st.session_state["user_role"] = "guest"
    if "portal_mode" not in st.session_state:
        st.session_state["portal_mode"] = "user"
    if "rate_limit_ts" not in st.session_state:
        st.session_state["rate_limit_ts"] = []

    sample_bundle = load_sample_bundle()
    sqlite_ready = has_ready_sqlite(SQLITE_DB_PATH)
    chroma_ready = has_ready_chroma(CHROMA_PERSIST_DIR)
    docs_catalog = load_documents_catalog(sample_bundle)
    variants_catalog = load_variants_catalog(sample_bundle)
    ablation_data = load_ablation_data(sample_bundle)
    presets = list(sample_bundle.get("demo_qa_presets") or [])

    all_doc_ids = [d["doc_id"] for d in docs_catalog]
    doc_policies = get_doc_policies(all_doc_ids, policy_path=DOC_POLICY_PATH)
    user_role = st.session_state["user_role"]
    allowed_doc_ids = filter_allowed_doc_ids(all_doc_ids, role=user_role, policies=doc_policies)
    visibility = (user_role, tuple(sorted(allowed_doc_ids)))
    if st.session_state.get("user_visibility") != visibility:
        for key in (
            "user_history",
            "user_live_result",
            "user_active_preset",
            "user_qa_input",
            "user_chat_messages",
            "user_pending_prompt",
            "user_feedback_map",
        ):
            st.session_state.pop(key, None)
        st.session_state["user_visibility"] = visibility
    allowed_set = set(allowed_doc_ids)
    visible_variant_cnt = sum(1 for v in variants_catalog if v.get("doc_id") in allowed_set)

    effective_key = resolve_server_api_key()
    live_ready = sqlite_ready and bool(effective_key)
    expected_pwd, is_demo_pwd = get_admin_password(_resolve_secret_admin_password())

    with st.sidebar:
        render_sidebar_brand(
            brand_title="NOVOSENSE AI Studio",
            role_text=ROLE_LABELS.get(user_role, user_role),
            live_text="全栈实时模式" if live_ready else "云端免密演示",
            live_ready=live_ready,
        )

        s1, s2 = st.columns(2)
        s1.metric("授权手册", f"{len(allowed_doc_ids)}/{len(all_doc_ids)}")
        s2.metric("可查料号", f"{visible_variant_cnt}/{len(variants_catalog)}")

        if user_role == "admin":
            mode_pick = st.radio(
                "视图模式",
                options=["user", "admin"],
                format_func=lambda m: "前台工程师工作台" if m == "user" else "管理员后台控制面板",
                index=0 if st.session_state["portal_mode"] == "user" else 1,
                key="sidebar_portal_switch",
            )
            st.session_state["portal_mode"] = mode_pick

        if st.session_state["portal_mode"] == "user" or user_role != "admin":
            if st.button("＋ 新建对话", type="primary", key="sidebar_new_chat_btn", width="stretch"):
                for key in (
                    "user_chat_messages",
                    "user_history",
                    "user_live_result",
                    "user_pending_prompt",
                    "user_active_preset",
                    "user_feedback_map",
                ):
                    st.session_state.pop(key, None)
                st.session_state["user_nav_view"] = "chat"
                st.rerun()

            st.radio(
                "工作台视图",
                options=["chat", "matrix"],
                format_func=lambda v: "💬 智能选型对话" if v == "chat" else "📊 多型号参数矩阵",
                key="user_nav_view",
            )

        with st.expander("账号与权限切换", expanded=(user_role == "guest")):
            if user_role == "guest":
                login_role = st.selectbox(
                    "选择角色",
                    options=["internal_fae", "admin"],
                    format_func=lambda r: "内部 FAE（解锁内部手册）" if r == "internal_fae" else "系统管理员（进入后台）",
                    key="sidebar_login_role",
                )
                pwd_in = st.text_input("登录口令", type="password", key="sidebar_login_pwd")
                if is_demo_pwd:
                    st.caption("演示默认口令：`admin123`")
                if st.button("登录", type="primary", key="sidebar_login_btn", width="stretch"):
                    if verify_login_password(pwd_in, expected_pwd):
                        st.session_state["user_role"] = login_role
                        st.session_state["portal_mode"] = "admin" if login_role == "admin" else "user"
                        st.rerun()
                    else:
                        st.error("口令错误，请重试。")
            else:
                st.caption(f"当前登录身份：`{user_role}`")
                if st.button("退出登录", key="sidebar_logout_btn", width="stretch"):
                    st.session_state["user_role"] = "guest"
                    st.session_state["portal_mode"] = "user"
                    st.rerun()

        st.caption(
            "安全原则：推荐工作条件与绝对极限值物理隔离；结论均附 `[文件名, P.X]` 原件出处。"
        )

    if st.session_state["portal_mode"] == "admin" and user_role == "admin":
        _render_admin_console(
            live_ready=live_ready,
            chroma_ready=chroma_ready,
            sqlite_ready=sqlite_ready,
            effective_key=effective_key,
            docs_catalog=docs_catalog,
            doc_policies=doc_policies,
            ablation_data=ablation_data,
            presets=presets,
        )
    else:
        _render_user_portal(
            user_role=user_role,
            live_ready=live_ready,
            effective_key=effective_key,
            sqlite_ready=sqlite_ready,
            allowed_doc_ids=allowed_doc_ids,
            variants_catalog=variants_catalog,
            sample_bundle=sample_bundle,
            presets=presets,
            active_view=st.session_state.get("user_nav_view", "chat"),
        )


if __name__ == "__main__":
    main()
