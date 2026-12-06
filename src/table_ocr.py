"""qwen-vl-ocr 局部表格识别（带本地缓存）与 4 条确定性跨页/脚注缝合规则。"""

import base64
import hashlib
import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from bs4 import BeautifulSoup
from openai import OpenAI

from src.config import OCR_MODEL, PROCESSED_DIR
from src.pdf_parser import TableCrop

DEFAULT_OCR_CACHE_DIR = PROCESSED_DIR / "ocr_cache"

_NEW_SECTION_HEADING_RE = re.compile(
    r"^\s*\d+(?:\.\d+)*\.?\s+[A-Za-z][^\n]{3,}$",
    re.MULTILINE,
)
_CONTINUED_RE = re.compile(r"\((?:continued|续)\)|continued\b", re.IGNORECASE)
_FOOTNOTE_DEF_RE = re.compile(
    r"(?:^|\n)\s*(?:\((\d+)\)|\[(\d+)\]|Note\s*(\d+)\s*[:.]|([①②③④⑤⑥⑦⑧⑨⑩]))\s*(.+?)(?=(?:\n\s*(?:\(\d+\)|\[\d+\]|Note\s*\d+\s*[:.]|[①②③④⑤⑥⑦⑧⑨⑩]))|\Z)",
    re.DOTALL | re.IGNORECASE,
)
_DEFAULT_COND_RE = re.compile(
    r"(\([^()\n]*(?:unless\s+otherwise\s+noted|VDD|Ta\s*=|TA\s*=)[^()\n]*\)|unless\s+otherwise\s+noted[^\n]*)",
    re.IGNORECASE,
)
_MARKER_RE = re.compile(r"\((\d+)\)|\[(\d+)\]|([①②③④⑤⑥⑦⑧⑨⑩])")

_CIRCLED_TO_NUM = {
    "①": "1",
    "②": "2",
    "③": "3",
    "④": "4",
    "⑤": "5",
    "⑥": "6",
    "⑦": "7",
    "⑧": "8",
    "⑨": "9",
    "⑩": "10",
}

_HEADER_KEYWORDS = (
    "parameter",
    "parameters",
    "symbol",
    "min",
    "typ",
    "max",
    "unit",
    "pin no",
    "pin name",
    "description",
    "function",
)


@dataclass
class OcrTableResult:
    """单块裁剪表格的 OCR 识别结果。"""

    crop_id: str
    source_file: str
    page_number: int
    table_index: int
    section_title: str
    section_bucket: str
    bbox_rel: Tuple[float, float, float, float]
    lead_in_text: str
    footnote_text: str
    raw_html: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    from_cache: bool = False
    elapsed_sec: float = 0.0


@dataclass
class LogicalTable:
    """经过跨页拼接、分组横栏状态机、脚注与全局工况绑定的逻辑整表。"""

    table_id: str
    source_file: str
    pages: List[int]
    section_title: str
    section_bucket: str
    stitched: bool
    default_test_conditions: str
    headers: List[str]
    rows: List[Dict[str, Any]]
    footnotes_map: Dict[str, str]
    html_fragments: List[str] = field(default_factory=list)


def _strip_code_fences(text: str) -> str:
    cleaned = text.strip()
    cleaned = re.sub(r"^```(?:html)?\s*", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    return cleaned.strip()


def ocr_table_crop(
    client: OpenAI,
    crop: TableCrop,
    cache_dir: Path = DEFAULT_OCR_CACHE_DIR,
    model: str = OCR_MODEL,
) -> OcrTableResult:
    """调用 qwen-vl-ocr 将单张表格 PNG 转为 HTML <table>，并做本地缓存。"""
    cache_dir = Path(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    img_hash = hashlib.sha256(crop.png_bytes).hexdigest()[:16]
    cache_file = cache_dir / f"{crop.crop_id}_{img_hash}.json"
    existing = next(cache_dir.glob(f"*_{img_hash}.json"), None)

    if existing is not None:
        cached = json.loads(existing.read_text(encoding="utf-8"))
        return OcrTableResult(
            crop_id=crop.crop_id,
            source_file=crop.source_file,
            page_number=crop.page_number,
            table_index=crop.table_index,
            section_title=crop.section_title,
            section_bucket=crop.section_bucket,
            bbox_rel=crop.bbox_rel,
            lead_in_text=crop.lead_in_text,
            footnote_text=crop.footnote_text,
            raw_html=cached["raw_html"],
            prompt_tokens=0,
            completion_tokens=0,
            from_cache=True,
            elapsed_sec=0.0,
        )

    b64 = base64.b64encode(crop.png_bytes).decode("ascii")
    data_url = f"data:image/png;base64,{b64}"

    t0 = time.perf_counter()
    last_err: Optional[Exception] = None
    resp = None
    for attempt in range(3):
        try:
            resp = client.chat.completions.create(
                model=model,
                max_tokens=4096,
                messages=[
                    {
                        "role": "user",
                        "content": [
                            {"type": "image_url", "image_url": {"url": data_url}},
                            {
                                "type": "text",
                                "text": (
                                    "请精确识别图中的半导体芯片规格表格，严格使用标准 HTML "
                                    "<table>、<thead>、<tbody>、<tr>、<th>、<td> 标签输出完整表格，"
                                    "务必完整保留跨行/跨列单元格（rowspan/colspan）以及单位、上标脚注编号"
                                    "（如 (1)、(2)）。不要输出多余解释文字。"
                                ),
                            },
                        ],
                    }
                ],
            )
            break
        except Exception as exc:
            last_err = exc
            print(f"[WARN] OCR 重试 {attempt + 1}/3 ({crop.crop_id}): {exc}", flush=True)
            time.sleep(1.5 * (attempt + 1))

    if resp is None:
        raise RuntimeError(f"qwen-vl-ocr 调用失败 ({crop.crop_id}): {last_err}")

    elapsed = time.perf_counter() - t0
    print(f"  [OCR] {crop.crop_id} ({elapsed:.1f}s)", flush=True)
    raw_html = _strip_code_fences(resp.choices[0].message.content or "")
    usage = resp.usage
    prompt_tokens = int(usage.prompt_tokens) if usage else 0
    completion_tokens = int(usage.completion_tokens) if usage else 0

    cache_file.write_text(
        json.dumps(
            {
                "crop_id": crop.crop_id,
                "model": model,
                "raw_html": raw_html,
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    return OcrTableResult(
        crop_id=crop.crop_id,
        source_file=crop.source_file,
        page_number=crop.page_number,
        table_index=crop.table_index,
        section_title=crop.section_title,
        section_bucket=crop.section_bucket,
        bbox_rel=crop.bbox_rel,
        lead_in_text=crop.lead_in_text,
        footnote_text=crop.footnote_text,
        raw_html=raw_html,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        from_cache=False,
        elapsed_sec=elapsed,
    )


def _x_overlap_ratio(a: Tuple[float, float, float, float], b: Tuple[float, float, float, float]) -> float:
    x0 = max(a[0], b[0])
    x1 = min(a[2], b[2])
    if x1 <= x0:
        return 0.0
    inter = x1 - x0
    min_w = max(1e-6, min(a[2] - a[0], b[2] - b[0]))
    return inter / min_w


def _has_new_section_heading(lead_in_text: str) -> bool:
    """判断表前导文本中是否包含独立的新编号章节标题（避免误拼不同章节表格）。"""
    for line in lead_in_text.splitlines():
        if _NEW_SECTION_HEADING_RE.match(line) and not _CONTINUED_RE.search(line):
            return True
    return False


def _should_stitch_continuation(prev_item: OcrTableResult, curr_item: OcrTableResult) -> bool:
    """规则 1：判定 curr_item 是否为 prev_item 的跨页续表。"""
    if curr_item.source_file != prev_item.source_file:
        return False
    if curr_item.page_number != prev_item.page_number + 1 or curr_item.table_index != 1:
        return False
    if prev_item.bbox_rel[3] < 0.72:
        return False
    if curr_item.bbox_rel[1] > 0.30:
        return False
    if _CONTINUED_RE.search(curr_item.lead_in_text):
        return True
    if _has_new_section_heading(curr_item.lead_in_text):
        return False
    return _x_overlap_ratio(prev_item.bbox_rel, curr_item.bbox_rel) >= 0.75


def _expand_html_table_to_grid(html_text: str) -> Tuple[List[List[str]], List[bool]]:
    """
    将 HTML <table> 展开为二维网格，并记录每一行是否跨越了全列（用于识别分组横栏）。
    返回: (grid_rows, is_full_width_banner_flags)
    """
    soup = BeautifulSoup(html_text, "lxml")
    table = soup.find("table")
    if table is None:
        return [], []

    tr_list = table.find_all("tr")
    grid: List[List[Optional[str]]] = []
    full_span_flags: List[bool] = []

    for r_idx, tr in enumerate(tr_list):
        while len(grid) <= r_idx:
            grid.append([])
        cells = tr.find_all(["th", "td"])
        # 记录单单元格覆盖 >=3 列的行（典型子分组横栏特征）
        single_banner = (
            len(cells) == 1
            and int(cells[0].get("colspan", 1) or 1) >= 3
        )
        full_span_flags.append(single_banner)

        c_idx = 0
        for cell in cells:
            while c_idx < len(grid[r_idx]) and grid[r_idx][c_idx] is not None:
                c_idx += 1
            rowspan = max(1, int(cell.get("rowspan", 1) or 1))
            colspan = max(1, int(cell.get("colspan", 1) or 1))
            text = re.sub(r"\s+", " ", cell.get_text(" ", strip=True)).strip()

            for dr in range(rowspan):
                while len(grid) <= r_idx + dr:
                    grid.append([])
                row_ref = grid[r_idx + dr]
                while len(row_ref) < c_idx + colspan:
                    row_ref.append(None)
                for dc in range(colspan):
                    # 跨行合并的单元格仅在首列保留值或均填入以便行级完整读取
                    row_ref[c_idx + dc] = text
            c_idx += colspan

    max_cols = max((len(r) for r in grid), default=0)
    normalized: List[List[str]] = []
    for r in grid:
        padded = [(c if c is not None else "") for c in r] + [""] * (max_cols - len(r))
        normalized.append(padded)
    return normalized, full_span_flags


def _is_header_row(row: List[str]) -> bool:
    joined = " ".join(cell.lower() for cell in row if cell)
    if not joined:
        return False
    hits = sum(1 for kw in _HEADER_KEYWORDS if kw in joined)
    return hits >= 2


def _is_sub_header_banner(row: List[str], is_colspan_banner: bool) -> Optional[str]:
    """规则 2：识别全宽分组横栏（如 'NSI822x-DSPR' 或 'VDD1 = VDD2 = 5 V'），避免误判负载/公式单元格。"""
    non_empty = [c.strip() for c in row if c.strip()]
    if not non_empty:
        return None
    candidate = non_empty[0]
    # 排除典型负载注释或公式残片（如 'C=L=15pF'、'V VDD +0.3'、纯数字单位）
    if re.match(r"^(?:C\s*=\s*L|V\s*VDD|[\d\.\+\-±])", candidate, re.IGNORECASE):
        return None
    if is_colspan_banner:
        return candidate
    # 展开 colspan 后如果整行只有唯一文本值且包含常见分组词，才判定为横栏
    unique_vals = list(dict.fromkeys(non_empty))
    if (
        len(unique_vals) == 1
        and len(row) >= 3
        and not _is_header_row(row)
        and re.search(
            r"(?:NSI|NSM|SOP|SOW|LGA|Supply|Side|Input|Output|Characteristics|Safety|Only|VDD|VCC|Ta\s*=)",
            candidate,
            re.IGNORECASE,
        )
    ):
        return candidate
    return None


def _parse_footnotes(footnote_text: str) -> Dict[str, str]:
    """规则 3：从表底文本解析编号脚注映射表。"""
    notes: Dict[str, str] = {}
    if not footnote_text.strip():
        return notes
    for m in _FOOTNOTE_DEF_RE.finditer(footnote_text):
        num = m.group(1) or m.group(2) or m.group(3)
        if not num and m.group(4):
            num = _CIRCLED_TO_NUM.get(m.group(4), m.group(4))
        body = re.sub(r"\s+", " ", m.group(5)).strip()
        if num and body:
            notes[num] = body
    return notes


def _extract_default_conditions(lead_in_text: str) -> str:
    """规则 4：提取表上方紧邻的全局测试前提句。"""
    if not lead_in_text.strip():
        return ""
    matches = [re.sub(r"\s+", " ", m.group(1)).strip() for m in _DEFAULT_COND_RE.finditer(lead_in_text)]
    if matches:
        return " | ".join(dict.fromkeys(matches))
    return ""


def _match_row_footnotes(row: List[str], footnotes_map: Dict[str, str]) -> List[str]:
    if not footnotes_map:
        return []
    joined = " ".join(row)
    matched: List[str] = []
    for m in _MARKER_RE.finditer(joined):
        num = m.group(1) or m.group(2)
        if not num and m.group(3):
            num = _CIRCLED_TO_NUM.get(m.group(3), m.group(3))
        if num and num in footnotes_map:
            entry = f"({num}) {footnotes_map[num]}"
            if entry not in matched:
                matched.append(entry)
    return matched


def stitch_logical_tables(ocr_items: List[OcrTableResult]) -> List[LogicalTable]:
    """执行 4 条确定性缝合与绑定规则，把页内表碎片组合成完整逻辑整表。"""
    if not ocr_items:
        return []

    ordered = sorted(ocr_items, key=lambda x: (x.source_file, x.page_number, x.table_index))

    # 分组为逻辑表链
    groups: List[List[OcrTableResult]] = []
    for item in ordered:
        if groups and _should_stitch_continuation(groups[-1][-1], item):
            groups[-1].append(item)
        else:
            groups.append([item])

    logical_tables: List[LogicalTable] = []
    for g_idx, group in enumerate(groups, start=1):
        first = group[0]
        pages = [it.page_number for it in group]
        stitched = len(group) > 1

        # 合并所有片段的脚注与默认测试工况
        merged_footnotes: Dict[str, str] = {}
        conds: List[str] = []
        for it in group:
            merged_footnotes.update(_parse_footnotes(it.footnote_text))
            c = _extract_default_conditions(it.lead_in_text)
            if c and c not in conds:
                conds.append(c)
        default_conditions = " | ".join(conds)

        headers: List[str] = []
        structured_rows: List[Dict[str, Any]] = []
        active_sub_header: str = ""
        html_fragments: List[str] = []

        for frag_idx, it in enumerate(group):
            html_fragments.append(it.raw_html)
            grid, banner_flags = _expand_html_table_to_grid(it.raw_html)
            if not grid:
                continue

            for r_idx, row in enumerate(grid):
                if not any(cell.strip() for cell in row):
                    continue

                # 第一段捕获主表头；续表若重复出现相同表头则去重跳过
                if not headers and r_idx == 0 and _is_header_row(row):
                    headers = [c or f"Col{i+1}" for i, c in enumerate(row)]
                    continue
                if frag_idx > 0 and headers and row[: len(headers)] == headers:
                    continue
                if frag_idx > 0 and _is_header_row(row):
                    continue

                banner = _is_sub_header_banner(row, banner_flags[r_idx] if r_idx < len(banner_flags) else False)
                if banner:
                    active_sub_header = banner
                    continue

                if not headers:
                    headers = [f"Col{i+1}" for i in range(len(row))]

                row_dict = {
                    headers[i] if i < len(headers) else f"Col{i+1}": row[i]
                    for i in range(len(row))
                }
                row_notes = _match_row_footnotes(row, merged_footnotes)

                structured_rows.append(
                    {
                        "page": it.page_number,
                        "sub_header": active_sub_header,
                        "cells": row_dict,
                        "footnotes": row_notes,
                    }
                )

        if structured_rows:
            logical_tables.append(
                LogicalTable(
                    table_id=f"{Path(first.source_file).stem}_L{g_idx:02d}_p{'-'.join(map(str, pages))}",
                    source_file=first.source_file,
                    pages=pages,
                    section_title=first.section_title,
                    section_bucket=first.section_bucket,
                    stitched=stitched,
                    default_test_conditions=default_conditions,
                    headers=headers,
                    rows=structured_rows,
                    footnotes_map=merged_footnotes,
                    html_fragments=html_fragments,
                )
            )

    return logical_tables


def export_tables_preview(
    logical_tables: List[LogicalTable],
    json_path: Path,
    html_path: Path,
) -> None:
    """导出结构化 JSON 与浏览器可直接查看的 HTML 预览报告。"""
    json_path.parent.mkdir(parents=True, exist_ok=True)
    html_path.parent.mkdir(parents=True, exist_ok=True)

    serializable = [
        {
            "table_id": lt.table_id,
            "source_file": lt.source_file,
            "pages": lt.pages,
            "section_title": lt.section_title,
            "section_bucket": lt.section_bucket,
            "stitched": lt.stitched,
            "default_test_conditions": lt.default_test_conditions,
            "headers": lt.headers,
            "footnotes_map": lt.footnotes_map,
            "rows": lt.rows,
        }
        for lt in logical_tables
    ]
    json_path.write_text(json.dumps(serializable, ensure_ascii=False, indent=2), encoding="utf-8")

    sections_html: List[str] = []
    for lt in logical_tables:
        badge = "<span class='badge'>跨页已缝合</span>" if lt.stitched else ""
        cond_html = f"<div class='meta'><b>全局工况：</b>{lt.default_test_conditions}</div>" if lt.default_test_conditions else ""
        notes_html = (
            "<div class='meta'><b>表底脚注：</b>"
            + " ; ".join(f"({k}) {v}" for k, v in lt.footnotes_map.items())
            + "</div>"
            if lt.footnotes_map
            else ""
        )
        cols = lt.headers + ["页码", "分组横栏(active_sub_header)", "绑定脚注"]
        thead = "<tr>" + "".join(f"<th>{c}</th>" for c in cols) + "</tr>"
        tbody_rows = []
        for r in lt.rows:
            vals = [r["cells"].get(h, "") for h in lt.headers]
            vals.extend([str(r["page"]), r["sub_header"], " | ".join(r["footnotes"])])
            tbody_rows.append("<tr>" + "".join(f"<td>{v}</td>" for v in vals) + "</tr>")

        sections_html.append(
            f"""
            <section class="card">
              <h3>{lt.table_id} · {lt.section_title} [{lt.section_bucket}] {badge}</h3>
              <div class="meta"><b>页码：</b>{lt.pages} ｜ <b>数据行数：</b>{len(lt.rows)}</div>
              {cond_html}
              {notes_html}
              <div class="tbl-wrap">
                <table><thead>{thead}</thead><tbody>{''.join(tbody_rows)}</tbody></table>
              </div>
            </section>
            """
        )

    page_html = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8" />
  <title>逻辑表缝合预览 - {logical_tables[0].source_file if logical_tables else ''}</title>
  <style>
    body {{ font-family: "Microsoft YaHei", sans-serif; margin: 20px; background: #f8fafc; color: #1e293b; }}
    .card {{ background: #fff; border: 1px solid #cbd5e1; border-radius: 6px; padding: 14px 18px; margin-bottom: 18px; }}
    .badge {{ background: #1d4ed8; color: #fff; font-size: 12px; padding: 2px 7px; border-radius: 4px; margin-left: 8px; }}
    .meta {{ font-size: 13px; color: #475569; margin: 4px 0; }}
    .tbl-wrap {{ overflow-x: auto; margin-top: 10px; }}
    table {{ border-collapse: collapse; width: 100%; font-size: 12px; }}
    th, td {{ border: 1px solid #cbd5e1; padding: 5px 7px; text-align: left; vertical-align: top; }}
    th {{ background: #eef2ff; color: #1e3a8a; }}
  </style>
</head>
<body>
  <h2>逻辑表格缝合与上下文绑定预览（共 {len(logical_tables)} 张逻辑表）</h2>
  {''.join(sections_html)}
</body>
</html>
"""
    html_path.write_text(page_html, encoding="utf-8")
