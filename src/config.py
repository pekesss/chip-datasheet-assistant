"""项目路径与环境变量配置模块（默认适配硅基流动 SiliconFlow OpenAI 兼容接口）。"""

import os
import socket
import urllib.parse
import urllib.request
from pathlib import Path

import httpx
from dotenv import load_dotenv
from openai import OpenAI

PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env")

DATA_DIR = PROJECT_ROOT / "data"
DATASHEETS_DIR = DATA_DIR / "datasheets"
PROCESSED_DIR = DATA_DIR / "processed"

SQLITE_DB_PATH = Path(
    os.getenv("SQLITE_DB_PATH", str(PROCESSED_DIR / "chips.db"))
)
if not SQLITE_DB_PATH.is_absolute():
    SQLITE_DB_PATH = PROJECT_ROOT / SQLITE_DB_PATH

CHROMA_PERSIST_DIR = Path(
    os.getenv("CHROMA_PERSIST_DIR", str(PROCESSED_DIR / "chroma_db"))
)
if not CHROMA_PERSIST_DIR.is_absolute():
    CHROMA_PERSIST_DIR = PROJECT_ROOT / CHROMA_PERSIST_DIR

LLM_API_KEY = (
    os.getenv("SILICONFLOW_API_KEY")
    or os.getenv("LLM_API_KEY")
    or os.getenv("DASHSCOPE_API_KEY", "")
)
LLM_BASE_URL = os.getenv("LLM_BASE_URL", "https://api.siliconflow.cn/v1")
LLM_MODEL = os.getenv("LLM_MODEL", "Qwen/Qwen3-30B-A3B-Instruct-2507")
OCR_MODEL = os.getenv("OCR_MODEL", "Qwen/Qwen3-VL-30B-A3B-Instruct")
EMBEDDING_MODEL = os.getenv("EMBEDDING_MODEL", "BAAI/bge-m3")
EMBEDDING_DIMENSIONS = int(os.getenv("EMBEDDING_DIMENSIONS", "1024"))
RERANK_MODEL = os.getenv("RERANK_MODEL", "BAAI/bge-reranker-v2-m3")
RERANK_URL = os.getenv("RERANK_URL", "https://api.siliconflow.cn/v1/rerank")


def should_bypass_system_proxy() -> bool:
    """支持显式直连，默认仅在本地代理未启动时自动直连。"""
    if os.getenv("MODEL_API_DIRECT", "").strip().lower() in {"1", "true", "yes", "on"}:
        return True
    proxy_url = (
        os.getenv("HTTPS_PROXY")
        or os.getenv("HTTP_PROXY")
        or os.getenv("https_proxy")
        or os.getenv("http_proxy")
        or urllib.request.getproxies().get("https")
        or urllib.request.getproxies().get("http")
        or ""
    ).strip()
    if not proxy_url:
        return False

    parsed = urllib.parse.urlparse(proxy_url if "://" in proxy_url else f"http://{proxy_url}")
    host = (parsed.hostname or "").lower()
    port = parsed.port
    if host in ("127.0.0.1", "localhost", "::1") and port:
        try:
            with socket.create_connection((host, port), timeout=0.25):
                return False
        except OSError:
            return True
    return False


def create_openai_client(
    api_key: str,
    base_url: str = LLM_BASE_URL,
    timeout: float = 90.0,
    max_retries: int = 2,
) -> OpenAI:
    """构建自动规避失效本地系统代理的 OpenAI 兼容客户端。"""
    bypass = should_bypass_system_proxy()
    http_client = httpx.Client(trust_env=not bypass, timeout=timeout)
    return OpenAI(
        api_key=api_key,
        base_url=base_url,
        timeout=timeout,
        max_retries=max_retries,
        http_client=http_client,
    )
