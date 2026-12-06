"""Sprint 2.1 向量知识库入库脚本：构建 V1（固定切片）与 V2（Markdown + BM25/Dense RRF + Rerank）双索引。"""

import argparse
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from openai import OpenAI  # noqa: E402

from src.config import CHROMA_PERSIST_DIR, DATASHEETS_DIR, LLM_API_KEY, LLM_BASE_URL  # noqa: E402
from src.rag_store import (  # noqa: E402
    V1_COLLECTION_NAME,
    V2_COLLECTION_NAME,
    _get_chroma_collection,
    ingest_pdf_to_chroma,
)


def main() -> int:
    parser = argparse.ArgumentParser(description="将纳芯微 Datasheet PDF 向量化入库 ChromaDB（V1 + V2）")
    parser.add_argument("--files", nargs="*", help="指定文件名列表（位于 data/datasheets/）")
    parser.add_argument("--all", action="store_true", help="处理 data/datasheets/ 下全部 PDF")
    parser.add_argument(
        "--mode",
        choices=("v1", "v2", "both"),
        default="both",
        help="选择写入 V1、V2 或两者（默认 both）",
    )
    args = parser.parse_args()

    if not LLM_API_KEY or LLM_API_KEY.startswith("your_"):
        print("ERROR: 未检测到有效的 SILICONFLOW_API_KEY。", flush=True)
        return 1

    if args.all:
        targets = sorted(DATASHEETS_DIR.glob("*.pdf"))
    elif args.files:
        targets = [DATASHEETS_DIR / f for f in args.files]
    else:
        print("请指定 --files <文件名...> 或 --all", flush=True)
        return 1

    for p in targets:
        if not p.exists():
            print(f"ERROR: 未找到 PDF: {p}", flush=True)
            return 1

    modes = ("v1", "v2") if args.mode == "both" else (args.mode,)
    client = OpenAI(api_key=LLM_API_KEY, base_url=LLM_BASE_URL, timeout=90.0, max_retries=2)

    tot_emb = 0
    tot_v1 = 0
    tot_v2 = 0
    max_v1_tok = 0
    max_v2_tok = 0

    for idx, pdf_path in enumerate(targets, start=1):
        print(f"[{idx}/{len(targets)}] 正在切片并向量化 {pdf_path.name} ...", flush=True)
        rep = ingest_pdf_to_chroma(client, pdf_path, chroma_dir=CHROMA_PERSIST_DIR, modes=modes)
        v1_n = rep.get("v1_chunks", 0)
        v2_n = rep.get("v2_chunks", 0)
        v1_mt = rep.get("v1_max_tokens", 0)
        v2_mt = rep.get("v2_max_tokens", 0)
        tot_v1 += v1_n
        tot_v2 += v2_n
        max_v1_tok = max(max_v1_tok, v1_mt)
        max_v2_tok = max(max_v2_tok, v2_mt)
        tot_emb += rep.get("embedding_tokens", 0)
        print(
            f"  完成: V1={v1_n}块(max={v1_mt} tok) | V2={v2_n}块(max={v2_mt} tok) | "
            f"emb_tok={rep['embedding_tokens']} | {rep['elapsed_sec']}s",
            flush=True,
        )

    c1 = _get_chroma_collection(CHROMA_PERSIST_DIR, V1_COLLECTION_NAME).count()
    c2 = _get_chroma_collection(CHROMA_PERSIST_DIR, V2_COLLECTION_NAME).count()
    print("\n================ ChromaDB 入库汇总 ================", flush=True)
    print(f"持久化目录   : {CHROMA_PERSIST_DIR}", flush=True)
    print(f"本次入库统计 : V1={tot_v1}块(max_tok={max_v1_tok}) | V2={tot_v2}块(max_tok={max_v2_tok})", flush=True)
    print(f"集合总文档数 : {V1_COLLECTION_NAME}={c1} | {V2_COLLECTION_NAME}={c2}", flush=True)
    print(f"Embedding消耗: {tot_emb} tokens", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
