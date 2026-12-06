"""本地问答可观测性日志与用户反馈闭环模块（独立于只读芯片库 chips.db，按 .gitignore 隔离）。"""

import json
import threading
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List

from src.config import PROCESSED_DIR

QUERY_LOG_PATH = PROCESSED_DIR / "query_logs.jsonl"
_LOG_LOCK = threading.Lock()


def append_query_log(
    query: str,
    result: Dict[str, Any],
    log_path: Path = QUERY_LOG_PATH,
    user_role: str = "guest",
) -> str:
    """将单次在线问答全链路快照追加写入 JSONL，并返回唯一 trace_id。"""
    trace_id = uuid.uuid4().hex[:10]
    verifier = result.get("verifier") or {}
    record = {
        "trace_id": trace_id,
        "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "user_role": (user_role or "guest").strip().lower(),
        "query": query,
        "version": result.get("version", "V3"),
        "route": result.get("route", "hybrid"),
        "intent": result.get("intent", ""),
        "sql": result.get("sql") or "",
        "sources": result.get("sources") or [],
        "verifier_passed": bool(verifier.get("passed", True)),
        "verifier_warnings": verifier.get("warnings") or [],
        "safety_card_count": len(result.get("safety_margin_card") or []),
        "elapsed_sec": float(result.get("elapsed_sec") or 0.0),
        "prompt_tokens": int(result.get("prompt_tokens") or 0),
        "completion_tokens": int(result.get("completion_tokens") or 0),
        "answer_preview": (result.get("answer") or "")[:400],
        "feedback": None,
        "feedback_note": "",
    }
    target = Path(log_path)
    try:
        with _LOG_LOCK:
            target.parent.mkdir(parents=True, exist_ok=True)
            with open(target, "a", encoding="utf-8") as f:
                f.write(json.dumps(record, ensure_ascii=False) + "\n")
    except OSError:
        pass
    return trace_id


def record_feedback(
    trace_id: str,
    rating: str,
    note: str = "",
    log_path: Path = QUERY_LOG_PATH,
) -> bool:
    """根据 trace_id 更新用户的 👍/👎 反馈与错因备注，便于后台筛选 Bad Case。"""
    if rating not in ("up", "down") or not trace_id:
        return False
    target = Path(log_path)
    if not target.exists():
        return False
    try:
        with _LOG_LOCK:
            lines = target.read_text(encoding="utf-8").splitlines()
            updated = False
            out_lines: List[str] = []
            for line in lines:
                s = line.strip()
                if not s:
                    continue
                try:
                    obj = json.loads(s)
                except json.JSONDecodeError:
                    out_lines.append(s)
                    continue
                if obj.get("trace_id") == trace_id:
                    obj["feedback"] = rating
                    obj["feedback_note"] = (note or "").strip()
                    updated = True
                out_lines.append(json.dumps(obj, ensure_ascii=False))
            if updated:
                target.write_text("\n".join(out_lines) + "\n", encoding="utf-8")
            return updated
    except OSError:
        return False


def load_query_logs(
    log_path: Path = QUERY_LOG_PATH,
    limit: int = 200,
) -> List[Dict[str, Any]]:
    """按时间倒序读取最近 limit 条问答与反馈日志。"""
    target = Path(log_path)
    if not target.exists():
        return []
    records: List[Dict[str, Any]] = []
    try:
        with _LOG_LOCK:
            lines = target.read_text(encoding="utf-8").splitlines()
        for line in lines:
            s = line.strip()
            if not s:
                continue
            try:
                records.append(json.loads(s))
            except json.JSONDecodeError:
                continue
    except OSError:
        return []
    records.reverse()
    return records[: max(1, int(limit))]
