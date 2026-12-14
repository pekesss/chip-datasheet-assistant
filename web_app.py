"""极简芯片 Datasheet 智能选型助手 FastAPI 后端（Perplexica + Kotaemon 渐进式披露范式）。"""

from __future__ import annotations

import asyncio
import json
import os
import re
import threading
import uuid
from collections import OrderedDict
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence
from urllib.parse import quote

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from src.access_control import DOC_POLICY_PATH, check_rate_limit, filter_allowed_doc_ids, get_doc_policies
from src.config import (
    CHROMA_PERSIST_DIR,
    DATASHEETS_DIR,
    LLM_API_KEY,
    PROCESSED_DIR,
    SQLITE_DB_PATH,
)
from src.db import execute_readonly_query
from src.fae import budget_evidence, evidence_status, format_brief, resolve_followup
from src.query_logger import append_query_log, record_feedback
from src.retriever import query_assistant
from src.verifier import _CITATION_BLOCK_RE, _expand_page_tokens

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
SAMPLE_DATA_PATH = PROCESSED_DIR / "sample_chips.json"
CHAT_SESSIONS_PATH = PROCESSED_DIR / "chat_sessions.json"
_MAX_PERSISTED_THREADS = 100

_SAFETY_QUERY_RE = re.compile(
    r"(?:绝对最大|极限|损坏|耐受|超压|过压|安全裕量|6\.0\s*v|absolute\s+max|over[- ]?voltage)",
    re.IGNORECASE,
)
_SAFETY_ANSWER_RE = re.compile(r"(?:绝对最大额定值|ABSOLUTE_MAX_RATING)", re.IGNORECASE)

_STARTERS = [
    {
        "docs": ['NSI6602_Datasheet'],
        "title": "NSI6602 封装耐压与引脚对比",
        "prompt": "NSI6602 从 SOW16 改用 SOP16，请核对两种封装的 12 脚各是什么，并比较结到环境热阻 RJA 和隔离耐压 VISO。",
    },
    {
        "docs": ['NSI822x_Datasheet'],
        "title": "NSI8220 6.0V 极限红线核对",
        "prompt": "NSI8220 数字隔离器能否长期工作在 6.0V 供电？请核对推荐工作范围与绝对最大额定值。",
    },
    {
        "docs": ['NSI822x_Datasheet', 'NSI6602_Datasheet', 'NSI66x1A_NSI6611_Datasheet'],
        "title": "跨芯片隔离栅三指标筛选",
        "prompt": "只评估隔离栅规格。候选为 NSI822x 的 SOP8 和 SOW8 版本、NSI6602 的 SOW16 版本，以及 NSI66x1A 的 SOW16 版本。要求 VISO ≥ 5000 Vrms、交流工作隔离电压 VIOWM ≥ 1500 Vrms，且 1 MHz 下 CIO ≤ 0.6 pF。哪一项可以保留？其余分别卡在哪一项？",
    },
    {
        "docs": ['NSI6601_Datasheet'],
        "title": "NSI6601 量产验收上限核对",
        "prompt": "NSI6601 在 VCC1=5V、VCC2=15V、VEE2=GND2、100 kHz、环境温度 100 °C 下，可用于量产验收的 VCC1 工作电流保证上限是多少？",
    },
]

_MAX_SESSIONS = 200
_SESSION_LOCK = threading.Lock()
_SESSIONS: "OrderedDict[str, Dict[str, Any]]" = OrderedDict()
_BRIEFS: "OrderedDict[str, str]" = OrderedDict()


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=4000)
    session_id: str = Field(default_factory=lambda: uuid.uuid4().hex[:12])
    role: str = Field(default="guest")


class FeedbackRequest(BaseModel):
    trace_id: str = Field(..., min_length=1, max_length=64)
    rating: str = Field(..., pattern="^(up|down)$")
    note: str = Field(default="", max_length=500)


def _make_thread_title(message: str, max_len: int = 24) -> str:
    clean = re.sub(r"\s+", " ", (message or "").strip())
    if not clean:
        return "未命名对话"
    return clean if len(clean) <= max_len else clean[:max_len].rstrip() + "…"


def _load_sessions_store(sessions_path: Optional[Path] = None) -> Dict[str, Any]:
    path = Path(sessions_path) if sessions_path is not None else CHAT_SESSIONS_PATH
    if not path.is_file():
        return {"threads": {}}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, dict) and isinstance(raw.get("threads"), dict):
            return raw
    except (OSError, json.JSONDecodeError):
        pass
    return {"threads": {}}


def _save_sessions_store(store: Dict[str, Any], sessions_path: Optional[Path] = None) -> None:
    path = Path(sessions_path) if sessions_path is not None else CHAT_SESSIONS_PATH
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = path.with_suffix(path.suffix + f".{uuid.uuid4().hex[:6]}.tmp")
        tmp_path.write_text(json.dumps(store, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp_path, path)
    except OSError:
        pass


def list_threads(sessions_path: Optional[Path] = None) -> List[Dict[str, Any]]:
    """按更新时间倒序返回历史会话摘要列表。"""
    with _SESSION_LOCK:
        store = _load_sessions_store(sessions_path)
    items: List[Dict[str, Any]] = []
    for sid, th in (store.get("threads") or {}).items():
        if not isinstance(th, dict):
            continue
        turns = th.get("turns") or []
        if not turns:
            continue
        items.append(
            {
                "session_id": str(th.get("session_id") or sid),
                "title": str(th.get("title") or _make_thread_title(turns[0].get("user", ""))),
                "updated_at": str(th.get("updated_at") or th.get("created_at") or ""),
                "turn_count": len(turns),
            }
        )
    items.sort(key=lambda x: x["updated_at"], reverse=True)
    return items


def get_thread(session_id: str, sessions_path: Optional[Path] = None) -> Optional[Dict[str, Any]]:
    """读取单个完整历史会话。"""
    sid = (session_id or "").strip()[:64]
    if not sid:
        return None
    with _SESSION_LOCK:
        store = _load_sessions_store(sessions_path)
        th = (store.get("threads") or {}).get(sid)
    if not isinstance(th, dict):
        return None
    for turn in th.get("turns") or []:
        done = turn.get("done") or {}
        done.setdefault("evidence_status", evidence_status(done))
        if (done.get("verifier") or {}).get("passed") is not True:
            done["has_brief"] = False
            turn["brief_md"] = ""
    return th


def append_thread_turn(
    session_id: str,
    user_query: str,
    resolved_query: str,
    done_payload: Dict[str, Any],
    brief_md: str = "",
    pending_inputs: Sequence[str] = (),
    has_sources: bool = False,
    sessions_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """原子追加单轮问答并持久化到本地 JSON。"""
    sid = (session_id or "default").strip()[:64] or "default"
    now_iso = datetime.now().isoformat(timespec="seconds")
    with _SESSION_LOCK:
        store = _load_sessions_store(sessions_path)
        threads = store.setdefault("threads", {})
        th = threads.get(sid)
        if not isinstance(th, dict):
            th = {
                "session_id": sid,
                "title": _make_thread_title(user_query),
                "created_at": now_iso,
                "updated_at": now_iso,
                "history": [],
                "last_question": "",
                "last_pending_inputs": [],
                "turns": [],
            }
        turns = list(th.get("turns") or [])
        turns.append(
            {
                "user": user_query,
                "resolved": resolved_query,
                "done": dict(done_payload),
                "brief_md": brief_md or "",
                "timestamp": now_iso,
            }
        )
        history = list(th.get("history") or [])
        if has_sources:
            history = (history + [resolved_query])[-3:]
        th["turns"] = turns
        th["history"] = history
        th["last_question"] = resolved_query
        th["last_pending_inputs"] = list(pending_inputs or [])
        th["updated_at"] = now_iso
        if not th.get("title"):
            th["title"] = _make_thread_title(user_query)
        threads[sid] = th

        if len(threads) > _MAX_PERSISTED_THREADS:
            ordered = sorted(
                threads.items(),
                key=lambda kv: str((kv[1] or {}).get("updated_at") or ""),
                reverse=True,
            )
            store["threads"] = dict(ordered[:_MAX_PERSISTED_THREADS])
        _save_sessions_store(store, sessions_path)
        return dict(th)


def delete_thread(session_id: str, sessions_path: Optional[Path] = None) -> bool:
    """删除历史会话并同步清理内存缓存。"""
    sid = (session_id or "").strip()[:64]
    if not sid:
        return False
    with _SESSION_LOCK:
        _SESSIONS.pop(sid, None)
        store = _load_sessions_store(sessions_path)
        threads = store.get("threads") or {}
        if sid not in threads:
            return False
        del threads[sid]
        store["threads"] = threads
        _save_sessions_store(store, sessions_path)
        return True


def _get_session(session_id: str) -> Dict[str, Any]:
    sid = (session_id or "default").strip()[:64] or "default"
    with _SESSION_LOCK:
        if sid in _SESSIONS:
            _SESSIONS.move_to_end(sid)
            return _SESSIONS[sid]
        store = _load_sessions_store()
        th = (store.get("threads") or {}).get(sid)
        history: List[str] = []
        last_result: Optional[Dict[str, Any]] = None
        if isinstance(th, dict):
            history = list(th.get("history") or [])
            if th.get("last_question") or th.get("last_pending_inputs"):
                last_result = {
                    "question": str(th.get("last_question") or ""),
                    "pending_operating_inputs": list(th.get("last_pending_inputs") or []),
                }
        sess: Dict[str, Any] = {
            "history": history,
            "last_result": last_result,
            "rate_limit_ts": [],
        }
        _SESSIONS[sid] = sess
        while len(_SESSIONS) > _MAX_SESSIONS:
            _SESSIONS.popitem(last=False)
        return sess


def _store_brief(trace_id: str, brief_md: str) -> None:
    if not trace_id or not brief_md:
        return
    with _SESSION_LOCK:
        _BRIEFS[trace_id] = brief_md
        _BRIEFS.move_to_end(trace_id)
        while len(_BRIEFS) > 400:
            _BRIEFS.popitem(last=False)


def _get_brief(trace_id: str, sessions_path: Optional[Path] = None) -> Optional[str]:
    with _SESSION_LOCK:
        cached = _BRIEFS.get(trace_id)
        if cached:
            return cached
        store = _load_sessions_store(sessions_path)
    for th in (store.get("threads") or {}).values():
        if not isinstance(th, dict):
            continue
        for turn in reversed(th.get("turns") or []):
            done = turn.get("done") or {}
            if (done.get("trace_id") == trace_id and turn.get("brief_md")
                    and (done.get("verifier") or {}).get("passed") is True):
                return str(turn["brief_md"])
    return None


def _short_doc_label(filename: str) -> str:
    stem = Path(filename).stem
    return re.sub(r"_Datasheet$", "", stem, flags=re.IGNORECASE)


def _load_allowed_docs(role: str = "guest") -> List[str]:
    doc_ids: List[str] = []
    if SQLITE_DB_PATH.exists():
        try:
            rows = execute_readonly_query(
                SQLITE_DB_PATH,
                "SELECT doc_id FROM documents ORDER BY doc_id",
                max_rows=100,
            )
            doc_ids = [str(r["doc_id"]) for r in rows if r.get("doc_id")]
        except Exception:
            doc_ids = []
    if not SQLITE_DB_PATH.exists() and SAMPLE_DATA_PATH.exists():
        try:
            bundle = json.loads(SAMPLE_DATA_PATH.read_text(encoding="utf-8"))
            doc_ids = [str(d["doc_id"]) for d in (bundle.get("documents") or []) if d.get("doc_id")]
        except Exception:
            doc_ids = []
    policies = get_doc_policies(doc_ids, policy_path=DOC_POLICY_PATH)
    return filter_allowed_doc_ids(doc_ids, role=role, policies=policies)


def _load_library_stats(catalog) -> Dict[str, int]:
    visible = {item["doc_id"] for item in catalog}
    spec_count = 0
    if visible and SQLITE_DB_PATH.exists():
        try:
            counts = execute_readonly_query(SQLITE_DB_PATH,
                "SELECT doc_id, COUNT(*) AS n FROM spec_parameters GROUP BY doc_id", max_rows=100)
            spec_count = sum(row["n"] for row in counts if row["doc_id"] in visible)
        except Exception:
            pass
    return {"doc_count": len(catalog), "variant_count": sum(item["variant_count"] for item in catalog),
            "spec_count": spec_count}


def _load_catalog(role: str = "guest") -> List[Dict[str, Any]]:
    """返回当前角色允许访问的芯片手册目录、封装与代表料号。"""
    allowed = set(_load_allowed_docs(role))
    docs: List[Dict[str, Any]] = []
    variants: List[Dict[str, Any]] = []

    if SQLITE_DB_PATH.exists():
        try:
            docs = execute_readonly_query(
                SQLITE_DB_PATH,
                "SELECT doc_id, family_name, category, total_pages FROM documents ORDER BY doc_id",
                max_rows=100,
            )
            variants = execute_readonly_query(
                SQLITE_DB_PATH,
                "SELECT doc_id, mpn, package_code FROM part_variants ORDER BY doc_id, package_code, mpn",
                max_rows=500,
            )
        except Exception:
            docs, variants = [], []

    by_doc: Dict[str, Dict[str, Any]] = {}
    for v in variants:
        did = str(v.get("doc_id") or "")
        if not did:
            continue
        bucket = by_doc.setdefault(did, {"packages": set(), "mpns": []})
        pkg = str(v.get("package_code") or "").strip()
        if pkg:
            bucket["packages"].add(pkg)
        mpn = str(v.get("mpn") or "").strip()
        if mpn:
            bucket["mpns"].append(mpn)

    catalog: List[Dict[str, Any]] = []
    for d in docs:
        did = str(d.get("doc_id") or "").strip()
        if did not in allowed:
            continue
        filename = f"{did}.pdf"
        info = by_doc.get(did, {"packages": set(), "mpns": []})
        mpns = info["mpns"]
        catalog.append(
            {
                "doc_id": did,
                "short_doc": _short_doc_label(filename),
                "family_name": str(d.get("family_name") or _short_doc_label(filename)),
                "category": str(d.get("category") or "-"),
                "total_pages": int(d.get("total_pages") or 0),
                "variant_count": len(mpns),
                "packages": sorted(info["packages"]),
                "sample_mpns": mpns[:4],
                "filename": filename,
                "pdf_url": f"/api/pdf/{quote(filename)}?p=1#page=1&view=FitH",
            }
        )
    return catalog


def extract_cited_pdf_pages(
    answer: str,
    sources: Sequence[Dict[str, Any]],
    datasheets_dir: Path = DATASHEETS_DIR,
    max_items: int = 8,
) -> List[Dict[str, Any]]:
    """优先从正文提取 [文件名, P.X] 引用页；正文无显式引用时才回退 sources。"""
    picked: List[Dict[str, Any]] = []
    seen = set()
    base_dir = Path(datasheets_dir)

    def _try_add(raw_doc: str, page: int) -> None:
        if len(picked) >= max_items:
            return
        name = Path(str(raw_doc).strip()).name
        if not name:
            return
        if not name.lower().endswith(".pdf"):
            name = f"{name}.pdf"
        if not (base_dir / name).is_file():
            return
        pg = int(page)
        key = (name, pg)
        if pg >= 1 and key not in seen:
            seen.add(key)
            encoded = quote(name)
            picked.append(
                {
                    "doc": name,
                    "short_doc": _short_doc_label(name),
                    "page": pg,
                    "url": f"/api/pdf/{encoded}?p={pg}#page={pg}&view=FitH",
                }
            )

    for m in _CITATION_BLOCK_RE.finditer(answer or ""):
        raw_doc = m.group(1)
        if raw_doc in ("文件名", "文档名", "Doc", "Document", "filename", "source_file"):
            continue
        for pg in _expand_page_tokens(m.group(2)):
            _try_add(raw_doc, pg)

    if not picked:
        for src in sources or []:
            doc_name = str(src.get("doc") or src.get("filename") or "").strip()
            for pg in src.get("pages") or []:
                _try_add(doc_name, int(pg))

    return picked


def should_show_safety_alert(query: str, res: Dict[str, Any]) -> bool:
    """仅当问题涉及极限/过压红线或正文显式提及绝对最大额定值时才展示安全裕量告警。"""
    if not res.get("safety_margin_card"):
        return False
    if bool(res.get("asks_abs_max")):
        return True
    if _SAFETY_QUERY_RE.search(query or ""):
        return True
    if _SAFETY_ANSWER_RE.search(str(res.get("answer") or "")):
        return True
    return False


def _sse_pack(payload: Dict[str, Any]) -> str:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


app = FastAPI(title="芯片 Datasheet 智能选型助手", docs_url=None, redoc_url=None)
STATIC_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/", response_class=HTMLResponse)
async def index() -> HTMLResponse:
    index_path = STATIC_DIR / "index.html"
    if not index_path.is_file():
        raise HTTPException(status_code=500, detail="前端页面 static/index.html 缺失")
    return HTMLResponse(
        content=index_path.read_text(encoding="utf-8"),
        headers={"Cache-Control": "no-store"},
    )


@app.get("/api/meta")
async def get_meta(role: str = Query(default="guest")) -> JSONResponse:
    catalog = _load_catalog(role)
    visible = {item["doc_id"] for item in catalog}
    starters = [{"title": item["title"], "prompt": item["prompt"]} for item in _STARTERS
                if visible.issuperset(item["docs"])]
    if not starters:
        for doc in catalog[:4]:
            part = next(iter(doc["sample_mpns"]), doc["family_name"])
            starters.append({"title": f"{part} 封装与引脚", "prompt": f"请查 {part} 的封装与引脚定义，给出原文页码。"})
    stats = _load_library_stats(catalog)
    return JSONResponse({"stats": stats, "starters": starters, "catalog": catalog})



@app.get("/api/sessions")
async def get_sessions() -> JSONResponse:
    return JSONResponse({"sessions": list_threads()})


@app.get("/api/sessions/{session_id}")
async def get_session_detail(session_id: str) -> JSONResponse:
    th = get_thread(session_id)
    if th is None:
        raise HTTPException(status_code=404, detail="历史对话不存在。")
    return JSONResponse(th)


@app.delete("/api/sessions/{session_id}")
async def remove_session(session_id: str) -> JSONResponse:
    ok = delete_thread(session_id)
    if not ok:
        raise HTTPException(status_code=404, detail="历史对话不存在。")
    return JSONResponse({"ok": True})


@app.post("/api/chat/stream")
async def chat_stream(req: ChatRequest) -> StreamingResponse:
    user_query = req.message.strip()
    if not user_query:
        raise HTTPException(status_code=400, detail="请输入芯片型号或选型问题。")

    sess = _get_session(req.session_id)
    with _SESSION_LOCK:
        ok_rate, updated_ts = check_rate_limit(list(sess["rate_limit_ts"]), max_per_minute=12)
        sess["rate_limit_ts"] = updated_ts
        history = list(sess["history"])
        last_result = dict(sess["last_result"] or {})

    if not ok_rate:
        async def _rate_err():
            yield _sse_pack({"type": "error", "message": "请求过于频繁（单会话限 12 次/分钟），请稍候再试。"})
        return StreamingResponse(_rate_err(), media_type="text/event-stream")

    if not LLM_API_KEY or LLM_API_KEY.startswith("your_"):
        async def _key_err():
            yield _sse_pack({"type": "error", "message": "未检测到有效 SILICONFLOW_API_KEY，请在 .env 中配置后重启。"})
        return StreamingResponse(_key_err(), media_type="text/event-stream")

    pending = last_result.get("pending_operating_inputs") or []
    if pending and last_result.get("question"):
        history = [last_result["question"]]
    resolved = resolve_followup(user_query, history, pending)
    allowed_doc_ids = _load_allowed_docs(req.role)

    async def _event_generator():
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue = asyncio.Queue()

        def _push(kind: str, payload: Any) -> None:
            loop.call_soon_threadsafe(queue.put_nowait, (kind, payload))

        def _run_sync() -> None:
            try:
                res = query_assistant(
                    resolved,
                    db_path=SQLITE_DB_PATH,
                    version="V3",
                    api_key=LLM_API_KEY,
                    chroma_dir=CHROMA_PERSIST_DIR,
                    allowed_doc_ids=allowed_doc_ids,
                    on_stage=lambda stage: _push("stage", stage),
                    on_text=lambda full_text: _push("delta", full_text),
                )
                _push("done", res)
            except Exception as exc:
                _push("error", str(exc))

        worker = loop.run_in_executor(None, _run_sync)
        try:
            while True:
                kind, payload = await queue.get()
                if kind == "stage":
                    yield _sse_pack({"type": "stage", "stage": str(payload)})
                elif kind == "delta":
                    yield _sse_pack({"type": "delta", "text": str(payload or "")})
                elif kind == "error":
                    yield _sse_pack({"type": "error", "message": f"在线服务调用失败：{payload}"})
                    break
                elif kind == "done":
                    res = dict(payload or {})
                    res["question"] = resolved
                    trace_id = append_query_log(resolved, res, user_role=req.role)
                    res["trace_id"] = trace_id

                    keep_context = bool(res.get("sources") or res.get("current_budget"))
                    with _SESSION_LOCK:
                        if keep_context:
                            sess["history"] = (list(sess["history"]) + [resolved])[-3:]
                        sess["last_result"] = res

                    verifier = res.get("verifier") or {}
                    show_safety = should_show_safety_alert(resolved, res)
                    has_brief = bool(res.get("sources") and verifier.get("passed") is True)
                    brief_input = {
                        **res,
                        "safety_margin_card": list(res.get("safety_margin_card") or []) if show_safety else [],
                    }
                    brief_md = format_brief(resolved, brief_input) if has_brief else ""
                    if brief_md:
                        _store_brief(trace_id, brief_md)

                    citations = extract_cited_pdf_pages(
                        str(res.get("answer") or ""),
                        res.get("sources") or [],
                    )
                    done_payload: Dict[str, Any] = {
                        "type": "done",
                        "answer": str(res.get("answer") or "未生成有效回答。"),
                        "evidence_status": evidence_status(res),
                        "row_evidence": budget_evidence(res),
                        "budget_point": (res.get("current_budget") or {}).get("point", ""),
                        "budget_changes": (res.get("current_budget") or {}).get("changes", []),
                        "budget_rows": (res.get("current_budget") or {}).get("rows", []),
                        "psrr_source_rows": res.get("psrr_source_rows", []),
                        "elapsed_sec": float(res.get("elapsed_sec") or 0.0),
                        "route": str(res.get("route") or "hybrid"),
                        "verifier": {
                            "passed": verifier.get("passed"),
                            "warnings": list(verifier.get("warnings") or []),
                            "repaired": bool(verifier.get("repaired", False)),
                        },
                        "sql": str(res.get("sql") or ""),
                        "citations": citations,
                        "show_safety": show_safety,
                        "safety_card": list(res.get("safety_margin_card") or []) if show_safety else [],
                        "trace_id": trace_id,
                        "has_brief": has_brief,
                    }
                    thread = append_thread_turn(
                        req.session_id,
                        user_query=user_query,
                        resolved_query=resolved,
                        done_payload=done_payload,
                        brief_md=brief_md,
                        pending_inputs=res.get("pending_operating_inputs") or [],
                        has_sources=keep_context,
                    )
                    done_payload["session"] = {
                        "session_id": thread["session_id"],
                        "title": thread["title"],
                        "updated_at": thread["updated_at"],
                        "turn_count": len(thread.get("turns") or []),
                    }
                    yield _sse_pack(done_payload)
                    break
        finally:
            await worker

    return StreamingResponse(
        _event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@app.get("/api/brief/{trace_id}")
async def download_brief(trace_id: str) -> Response:
    safe_id = re.sub(r"[^A-Za-z0-9_-]", "", trace_id or "")
    brief_md = _get_brief(safe_id)
    if not brief_md:
        raise HTTPException(status_code=404, detail="该轮评估简报已过期或不存在。")
    return Response(
        content=brief_md.encode("utf-8"),
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="FAE_Brief_{safe_id}.md"'},
    )


@app.post("/api/feedback")
async def post_feedback(req: FeedbackRequest) -> JSONResponse:
    ok = record_feedback(req.trace_id, req.rating, req.note)
    return JSONResponse({"ok": ok})


@app.get("/api/pdf/{filename}")
async def serve_pdf(filename: str, role: str = Query(default="guest")) -> FileResponse:
    safe_name = Path(filename).name
    if (
        not safe_name
        or safe_name != filename
        or ".." in filename
        or "/" in filename
        or "\\" in filename
        or not safe_name.lower().endswith(".pdf")
    ):
        raise HTTPException(status_code=400, detail="非法文件名。")

    base_dir = DATASHEETS_DIR.resolve()
    target = (base_dir / safe_name).resolve()
    if target.parent != base_dir or not target.is_file():
        raise HTTPException(status_code=404, detail="原版 PDF 文件不存在。")

    allowed_ids = set(_load_allowed_docs(role))
    doc_id = target.stem
    if doc_id not in allowed_ids:
        raise HTTPException(status_code=403, detail="当前角色无权访问该文档。")

    return FileResponse(
        path=str(target),
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'inline; filename="{safe_name}"',
            "Cache-Control": "private, max-age=3600",
        },
    )
