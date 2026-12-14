"""Sprint 1.2 结构化入库脚本：串联目录路由 -> VL OCR 裁表缝合 -> LLM 抽取 -> 四层 SQLite。"""

import argparse
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import List

import pymupdf

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from openai import OpenAI  # noqa: E402

from src.config import DATASHEETS_DIR, LLM_API_KEY, LLM_BASE_URL, SQLITE_DB_PATH, create_openai_client  # noqa: E402
from src.db import replace_document_bundle  # noqa: E402
from src.extractor import (  # noqa: E402
    extract_document_and_variants,
    extract_pins_from_table,
    extract_specs_from_table,
)
from src.pdf_parser import (  # noqa: E402
    compute_file_sha256,
    detect_table_crops,
    extract_clean_pages,
    route_core_spec_pages,
)
from src.table_ocr import ocr_table_crop, stitch_logical_tables  # noqa: E402


def _collect_ordering_context(pdf_path: Path, logical_tables) -> str:
    """汇总 Order/Ordering Information 页面文本与 OCR HTML，确保型号表不漏。"""
    parts: List[str] = []
    for lt in logical_tables:
        if lt.section_bucket == "ORDERING_INFO":
            parts.append("\n".join(lt.html_fragments))

    with pymupdf.open(str(pdf_path)) as doc:
        cand_pages = []
        for idx, page in enumerate(doc):
            txt = page.get_text("text") or ""
            if "order" in txt.lower() and ("package" in txt.lower() or "part number" in txt.lower()):
                cand_pages.append(idx + 1)
        if cand_pages:
            for p_item in extract_clean_pages(pdf_path, cand_pages):
                parts.append(p_item["text"])

    return "\n\n".join(parts)


def ingest_single_pdf(
    client: OpenAI,
    pdf_path: Path,
    db_path: Path,
    apply_manual_errata: bool = False,
) -> None:
    t0 = time.perf_counter()
    doc_id = pdf_path.stem
    print(f"\n>>> 开始处理 {pdf_path.name} ...", flush=True)
    doc_sha256 = compute_file_sha256(pdf_path)
    routing = route_core_spec_pages(pdf_path)
    crops = detect_table_crops(pdf_path, routing_info=routing)

    with ThreadPoolExecutor(max_workers=4) as pool:
        ocr_results = list(pool.map(lambda c: ocr_table_crop(client, c), crops))

    ocr_pt = sum(r.prompt_tokens for r in ocr_results)
    ocr_ct = sum(r.completion_tokens for r in ocr_results)
    ocr_hits = sum(1 for r in ocr_results if r.from_cache)

    logical_tables = stitch_logical_tables(ocr_results)
    print(
        f"[{pdf_path.name}] OCR 完成: {len(crops)} crops (cache {ocr_hits}/{len(crops)}) -> {len(logical_tables)} 逻辑表",
        flush=True,
    )

    page1_list = extract_clean_pages(pdf_path, [1])
    page1_text = page1_list[0]["text"] if page1_list else ""
    ordering_ctx = _collect_ordering_context(pdf_path, logical_tables)

    doc_meta, variants, pt0, ct0, c0 = extract_document_and_variants(
        client=client,
        doc_id=doc_id,
        doc_sha256=doc_sha256,
        total_pages=routing["total_pages"],
        page1_text=page1_text,
        ordering_context=ordering_ctx,
    )
    print(
        f"[{pdf_path.name}] 文档与变体抽取完成: {len(variants)} variants (cache={c0})",
        flush=True,
    )

    all_pins = []
    all_specs = []
    llm_pt = pt0
    llm_ct = ct0
    llm_hits = 1 if c0 else 0
    llm_calls = 1

    def _extract_table(lt):
        t_tbl = time.perf_counter()
        if lt.section_bucket == "PIN_CONFIG":
            pins, pt, ct, cached = extract_pins_from_table(client, doc_id, lt)
            print(
                f"  [{lt.table_id}] pins={len(pins)} cache={cached} ({time.perf_counter() - t_tbl:.1f}s)",
                flush=True,
            )
            return ("pins", pins, pt, ct, cached)
        if lt.section_bucket == "ORDERING_INFO":
            print(f"  [{lt.table_id}] skip (ORDERING_INFO)", flush=True)
            return ("skip", [], 0, 0, True)
        specs, pt, ct, cached = extract_specs_from_table(
            client, doc_id, lt, pdf_path=pdf_path, variants=variants, strict_column_check=False
        )
        print(
            f"  [{lt.table_id}] specs={len(specs)} cache={cached} ({time.perf_counter() - t_tbl:.1f}s)",
            flush=True,
        )
        return ("specs", specs, pt, ct, cached)

    with ThreadPoolExecutor(max_workers=4) as pool:
        extracted_items = list(pool.map(_extract_table, logical_tables))

    for kind, items, pt, ct, cached in extracted_items:
        if kind == "skip":
            continue
        llm_calls += 1
        llm_pt += pt
        llm_ct += ct
        if cached:
            llm_hits += 1
        if kind == "pins":
            all_pins.extend(items)
        elif kind == "specs":
            all_specs.extend(items)

    # 单连接单事务原子替换四层 SQLite 数据库
    counts = replace_document_bundle(
        db_path=db_path,
        doc_data=doc_meta.model_dump(),
        variants=[v.model_dump() for v in variants],
        specs=[s.model_dump() for s in all_specs],
        pins=[p.model_dump() for p in all_pins],
        apply_manual_errata=apply_manual_errata,
    )
    n_var = counts["variants"]
    n_spec = counts["specs"]
    n_pin = counts["pins"]

    elapsed = time.perf_counter() - t0
    print(f"\n================ {pdf_path.name} ================", flush=True)
    print(f"Doc Meta  : family={doc_meta.family_name}, cat={doc_meta.category}, rev={doc_meta.revision}", flush=True)
    print(f"DB Counts : variants={n_var}, specs={n_spec}, pins={n_pin}", flush=True)
    print(f"OCR Tokens: prompt={ocr_pt}, completion={ocr_ct} (cache_hits={ocr_hits}/{len(crops)})", flush=True)
    print(f"LLM Tokens: prompt={llm_pt}, completion={llm_ct} (cache_hits={llm_hits}/{llm_calls})", flush=True)
    print(f"Elapsed   : {elapsed:.1f}s", flush=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="将纳芯微 Datasheet PDF 结构化抽取入库四层 SQLite")
    parser.add_argument("--files", nargs="*", help="指定文件名列表（位于 data/datasheets/）")
    parser.add_argument("--all", action="store_true", help="处理 data/datasheets/ 下全部 PDF")
    parser.add_argument("--db", type=Path, default=SQLITE_DB_PATH, help="目标 SQLite 数据库路径")
    parser.add_argument(
        "--with-manual-errata",
        action="store_true",
        help="叠加人工复核勘误表（仅用于生产/演示，消融评测禁止开启）",
    )
    args = parser.parse_args()

    if not LLM_API_KEY or LLM_API_KEY.startswith("your_"):
        print("ERROR: 未检测到有效的 SILICONFLOW_API_KEY。")
        return 1

    if args.all:
        targets = sorted(DATASHEETS_DIR.glob("*.pdf"))
    elif args.files:
        targets = [DATASHEETS_DIR / f for f in args.files]
    else:
        print("请指定 --files <文件名...> 或 --all")
        return 1

    for p in targets:
        if not p.exists():
            print(f"ERROR: 未找到 PDF: {p}")
            return 1

    client = create_openai_client(LLM_API_KEY, base_url=LLM_BASE_URL, timeout=150.0, max_retries=2)
    for pdf_path in targets:
        ingest_single_pdf(client, pdf_path, args.db, apply_manual_errata=args.with_manual_errata)

    print(f"\n数据库已更新: {args.db} (apply_manual_errata={args.with_manual_errata})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
