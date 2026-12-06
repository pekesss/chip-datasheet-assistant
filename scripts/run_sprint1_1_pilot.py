"""Sprint 1.1 打样脚本：对 NSI822x 与 NSI6602 运行目录路由 + qwen-vl-ocr + 跨页缝合。"""

import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from openai import OpenAI  # noqa: E402

from src.config import DATASHEETS_DIR, LLM_API_KEY, LLM_BASE_URL, PROCESSED_DIR  # noqa: E402
from src.pdf_parser import detect_table_crops, route_core_spec_pages  # noqa: E402
from src.table_ocr import export_tables_preview, ocr_table_crop, stitch_logical_tables  # noqa: E402


PILOT_FILES = ["NSI822x_Datasheet.pdf", "NSI6602_Datasheet.pdf"]


def main() -> int:
    if not LLM_API_KEY or LLM_API_KEY.startswith("your_"):
        print("ERROR: 未检测到有效的 DASHSCOPE_API_KEY。")
        return 1

    client = OpenAI(api_key=LLM_API_KEY, base_url=LLM_BASE_URL)
    out_dir = PROCESSED_DIR / "pilot_tables"
    out_dir.mkdir(parents=True, exist_ok=True)

    for fname in PILOT_FILES:
        pdf_path = DATASHEETS_DIR / fname
        if not pdf_path.exists():
            print(f"MISSING: {pdf_path}")
            return 1

        t_start = time.perf_counter()
        routing = route_core_spec_pages(pdf_path)
        crops = detect_table_crops(pdf_path, routing_info=routing)

        def _run_one(crop):
            return ocr_table_crop(client, crop)

        with ThreadPoolExecutor(max_workers=3) as pool:
            ocr_results = list(pool.map(_run_one, crops))

        total_prompt = sum(r.prompt_tokens for r in ocr_results)
        total_completion = sum(r.completion_tokens for r in ocr_results)
        cache_hits = sum(1 for r in ocr_results if r.from_cache)

        logical_tables = stitch_logical_tables(ocr_results)
        stem = pdf_path.stem.replace("_Datasheet", "")
        json_path = out_dir / f"{stem}_logical_tables.json"
        html_path = out_dir / f"{stem}_logical_tables.html"
        export_tables_preview(logical_tables, json_path, html_path)

        elapsed = time.perf_counter() - t_start
        stitched_list = [lt for lt in logical_tables if lt.stitched]
        sub_header_rows = sum(
            1 for lt in logical_tables for r in lt.rows if r.get("sub_header")
        )
        footnote_rows = sum(
            1 for lt in logical_tables for r in lt.rows if r.get("footnotes")
        )
        cond_tables = sum(1 for lt in logical_tables if lt.default_test_conditions)
        total_rows = sum(len(lt.rows) for lt in logical_tables)

        print(f"\n================ {fname} ================")
        print(
            f"Pages      : {len(routing['core_pages'])}/{routing['total_pages']} core pages "
            f"(excluded curve_pages={routing['curve_pages']})"
        )
        print(f"Table crops: {len(crops)} -> Logical tables: {len(logical_tables)} (total data rows={total_rows})")
        print(f"Stitched   : {len(stitched_list)} -> {[ (lt.table_id, lt.pages) for lt in stitched_list ]}")
        print(
            f"Context    : sub_header_rows={sub_header_rows}, "
            f"footnote_bound_rows={footnote_rows}, tables_with_default_cond={cond_tables}"
        )
        print(
            f"OCR Usage  : prompt={total_prompt}, completion={total_completion}, "
            f"cache_hits={cache_hits}/{len(crops)}, elapsed={elapsed:.1f}s"
        )
        print(f"Preview    : {html_path}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
