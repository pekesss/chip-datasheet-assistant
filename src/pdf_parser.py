"""PDF 目录感知路由、栏序文本清洗与局部表格裁剪模块（基于 PyMuPDF）。"""

import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import pymupdf

# 核心目标章节映射规则（按匹配优先级排列）
_SECTION_BUCKET_RULES: List[Tuple[str, re.Pattern[str]]] = [
    ("ABSOLUTE_MAX_RATING", re.compile(r"absolute\s+maximum\s+ratings?", re.IGNORECASE)),
    ("RECOMMENDED_OPERATING", re.compile(r"recommended\s+operating\s+conditions?", re.IGNORECASE)),
    ("THERMAL_INFO", re.compile(r"thermal\s+(characteristics|information)", re.IGNORECASE)),
    ("INSULATION_SAFETY", re.compile(r"(insulation|isolation\s+characteristics|high\s+voltage\s+feature|safety[- ]related|safety[- ]limiting|esd\s+ratings?|regulatory\s+information)", re.IGNORECASE)),
    ("SWITCHING_CHAR", re.compile(r"switching\s+characteristics", re.IGNORECASE)),
    ("ELECTRICAL_CHAR", re.compile(r"(electrical\s+characteristics|supply\s+current\s+characteristics|specifications|dc\s+characteristics|(?:common|[\w-]+)\s+characteristics)", re.IGNORECASE)),
    ("PIN_CONFIG", re.compile(r"pin\s+configuration", re.IGNORECASE)),
    ("ORDERING_INFO", re.compile(r"order(?:ing)?\s+(?:information|and\s+package)", re.IGNORECASE)),
]

_EXCLUDED_SECTION_PATTERN = re.compile(
    r"(typical\s+(?:performance\s+)?characteristics|parameter\s+measurement\s+information|"
    r"package\s+information|tape\s+and\s+reel|revision\s+history|"
    r"application\s+information|typical\s+application|functional\s+block\s+diagram|"
    r"feature\s+description|function\s+description)",
    re.IGNORECASE,
)

_HEADER_FOOTER_LINE = re.compile(
    r"^\s*(copyright\s*©.*novosense.*|page\s+\d+(\s+of\s+\d+)?|novosense\s+confidential.*)\s*$",
    re.IGNORECASE,
)


@dataclass
class TocSection:
    """目录章节条目。"""

    level: int
    title: str
    start_page: int
    end_page: int
    bucket: str  # 核心桶名称 / 'CURVE' / 'EXCLUDED' / 'OTHER'


@dataclass
class TableCrop:
    """单页裁剪出的表格区域及上下文。"""

    crop_id: str
    source_file: str
    page_number: int
    table_index: int
    section_title: str
    section_bucket: str
    bbox_rel: Tuple[float, float, float, float]  # (x0/w, y0/h, x1/w, y1/h)
    row_count: int
    col_count: int
    lead_in_text: str
    footnote_text: str
    png_bytes: bytes = field(repr=False)
    image_width: int = 0
    image_height: int = 0


def compute_file_sha256(pdf_path: Path) -> str:
    """计算 PDF 文件的 SHA-256 哈希，用于防止修订版混淆。"""
    h = hashlib.sha256()
    with open(pdf_path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _classify_section_title(title: str) -> str:
    if re.search(r"(?:typical\s+(?:performance\s+)?characteristics|\bwave\b)", title, re.IGNORECASE):
        return "CURVE"
    if _EXCLUDED_SECTION_PATTERN.search(title):
        return "EXCLUDED"
    for bucket, pat in _SECTION_BUCKET_RULES:
        if pat.search(title):
            return bucket
    return "OTHER"


def parse_toc_sections(doc: pymupdf.Document) -> List[TocSection]:
    """解析 PDF 书签或前 3 页目录文本，生成带页码区间的章节列表。"""
    raw_toc = doc.get_toc() or []
    entries: List[Tuple[int, str, int]] = []
    if raw_toc:
        for level, title, page_num in raw_toc:
            if page_num >= 1:
                entries.append((int(level), str(title).strip(), int(page_num)))
    else:
        # 兜底：扫描前 3 页目录行（如 "2. Absolute Maximum Ratings ...... 4"）
        toc_line_re = re.compile(r"^\s*(\d+(?:\.\d+)*\.?\s+[A-Za-z][^\.\n]{3,70}?)\s*\.{2,}\s*(\d+)\s*$")
        for p_idx in range(min(3, len(doc))):
            for line in (doc[p_idx].get_text("text") or "").splitlines():
                m = toc_line_re.match(line)
                if m:
                    title = m.group(1).strip()
                    p_num = int(m.group(2))
                    level = 2 if re.match(r"^\d+\.\d+", title) else 1
                    if 1 <= p_num <= len(doc):
                        entries.append((level, title, p_num))

    total_pages = len(doc)
    sections: List[TocSection] = []
    for idx, (level, title, start_page) in enumerate(entries):
        end_page = total_pages
        for j in range(idx + 1, len(entries)):
            next_level, _, next_start = entries[j]
            if next_level <= level and next_start >= start_page:
                end_page = max(start_page, next_start - 1 if next_start > start_page else next_start)
                break
        bucket = _classify_section_title(title)
        sections.append(
            TocSection(
                level=level,
                title=title,
                start_page=start_page,
                end_page=end_page,
                bucket=bucket,
            )
        )
    return sections


def route_core_spec_pages(pdf_path: Path) -> Dict[str, Any]:
    """
    基于目录路由锁定核心电气参数页，并单独记录曲线图页码。

    返回字典包含:
    - total_pages: 总页数
    - core_pages: 排序后的核心页码列表（1-based）
    - page_section_map: {page_number: TocSection}
    - curve_pages: 特性曲线图所在页码列表
    - sections: 全部解析到的 TocSection
    """
    if not pdf_path.exists():
        raise FileNotFoundError(f"未找到 PDF 文件: {pdf_path}")

    with pymupdf.open(str(pdf_path)) as doc:
        total_pages = len(doc)
        sections = parse_toc_sections(doc)

        page_buckets: Dict[int, List[TocSection]] = {p: [] for p in range(1, total_pages + 1)}
        for sec in sections:
            for p in range(sec.start_page, min(sec.end_page, total_pages) + 1):
                page_buckets[p].append(sec)

        core_pages: List[int] = []
        curve_pages: List[int] = []
        page_section_map: Dict[int, TocSection] = {}

        for p in range(1, total_pages + 1):
            secs = page_buckets[p]
            if not secs:
                continue
            max_lvl = max(s.level for s in secs)
            finest_secs = [s for s in secs if s.level == max_lvl]
            core_secs = [s for s in finest_secs if s.bucket not in ("EXCLUDED", "CURVE", "OTHER")]
            if any(s.bucket == "CURVE" for s in finest_secs):
                curve_pages.append(p)
            if core_secs:
                chosen = sorted(core_secs, key=lambda s: (s.level, s.start_page))[-1]
                starts_here = [s for s in finest_secs if s.start_page == p]
                if starts_here and all(s.bucket in ("CURVE", "EXCLUDED") for s in starts_here) and not any(
                    s.start_page == p for s in core_secs
                ):
                    continue
                core_pages.append(p)
                page_section_map[p] = chosen

        # 若极端情况未解析到目录，退化为关键词打分挑选前 12 页核心页
        if not core_pages:
            for idx in range(total_pages):
                txt = doc[idx].get_text("text") or ""
                if any(pat.search(txt) for _, pat in _SECTION_BUCKET_RULES):
                    p = idx + 1
                    core_pages.append(p)
                    page_section_map[p] = TocSection(1, f"Page {p}", p, p, "ELECTRICAL_CHAR")

        return {
            "source_file": pdf_path.name,
            "total_pages": total_pages,
            "core_pages": sorted(set(core_pages)),
            "curve_pages": sorted(set(curve_pages)),
            "page_section_map": page_section_map,
            "sections": sections,
        }


def clean_page_text(raw_text: str) -> str:
    """去除常见重复页眉页脚行并规范空行。"""
    lines = []
    for line in raw_text.splitlines():
        if _HEADER_FOOTER_LINE.match(line):
            continue
        lines.append(line.rstrip())
    return "\n".join(lines).strip()


def extract_clean_pages(pdf_path: Path, page_numbers: Optional[Sequence[int]] = None) -> List[Dict[str, Any]]:
    """提取带 --- PAGE N --- 锚点的洁净按页文本。"""
    if not pdf_path.exists():
        raise FileNotFoundError(f"未找到 PDF 文件: {pdf_path}")

    results: List[Dict[str, Any]] = []
    with pymupdf.open(str(pdf_path)) as doc:
        targets = page_numbers if page_numbers is not None else list(range(1, len(doc) + 1))
        for p in targets:
            if 1 <= p <= len(doc):
                raw = doc[p - 1].get_text("text") or ""
                cleaned = clean_page_text(raw)
                results.append(
                    {
                        "page_number": p,
                        "text": f"--- PAGE {p} ---\n{cleaned}",
                        "raw_clean_text": cleaned,
                    }
                )
    return results


def _bbox_iou(a: Tuple[float, float, float, float], b: Tuple[float, float, float, float]) -> float:
    x0 = max(a[0], b[0])
    y0 = max(a[1], b[1])
    x1 = min(a[2], b[2])
    y1 = min(a[3], b[3])
    if x1 <= x0 or y1 <= y0:
        return 0.0
    inter = (x1 - x0) * (y1 - y0)
    area_a = max(1e-6, (a[2] - a[0]) * (a[3] - a[1]))
    area_b = max(1e-6, (b[2] - b[0]) * (b[3] - b[1]))
    return inter / min(area_a, area_b)


def _extract_vertical_band_text(page: pymupdf.Page, y_top: float, y_bottom: float) -> str:
    """提取页面指定垂直区间内的洁净文本（用于捕获表前工况句与表底脚注）。"""
    if y_bottom <= y_top:
        return ""
    rect = page.rect
    clip = pymupdf.Rect(rect.x0, max(rect.y0, y_top), rect.x1, min(rect.y1, y_bottom))
    txt = page.get_text("text", clip=clip) or ""
    return clean_page_text(txt)


def detect_table_crops(
    pdf_path: Path,
    routing_info: Optional[Dict[str, Any]] = None,
    dpi: int = 200,
) -> List[TableCrop]:
    """在目录路由锁定的核心页上检测表格区域，裁剪为 PNG 并采集上下文。"""
    if routing_info is None:
        routing_info = route_core_spec_pages(pdf_path)

    core_pages: List[int] = routing_info["core_pages"]
    page_section_map: Dict[int, TocSection] = routing_info["page_section_map"]
    crops: List[TableCrop] = []

    with pymupdf.open(str(pdf_path)) as doc:
        for p_num in core_pages:
            page = doc[p_num - 1]
            rect = page.rect
            w, h = float(rect.width), float(rect.height)
            sec = page_section_map.get(p_num)
            sec_title = sec.title if sec else f"Page {p_num}"
            sec_bucket = sec.bucket if sec else "ELECTRICAL_CHAR"

            found = page.find_tables()
            raw_tables = list(found.tables) if found and found.tables else []

            # 过滤小图框噪声并按垂直位置排序、去重重叠框
            filtered = []
            for tb in raw_tables:
                bx0, by0, bx1, by1 = tb.bbox
                if (by1 - by0) < 35 or tb.row_count < 2 or tb.col_count < 2:
                    continue
                if any(_bbox_iou(tb.bbox, kept.bbox) > 0.75 for kept in filtered):
                    continue
                filtered.append(tb)

            filtered.sort(key=lambda t: (t.bbox[1], t.bbox[0]))

            for t_idx, tb in enumerate(filtered):
                bx0, by0, bx1, by1 = tb.bbox
                prev_bottom = filtered[t_idx - 1].bbox[3] if t_idx > 0 else rect.y0 + h * 0.06
                next_top = filtered[t_idx + 1].bbox[1] if t_idx + 1 < len(filtered) else rect.y1 - h * 0.04

                # 表前导语（节标题、全局工况句）与表底脚注提取
                lead_top = max(prev_bottom, by0 - 110)
                lead_in_text = _extract_vertical_band_text(page, lead_top, by0 - 2)
                foot_bottom = min(next_top, by1 + 95)
                footnote_text = _extract_vertical_band_text(page, by1 + 2, foot_bottom)

                # 若表前紧邻存在明确编号章节标题或 Table X.Y 标题，则按该表实际标题细化归属章节与桶
                table_sec_title = sec_title
                table_sec_bucket = sec_bucket
                heading_candidates: List[Tuple[int, str]] = []
                for pat in (
                    r"^\s*(\d+(?:\.\d+)*\.?\s+[A-Za-z][^\n]{3,70})\s*$",
                    r"^\s*(Table\s+\d+(?:\.\d+)*\.?\s+[^\n]{3,90})\s*$",
                ):
                    for m in re.finditer(pat, lead_in_text, re.MULTILINE | re.IGNORECASE):
                        heading_candidates.append((m.start(), m.group(1).strip()))
                heading_candidates.sort(key=lambda x: x[0])
                for _, candidate_title in heading_candidates:
                    candidate_bucket = _classify_section_title(candidate_title)
                    if candidate_bucket not in ("OTHER", "EXCLUDED", "CURVE"):
                        table_sec_title = candidate_title
                        table_sec_bucket = candidate_bucket

                # 过滤 PIN_CONFIG 页上的封装示意图误框（如 Figure 1.x，且非 Table 1.x）
                if table_sec_bucket == "PIN_CONFIG":
                    inner_text = _extract_vertical_band_text(page, by0, by1)
                    has_fig = bool(
                        re.search(
                            r"Figure\s+\d+\.\d+",
                            f"{footnote_text[:120]}\n{inner_text}",
                            re.IGNORECASE,
                        )
                    )
                    has_tbl = bool(
                        re.search(
                            r"Table\s*\d+\.\d+",
                            f"{lead_in_text}\n{inner_text}",
                            re.IGNORECASE,
                        )
                    )
                    if has_fig and not has_tbl:
                        continue

                # 裁剪 PNG 时向四周略留白，并把紧邻表上方的单行/双行工况说明适度收入图内辅助 OCR
                clip = pymupdf.Rect(
                    max(rect.x0, bx0 - 14),
                    max(rect.y0, by0 - 24),
                    min(rect.x1, bx1 + 14),
                    min(rect.y1, by1 + 12),
                )
                pix = page.get_pixmap(dpi=dpi, clip=clip)
                png_bytes = pix.tobytes("png")

                crops.append(
                    TableCrop(
                        crop_id=f"{pdf_path.stem}_p{p_num}_t{t_idx + 1}",
                        source_file=pdf_path.name,
                        page_number=p_num,
                        table_index=t_idx + 1,
                        section_title=table_sec_title,
                        section_bucket=table_sec_bucket,
                        bbox_rel=(bx0 / w, by0 / h, bx1 / w, by1 / h),
                        row_count=tb.row_count,
                        col_count=tb.col_count,
                        lead_in_text=lead_in_text,
                        footnote_text=footnote_text,
                        png_bytes=png_bytes,
                        image_width=pix.width,
                        image_height=pix.height,
                    )
                )

    return crops


def summarize_pdf_metadata(pdf_path: Path) -> Dict[str, Any]:
    """返回 PDF 基础页数、SHA-256 与路由信息，供抽取流水线记录。"""
    routing = route_core_spec_pages(pdf_path)
    return {
        "source_file": pdf_path.name,
        "sha256": compute_file_sha256(pdf_path),
        "num_pages": routing["total_pages"],
        "core_pages": routing["core_pages"],
        "curve_pages": routing["curve_pages"],
    }
