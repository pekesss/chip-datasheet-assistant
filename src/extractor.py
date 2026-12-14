"""基于原始 HTML 表格与结构化 JSON Schema 的芯片参数、变体与引脚抽取器。"""

import hashlib
import json
import re
import time
from copy import deepcopy
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from bs4 import BeautifulSoup
from openai import OpenAI
from pydantic import ValidationError

from src.config import LLM_BASE_URL, LLM_MODEL, PROCESSED_DIR
from src.current_tables import read_supply_current_table, read_switching_table
from src.regulatory_tables import read_regulatory_matrix
from src.schemas import (
    DocumentMeta,
    PartVariant,
    PinDefinition,
    SpecCategory,
    SpecParameter,
)
from src.table_ocr import LogicalTable
from src.unit_normalizer import normalize_spec_values

DEFAULT_EXTRACT_CACHE_DIR = PROCESSED_DIR / "extract_cache"

_VALID_SPEC_CATEGORIES = {
    "ABSOLUTE_MAX_RATING",
    "RECOMMENDED_OPERATING",
    "ELECTRICAL_CHAR",
    "SWITCHING_CHAR",
    "INSULATION_SAFETY",
    "THERMAL_INFO",
}

_VALID_SCOPE_LEVELS = {"FAMILY", "SUB_MODEL", "PACKAGE", "MPN"}


def _to_float_or_none(val: Any) -> Optional[float]:
    if val is None or val == "" or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        return float(val)
    s = str(val).strip().replace(",", "")
    if re.search(r"\d\s*[*+/]\s*[A-Za-z_]", s) or re.search(r"[A-Za-z_]\w*\s*[-+*/]", s):
        return None
    # 剔除正负号外的常见前缀 ±（若为 ±200 取数值 200.0 或保留首数）
    m = re.search(r"[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?", s)
    if m:
        try:
            return float(m.group(0))
        except ValueError:
            return None
    return None


_HEADER_HINT_RE = re.compile(
    r"(^table\s+\d|pin\s*no|pin\s*name|parameter|parameters|symbol|min|typ|max|unit|description|function|condition|test\s*condition|\b(?:lga|sow|sop|soic|qfn|dfn)\s*-?\d+)",
    re.IGNORECASE,
)


def _extract_tr_elements(raw_html: str) -> List[Any]:
    soup = BeautifulSoup(raw_html or "", "lxml")
    return soup.find_all("tr")


def _is_header_tr(tr: Any, idx: int) -> bool:
    if tr.find_parent("thead") is not None:
        return True
    if tr.find_all("th") and idx <= 2:
        return True
    if idx <= 2 and _HEADER_HINT_RE.search(tr.get_text(" ", strip=True)):
        return True
    return False


def _is_group_banner_tr(tr: Any) -> bool:
    cells = tr.find_all(["td", "th"], recursive=False)
    if len(cells) != 1:
        return False
    text = cells[0].get_text(" ", strip=True)
    if not text:
        return False
    colspan = int(cells[0].get("colspan") or 1)
    return colspan >= 3 or len(cells) == 1


def _expand_rowspans(trs):
    """Materialize cells while their originating rows are still present."""
    active = {}
    for row_no, tr in enumerate(trs):
        cells = tr.find_all(["td", "th"], recursive=False)
        tr.clear()
        col = 0
        for cell in cells:
            while col in active:
                template, last_row, width = active[col]
                tr.append(deepcopy(template))
                if row_no == last_row:
                    del active[col]
                col += width
            width = max(1, int(cell.get("colspan") or 1))
            height = max(1, int(cell.attrs.pop("rowspan", 1)))
            if height > 1:
                active[col] = (deepcopy(cell), row_no + height - 1, width)
            tr.append(cell)
            col += width
        while col in active:
            template, last_row, width = active[col]
            tr.append(deepcopy(template))
            if row_no == last_row:
                del active[col]
            col += width


def _is_repeated_header_tr(tr: Any, header_texts: List[str]) -> bool:
    txt = tr.get_text(" ", strip=True)
    return bool(txt and txt in header_texts)


def split_html_fragments_into_chunks(
    html_fragments: List[str], max_rows: int = 10, pages: Optional[List[int]] = None
) -> List[str]:
    """
    将原始 HTML 表格片段按行分块，避免超长表超出单次 max_tokens 引发 JSON 截断。

    - 0 行或仅表头无有效数据行的空表返回 []；
    - 总行数 <= 14 的小表保持原样返回单块；
    - 大表拆分为多块时每块继承主表头与最近生效的分组横栏（banner）。
    """
    parsed_fragments = [_extract_tr_elements(frag) for frag in html_fragments]
    all_trs = [tr for trs in parsed_fragments for tr in trs]
    if not all_trs:
        return []

    first_trs = next((trs for trs in parsed_fragments if trs), [])
    first_headers: List[Any] = []
    for idx, tr in enumerate(first_trs):
        if _is_header_tr(tr, idx):
            first_headers.append(tr)
        else:
            break
    if not first_headers and first_trs:
        first_headers = [first_trs[0]]
    header_texts = [tr.get_text(" ", strip=True) for tr in first_headers if tr.get_text(" ", strip=True)]

    non_header_count = 0
    for trs in parsed_fragments:
        for idx, tr in enumerate(trs):
            if _is_header_tr(tr, idx) or _is_repeated_header_tr(tr, header_texts):
                continue
            if tr.get_text(" ", strip=True):
                non_header_count += 1
    if non_header_count == 0:
        return []

    if len(all_trs) <= 14 and not (pages and len(set(pages)) > 1):
        return ["\n".join(html_fragments)]

    for trs in parsed_fragments:
        _expand_rowspans(trs)

    header_html = "\n".join(str(tr) for tr in first_headers)
    body_items: List[Tuple[str, bool, Optional[int]]] = []
    for frag_idx, trs in enumerate(parsed_fragments):
        for idx, tr in enumerate(trs):
            if frag_idx == 0 and tr in first_headers:
                continue
            if frag_idx > 0 and (_is_repeated_header_tr(tr, header_texts) or tr.find_parent("thead") is not None):
                continue
            if not tr.get_text(" ", strip=True):
                continue
            body_items.append((str(tr), _is_group_banner_tr(tr), pages[frag_idx] if pages else None))

    if not body_items:
        return []

    chunks: List[str] = []
    curr_rows: List[str] = []
    active_banner: Optional[str] = None
    chunk_page = None

    def finish_chunk():
        page_attr = f' data-source-page="{chunk_page}"' if chunk_page is not None else ""
        chunks.append(f"<table{page_attr}>\n{header_html}\n" + "\n".join(curr_rows) + "\n</table>")

    for row_html, is_banner, page in body_items:
        if curr_rows and (len(curr_rows) >= max_rows or page != chunk_page):
            finish_chunk()
            curr_rows = []
        if not curr_rows:
            chunk_page = page
            if active_banner and not is_banner:
                curr_rows.append(active_banner)
        if is_banner:
            active_banner = row_html
        curr_rows.append(row_html)

    if curr_rows:
        finish_chunk()
    return chunks


def _parse_html_grid(chunk_html: str) -> List[Tuple[List[str], int, bool, bool]]:
    """
    将 HTML 表格解析为展开 colspan/rowspan 后的逻辑行列表：
    返回 [(cells_text, raw_cell_count, is_header_hint, is_banner), ...]
    """
    soup = BeautifulSoup(chunk_html or "", "lxml")
    trs = soup.find_all("tr")
    if not trs:
        return []

    raw_rows: List[Tuple[int, List[Tuple[str, int, int]], bool]] = []
    max_cols = 0
    for idx, tr in enumerate(trs):
        cells = tr.find_all(["td", "th"], recursive=False)
        parsed_cells: List[Tuple[str, int, int]] = []
        col_sum = 0
        for cell in cells:
            txt = re.sub(r"\s+", " ", cell.get_text(" ", strip=True)).strip()
            try:
                cs = max(1, int(cell.get("colspan") or 1))
            except (TypeError, ValueError):
                cs = 1
            try:
                rs = max(1, int(cell.get("rowspan") or 1))
            except (TypeError, ValueError):
                rs = 1
            parsed_cells.append((txt, cs, rs))
            col_sum += cs
        max_cols = max(max_cols, col_sum)
        raw_rows.append((idx, parsed_cells, _is_header_tr(tr, idx)))

    if max_cols == 0:
        return []

    occupied: Dict[Tuple[int, int], str] = {}
    grid_rows: List[Tuple[List[str], int, bool, bool]] = []

    for r_idx, (orig_idx, parsed_cells, is_hdr) in enumerate(raw_rows):
        row_vals: List[str] = []
        c_ptr = 0
        for txt, cs, rs in parsed_cells:
            while (r_idx, c_ptr) in occupied:
                row_vals.append(occupied[(r_idx, c_ptr)])
                c_ptr += 1
            for dc in range(cs):
                col_pos = c_ptr + dc
                if dc == 0:
                    row_vals.append(txt)
                else:
                    # 非首格记录同值以便跨封装列如 <td colspan="3">32</td> 显式映射
                    row_vals.append(txt)
                for dr in range(1, rs):
                    occupied[(r_idx + dr, col_pos)] = txt
            c_ptr += cs
        while (r_idx, c_ptr) in occupied:
            row_vals.append(occupied[(r_idx, c_ptr)])
            c_ptr += 1

        is_single_cell = len(parsed_cells) == 1
        non_empty_unique = {v for v in row_vals if v}
        is_banner = bool(is_single_cell and non_empty_unique)
        grid_rows.append((row_vals, len(parsed_cells), is_hdr, is_banner))

    return grid_rows


def render_aligned_table_text(chunk_html: str) -> str:
    """
    将 HTML 表格转为确定性「列名=值」行视图，消除 LLM 数 <td> 下标时的列错位与漏列。
    """
    grid_rows = _parse_html_grid(chunk_html)
    if not grid_rows:
        return ""

    # 识别顶部连续表头（排除单格表标题行）
    header_rows: List[List[str]] = []
    data_start_idx = 0
    for r_idx, (vals, raw_cnt, is_hdr, is_banner) in enumerate(grid_rows):
        if r_idx <= 3 and (is_hdr or is_banner):
            if not is_banner and raw_cnt >= 2:
                header_rows.append(vals)
            data_start_idx = r_idx + 1
        else:
            break

    data_rows = grid_rows[data_start_idx:]
    target_cols = max([len(r[0]) for r in data_rows] + [len(h) for h in header_rows] + [0])
    if target_cols == 0:
        return ""

    col_names: List[str] = [f"Col{i + 1}" for i in range(target_cols)]
    if header_rows:
        last_h = header_rows[-1]
        if len(last_h) >= target_cols:
            col_names = [h or f"Col{i + 1}" for i, h in enumerate(last_h[:target_cols])]
        elif len(header_rows) >= 2:
            prev_h = header_rows[-2]
            if len(prev_h) >= target_cols:
                # 上行全宽已命名各子型号/封装列（如 NSI8220W | NSI8221W | NSI8222W | SYMBOL | FUNCTION），下行仅重复 "PIN NO."
                col_names = [
                    (
                        f"{prev_h[i]} ({last_h[i]})"
                        if i < len(last_h) and last_h[i] and last_h[i].upper() not in prev_h[i].upper()
                        else (prev_h[i] or f"Col{i + 1}")
                    )
                    for i in range(target_cols)
                ]
            else:
                rem = target_cols - len(last_h)
                if rem > 0 and len(prev_h) >= rem:
                    combined = list(last_h) + list(prev_h[-rem:])
                    col_names = [h or f"Col{i + 1}" for i, h in enumerate(combined[:target_cols])]
                else:
                    col_names = [
                        (last_h[i] if i < len(last_h) and last_h[i] else f"Col{i + 1}")
                        for i in range(target_cols)
                    ]
        else:
            col_names = [
                (last_h[i] if i < len(last_h) and last_h[i] else f"Col{i + 1}")
                for i in range(target_cols)
            ]

    lines: List[str] = [f"Columns ({target_cols}): " + " | ".join(col_names)]
    row_seq = 0
    for r_idx, (vals, raw_cnt, _, is_banner) in enumerate(grid_rows):
        if r_idx < data_start_idx:
            if is_banner:
                title_txt = next((v for v in vals if v), "")
                if title_txt:
                    lines.append(f"[HeaderTitle] {title_txt}")
            continue
        if is_banner:
            banner_txt = next((v for v in vals if v), "")
            if banner_txt:
                lines.append(f"=== 分组: {banner_txt} ===")
            continue
        row_seq += 1
        pairs: List[str] = []
        for i in range(max(len(vals), target_cols)):
            cname = col_names[i] if i < len(col_names) else f"Col{i + 1}"
            cval = vals[i] if i < len(vals) and vals[i] != "" else "(empty)"
            pairs.append(f"[{cname}={cval}]")
        lines.append(f"Row {row_seq}: " + " | ".join(pairs))

    return "\n".join(lines)


def expand_scope_values(scope_level: str, scope_value: str) -> List[str]:
    """
    标准化并展开合并封装取值（如 'LGA 13' -> ['LGA13']，'SOW16/14' -> ['SOW16', 'SOW14']）。
    """
    val = (scope_value or "").strip()
    if not val:
        return ["ALL"] if scope_level == "FAMILY" else []
    if scope_level != "PACKAGE":
        return [val]

    cleaned = re.sub(r"([A-Za-z]+)\s+(\d+)", r"\1\2", val)
    cleaned = re.sub(r"\s*([/&,+])\s*", r"\1", cleaned)
    parts = [p.strip() for p in re.split(r"[/&,+]|(?:\band\b)", cleaned) if p.strip()]
    if not parts:
        return [cleaned.replace(" ", "")]

    expanded: List[str] = []
    last_alpha_prefix = ""
    for part in parts:
        p = re.sub(r"\s+", "", part)
        m_full = re.match(r"^([A-Za-z]+)(\d+.*)$", p)
        if m_full:
            last_alpha_prefix = m_full.group(1).upper()
            norm_p = last_alpha_prefix + m_full.group(2).upper()
            if norm_p not in expanded:
                expanded.append(norm_p)
        elif p.isdigit() and last_alpha_prefix:
            norm_p = f"{last_alpha_prefix}{p}"
            if norm_p not in expanded:
                expanded.append(norm_p)
        else:
            if p not in expanded:
                expanded.append(p)
    return expanded or [cleaned.replace(" ", "")]


def _call_llm_json(
    client: OpenAI,
    system_prompt: str,
    user_prompt: str,
    cache_key: str,
    cache_dir: Path = DEFAULT_EXTRACT_CACHE_DIR,
    model: str = LLM_MODEL,
) -> Tuple[Dict[str, Any], int, int, bool]:
    """调用大模型返回合法 JSON 对象，支持本地缓存、截断校验与 3 次重试。"""
    cache_dir = Path(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_file = cache_dir / f"{cache_key}.json"
    if cache_file.exists():
        cached = json.loads(cache_file.read_text(encoding="utf-8"))
        return cached["data"], 0, 0, True

    extra_kwargs: Dict[str, Any] = {}
    if "dashscope" in LLM_BASE_URL.lower():
        extra_kwargs["extra_body"] = {"enable_thinking": False}

    last_err: Optional[Exception] = None
    for attempt in range(3):
        try:
            resp = client.chat.completions.create(
                model=model,
                temperature=0,
                max_tokens=4096,
                response_format={"type": "json_object"},
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                **extra_kwargs,
            )
            choice = resp.choices[0]
            if getattr(choice, "finish_reason", None) == "length":
                raise ValueError("LLM 输出因达到 max_tokens=4096 被截断")
            raw = (choice.message.content or "").strip()
            data = json.loads(raw)
            usage = resp.usage
            pt = int(usage.prompt_tokens) if usage else 0
            ct = int(usage.completion_tokens) if usage else 0
            cache_file.write_text(
                json.dumps(
                    {"model": model, "data": data, "prompt_tokens": pt, "completion_tokens": ct},
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )
            return data, pt, ct, False
        except Exception as exc:
            last_err = exc
            print(
                f"[WARN] LLM JSON 重试 {attempt + 1}/3 ({cache_key}): {exc}",
                flush=True,
            )
            time.sleep(1.5 * (attempt + 1))

    raise RuntimeError(f"LLM JSON 抽取失败 ({cache_key}): {last_err}")


def extract_document_and_variants(
    client: OpenAI,
    doc_id: str,
    doc_sha256: str,
    total_pages: int,
    page1_text: str,
    ordering_context: str,
    cache_dir: Path = DEFAULT_EXTRACT_CACHE_DIR,
) -> Tuple[DocumentMeta, List[PartVariant], int, int, bool]:
    """从首页概览与 Ordering Information 中抽取文档元数据及全部可订购变体。"""
    system_prompt = (
        "你是半导体芯片规格书（Datasheet）结构化解析专家。"
        "请严格依据提供的首页信息与 Ordering Information 原文，输出一个合法 JSON 对象，格式如下：\n"
        "{\n"
        '  "document": {\n'
        '    "vendor": "NOVOSENSE",\n'
        '    "family_name": "如 NSI822x 或 NSI6602",\n'
        '    "category": "如 Digital Isolator / Isolated Gate Driver / Current Sensor / Isolated Amplifier / Isolated CAN Transceiver",\n'
        '    "revision": "如 Rev 2.0 或 1.8"\n'
        "  },\n"
        '  "variants": [\n'
        "    {\n"
        '      "mpn": "完整可订购料号，如 NSI8220W0-DSPR",\n'
        '      "sub_model": "子型号，如 NSI8220 或 NSI6602B",\n'
        '      "package_code": "标准化封装名，如 SOP8 / SOW8 / SOP16 / SOW16 / SOW14 / LGA13 / DSWVR",\n'
        '      "channel_config": "通道配置，如 2/0 或 1/1 或 Dual-Ch，未知填 null",\n'
        '      "default_output": "High / Low，未知填 null",\n'
        '      "isolation_grade": "如 5kVrms / 3.75kVrms / 3kVrms / 5.7kVrms / 2.5kVrms，未知填 null",\n'
        '      "auto_grade": "AEC-Q100 或 Industrial，未知填 null"\n'
        "    }\n"
        "  ]\n"
        "}\n"
        "注意：必须逐条列出 Ordering Information 表中的每一个可订购料号（mpn），严禁编造原文不存在的型号。"
    )
    user_prompt = (
        f"文档 ID: {doc_id}（总页数: {total_pages}）\n\n"
        f"=== 首页原文 ===\n{page1_text[:3500]}\n\n"
        f"=== Ordering Information / 型号列表原文 ===\n{ordering_context[:8000]}"
    )
    key_hash = hashlib.sha256(f"{doc_sha256}|{user_prompt}".encode("utf-8")).hexdigest()[:16]
    data, pt, ct, from_cache = _call_llm_json(
        client, system_prompt, user_prompt, f"{doc_id}_doc_variants_{key_hash}", cache_dir
    )

    doc_raw = data.get("document") or {}
    doc_meta = DocumentMeta(
        doc_id=doc_id,
        doc_sha256=doc_sha256,
        vendor=str(doc_raw.get("vendor") or "NOVOSENSE"),
        family_name=str(doc_raw.get("family_name") or doc_id.replace("_Datasheet", "")),
        category=str(doc_raw.get("category") or "Semiconductor IC"),
        revision=doc_raw.get("revision"),
        total_pages=total_pages,
    )

    variants: List[PartVariant] = []
    seen_mpn = set()
    for item in data.get("variants") or []:
        mpn = str(item.get("mpn") or "").strip()
        if not mpn or mpn in seen_mpn:
            continue
        seen_mpn.add(mpn)
        try:
            variants.append(
                PartVariant(
                    mpn=mpn,
                    doc_id=doc_id,
                    sub_model=str(item.get("sub_model") or mpn.split("-")[0]),
                    package_code=str(item.get("package_code") or "UNKNOWN"),
                    channel_config=item.get("channel_config"),
                    default_output=item.get("default_output"),
                    isolation_grade=item.get("isolation_grade"),
                    auto_grade=item.get("auto_grade"),
                )
            )
        except ValidationError:
            continue

    return doc_meta, variants, pt, ct, from_cache


def expand_pin_numbers(pin_number: str) -> List[str]:
    """
    将合并的物理引脚列表（如 '7,12,13'、'4, 7'、'7，12，13'）拆分为单个物理引脚号，
    保留如 'A1'、'EP'、'PAD' 等单脚标识，便于后续 Text2SQL 直接精确查询 `WHERE pin_number = '12'`。
    """
    raw = (pin_number or "").strip()
    if not raw or raw in ("-", "—", "/", "N/A", "(empty)"):
        return []
    parts = [p.strip() for p in re.split(r"[,，、;；]+", raw) if p.strip()]
    deduped: List[str] = []
    for p in parts:
        if p not in ("-", "—", "/", "N/A", "(empty)") and p not in deduped:
            deduped.append(p)
    return deduped


def extract_pins_from_table(
    client: OpenAI,
    doc_id: str,
    logical_table: LogicalTable,
    cache_dir: Path = DEFAULT_EXTRACT_CACHE_DIR,
) -> Tuple[List[PinDefinition], int, int, bool]:
    """从 PIN_CONFIG 原始 HTML 表格抽取按 sub_model 与 package_code 隔离的引脚定义。"""
    chunks = split_html_fragments_into_chunks(logical_table.html_fragments, max_rows=6, pages=logical_table.pages)
    if not chunks:
        return [], 0, 0, True

    n_chunks = len(chunks)
    system_prompt = (
        "你是半导体芯片引脚表解析专家。请严格逐行解析『列对齐视图』中的全部 Row（每行必须提取，严禁遗漏 NC、NRC 等任意行），输出单行紧凑合法 JSON 对象（禁止换行缩进）：\n"
        'Schema: {"pins":[{"sm":"<子型号或ALL>","pkg":"<封装名如LGA13/SOW16/SOP16/SOW14或ALL>","no":"<引脚号字符串如1或7,12,13>","nm":"<SYMBOL引脚符号>","tp":"<Power|Input|Output|Ground|NC|Other>","d":"<=50字功能说明","pg":<页码整数>}]}\n'
        "核心要求：\n"
        "1. 必须遍历『列对齐视图』的每一条 Row，按列输出全部引脚记录；\n"
        "2. 情况A（按封装分列，如 Columns 含 LGA 13 / SOW 16 / SOP 16 / SOW 14）：sm 填 'ALL'，对每个非 `/`、非 `(empty)` 的封装列输出独立记录（pkg 去掉空格）；如 NC 行在 SOW 16=7,12,13、SOP 16=7,13、SOW 14=7，必须输出这 3 条 NC 记录；\n"
        "3. 情况B（按子型号分列，如 Columns 含 NSI8220W (PIN NO.) / NSI8221W (PIN NO.) / NSI8222W (PIN NO.)）：pkg 填 'ALL'，为每个子型号输出独立记录（sm 填对应子型号如 NSI8220W）；\n"
        "4. 禁止把某列的数据串行或错归到相邻列，禁止只输出部分行。"
    )

    pins: List[PinDefinition] = []
    default_page = logical_table.pages[0] if logical_table.pages else 1
    total_pt = 0
    total_ct = 0
    all_from_cache = True

    for chunk_idx, chunk_html in enumerate(chunks):
        page_tag = re.match(r'<table data-source-page="(\d+)">', chunk_html)
        chunk_page = int(page_tag[1]) if page_tag else default_page
        aligned_view = render_aligned_table_text(chunk_html)
        user_prompt = (
            f"文档: {doc_id} | 章节: {logical_table.section_title} | 页码: {logical_table.pages}\n"
            f"表底脚注: {json.dumps(logical_table.footnotes_map, ensure_ascii=False)}\n\n"
            f"=== 列对齐视图（权威列对应关系） ===\n{aligned_view}\n\n"
            f"=== 原始 HTML 表格 ===\n{chunk_html}"
        )
        key_hash = hashlib.sha256(f"{LLM_MODEL}|pins_v4|{user_prompt}".encode("utf-8")).hexdigest()[:16]
        if n_chunks == 1:
            cache_key = f"{logical_table.table_id}_pins_{key_hash}"
        else:
            cache_key = f"{logical_table.table_id}_pins_c{chunk_idx + 1}of{n_chunks}_{key_hash}"

        data, pt, ct, from_cache = _call_llm_json(
            client, system_prompt, user_prompt, cache_key, cache_dir
        )
        total_pt += pt
        total_ct += ct
        all_from_cache = all_from_cache and from_cache

        for item in data.get("pins") or []:
            pin_num = str(item.get("no") or item.get("pin_number") or "").strip()
            pin_name = str(item.get("nm") or item.get("pin_name") or "").strip()
            raw_pkg = str(item.get("pkg") or item.get("package_code") or "").strip()
            if not pin_num or not pin_name or not raw_pkg:
                continue
            if pin_num in ("-", "—", "/", "N/A", "(empty)"):
                continue
            page_val = chunk_page
            sub_m = str(item.get("sm") or item.get("sub_model") or "ALL").strip()
            p_type = item.get("tp") if "tp" in item else item.get("pin_type")
            p_desc = item.get("d") if "d" in item else item.get("description")
            for pkg in expand_scope_values("PACKAGE", raw_pkg):
                for single_pin in expand_pin_numbers(pin_num):
                    try:
                        pins.append(
                            PinDefinition(
                                doc_id=doc_id,
                                sub_model=sub_m,
                                package_code=pkg,
                                pin_number=single_pin,
                                pin_name=pin_name,
                                pin_type=p_type,
                                description=p_desc,
                                source_page=page_val,
                            )
                        )
                    except ValidationError:
                        continue

    return pins, total_pt, total_ct, all_from_cache


def extract_specs_from_table(
    client: OpenAI,
    doc_id: str,
    logical_table: LogicalTable,
    cache_dir: Path = DEFAULT_EXTRACT_CACHE_DIR,
    pdf_path: Optional[Path] = None,
    variants: Optional[List[PartVariant]] = None,
    strict_column_check: bool = True,
) -> Tuple[List[SpecParameter], int, int, bool]:
    """从电气/极限/推荐/热阻/安规/开关原始 HTML 表中抽取参数并用 Pint 归一化 SI 单位。"""
    if pdf_path is not None:
        native_rows = (read_supply_current_table(pdf_path, logical_table)
                       or read_switching_table(pdf_path, logical_table)
                       or read_regulatory_matrix(pdf_path, logical_table, variants))
        if native_rows:
            return native_rows, 0, 0, False
    chunks = split_html_fragments_into_chunks(logical_table.html_fragments, max_rows=10, pages=logical_table.pages)
    if not chunks:
        return [], 0, 0, True

    default_cat = logical_table.section_bucket
    if default_cat not in _VALID_SPEC_CATEGORIES:
        default_cat = "ELECTRICAL_CHAR"

    system_prompt = (
        "你是半导体模拟与隔离芯片规格书抽取专家。请严格结合『列对齐视图』与 HTML 表格，输出单行紧凑合法 JSON 对象（禁止多余换行与缩进；值为 null 或空的键省略）：\n"
        '示例格式：{"specs":[{"sl":"FAMILY","sv":"ALL","cat":"RECOMMENDED_OPERATING","sym":"VDD","std":"supply_voltage","min":2.5,"max":5.5,"u":"V","tc":{"Ta":"-40~125C"},"pg":4,"q":"VDD 2.5~5.5V","c":"h"},'
        '{"sl":"PACKAGE","sv":"SOP16","cat":"THERMAL_INFO","sym":"RJA","std":"junction_to_ambient_thermal_resistance","typ":150.5,"u":"°C/W","pg":6,"q":"RJA SOP16 150.5","c":"h"}]}\n'
        "字段合法值规范：\n"
        "- sl: 只能取单个枚举词 `FAMILY` / `SUB_MODEL` / `PACKAGE` / `MPN` 之一（严禁出现 `|` 或 `/`）；\n"
        "- sv: 对应具体取值（sl=FAMILY 时填 ALL；sl=PACKAGE 时填 LGA13 / SOW16 / SOW14 / SOP16 / SOP8 / SOW8 / SOW16/14 等；sl=SUB_MODEL 时填 NSI8220 / NSI6602A / NSI6602B 等）；\n"
        "- cat: `ABSOLUTE_MAX_RATING` / `RECOMMENDED_OPERATING` / `ELECTRICAL_CHAR` / `SWITCHING_CHAR` / `INSULATION_SAFETY` / `THERMAL_INFO` 之一；\n"
        "- sym/std: 原表符号与标准化蛇形英文名（如 supply_voltage, operating_temperature, withstand_isolation_voltage, working_isolation_voltage, junction_to_ambient_thermal_resistance, supply_current, propagation_delay）；\n"
        "- min/typ/max/u: 若表头无 Min/Typ/Max 区分（如单列热阻 RJA、隔离耐压 VISO），单一数值默认填入 `typ`；有明确 Min/Max 才填对应字段；\n"
        "- tc: 测试条件对象（保留全局与行内前提）；fn: 脚注；pg: 页码整数；q: 40字内摘录；c: `h`/`m`/`l`。\n"
        "关键防错规则：\n"
        "1. 当『列对齐视图』中出现多个封装列（如 `[LGA 13=2500] | [SOW16/14=5700] | [SOP16=3000]` 或 `[LGA 13=209.5] | [SOW 16/SOW 14=97.0] | [SOP 16=150.5]`）时，必须为每一个封装列生成独立记录且 `sl=\"PACKAGE\"`、`sv=\"LGA13\"` 等，严禁漏掉末列也严禁填成 FAMILY/ALL！\n"
        "2. 当表格行或分组横栏明确区分了子型号（如 `NSI8220-DSPR`、`NSI6602A`、`NSI6602B`、`NSI6602C`、`GNDA to GNDB in SOW14 package`）时，必须填入准确 `sl=\"SUB_MODEL\"`（或 `sl=\"PACKAGE\"`）及具体名称！\n"
        "3. 同一区间 `-40 to 125 °C` 记 `min=-40, max=125`；`±150 kV/us` 记 `typ=150`；\n"
        "4. 绝对禁止编造表格中没有的数字；纯公式表达（如 `0.7*VDD`）无法定值可跳过。"
    )

    specs: List[SpecParameter] = []
    default_page = logical_table.pages[0] if logical_table.pages else 1
    total_pt = 0
    total_ct = 0
    all_from_cache = True
    n_chunks = len(chunks)
    conf_map = {"h": "high", "m": "medium", "l": "low", "high": "high", "medium": "medium", "low": "low"}

    for chunk_idx, chunk_html in enumerate(chunks):
        page_tag = re.match(r'<table data-source-page="(\d+)">', chunk_html)
        chunk_page = int(page_tag[1]) if page_tag else default_page
        aligned_view = render_aligned_table_text(chunk_html)
        shift_warnings: List[str] = []
        for line in aligned_view.splitlines():
            if re.search(r"\[(?:Min|Typ|Max)\.?=(?:[pnuµμmkM]?[AVWFΩs]|[kM]?Hz|dB|℃)\]", line):
                if strict_column_check:
                    raise ValueError(f"{doc_id} 第 {chunk_page} 页数值列出现单位，请复核原表：{line}")
                shift_warnings.append(line)
        shift_note = (
            "\n注意：以下行存在 OCR 空白列左移（单位落入数值列），请结合物理语义还原 Min/Typ/Max 与 Unit，严禁把单位当数值：\n"
            + "\n".join(shift_warnings[:6])
            if shift_warnings
            else ""
        )
        user_prompt = (
            f"文档: {doc_id}\n"
            f"章节: {logical_table.section_title} (默认分类: {default_cat})\n"
            f"页码范围: {logical_table.pages}\n"
            f"全局默认工况: {logical_table.default_test_conditions or '无'}\n"
            f"表底脚注映射: {json.dumps(logical_table.footnotes_map, ensure_ascii=False)}\n"
            f"{shift_note}\n"
            f"=== 列对齐视图（权威列对应关系） ===\n{aligned_view}\n\n"
            f"=== 原始 HTML 表格 ===\n{chunk_html}"
        )
        key_hash = hashlib.sha256(f"{LLM_MODEL}|compact_v3|{user_prompt}".encode("utf-8")).hexdigest()[:16]
        if n_chunks == 1:
            cache_key = f"{logical_table.table_id}_specs_{key_hash}"
        else:
            cache_key = f"{logical_table.table_id}_specs_c{chunk_idx + 1}of{n_chunks}_{key_hash}"

        data, pt, ct, from_cache = _call_llm_json(
            client, system_prompt, user_prompt, cache_key, cache_dir
        )
        total_pt += pt
        total_ct += ct
        all_from_cache = all_from_cache and from_cache

        for item in data.get("specs") or []:
            min_raw_v = item["min"] if "min" in item else item.get("min_raw")
            typ_raw_v = item["typ"] if "typ" in item else item.get("typ_raw")
            max_raw_v = item["max"] if "max" in item else item.get("max_raw")
            min_r = _to_float_or_none(min_raw_v)
            typ_r = _to_float_or_none(typ_raw_v)
            max_r = _to_float_or_none(max_raw_v)
            if min_r is None and typ_r is None and max_r is None:
                continue

            scope_level = str(item.get("sl") or item.get("scope_level") or "FAMILY").upper().strip()
            if scope_level not in _VALID_SCOPE_LEVELS:
                scope_level = "FAMILY"

            raw_scope_value = str(item.get("sv") or item.get("scope_value") or "ALL").strip()
            if scope_level == "FAMILY":
                expanded_scopes = ["ALL"]
            else:
                expanded_scopes = expand_scope_values(scope_level, raw_scope_value) or [raw_scope_value]

            # 物理硬规则：ABSOLUTE_MAX_RATING 章节强制锁死类别，防止误归类为推荐工作条件
            if default_cat == "ABSOLUTE_MAX_RATING":
                spec_cat: SpecCategory = "ABSOLUTE_MAX_RATING"
            else:
                cand_cat = str(item.get("cat") or item.get("spec_category") or default_cat).upper()
                spec_cat = cand_cat if cand_cat in _VALID_SPEC_CATEGORIES else default_cat  # type: ignore[assignment]

            raw_unit = item.get("u") if "u" in item else item.get("raw_unit")
            raw_unit_str = str(raw_unit).strip() if raw_unit else None
            si_min, si_typ, si_max, si_unit, qualifier = normalize_spec_values(
                min_r, typ_r, max_r, raw_unit_str
            )

            cond_raw = item.get("tc") if "tc" in item else item.get("test_conditions")
            if isinstance(cond_raw, dict):
                cond_json = json.dumps(cond_raw, ensure_ascii=False)
            elif isinstance(cond_raw, str) and cond_raw.strip():
                cond_json = cond_raw.strip()
            else:
                cond_json = json.dumps(
                    {"default": logical_table.default_test_conditions}
                    if logical_table.default_test_conditions
                    else {},
                    ensure_ascii=False,
                )

            page_val = chunk_page

            param_sym = item.get("sym") if "sym" in item else item.get("param_symbol")
            param_name = str(
                item.get("std") or item.get("param_name_std") or param_sym or "unknown_param"
            ).strip()
            raw_quote = item.get("q") if "q" in item else item.get("source_quote")
            quote = str(raw_quote or f"{param_name}: {min_r}/{typ_r}/{max_r} {raw_unit_str or ''}").strip()
            raw_conf = str(item.get("c") or item.get("confidence") or "h").lower().strip()
            conf = conf_map.get(raw_conf, "medium")
            footnote_val = item.get("fn") if "fn" in item else item.get("footnote_text")

            for scope_value in expanded_scopes:
                try:
                    specs.append(
                        SpecParameter(
                            doc_id=doc_id,
                            scope_level=scope_level,  # type: ignore[arg-type]
                            scope_value=scope_value,
                            spec_category=spec_cat,
                            param_symbol=param_sym,
                            param_name_std=param_name,
                            min_raw=min_r,
                            typ_raw=typ_r,
                            max_raw=max_r,
                            raw_unit=raw_unit_str,
                            si_min=si_min,
                            si_typ=si_typ,
                            si_max=si_max,
                            si_unit=si_unit,
                            value_qualifier=qualifier,
                            test_conditions=cond_json,
                            footnote_text=footnote_val,
                            source_page=page_val,
                            source_section=logical_table.section_title,
                            source_quote=quote[:400],
                            confidence=conf,  # type: ignore[arg-type]
                        )
                    )
                except ValidationError:
                    continue

    return specs, total_pt, total_ct, all_from_cache
