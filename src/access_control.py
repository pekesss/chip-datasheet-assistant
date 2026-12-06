"""角色鉴权、文档密级 RBAC 策略与会话限流模块（仅依赖 Python 标准库）。"""

import hmac
import json
import os
import threading
import time
from pathlib import Path
from typing import Dict, List, Mapping, Optional, Sequence, Tuple

from src.config import PROCESSED_DIR

DOC_POLICY_PATH = PROCESSED_DIR / "doc_policies.json"
VALID_LEVELS = ("PUBLIC", "INTERNAL")
_POLICY_LOCK = threading.Lock()


def _read_policy_dict(policy_path: Path) -> Dict[str, str]:
    target = Path(policy_path)
    if not target.exists():
        return {}
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return {str(k): str(v) for k, v in data.items() if str(v) in VALID_LEVELS}
    except (OSError, json.JSONDecodeError):
        pass
    return {}


def get_doc_policies(
    doc_ids: Sequence[str],
    policy_path: Path = DOC_POLICY_PATH,
) -> Dict[str, str]:
    """获取各手册密级配置，未显式配置的手册默认属于 PUBLIC。"""
    with _POLICY_LOCK:
        stored = _read_policy_dict(policy_path)
    return {did: stored.get(did, "PUBLIC") for did in doc_ids}


def set_doc_policy(
    doc_id: str,
    level: str,
    policy_path: Path = DOC_POLICY_PATH,
) -> bool:
    """设置单份手册的访问密级（PUBLIC / INTERNAL），原子落盘。"""
    if level not in VALID_LEVELS or not doc_id:
        return False
    target = Path(policy_path)
    try:
        with _POLICY_LOCK:
            stored = _read_policy_dict(target)
            stored[doc_id] = level
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(json.dumps(stored, ensure_ascii=False, indent=2), encoding="utf-8")
        return True
    except OSError:
        return False


def filter_allowed_doc_ids(
    doc_ids: Sequence[str],
    role: str,
    policies: Optional[Mapping[str, str]] = None,
    policy_path: Path = DOC_POLICY_PATH,
) -> List[str]:
    """按用户角色在检索前过滤可访问的手册集合：guest 仅可见 PUBLIC，internal_fae/admin 可见全部。"""
    role_norm = (role or "guest").strip().lower()
    if role_norm in ("admin", "internal_fae"):
        return list(doc_ids)
    pol_map = dict(policies) if policies is not None else get_doc_policies(doc_ids, policy_path=policy_path)
    return [did for did in doc_ids if pol_map.get(did, "PUBLIC") == "PUBLIC"]


def get_admin_password(secrets_password: Optional[str] = None) -> Tuple[str, bool]:
    """读取后台密码（Secrets -> 环境变量 ADMIN_PASSWORD -> 演示口令 admin123），返回 (password, is_demo_default)。"""
    if secrets_password and str(secrets_password).strip():
        return str(secrets_password).strip(), False
    env_pwd = os.getenv("ADMIN_PASSWORD", "").strip()
    if env_pwd:
        return env_pwd, False
    return "admin123", True


def verify_login_password(input_password: str, expected_password: str) -> bool:
    """使用常量时间比较校验登录口令。"""
    if not input_password or not expected_password:
        return False
    return hmac.compare_digest(input_password.strip(), expected_password.strip())


def check_rate_limit(
    timestamps: Sequence[float],
    max_per_minute: int = 12,
    now: Optional[float] = None,
) -> Tuple[bool, List[float]]:
    """60 秒滑动窗口防刷限流校验，返回 (是否允许放行, 更新后时间窗口列表)。"""
    cur = time.time() if now is None else float(now)
    cutoff = cur - 60.0
    pruned = [float(t) for t in timestamps if float(t) >= cutoff]
    if len(pruned) >= max(1, int(max_per_minute)):
        return False, pruned
    pruned.append(cur)
    return True, pruned
