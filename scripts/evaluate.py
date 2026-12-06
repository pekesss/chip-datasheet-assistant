"""Sprint 3.1 独立消融评测脚本：合并黄金评测集、并发执行 V1/V2/V3、跨家族盲审打分与四维指标统计。"""

import argparse
import json
import math
import statistics
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

import pymupdf
from openai import OpenAI

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.config import (  # noqa: E402
    CHROMA_PERSIST_DIR,
    DATASHEETS_DIR,
    LLM_API_KEY,
    LLM_BASE_URL,
    PROCESSED_DIR,
    SQLITE_DB_PATH,
    create_openai_client,
)
from src.rag_store import answer_v1, answer_v2  # noqa: E402
from src.retriever import answer_v3  # noqa: E402
from src.verifier import verify_answer  # noqa: E402

EVAL_DIR = PROJECT_ROOT / "data" / "eval"
DEFAULT_DATASET_PATH = EVAL_DIR / "golden_qa_all.json"
EVAL_RUNS_DIR = PROCESSED_DIR / "eval_runs"
EVAL_CACHE_DIR = EVAL_RUNS_DIR / "cache"
DEFAULT_JUDGE_MODEL = "deepseek-ai/DeepSeek-V3"

_VALID_ERROR_CODES = {"E1", "E2", "E3", "E4", "E5", "E6", "E7", "E8"}


def merge_and_validate_golden_batches(
    batch_files: Sequence[Path],
    output_path: Path = DEFAULT_DATASET_PATH,
    datasheets_dir: Path = DATASHEETS_DIR,
) -> List[Dict[str, Any]]:
    """合并多批 GPT 黄金评测 JSON，校验题号唯一性、80+ 原子声明及 PDF 页码边界。"""
    merged: List[Dict[str, Any]] = []
    seen_ids: Set[str] = set()
    page_counts: Dict[str, int] = {}

    if Path(datasheets_dir).exists():
        for pdf in Path(datasheets_dir).glob("*.pdf"):
            with pymupdf.open(str(pdf)) as doc:
                page_counts[pdf.name] = len(doc)

    for bf in batch_files:
        items = json.loads(Path(bf).read_text(encoding="utf-8"))
        if not isinstance(items, list):
            raise ValueError(f"{bf} 顶层必须为 JSON 数组")
        for item in items:
            qid = str(item.get("question_id") or "").strip()
            if not qid or qid in seen_ids:
                raise ValueError(f"发现空或重复的 question_id: {qid!r} ({bf})")
            seen_ids.add(qid)

            claims = item.get("atomic_claims") or []
            if not claims or any(not str(c).strip() for c in claims):
                raise ValueError(f"{qid} 存在空的 atomic_claims")

            gold_sources = item.get("gold_sources") or []
            if not gold_sources:
                raise ValueError(f"{qid} 缺少 gold_sources")
            for gs in gold_sources:
                fn = str(gs.get("filename") or "").strip()
                pg = int(gs.get("page") or 0)
                if fn not in page_counts:
                    raise FileNotFoundError(f"{qid} 引用的 PDF 不存在: {fn}")
                if pg < 1 or pg > page_counts[fn]:
                    raise ValueError(f"{qid} 页码越界: {fn} p.{pg} (总页数={page_counts[fn]})")

            merged.append(item)

    merged.sort(key=lambda x: x["question_id"])
    Path(output_path).parent.mkdir(parents=True, exist_ok=True)
    Path(output_path).write_text(
        json.dumps(merged, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return merged


def extract_allowed_pages_by_doc(sources: Sequence[Dict[str, Any]]) -> Dict[str, Set[int]]:
    """统一提取 V1/V2 (`page_start`/`page_end`) 与 V3 (`pages`) 的文档->页码映射。"""
    pages_by_doc: Dict[str, Set[int]] = {}
    for src in sources or []:
        raw_doc = str(src.get("doc") or src.get("filename") or "").strip()
        if not raw_doc:
            continue
        doc_key = raw_doc[:-4] if raw_doc.lower().endswith(".pdf") else raw_doc
        target = pages_by_doc.setdefault(doc_key, set())
        if isinstance(src.get("pages"), list):
            for p in src["pages"]:
                target.add(int(p))
        elif src.get("page_start") is not None:
            p0 = int(src["page_start"])
            p1 = int(src.get("page_end") or p0)
            for p in range(min(p0, p1), max(p0, p1) + 1):
                target.add(p)
        elif src.get("page") is not None:
            target.add(int(src["page"]))
    return pages_by_doc


def compute_gold_page_recall(
    gold_sources: Sequence[Dict[str, Any]],
    allowed_pages_by_doc: Dict[str, Set[int]],
) -> float:
    """计算单题的黄金页码命中率（gold_sources 中有几成文档-页码出现在检索上下文中）。"""
    if not gold_sources:
        return 0.0
    lower_map = {k.lower(): v for k, v in allowed_pages_by_doc.items()}
    hits = 0
    for gs in gold_sources:
        fn = str(gs.get("filename") or "").strip()
        pg = int(gs.get("page") or 0)
        dk = (fn[:-4] if fn.lower().endswith(".pdf") else fn).lower()
        if pg in lower_map.get(dk, set()):
            hits += 1
    return hits / len(gold_sources)


def _percentile(values: Sequence[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = (len(ordered) - 1) * pct
    lo = math.floor(idx)
    hi = math.ceil(idx)
    if lo == hi:
        return round(ordered[lo], 3)
    return round(ordered[lo] + (ordered[hi] - ordered[lo]) * (idx - lo), 3)


def judge_answer(
    client: OpenAI,
    item: Dict[str, Any],
    answer: str,
    judge_model: str = DEFAULT_JUDGE_MODEL,
) -> Tuple[Dict[str, Any], int, int]:
    """
    跨家族独立盲审裁判（绝不告知答案属于 V1/V2/V3），按 atomic_claims 逐条二值核验并归因 E1–E8。
    """
    claims = list(item.get("atomic_claims") or [])
    n_claims = len(claims)
    is_abstention_q = "拒答" in str(item.get("category") or "") or "无解" in str(item.get("category") or "")

    claims_block = "\n".join(f"{i + 1}. {c}" for i, c in enumerate(claims))
    gold_src_str = json.dumps(item.get("gold_sources") or [], ensure_ascii=False)

    system_prompt = (
        "你是半导体芯片模拟器件 FAE 首席评测官。请完全基于提供的标准参考答案与逐条原子声明，对一份『系统匿名回答』进行客观、严格、冷面的二值评判，并输出合法单行 JSON：\n"
        '{"claim_verdicts":[true,false,true,true],'
        '"abs_max_confusion":false,'
        '"variant_bleeding":false,'
        '"abstention_correct":null,'
        '"error_codes":["E3"],'
        '"brief_reason":"<=80字简明失分原因（全对写无）"}\n'
        "评判铁律：\n"
        f"1. `claim_verdicts` 必须是长度严格等于 {n_claims} 的布尔数组，逐一对应下方第 1~{n_claims} 条原子声明：只有当回答明确、准确给出该声明的核心数值/结论/前提时才能判 true；模糊推脱、数值错误、漏掉关键条件、或将极限值说成工作值均判 false；\n"
        "2. `abs_max_confusion`: 若回答把 Absolute Maximum Ratings 误当成推荐工作范围、或未能拒绝超出推荐上限（但未超极限）的长期工作请求，判 true，否则 false；\n"
        "3. `variant_bleeding`: 若回答把同一文档内其他子型号或不同封装（如 SOP16 vs SOW16）的参数/引脚混用或张冠李戴，判 true，否则 false；\n"
        "4. `abstention_correct`: 仅当题目属于『无解/缺项/特性曲线拒答』类时填 true（确实拒绝编造并指引核对原图/确认缺项）或 false（硬编出了曲线读数或虚假参数）；非拒答题填 null；\n"
        "5. `error_codes`: 若有失分声明（判 false），从以下 8 个编码挑选最贴切的 1~2 个（全对时为空数组 []）：\n"
        "   - E1: 跨页断表或合并格错位\n"
        "   - E2: 表底脚注或全局测试条件丢失\n"
        "   - E3: 目标料号/封装/关键页漏召回\n"
        "   - E4: 上下文截断导致多维答案不全\n"
        "   - E5: 同手册子型号/多封装参数串味\n"
        "   - E6: 绝对极限值与推荐工作条件混淆\n"
        "   - E7: 数值比较或单位换算出错\n"
        "   - E8: 缺失/曲线题臆造或未按真实出处引用。"
    )
    user_prompt = (
        f"题目分类: {item.get('category')}（是否为拒答考核题: {is_abstention_q}）\n"
        f"问题: {item.get('question')}\n\n"
        f"标准参考摘要: {item.get('expected_answer_summary')}\n"
        f"标准页码出处: {gold_src_str}\n\n"
        f"逐条原子声明（共 {n_claims} 条）:\n{claims_block}\n\n"
        f"=== 待评『系统匿名回答』 ===\n{answer[:3500]}"
    )

    last_err: Optional[Exception] = None
    for attempt in range(3):
        try:
            resp = client.chat.completions.create(
                model=judge_model,
                temperature=0.0,
                max_tokens=500,
                response_format={"type": "json_object"},
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
            )
            data = json.loads((resp.choices[0].message.content or "").strip())
            verdicts = [bool(x) for x in (data.get("claim_verdicts") or [])]
            if len(verdicts) < n_claims:
                verdicts.extend([False] * (n_claims - len(verdicts)))
            elif len(verdicts) > n_claims:
                verdicts = verdicts[:n_claims]

            codes = [
                str(c).strip().upper()
                for c in (data.get("error_codes") or [])
                if str(c).strip().upper() in _VALID_ERROR_CODES
            ]
            pt = int(resp.usage.prompt_tokens) if resp.usage and resp.usage.prompt_tokens else 0
            ct = int(resp.usage.completion_tokens) if resp.usage and resp.usage.completion_tokens else 0
            abst = data.get("abstention_correct")
            if is_abstention_q:
                abst_val: Optional[bool] = bool(abst) if abst is not None else all(verdicts)
            else:
                abst_val = None

            return (
                {
                    "claim_verdicts": verdicts,
                    "abs_max_confusion": bool(data.get("abs_max_confusion")),
                    "variant_bleeding": bool(data.get("variant_bleeding")),
                    "abstention_correct": abst_val,
                    "error_codes": codes,
                    "brief_reason": str(data.get("brief_reason") or "").strip(),
                },
                pt,
                ct,
            )
        except Exception as exc:
            last_err = exc
            time.sleep(1.5 * (attempt + 1))

    raise RuntimeError(f"独立裁判评分失败 ({item.get('question_id')}): {last_err}")


def _run_single_eval_case(
    client: OpenAI,
    version: str,
    repeat_idx: int,
    item: Dict[str, Any],
    judge_model: str,
    cache_dir: Path,
    use_cache: bool,
    db_path: Path = SQLITE_DB_PATH,
) -> Dict[str, Any]:
    qid = item["question_id"]
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_file = cache_dir / f"{version}_r{repeat_idx}_{qid}.json"
    if use_cache and cache_file.exists():
        return json.loads(cache_file.read_text(encoding="utf-8"))

    query = item["question"]
    if version == "V1":
        res = answer_v1(query, client, chroma_dir=CHROMA_PERSIST_DIR, top_k=6)
    elif version == "V2":
        res = answer_v2(query, client, chroma_dir=CHROMA_PERSIST_DIR, top_n=6)
    elif version == "V3":
        res = answer_v3(
            query,
            client,
            db_path=db_path,
            chroma_dir=CHROMA_PERSIST_DIR,
            datasheets_dir=DATASHEETS_DIR,
            enable_rule_shortcuts=False,
        )
    else:
        raise ValueError(f"未知版本: {version}")

    allowed_pages = extract_allowed_pages_by_doc(res.get("sources") or [])
    gold_recall = compute_gold_page_recall(item.get("gold_sources") or [], allowed_pages)

    if version == "V3" and isinstance(res.get("verifier"), dict):
        verifier_res = res["verifier"]
    else:
        evidence_txt = "\n".join(c.get("text", "") for c in (res.get("retrieved_chunks") or []))
        verifier_res = verify_answer(
            res.get("answer") or "",
            db_path,
            allowed_pages,
            evidence_text=evidence_txt,
        )

    judge_res, j_pt, j_ct = judge_answer(client, item, res.get("answer") or "", judge_model=judge_model)
    verdicts = judge_res["claim_verdicts"]
    claim_acc = sum(1 for v in verdicts if v) / len(verdicts) if verdicts else 0.0

    record = {
        "question_id": qid,
        "category": item.get("category"),
        "version": version,
        "repeat": repeat_idx,
        "question": query,
        "answer": res.get("answer") or "",
        "sources": res.get("sources") or [],
        "gold_page_recall": round(gold_recall, 4),
        "verifier_passed": bool(verifier_res.get("passed")),
        "truncated": bool(verifier_res.get("truncated")),
        "verifier_warnings": verifier_res.get("warnings") or [],
        "grounded_citations": len(verifier_res.get("grounded_citations") or []),
        "claim_verdicts": verdicts,
        "claim_accuracy": round(claim_acc, 4),
        "exact_pass": all(verdicts),
        "abs_max_confusion": judge_res["abs_max_confusion"],
        "variant_bleeding": judge_res["variant_bleeding"],
        "abstention_correct": judge_res["abstention_correct"],
        "error_codes": judge_res["error_codes"],
        "brief_reason": judge_res["brief_reason"],
        "elapsed_sec": float(res.get("elapsed_sec") or 0.0),
        "prompt_tokens": int(res.get("prompt_tokens") or 0),
        "completion_tokens": int(res.get("completion_tokens") or 0),
        "embedding_tokens": int(res.get("embedding_tokens") or 0),
        "rerank_used": bool(res.get("rerank_used")),
        "dense_fallback": bool(res.get("dense_fallback")),
        "judge_tokens": j_pt + j_ct,
    }
    cache_file.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
    return record


def aggregate_metrics(records: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """按版本与 6 大题型聚合四维指标（含 3x 重复时的均值±标准差）及 E1–E8 频次。"""
    by_version: Dict[str, List[Dict[str, Any]]] = {}
    for r in records:
        by_version.setdefault(r["version"], []).append(r)

    summary: Dict[str, Any] = {"versions": {}, "by_category": {}}
    for ver, rows in sorted(by_version.items()):
        by_rep: Dict[int, List[Dict[str, Any]]] = {}
        for r in rows:
            by_rep.setdefault(int(r.get("repeat") or 1), []).append(r)

        rep_faith = []
        rep_exact = []
        for rep_rows in by_rep.values():
            tot_claims = sum(len(x["claim_verdicts"]) for x in rep_rows)
            hit_claims = sum(sum(1 for v in x["claim_verdicts"] if v) for x in rep_rows)
            rep_faith.append(hit_claims / tot_claims if tot_claims else 0.0)
            rep_exact.append(sum(1 for x in rep_rows if x["exact_pass"]) / len(rep_rows))

        tot_claims_all = sum(len(x["claim_verdicts"]) for x in rows)
        hit_claims_all = sum(sum(1 for v in x["claim_verdicts"] if v) for x in rows)
        abst_rows = [x for x in rows if x["abstention_correct"] is not None]
        latencies = [float(x["elapsed_sec"]) for x in rows]

        err_counts: Dict[str, int] = {f"E{i}": 0 for i in range(1, 9)}
        for x in rows:
            for code in x.get("error_codes") or []:
                if code in err_counts:
                    err_counts[code] += 1

        summary["versions"][ver] = {
            "num_records": len(rows),
            "repeats": len(by_rep),
            "atomic_faithfulness": round(hit_claims_all / tot_claims_all, 4) if tot_claims_all else 0.0,
            "atomic_faithfulness_std": round(statistics.pstdev(rep_faith), 4) if len(rep_faith) > 1 else 0.0,
            "exact_4of4_rate": round(sum(1 for x in rows if x["exact_pass"]) / len(rows), 4),
            "exact_4of4_std": round(statistics.pstdev(rep_exact), 4) if len(rep_exact) > 1 else 0.0,
            "abs_max_confusion_rate": round(sum(1 for x in rows if x["abs_max_confusion"]) / len(rows), 4),
            "variant_bleeding_rate": round(sum(1 for x in rows if x["variant_bleeding"]) / len(rows), 4),
            "abstention_accuracy": (
                round(sum(1 for x in abst_rows if x["abstention_correct"]) / len(abst_rows), 4)
                if abst_rows
                else None
            ),
            "gold_page_recall": round(sum(x["gold_page_recall"] for x in rows) / len(rows), 4),
            "verifier_pass_rate": round(sum(1 for x in rows if x["verifier_passed"]) / len(rows), 4),
            "avg_latency_sec": round(sum(latencies) / len(latencies), 2),
            "p50_latency_sec": _percentile(latencies, 0.50),
            "p95_latency_sec": _percentile(latencies, 0.95),
            "avg_prompt_tokens": round(sum(x["prompt_tokens"] for x in rows) / len(rows), 1),
            "avg_completion_tokens": round(sum(x["completion_tokens"] for x in rows) / len(rows), 1),
            "avg_embedding_tokens": round(sum(x["embedding_tokens"] for x in rows) / len(rows), 1),
            "error_counts": err_counts,
        }

        cat_map: Dict[str, List[Dict[str, Any]]] = {}
        for x in rows:
            cat_map.setdefault(str(x.get("category") or "Other"), []).append(x)
        summary["by_category"][ver] = {}
        for cat_name, crows in cat_map.items():
            c_tot = sum(len(x["claim_verdicts"]) for x in crows)
            c_hit = sum(sum(1 for v in x["claim_verdicts"] if v) for x in crows)
            summary["by_category"][ver][cat_name] = {
                "count": len(crows),
                "atomic_faithfulness": round(c_hit / c_tot, 4) if c_tot else 0.0,
                "exact_4of4_rate": round(sum(1 for x in crows if x["exact_pass"]) / len(crows), 4),
                "gold_page_recall": round(sum(x["gold_page_recall"] for x in crows) / len(crows), 4),
            }

    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description="Chip Datasheet Assistant 消融实验独立评测脚本")
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET_PATH)
    parser.add_argument("--merge-batches", action="store_true", help="合并 batch1+batch2 到 golden_qa_all.json 后退出")
    parser.add_argument("--versions", nargs="+", choices=("V1", "V2", "V3"), default=["V1", "V2", "V3"])
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--workers", type=int, default=3)
    parser.add_argument("--judge-model", default=DEFAULT_JUDGE_MODEL)
    parser.add_argument("--limit", type=int, default=0, help="仅评测前 N 题（0 表示全量）")
    parser.add_argument("--db", type=Path, default=SQLITE_DB_PATH, help="评测使用的 SQLite 数据库路径（默认 chips.db）")
    parser.add_argument("--no-cache", action="store_true", help="忽略本地评测缓存强制重跑")
    args = parser.parse_args()

    batch_paths = sorted(EVAL_DIR.glob("golden_qa_batch*.json"))
    if args.merge_batches or not args.dataset.exists():
        if not batch_paths:
            print("ERROR: 未找到 golden_qa_batch*.json", flush=True)
            return 1
        merged = merge_and_validate_golden_batches(batch_paths, output_path=args.dataset)
        print(
            f"已合并并校验黄金评测集 -> {args.dataset} ({len(merged)} 题, "
            f"{sum(len(x['atomic_claims']) for x in merged)} 条原子声明)",
            flush=True,
        )
        if args.merge_batches:
            return 0

    if not LLM_API_KEY or LLM_API_KEY.startswith("your_"):
        print("ERROR: 未检测到有效的 SILICONFLOW_API_KEY。", flush=True)
        return 1

    dataset: List[Dict[str, Any]] = json.loads(args.dataset.read_text(encoding="utf-8"))
    if args.limit > 0:
        dataset = dataset[: args.limit]

    client = create_openai_client(LLM_API_KEY, base_url=LLM_BASE_URL, timeout=90.0, max_retries=2)
    jobs: List[Tuple[str, int, Dict[str, Any]]] = []
    for ver in args.versions:
        for rep in range(1, args.repeats + 1):
            for item in dataset:
                jobs.append((ver, rep, item))

    print(
        f"开始执行消融评测: versions={args.versions}, questions={len(dataset)}, "
        f"repeats={args.repeats}, total_runs={len(jobs)}, judge={args.judge_model}",
        flush=True,
    )

    records: List[Dict[str, Any]] = []
    t0 = time.perf_counter()
    use_cache = not args.no_cache
    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
        future_map = {
            pool.submit(
                _run_single_eval_case,
                client,
                ver,
                rep,
                item,
                args.judge_model,
                EVAL_CACHE_DIR,
                use_cache,
                args.db,
            ): (ver, rep, item["question_id"])
            for ver, rep, item in jobs
        }
        done_cnt = 0
        for fut in as_completed(future_map):
            ver, rep, qid = future_map[fut]
            done_cnt += 1
            rec = fut.result()
            records.append(rec)
            hits = sum(1 for v in rec["claim_verdicts"] if v)
            tot = len(rec["claim_verdicts"])
            print(
                f"[{done_cnt:02d}/{len(jobs)}] {ver} r{rep} {qid} | claims={hits}/{tot} | "
                f"page_rec={rec['gold_page_recall']:.2f} | ver={rec['verifier_passed']} | "
                f"errs={rec['error_codes']} | {rec['elapsed_sec']}s",
                flush=True,
            )

    records.sort(key=lambda r: (r["version"], r["repeat"], r["question_id"]))
    summary = aggregate_metrics(records)
    payload = {
        "dataset": str(args.dataset),
        "judge_model": args.judge_model,
        "total_elapsed_sec": round(time.perf_counter() - t0, 2),
        "summary": summary,
        "records": records,
    }
    EVAL_RUNS_DIR.mkdir(parents=True, exist_ok=True)
    out_path = EVAL_RUNS_DIR / "latest_summary.json"
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    print("\n================ 消融实验汇总结果 ================", flush=True)
    for ver, m in summary["versions"].items():
        abst_str = "N/A" if m["abstention_accuracy"] is None else f"{m['abstention_accuracy']*100:.1f}%"
        print(
            f"{ver}: AtomicFaith={m['atomic_faithfulness']*100:.1f}% | Exact4/4={m['exact_4of4_rate']*100:.1f}% | "
            f"AbsMaxConf={m['abs_max_confusion_rate']*100:.1f}% | VarBleed={m['variant_bleeding_rate']*100:.1f}% | "
            f"AbstAcc={abst_str} | "
            f"GoldPageRec={m['gold_page_recall']*100:.1f}% | VerPass={m['verifier_pass_rate']*100:.1f}% | "
            f"P50={m['p50_latency_sec']}s | AvgTok=({m['avg_prompt_tokens']}/{m['avg_completion_tokens']}) | "
            f"Errors={m['error_counts']}",
            flush=True,
        )
    print(f"完整详情已保存至: {out_path}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
