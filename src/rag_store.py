"""V1（纯 RAG 基线）与 V2（Markdown 章节切片 + BM25/Dense RRF + Rerank 混合检索）独立基线模块。"""

import math
import re
import threading
import time
from bisect import bisect_right
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import chromadb
import pymupdf4llm
import requests
from openai import OpenAI
from rank_bm25 import BM25Okapi

from src.config import (
    CHROMA_PERSIST_DIR,
    EMBEDDING_DIMENSIONS,
    EMBEDDING_MODEL,
    LLM_BASE_URL,
    LLM_MODEL,
    RERANK_MODEL,
    RERANK_URL,
    LLM_API_KEY,
    should_bypass_system_proxy,
)
from src.pdf_parser import extract_clean_pages

V1_COLLECTION_NAME = "datasheets_v1"
V2_COLLECTION_NAME = "datasheets_v2"

_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_MD_HEADING_RE = re.compile(
    r"^\s*(?:#{1,4}\s+(.+)|\*\*(\d+(?:\.\d+)*\.?\s+[^\*\n]{3,90})\*\*|(\d+(?:\.\d+)*\.?\s+[A-Z][^\n]{3,90}))\s*$"
)
_ALNUM_TOKEN_RE = re.compile(r"[a-z0-9]+(?:[._/-][a-z0-9]+)*", re.IGNORECASE)
_HEADER_FOOTER_MD_RE = re.compile(
    r"^\s*(?:\*{0,2}copyright\s*©.*novosense.*|page\s+\d+(?:\s+of\s+\d+)?|novosense\s+confidential.*)\s*$",
    re.IGNORECASE,
)

# 进程级线程安全缓存：Chroma PersistentClient 单例与 BM25Okapi 实例
_CHROMA_CLIENTS: Dict[str, Any] = {}
_CHROMA_LOCK = threading.Lock()
_BM25_CACHE: Dict[Tuple[str, int], Tuple[BM25Okapi, List[str], List[Dict[str, Any]]]] = {}
_BM25_LOCK = threading.Lock()


def estimate_tokens(text: str) -> int:
    """保守估算中英文混排文本 Token 数，确保满足 Rerank < 4,000 Token 硬守卫。"""
    if not text:
        return 0
    cjk_count = len(_CJK_RE.findall(text))
    non_cjk_count = max(0, len(text) - cjk_count)
    return int(cjk_count * 1.2 + non_cjk_count / 3.2)


def enforce_token_guard(text: str, max_tokens: int = 3500) -> str:
    """硬截断文本使其估算 Token 严格不超过 max_tokens（按行优先截断，兜底按字符比例收缩）。"""
    if estimate_tokens(text) <= max_tokens:
        return text

    lines = text.splitlines(keepends=True)
    kept: List[str] = []
    running = ""
    for line in lines:
        cand = running + line
        if estimate_tokens(cand) <= max_tokens:
            kept.append(line)
            running = cand
        else:
            break

    trimmed = "".join(kept).strip()
    if trimmed and estimate_tokens(trimmed) <= max_tokens:
        return trimmed

    # 极端无换行长文本兜底按比例折半截断
    lo, hi = 0, len(text)
    best = ""
    while lo <= hi:
        mid = (lo + hi) // 2
        cand = text[:mid]
        if estimate_tokens(cand) <= max_tokens:
            best = cand
            lo = mid + 1
        else:
            hi = mid - 1
    return best.strip()


def _split_long_block(text: str, max_tokens: int) -> List[str]:
    """按空行或单行边界将超长文本拆为均 <= max_tokens 的子块。"""
    stripped = text.strip()
    if not stripped:
        return []
    if estimate_tokens(stripped) <= max_tokens:
        return [stripped]

    paragraphs = re.split(r"\n{2,}", stripped)
    chunks: List[str] = []
    curr: List[str] = []

    def _flush() -> None:
        if curr:
            joined = "\n\n".join(curr).strip()
            if joined:
                chunks.append(enforce_token_guard(joined, max_tokens=max_tokens))
            curr.clear()

    for para in paragraphs:
        p = para.strip()
        if not p:
            continue
        if estimate_tokens(p) > max_tokens:
            _flush()
            # 按单行切分超长表格或段落
            sub_lines: List[str] = []
            for line in p.splitlines():
                if estimate_tokens(line) > max_tokens:
                    if sub_lines:
                        chunks.append("\n".join(sub_lines).strip())
                        sub_lines.clear()
                    step = max(200, int(max_tokens * 2.5))
                    for pos in range(0, len(line), step):
                        chunks.append(enforce_token_guard(line[pos : pos + step], max_tokens=max_tokens))
                else:
                    cand = "\n".join(sub_lines + [line])
                    if sub_lines and estimate_tokens(cand) > max_tokens:
                        chunks.append("\n".join(sub_lines).strip())
                        sub_lines = [line]
                    else:
                        sub_lines.append(line)
            if sub_lines:
                chunks.append(enforce_token_guard("\n".join(sub_lines).strip(), max_tokens=max_tokens))
            continue

        cand_block = "\n\n".join(curr + [p])
        if curr and estimate_tokens(cand_block) > max_tokens:
            _flush()
        curr.append(p)

    _flush()
    return [c for c in chunks if c]


def chunk_pdf_v1_fixed(
    pdf_path: Path,
    chunk_chars: int = 2200,
    overlap_chars: int = 440,
) -> List[Dict[str, Any]]:
    """
    V1（纯 RAG 基线）切片器：PyMuPDF 整本纯文本 + 固定长度滑窗（20% 重叠），仅保留基础页码范围。
    """
    if not pdf_path.exists():
        raise FileNotFoundError(f"未找到 PDF 文件: {pdf_path}")

    pages = extract_clean_pages(pdf_path)
    full_parts: List[str] = []
    page_starts: List[int] = []
    page_nums: List[int] = []
    cursor = 0

    for item in pages:
        txt = item["text"].strip()
        if not txt:
            continue
        page_starts.append(cursor)
        page_nums.append(int(item["page_number"]))
        part = txt + "\n\n"
        full_parts.append(part)
        cursor += len(part)

    full_text = "".join(full_parts)
    if not full_text:
        return []

    step = max(200, chunk_chars - overlap_chars)
    doc_id = pdf_path.stem
    chunks: List[Dict[str, Any]] = []
    pos = 0
    idx = 0
    total_len = len(full_text)

    while pos < total_len:
        end = min(total_len, pos + chunk_chars)
        snippet = enforce_token_guard(full_text[pos:end].strip(), max_tokens=3500)
        if snippet:
            i0 = max(0, bisect_right(page_starts, pos) - 1)
            i1 = max(0, bisect_right(page_starts, max(pos, end - 1)) - 1)
            p_start = page_nums[i0]
            p_end = page_nums[i1]
            chunks.append(
                {
                    "id": f"{doc_id}__v1__{idx:04d}",
                    "text": snippet,
                    "doc_id": doc_id,
                    "source_file": pdf_path.name,
                    "page_start": p_start,
                    "page_end": p_end,
                    "section_title": "full_text_fixed",
                    "chunk_index": idx,
                }
            )
            idx += 1
        if end >= total_len:
            break
        pos += step

    return chunks


def _clean_markdown_page(raw_md: str) -> str:
    lines = []
    for line in (raw_md or "").splitlines():
        if _HEADER_FOOTER_MD_RE.match(line):
            continue
        lines.append(line.rstrip())
    return "\n".join(lines).strip()


def chunk_pdf_v2_markdown(
    pdf_path: Path,
    max_chunk_tokens: int = 1100,
    hard_max_tokens: int = 3500,
) -> List[Dict[str, Any]]:
    """
    V2（增强混合检索）切片器：pymupdf4llm 按页转 Markdown + 章节标题切分 + <4,000 Token 硬守卫。
    """
    if not pdf_path.exists():
        raise FileNotFoundError(f"未找到 PDF 文件: {pdf_path}")

    page_items = pymupdf4llm.to_markdown(str(pdf_path), page_chunks=True)
    doc_id = pdf_path.stem
    chunks: List[Dict[str, Any]] = []
    active_section = "Overview / Front Page"
    idx = 0

    for p_idx, item in enumerate(page_items):
        meta = item.get("metadata") or {}
        p_num = int(meta.get("page_number") or (p_idx + 1))
        toc_items = item.get("toc_items") or []
        if toc_items:
            last_toc = toc_items[-1]
            if isinstance(last_toc, (list, tuple)) and len(last_toc) >= 2:
                active_section = str(last_toc[1]).strip() or active_section

        cleaned_md = _clean_markdown_page(item.get("text") or "")
        if not cleaned_md:
            continue

        # 按页内章节标题切为逻辑节片段
        segments: List[Tuple[str, str]] = []
        curr_sec = active_section
        buf: List[str] = []

        for line in cleaned_md.splitlines():
            m_head = _MD_HEADING_RE.match(line)
            if m_head:
                heading_text = next((g for g in m_head.groups() if g), "").strip()
                if buf:
                    body = "\n".join(buf).strip()
                    if body:
                        segments.append((curr_sec, body))
                    buf.clear()
                if heading_text:
                    curr_sec = heading_text[:120]
                    active_section = curr_sec
            buf.append(line)

        if buf:
            body = "\n".join(buf).strip()
            if body:
                segments.append((curr_sec, body))

        # 合并短节并按 hard_max_tokens 拆长节，同时每块注入文件/页码/章节锚点
        target_cap = min(max_chunk_tokens, hard_max_tokens - 120)
        for sec_title, seg_body in segments:
            prefix = f"[Document: {pdf_path.name} | Page: {p_num} | Section: {sec_title}]\n"
            prefix_tok = estimate_tokens(prefix) + 8
            body_budget = max(300, target_cap - prefix_tok)
            sub_parts = _split_long_block(seg_body, max_tokens=body_budget)
            for part in sub_parts:
                full_chunk = enforce_token_guard(prefix + part, max_tokens=hard_max_tokens)
                chunks.append(
                    {
                        "id": f"{doc_id}__v2__{idx:04d}",
                        "text": full_chunk,
                        "doc_id": doc_id,
                        "source_file": pdf_path.name,
                        "page_start": p_num,
                        "page_end": p_num,
                        "section_title": sec_title,
                        "chunk_index": idx,
                    }
                )
                idx += 1

    return chunks


def _build_embedding_kwargs(texts: List[str]) -> Dict[str, Any]:
    kwargs: Dict[str, Any] = {"model": EMBEDDING_MODEL, "input": texts}
    if any(k in EMBEDDING_MODEL for k in ("text-embedding-", "Qwen3-Embedding")):
        kwargs["dimensions"] = EMBEDDING_DIMENSIONS
    return kwargs


def embed_texts(
    client: OpenAI, texts: List[str], batch_size: int = 16
) -> Tuple[List[List[float]], int]:
    """批量生成向量（含 3 次指数退避重试），返回 (vectors, total_prompt_tokens)。"""
    if not texts:
        return [], 0

    vectors: List[List[float]] = []
    total_tokens = 0
    for start in range(0, len(texts), batch_size):
        batch = [enforce_token_guard(t, max_tokens=3500) for t in texts[start : start + batch_size]]
        last_err: Optional[Exception] = None
        resp = None
        for attempt in range(3):
            try:
                resp = client.embeddings.create(**_build_embedding_kwargs(batch))
                break
            except Exception as exc:
                last_err = exc
                time.sleep(1.5 * (attempt + 1))
        if resp is None:
            raise RuntimeError(f"Embedding 调用失败 (batch {start}): {last_err}")
        ordered = sorted(resp.data, key=lambda d: d.index)
        vectors.extend(item.embedding for item in ordered)
        if resp.usage and resp.usage.prompt_tokens:
            total_tokens += int(resp.usage.prompt_tokens)

    return vectors, total_tokens


def _get_chroma_collection(chroma_dir: Path, name: str):
    chroma_dir = Path(chroma_dir)
    chroma_dir.mkdir(parents=True, exist_ok=True)
    key = str(chroma_dir.resolve())
    with _CHROMA_LOCK:
        chroma_client = _CHROMA_CLIENTS.get(key)
        if chroma_client is None:
            chroma_client = chromadb.PersistentClient(path=str(chroma_dir))
            _CHROMA_CLIENTS[key] = chroma_client
        return chroma_client.get_or_create_collection(
            name=name,
            metadata={"hnsw:space": "cosine"},
        )


def clear_bm25_cache() -> None:
    """清空进程内 BM25 索引缓存（入库更新后自动触发）。"""
    with _BM25_LOCK:
        _BM25_CACHE.clear()


def ingest_pdf_to_chroma(
    client: OpenAI,
    pdf_path: Path,
    chroma_dir: Path = CHROMA_PERSIST_DIR,
    modes: Sequence[str] = ("v1", "v2"),
) -> Dict[str, Any]:
    """将单份 Datasheet 切片并向量化写入 ChromaDB（支持 V1 / V2 独立幂等重跑）。"""
    t0 = time.perf_counter()
    doc_id = pdf_path.stem
    report: Dict[str, Any] = {"source_file": pdf_path.name, "doc_id": doc_id}
    total_emb_tokens = 0

    if "v1" in modes:
        v1_chunks = chunk_pdf_v1_fixed(pdf_path)
        col_v1 = _get_chroma_collection(chroma_dir, V1_COLLECTION_NAME)
        try:
            col_v1.delete(where={"doc_id": doc_id})
        except Exception:
            pass
        vecs_v1, tok_v1 = embed_texts(client, [c["text"] for c in v1_chunks])
        total_emb_tokens += tok_v1
        if v1_chunks:
            col_v1.upsert(
                ids=[c["id"] for c in v1_chunks],
                documents=[c["text"] for c in v1_chunks],
                embeddings=vecs_v1,
                metadatas=[
                    {
                        "doc_id": c["doc_id"],
                        "source_file": c["source_file"],
                        "page_start": int(c["page_start"]),
                        "page_end": int(c["page_end"]),
                        "section_title": str(c["section_title"]),
                        "chunk_index": int(c["chunk_index"]),
                    }
                    for c in v1_chunks
                ],
            )
        report["v1_chunks"] = len(v1_chunks)
        report["v1_max_tokens"] = max((estimate_tokens(c["text"]) for c in v1_chunks), default=0)

    if "v2" in modes:
        v2_chunks = chunk_pdf_v2_markdown(pdf_path)
        col_v2 = _get_chroma_collection(chroma_dir, V2_COLLECTION_NAME)
        try:
            col_v2.delete(where={"doc_id": doc_id})
        except Exception:
            pass
        vecs_v2, tok_v2 = embed_texts(client, [c["text"] for c in v2_chunks])
        total_emb_tokens += tok_v2
        if v2_chunks:
            col_v2.upsert(
                ids=[c["id"] for c in v2_chunks],
                documents=[c["text"] for c in v2_chunks],
                embeddings=vecs_v2,
                metadatas=[
                    {
                        "doc_id": c["doc_id"],
                        "source_file": c["source_file"],
                        "page_start": int(c["page_start"]),
                        "page_end": int(c["page_end"]),
                        "section_title": str(c["section_title"]),
                        "chunk_index": int(c["chunk_index"]),
                    }
                    for c in v2_chunks
                ],
            )
        report["v2_chunks"] = len(v2_chunks)
        report["v2_max_tokens"] = max((estimate_tokens(c["text"]) for c in v2_chunks), default=0)
        clear_bm25_cache()

    report["embedding_tokens"] = total_emb_tokens
    report["elapsed_sec"] = round(time.perf_counter() - t0, 2)
    return report


def tokenize_for_bm25(text: str) -> List[str]:
    """半导体 Datasheet 专用中英混合分词：保留完整料号/封装（如 nsi6602b-dswr）、拆分子词并做中文 bigram。"""
    lowered = (text or "").lower()
    tokens: List[str] = []

    for m in _ALNUM_TOKEN_RE.finditer(lowered):
        full_tok = m.group(0)
        tokens.append(full_tok)
        if any(sep in full_tok for sep in ("-", "_", "/")):
            for sub in re.split(r"[-_/]+", full_tok):
                if sub and sub != full_tok:
                    tokens.append(sub)

    cjk_runs = re.findall(r"[\u4e00-\u9fff]+", lowered)
    for run in cjk_runs:
        for ch in run:
            tokens.append(ch)
        for i in range(len(run) - 1):
            tokens.append(run[i : i + 2])

    return tokens


def rrf_fuse(
    dense_hits: List[Dict[str, Any]],
    bm25_hits: List[Dict[str, Any]],
    k: int = 60,
    top_n: int = 20,
) -> List[Dict[str, Any]]:
    """倒数排名融合（Reciprocal Rank Fusion），对双路同时命中的文档提权。"""
    scores: Dict[str, float] = {}
    docs_by_id: Dict[str, Dict[str, Any]] = {}

    for rank, item in enumerate(dense_hits, start=1):
        cid = item["id"]
        scores[cid] = scores.get(cid, 0.0) + 1.0 / (k + rank)
        docs_by_id.setdefault(cid, dict(item))
        docs_by_id[cid]["dense_rank"] = rank

    for rank, item in enumerate(bm25_hits, start=1):
        cid = item["id"]
        scores[cid] = scores.get(cid, 0.0) + 1.0 / (k + rank)
        docs_by_id.setdefault(cid, dict(item))
        docs_by_id[cid]["bm25_rank"] = rank

    fused: List[Dict[str, Any]] = []
    for cid, score in sorted(scores.items(), key=lambda x: x[1], reverse=True)[:top_n]:
        entry = dict(docs_by_id[cid])
        entry["rrf_score"] = round(score, 6)
        fused.append(entry)
    return fused


def rerank_chunks(
    query: str,
    candidates: List[Dict[str, Any]],
    top_n: int = 6,
    timeout: float = 30.0,
) -> Tuple[List[Dict[str, Any]], bool, float]:
    """调用硅基流动 Rerank 接口重排（强控 <=500 篇且每篇 <4,000 Token；异常时优雅退回 RRF 顺序）。"""
    if not candidates:
        return [], False, 0.0
    if not LLM_API_KEY or LLM_API_KEY.startswith("your_"):
        return candidates[:top_n], False, 0.0

    capped = candidates[:500]
    safe_docs = [enforce_token_guard(c["text"], max_tokens=3500) for c in capped]
    headers = {
        "Authorization": f"Bearer {LLM_API_KEY}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": RERANK_MODEL,
        "query": query,
        "documents": safe_docs,
        "top_n": min(top_n, len(safe_docs)),
        "return_documents": False,
    }

    t0 = time.perf_counter()
    try:
        with requests.Session() as session:
            session.trust_env = not should_bypass_system_proxy()
            resp = session.post(RERANK_URL, headers=headers, json=payload, timeout=timeout)
        elapsed = time.perf_counter() - t0
        if resp.status_code == 200:
            results = resp.json().get("results") or []
            reranked: List[Dict[str, Any]] = []
            for r in results:
                idx = int(r["index"])
                if 0 <= idx < len(capped):
                    item = dict(capped[idx])
                    item["rerank_score"] = float(r.get("relevance_score", 0.0))
                    reranked.append(item)
            if reranked:
                return reranked[:top_n], True, elapsed
    except Exception:
        pass

    return capped[:top_n], False, round(time.perf_counter() - t0, 3)


def _get_v2_bm25_index(
    chroma_dir: Path,
) -> Tuple[Optional[BM25Okapi], List[str], List[str], List[Dict[str, Any]]]:
    col = _get_chroma_collection(chroma_dir, V2_COLLECTION_NAME)
    cnt = col.count()
    if cnt == 0:
        return None, [], [], []

    cache_key = (str(Path(chroma_dir).resolve()), cnt)
    with _BM25_LOCK:
        if cache_key in _BM25_CACHE:
            bm25, docs, metas = _BM25_CACHE[cache_key]
            return bm25, [m.get("_id", f"doc_{i}") for i, m in enumerate(metas)], docs, metas

        raw = col.get(include=["documents", "metadatas"])
        ids = list(raw.get("ids") or [])
        docs = list(raw.get("documents") or [])
        metas_raw = list(raw.get("metadatas") or [])
        metas: List[Dict[str, Any]] = []
        for cid, m in zip(ids, metas_raw):
            md = dict(m or {})
            md["_id"] = cid
            metas.append(md)

        tokenized_corpus = [tokenize_for_bm25(d) for d in docs]
        bm25 = BM25Okapi(tokenized_corpus)
        _BM25_CACHE.clear()
        _BM25_CACHE[cache_key] = (bm25, docs, metas)
        return bm25, ids, docs, metas


def _format_dense_results(res: Dict[str, Any]) -> List[Dict[str, Any]]:
    ids = (res.get("ids") or [[]])[0]
    docs = (res.get("documents") or [[]])[0]
    metas = (res.get("metadatas") or [[]])[0]
    dists = (res.get("distances") or [[]])[0]
    hits: List[Dict[str, Any]] = []
    for cid, doc, meta, dist in zip(ids, docs, metas, dists):
        md = dict(meta or {})
        hits.append(
            {
                "id": cid,
                "text": doc,
                "doc_id": md.get("doc_id", ""),
                "source_file": md.get("source_file", ""),
                "page_start": int(md.get("page_start") or 1),
                "page_end": int(md.get("page_end") or md.get("page_start") or 1),
                "section_title": md.get("section_title", ""),
                "dense_score": round(1.0 - float(dist), 4),
            }
        )
    return hits


def retrieve_v1(
    query: str,
    client: OpenAI,
    chroma_dir: Path = CHROMA_PERSIST_DIR,
    top_k: int = 6,
    doc_id_filter: Optional[str] = None,
) -> Tuple[List[Dict[str, Any]], int, float]:
    """V1 纯稠密向量召回。"""
    t0 = time.perf_counter()
    col = _get_chroma_collection(chroma_dir, V1_COLLECTION_NAME)
    if col.count() == 0:
        return [], 0, 0.0

    q_vecs, emb_tok = embed_texts(client, [query])
    query_kwargs: Dict[str, Any] = {
        "query_embeddings": q_vecs,
        "n_results": min(top_k, col.count()),
        "include": ["documents", "metadatas", "distances"],
    }
    if doc_id_filter:
        query_kwargs["where"] = {"doc_id": doc_id_filter}
    res = col.query(**query_kwargs)
    return _format_dense_results(res), emb_tok, time.perf_counter() - t0


def retrieve_v2(
    query: str,
    client: OpenAI,
    chroma_dir: Path = CHROMA_PERSIST_DIR,
    dense_k: int = 15,
    bm25_k: int = 15,
    rrf_k: int = 20,
    top_n: int = 6,
    use_rerank: bool = True,
    doc_id_filter: Optional[str] = None,
    allowed_doc_ids: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """V2（兼作 V3 正文检索底层）混合检索：Dense + BM25 -> RRF 融合 -> BGE Rerank 重排。"""
    t0 = time.perf_counter()
    col = _get_chroma_collection(chroma_dir, V2_COLLECTION_NAME)
    total_cnt = col.count()
    if total_cnt == 0 or allowed_doc_ids == []:
        return {
            "chunks": [],
            "embedding_tokens": 0,
            "rerank_used": False,
            "dense_fallback": False,
            "elapsed_sec": 0.0,
        }

    dense_hits: List[Dict[str, Any]] = []
    emb_tok = 0
    dense_fallback = False
    try:
        q_vecs, emb_tok = embed_texts(client, [query])
        query_kwargs: Dict[str, Any] = {
            "query_embeddings": q_vecs,
            "n_results": min(dense_k, total_cnt),
            "include": ["documents", "metadatas", "distances"],
        }
        if doc_id_filter:
            query_kwargs["where"] = {"doc_id": doc_id_filter}
        if allowed_doc_ids is not None and not doc_id_filter:
            query_kwargs["where"] = {"doc_id": {"$in": list(allowed_doc_ids)}}
        dense_res = col.query(**query_kwargs)
        dense_hits = _format_dense_results(dense_res)
    except Exception:
        dense_hits = []
        emb_tok = 0
        dense_fallback = True

    bm25, ids, docs, metas = _get_v2_bm25_index(chroma_dir)
    bm25_hits: List[Dict[str, Any]] = []
    if bm25 is not None:
        q_tokens = tokenize_for_bm25(query)
        scores = bm25.get_scores(q_tokens)
        ranked_indices = sorted(range(len(scores)), key=lambda i: scores[i], reverse=True)
        for idx in ranked_indices:
            if scores[idx] <= 0:
                break
            md = metas[idx]
            if allowed_doc_ids is not None and md.get("doc_id") not in allowed_doc_ids:
                continue
            if doc_id_filter and md.get("doc_id") != doc_id_filter:
                continue
            bm25_hits.append(
                {
                    "id": ids[idx],
                    "text": docs[idx],
                    "doc_id": md.get("doc_id", ""),
                    "source_file": md.get("source_file", ""),
                    "page_start": int(md.get("page_start") or 1),
                    "page_end": int(md.get("page_end") or md.get("page_start") or 1),
                    "section_title": md.get("section_title", ""),
                    "bm25_score": round(float(scores[idx]), 4),
                }
            )
            if len(bm25_hits) >= bm25_k:
                break

    fused = rrf_fuse(dense_hits, bm25_hits, k=60, top_n=rrf_k)
    if use_rerank:
        final_chunks, rerank_used, _ = rerank_chunks(query, fused, top_n=top_n)
    else:
        final_chunks, rerank_used = fused[:top_n], False

    return {
        "chunks": final_chunks,
        "embedding_tokens": emb_tok,
        "rerank_used": rerank_used,
        "dense_fallback": dense_fallback,
        "elapsed_sec": round(time.perf_counter() - t0, 3),
    }


def _dedup_sources(chunks: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    seen = set()
    sources: List[Dict[str, Any]] = []
    for c in chunks:
        doc = c.get("source_file", "")
        p0 = int(c.get("page_start") or 1)
        p1 = int(c.get("page_end") or p0)
        key = (doc, p0, p1)
        if doc and key not in seen:
            seen.add(key)
            sources.append({"doc": doc, "page_start": p0, "page_end": p1})
    return sources


def _generate_rag_answer(
    client: OpenAI, system_prompt: str, query: str, chunks: List[Dict[str, Any]]
) -> Tuple[str, int, int]:
    context_blocks = []
    for i, c in enumerate(chunks, start=1):
        p_label = (
            f"P.{c['page_start']}"
            if c["page_start"] == c["page_end"]
            else f"P.{c['page_start']}-{c['page_end']}"
        )
        context_blocks.append(f"--- 片段 {i} [{c['source_file']}, {p_label}] ---\n{c['text']}")
    user_prompt = f"用户问题：{query}\n\n检索到的芯片手册片段：\n" + "\n\n".join(context_blocks)

    extra_kwargs: Dict[str, Any] = {}
    if "dashscope" in LLM_BASE_URL.lower():
        extra_kwargs["extra_body"] = {"enable_thinking": False}

    resp = client.chat.completions.create(
        model=LLM_MODEL,
        temperature=0.0,
        max_tokens=1536,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        **extra_kwargs,
    )
    answer = (resp.choices[0].message.content or "").strip()
    usage = resp.usage
    pt = int(usage.prompt_tokens) if usage and usage.prompt_tokens else 0
    ct = int(usage.completion_tokens) if usage and usage.completion_tokens else 0
    return answer, pt, ct


def answer_v1(
    query: str,
    client: OpenAI,
    chroma_dir: Path = CHROMA_PERSIST_DIR,
    top_k: int = 6,
) -> Dict[str, Any]:
    """V1（纯 RAG 基线）端到端问答：固定切片 + 稠密召回 + 常规问答 Prompt。"""
    t0 = time.perf_counter()
    chunks, emb_tok, _ = retrieve_v1(query, client, chroma_dir=chroma_dir, top_k=top_k)
    if not chunks:
        return {
            "version": "V1",
            "answer": "知识库为空或未检索到相关芯片手册内容。",
            "sources": [],
            "retrieved_chunks": [],
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "embedding_tokens": emb_tok,
            "rerank_used": False,
            "elapsed_sec": round(time.perf_counter() - t0, 3),
        }

    system_prompt = (
        "你是半导体芯片文档问答助手。请根据提供的芯片手册片段回答用户问题，"
        "尽量给出关键数值、封装说明与来源页码；若片段中未提及请如实说明。"
    )
    ans, pt, ct = _generate_rag_answer(client, system_prompt, query, chunks)
    return {
        "version": "V1",
        "answer": ans,
        "sources": _dedup_sources(chunks),
        "retrieved_chunks": chunks,
        "prompt_tokens": pt,
        "completion_tokens": ct,
        "embedding_tokens": emb_tok,
        "rerank_used": False,
        "elapsed_sec": round(time.perf_counter() - t0, 3),
    }


def answer_v2(
    query: str,
    client: OpenAI,
    chroma_dir: Path = CHROMA_PERSIST_DIR,
    top_n: int = 6,
) -> Dict[str, Any]:
    """V2（常规混合检索 + 重排基线）端到端问答：Markdown 章节 + RRF + BGE Rerank + 工程化防幻觉 Prompt。"""
    t0 = time.perf_counter()
    ret = retrieve_v2(query, client, chroma_dir=chroma_dir, top_n=top_n, use_rerank=True)
    chunks = ret["chunks"]
    if not chunks:
        return {
            "version": "V2",
            "answer": "知识库为空或未检索到相关芯片手册内容。",
            "sources": [],
            "retrieved_chunks": [],
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "embedding_tokens": ret["embedding_tokens"],
            "rerank_used": ret["rerank_used"],
            "elapsed_sec": round(time.perf_counter() - t0, 3),
        }

    system_prompt = (
        "你是资深半导体模拟与隔离芯片 FAE 助手。请严格依据检索到的 Markdown 手册片段回答用户问题：\n"
        "1. 严格区分『Recommended Operating Conditions（推荐工作条件）』与『Absolute Maximum Ratings（绝对最大额定值）』，绝不能将极限值误作长期推荐工作范围；\n"
        "2. 若参数按不同子型号或不同封装（如 SOP16 vs SOW16）分化，必须逐一列清并注明对应测试前提（VDD、Ta、脚注）；\n"
        "3. 每个核心结论后必须标注原文出处 `[文件名, P.X]`；\n"
        "4. 若片段未包含该数据或需要读取特性曲线图（如热降额曲线/瞬态波形）才能精准读值，必须明确拒答并指引查阅对应手册页码。"
    )
    ans, pt, ct = _generate_rag_answer(client, system_prompt, query, chunks)
    return {
        "version": "V2",
        "answer": ans,
        "sources": _dedup_sources(chunks),
        "retrieved_chunks": chunks,
        "prompt_tokens": pt,
        "completion_tokens": ct,
        "embedding_tokens": ret["embedding_tokens"],
        "rerank_used": ret["rerank_used"],
        "elapsed_sec": round(time.perf_counter() - t0, 3),
    }
